"""ИИ-анализ закономерностей в заявках: повторяющиеся проблемы, перегруженные дома, «медленные» категории."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from ai.forecast import Forecaster, human

WINDOW_DAYS, REPEAT_MIN, SLOW_HOURS = 60, 3, 72


def find_patterns(requests, history=None, now=None):
    """requests — строки из data.requests_for_analysis(); history — data.history_hours().
    Возвращает [{kind, level, title, text, ids}] — самые важные сверху. Правила прозрачны: каждое объяснено пользователю."""
    now = now or datetime.now(); since = now - timedelta(days=WINDOW_DAYS)
    recent = [r for r in requests if datetime.fromisoformat(r["created_at"]) >= since]
    out = []
    # 1. одна и та же проблема по одному адресу снова и снова
    groups = defaultdict(list)
    for r in recent: groups[(r["addr"], r["cat"])].append(r)
    for (addr, cat), rs in groups.items():
        if len(rs) >= REPEAT_MIN:
            high = sum(r["prio"] == "high" for r in rs)
            out.append(dict(kind="repeat", level="high" if high else "mid", ids=[r["id"] for r in rs],
                            title=f"Повторяется проблема «{cat}» по адресу {addr}",
                            text=f"За {WINDOW_DAYS} дней подано {len(rs)} заявок" + (f", из них {high} срочных" if high else "") +
                                 ". Похоже, разовые ремонты не помогают — стоит назначить плановый осмотр и найти причину."))
    # 2. дом, на который приходится непропорционально много активных заявок
    active = Counter(r["addr"] for r in requests if r["status"] != "done")
    total = sum(active.values())
    if total >= 6:
        addr, n = active.most_common(1)[0]
        if n / total >= 0.4:
            out.append(dict(kind="house", level="mid", ids=[r["id"] for r in requests if r["addr"] == addr and r["status"] != "done"],
                            title=f"Высокая нагрузка на дом {addr}",
                            text=f"На него приходится {n} из {total} активных заявок ({n / total:.0%}). Имеет смысл проверить общее состояние дома."))
    # 3. категории, которые выполняются дольше всего, и в которых есть незакрытые заявки
    if history:
        fc = Forecaster().fit(history)
        openc = Counter(r["cat"] for r in requests if r["status"] != "done")
        for cat, n, med in fc.categories():
            if n >= 3 and med >= SLOW_HOURS and openc.get(cat):
                out.append(dict(kind="slow", level="mid", ids=[r["id"] for r in requests if r["cat"] == cat and r["status"] != "done"],
                                title=f"Категория «{cat}» выполняется долго",
                                text=f"Обычно такие заявки закрываются за {human(med)} (по {n} выполненным), сейчас открыто: {openc[cat]}. Можно заранее заказать материалы или привлечь второго мастера."))
    order = {"high": 0, "mid": 1}
    return sorted(out, key=lambda p: (order[p["level"]], -len(p["ids"])))
