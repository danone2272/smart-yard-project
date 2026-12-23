"""Прогноз срока выполнения заявки по истории уже выполненных заявок (медиана и «обычный разброс» по категории)."""
from statistics import median

MIN_SAMPLES = 3   # меньше примеров в категории — берём общую статистику; меньше и в целом — честно отвечаем «мало данных»


def _quantile(sorted_vals, q):
    if len(sorted_vals) == 1: return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1); lo = int(pos); hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


class Forecaster:
    """fit(rows): rows — [{cat, prio, hours}]. predict(cat) → {hours, low, high, n, scope} или None."""

    def fit(self, rows):
        self.by_cat, self.all = {}, sorted(r["hours"] for r in rows)
        for r in rows: self.by_cat.setdefault(r["cat"], []).append(r["hours"])
        for v in self.by_cat.values(): v.sort()
        return self

    def predict(self, cat):
        vals, scope = self.by_cat.get(cat, []), "категории"
        if len(vals) < MIN_SAMPLES: vals, scope = self.all, "всех категорий"
        if len(vals) < MIN_SAMPLES: return None
        return dict(hours=median(vals), low=_quantile(vals, 0.25), high=_quantile(vals, 0.75), n=len(vals), scope=scope)

    def categories(self):
        """Таблица для аналитики: [(категория, число выполненных, медиана, часы)] по убыванию медианы."""
        return sorted(((c, len(v), median(v)) for c, v in self.by_cat.items()), key=lambda t: -t[2])


def human(hours):
    """72 → «3 дн.», 6 → «6 ч»."""
    if hours >= 48: return f"{hours / 24:.0f} дн."
    if hours >= 1: return f"{hours:.0f} ч"
    return "менее часа"


def describe(fc):
    if not fc: return "Недостаточно выполненных заявок для прогноза срока."
    return f"обычно {human(fc['low'])}–{human(fc['high'])}, в среднем около {human(fc['hours'])} (по {fc['n']} выполненным заявкам {fc['scope']})"
