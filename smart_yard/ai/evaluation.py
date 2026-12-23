"""Проверка моделей на трёх разных наборах данных."""
from collections import Counter

from ai import datasets
from ai import db as aidb
from ai.models import Dispatcher, Sentiment


def _baseline(train_labels, test_labels):
    top = Counter(train_labels).most_common(1)[0][0]
    return sum(1 for y in test_labels if y == top) / len(test_labels)


def _top(conf, n=5):
    """Самые частые путаницы категорий: [(что должно быть, что ответил ИИ, сколько раз)]."""
    return [(a, b, k) for (a, b), k in conf.most_common(n)]


def dispatcher_report(path=None):
    """Набор 1 — заявки из БД (модель обучена БЕЗ них, на встроенных примерах);
    набор 2 — типовые заявки; набор 3 — трудные (опечатки, смесь тем)."""
    sets, notes = [], []
    train_cats = [c for _, c, _ in datasets.TRAIN_REQUESTS]; train_prios = [p for _, _, p in datasets.TRAIN_REQUESTS]
    base = Dispatcher().fit([])
    db_rows = []
    if path:
        con = aidb.connect(path)
        try: db_rows = [r for r in aidb.load_requests(con) if r["cat"]]
        finally: con.close()
    full = Dispatcher().fit(db_rows)  # рабочая модель (как в окне): встроенные примеры + заявки из БД
    if db_rows:
        errs, ok, conf = [], 0, Counter()
        for r in db_rows:
            text = r["title"]; got = base.predict(text)["category"] or "не распознано"
            ok += got == r["cat"]
            if got != r["cat"]: errs.append((text, r["cat"], got)); conf[(r["cat"], got)] += 1
        sets.append(dict(name="1. Заявки из БД (модель их не видела)", n=len(db_rows), cat_acc=ok / len(db_rows), prio_acc=None,
                         baseline=_baseline(train_cats, [r["cat"] for r in db_rows]), errors=errs, confusions=_top(conf)))
        notes.append("Приоритет на наборе 1 не оценивается: в демо-базе приоритеты расставлены без закономерности.")
    else:
        notes.append("Набор 1 пропущен: в БД нет заявок.")
    for name, data in (("2. Типовые заявки", datasets.TEST_TYPICAL), ("3. Трудные заявки (опечатки, смесь тем)", datasets.TEST_HARD)):
        errs, ok_c, ok_p, conf = [], 0, 0, Counter()
        for text, cat, prio in data:
            r = full.predict(text); ok_c += r["category"] == cat; ok_p += r["priority"] == prio
            if r["category"] != cat: conf[(cat, r["category"] or "не распознано")] += 1
            if r["category"] != cat or r["priority"] != prio:
                errs.append((text, f"{cat} / {prio}", f'{r["category"]} / {r["priority"]}'))
        sets.append(dict(name=name, n=len(data), cat_acc=ok_c / len(data), prio_acc=ok_p / len(data),
                         baseline=_baseline(train_cats, [c for _, c, _ in data]), prio_baseline=_baseline(train_prios, [p for _, _, p in data]),
                         errors=errs, confusions=_top(conf)))
    return sets, notes


def sentiment_report(path=None):
    sets, notes = [], []
    train_y = [y for _, y in datasets.TRAIN_REVIEWS]
    base = Sentiment().fit([])
    db_rev = []
    if path:
        con = aidb.connect(path)
        try: db_rev = [r for r in aidb.load_reviews(con) if r["rating"] != 3]
        finally: con.close()
    full = Sentiment().fit(db_rev)  # рабочая модель (на встроенных отзывах; отзывы из БД ей не показываются)
    def run(name, rows, model):
        errs, ok, unsure = [], 0, 0
        for text, y in rows:
            r = model.predict(text); ok += r["label_id"] == y; unsure += r["label"].startswith("Нейтр")
            if r["label_id"] != y: errs.append((text, "Положительный" if y else "Отрицательный", f'{r["label"]} ({r["p_pos"]:.0%})'))
        return dict(name=name, n=len(rows), acc=ok / len(rows), unsure=unsure, baseline=_baseline(train_y, [y for _, y in rows]), errors=errs)
    if len(db_rev) >= 4:
        sets.append(run("1. Отзывы из БД (оценка 4–5 / 1–2; модель их не видела)",
                        [(r["text"], 1 if r["rating"] >= 4 else 0) for r in db_rev], base))
    else:
        notes.append("Набор 1 пропущен: в БД меньше 4 отзывов с оценкой ≠ 3 (добавьте отзывы или нажмите «Загрузить демо-отзывы»).")
    sets.append(run("2. Типовые отзывы", datasets.REVIEWS_TYPICAL, full))
    sets.append(run("3. Трудные отзывы (отрицания, сарказм, короткие)", datasets.REVIEWS_HARD, full))
    return sets, notes
