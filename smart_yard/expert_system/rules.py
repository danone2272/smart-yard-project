"""База правил «ЕСЛИ–ТО» для заявок «Умного двора»."""
from dataclasses import dataclass, field
from typing import Callable, List, Optional

HIGH, LOW = 7.0, 4.0     # «высокий» / «низкий» балл по шкале 1–10
COST_HIGH = 8.0          # «дорогая / трудоёмкая» работа
TIE_EPS = 0.20           # «одинаковый приоритет»: разница итоговых баллов
DISAGREE_STD = 1.5       # расхождение экспертов (σ)
MASTER_LOAD = 3          # мастер перегружен, если активных заявок >= 3
HOUSE_LOAD = 5           # дом проблемный, если активных заявок >= 5
DB_PRIO = {"high": "высокий", "mid": "средний", "low": "низкий"}


@dataclass
class Facts:
    """Факты о заявке: оценки экспертов + данные из БД."""
    rid: int
    title: str
    cat: str
    addr: str
    master: Optional[str]
    db_prio: str                      # high / mid / low — как сейчас в заявке
    safety: float = 0; scale: float = 0; urgency: float = 0; cost: float = 0
    stds: List[float] = field(default_factory=lambda: [0, 0, 0, 0])
    total: float = 0.0
    exp_priority: str = "средний"     # его выставляют правила R1/R2
    free_masters: List[str] = field(default_factory=list)   # свободные мастера нужной категории
    free_any: List[str] = field(default_factory=list)       # все свободные мастера
    master_load: int = 0              # активных заявок у назначенного мастера
    house_active: int = 0             # активных заявок в доме


@dataclass
class Rule:
    rule_id: str
    name: str
    if_text: str
    then_text: str
    scope: str                        # "alt" — для заявки, "pair" — для пары заявок
    check: Callable
    detail: Callable
    advice: Callable
    sets_priority: Optional[str] = None


def _r3_advice(f):
    if f.free_masters:
        return f"Назначить свободного профильного мастера: {f.free_masters[0]}."
    if f.free_any:
        return f"Профильного мастера нет — назначить свободного: {', '.join(f.free_any)}."
    return "Все мастера заняты — привлечь подрядчика."


def _r6_advice(a, b):
    s, l = (a, b) if a.cost <= b.cost else (b, a)
    return (f"Приоритеты близки: сначала №{s.rid} «{s.title}» (затраты {s.cost:.1f}), "
            f"затем №{l.rid} «{l.title}» (затраты {l.cost:.1f}).")


# Порядок важен: R1/R2 определяют экспертный приоритет, остальные его используют.
RULES: List[Rule] = [
    Rule("R1", "Опасно и срочно",
         f"ЕСЛИ безопасность ≥ {HIGH:g} И срочность ≥ {HIGH:g}",
         "ТО установить высокий приоритет", "alt",
         lambda f: f.safety >= HIGH and f.urgency >= HIGH,
         lambda f: f"безопасность {f.safety:.1f}, срочность {f.urgency:.1f}",
         lambda f: "Высокий приоритет: выполнять в первую очередь.", "высокий"),
    Rule("R2", "Безопасно и не срочно",
         f"ЕСЛИ безопасность ≤ {LOW:g} И срочность ≤ {LOW:g}",
         "ТО установить низкий приоритет", "alt",
         lambda f: f.safety <= LOW and f.urgency <= LOW,
         lambda f: f"безопасность {f.safety:.1f}, срочность {f.urgency:.1f}",
         lambda f: "Низкий приоритет: выполнить в плановом порядке.", "низкий"),
    Rule("R3", "Важная заявка без мастера",
         "ЕСЛИ мастер не назначен И приоритет высокий (в заявке или по оценке экспертов)",
         "ТО назначить мастера немедленно", "alt",
         lambda f: f.master is None and (f.exp_priority == "высокий" or f.db_prio == "high"),
         lambda f: f"мастер не назначен; приоритет в заявке «{DB_PRIO[f.db_prio]}», по оценке «{f.exp_priority}»",
         _r3_advice),
    Rule("R4", "Затронуто много жителей",
         f"ЕСЛИ масштаб (число затронутых жителей) ≥ {HIGH:g}",
         "ТО оповестить жителей дома о проблеме и сроках", "alt",
         lambda f: f.scale >= HIGH,
         lambda f: f"масштаб {f.scale:.1f}",
         lambda f: f"Разместить объявление для жителей ({f.addr}) о проблеме и сроках ремонта."),
    Rule("R5", "Дорогая работа",
         f"ЕСЛИ затраты и трудоёмкость ≥ {COST_HIGH:g}",
         "ТО согласовать смету с УК и разбить работу на этапы", "alt",
         lambda f: f.cost >= COST_HIGH,
         lambda f: f"затраты {f.cost:.1f}",
         lambda f: "Согласовать смету с УК и разбить работу на этапы."),
    Rule("R6", "Одинаковый приоритет",
         f"ЕСЛИ у двух заявок итоговые баллы различаются менее чем на {TIE_EPS:g}",
         "ТО сначала выполнить заявку с меньшими затратами", "pair",
         lambda a, b: abs(a.total - b.total) < TIE_EPS,
         lambda a, b: f"баллы {a.total:.2f} и {b.total:.2f}; затраты {a.cost:.1f} и {b.cost:.1f}",
         _r6_advice),
    Rule("R7", "Приоритет в заявке не совпадает с оценкой",
         "ЕСЛИ приоритет в заявке отличается от приоритета по оценке экспертов (высокий/низкий)",
         "ТО пересмотреть приоритет заявки", "alt",
         lambda f: f.exp_priority != "средний" and DB_PRIO[f.db_prio] != f.exp_priority,
         lambda f: f"в заявке «{DB_PRIO[f.db_prio]}», по оценке «{f.exp_priority}»",
         lambda f: f"Изменить приоритет заявки на «{f.exp_priority}»."),
    Rule("R8", "Мастер перегружен",
         f"ЕСЛИ у назначенного мастера {MASTER_LOAD} и более активных заявок",
         "ТО перераспределить часть заявок между мастерами", "alt",
         lambda f: f.master is not None and f.master_load >= MASTER_LOAD,
         lambda f: f"у мастера «{f.master}» активных заявок: {f.master_load}",
         lambda f: f"Перераспределить заявки мастера «{f.master}» — он перегружен."),
    Rule("R9", "Проблемный дом",
         f"ЕСЛИ в доме {HOUSE_LOAD} и более активных заявок",
         "ТО провести комплексный осмотр дома", "alt",
         lambda f: f.house_active >= HOUSE_LOAD,
         lambda f: f"в доме «{f.addr}» активных заявок: {f.house_active}",
         lambda f: f"Провести комплексный осмотр дома «{f.addr}» — заявки могут иметь общую причину."),
    Rule("R10", "Эксперты расходятся во мнениях",
         f"ЕСЛИ разброс оценок экспертов по критерию (σ) > {DISAGREE_STD:g}",
         "ТО провести ещё один раунд оценки (метод Дельфи)", "alt",
         lambda f: max(f.stds) > DISAGREE_STD,
         lambda f: "σ: безопасность {:.2f}, масштаб {:.2f}, срочность {:.2f}, затраты {:.2f}".format(*f.stds),
         lambda f: "Оценки экспертов расходятся — провести второй раунд (Дельфи)."),
]
