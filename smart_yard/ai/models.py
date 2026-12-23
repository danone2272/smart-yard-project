"""Обученные модели: классификатор заявок (категория, приоритет) и классификатор тональности отзывов.
Алгоритм: TF-IDF по «основам» слов + логистическая регрессия (scikit-learn). Обучаются при каждом запуске окна."""
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression

from ai import datasets
from ai.text import analyzer, display_map

PRIO_NAMES = {"high": "Высокий", "mid": "Средний", "low": "Низкий"}
CONF_MIN = 0.35          # ниже этой уверенности по категории модель честно пишет «не уверен»
POS_T, NEG_T = 0.60, 0.40


def _vec():
    return TfidfVectorizer(analyzer=analyzer, sublinear_tf=True)


def explain(vec, clf, text, label, topn=6):
    """Какие слова текста подтолкнули модель к классу label: [(слово, вклад)], по убыванию вклада."""
    X = vec.transform([text]); names = vec.get_feature_names_out(); disp = display_map(text)
    classes = list(clf.classes_); k = classes.index(label)
    coef = (clf.coef_[0] if k == 1 else -clf.coef_[0]) if len(classes) == 2 else clf.coef_[k]
    c = X.tocoo()
    items = sorted(((names[j], v * coef[j]) for j, v in zip(c.col, c.data)), key=lambda t: -t[1])
    return [(disp.get(f, f), round(float(w), 3)) for f, w in items[:topn] if w > 0]


class Dispatcher:
    """Определяет категорию и приоритет заявки по тексту."""

    def fit(self, db_requests=(), use_db_priority=False):
        rows = list(datasets.TRAIN_REQUESTS)
        self.n_builtin, self.n_db = len(rows), 0
        for r in db_requests:
            if not r.get("cat"): continue
            text = r["title"] if not r.get("text") or r["text"].strip(". ") == r["title"] else f'{r["title"]}. {r["text"]}'
            rows.append((text, r["cat"], r.get("prio") if use_db_priority else None)); self.n_db += 1
        self.texts = [t for t, _, _ in rows]
        self.vec = _vec(); X = self.vec.fit_transform(self.texts)
        self.cat_clf = LogisticRegression(C=30, max_iter=3000).fit(X, [c for _, c, _ in rows])
        pr = [(i, p) for i, (_, _, p) in enumerate(rows) if p]
        self.prio_clf = LogisticRegression(C=30, max_iter=3000).fit(X[[i for i, _ in pr]], [p for _, p in pr])
        self.cats = [c for _, c, _ in rows]; self.X = X
        self.counts = {c: self.cats.count(c) for c in sorted(set(self.cats))}
        return self

    def predict(self, text):
        X = self.vec.transform([text]); vocab = self.vec.vocabulary_
        known = [w for f, w in display_map(text).items() if f in vocab]
        unknown = sorted({w for f, w in display_map(text).items() if f not in vocab and not f.startswith("не_")})
        res = dict(text=text, known=known, unknown=unknown, empty=X.nnz == 0)
        if res["empty"]:
            return dict(res, category=None, cat_conf=0.0, cat_top=[], priority=None, prio_conf=0.0, why_cat=[], why_prio=[],
                        similar=[], uncertain=True)
        p = self.cat_clf.predict_proba(X)[0]; order = p.argsort()[::-1]
        cat = self.cat_clf.classes_[order[0]]
        pp = self.prio_clf.predict_proba(X)[0]; prio = self.prio_clf.classes_[pp.argmax()]
        sims = (self.X @ X.T).toarray().ravel()
        similar = [(self.texts[i], self.cats[i], round(float(sims[i]), 2)) for i in sims.argsort()[::-1][:3] if sims[i] > 0]
        return dict(res, category=cat, cat_conf=float(p[order[0]]),
                    cat_top=[(self.cat_clf.classes_[i], float(p[i])) for i in order[:3]],
                    priority=prio, prio_conf=float(pp.max()), prio_proba={k: float(v) for k, v in zip(self.prio_clf.classes_, pp)},
                    why_cat=explain(self.vec, self.cat_clf, text, cat), why_prio=explain(self.vec, self.prio_clf, text, prio),
                    similar=similar, uncertain=p[order[0]] < CONF_MIN)

    def similarity(self, text, others):
        """Косинусное сходство текста с каждым из others (0..1) — для поиска дубликатов заявок."""
        if not others: return []
        X = self.vec.transform([text]); Y = self.vec.transform(others)
        if X.nnz == 0: return [0.0] * len(others)
        return [float(v) for v in (Y @ X.T).toarray().ravel()]

    # ---- рекомендация мастера ----
    WEIGHTS = {"normal": dict(match=.40, rating=.20, load=.15, avail=.10, reviews=.15),
               "high": dict(match=.35, rating=.10, load=.15, avail=.25, reviews=.15)}

    def recommend(self, masters, category, priority, review_pos=None):
        """masters: [{name, cat, specialty, status, rating, load}], review_pos: {имя: доля позитивных отзывов}."""
        review_pos = review_pos or {}
        w = self.WEIGHTS["high" if priority == "high" else "normal"]
        related = datasets.RELATED.get(category, [])
        out = []
        for m in masters:
            match = 1.0 if m["cat"] == category else 0.5 if m["cat"] in related else 0.0
            parts = dict(match=match, rating=(m["rating"] or 0) / 5, load=1 / (1 + m["load"]),
                         avail=1.0 if m["status"] == "Свободен" else 0.3,
                         reviews=review_pos.get(m["name"], 0.5))
            out.append(dict(m, match=match, has_reviews=m["name"] in review_pos, parts=parts,
                            score=round(sum(w[k] * parts[k] for k in w), 3)))
        out.sort(key=lambda r: -r["score"])
        return out, w


class Sentiment:
    """Определяет тональность отзыва: положительный / нейтральный (не уверен) / отрицательный."""

    def fit(self, db_reviews=(), use_db=False):
        """По умолчанию учится только на встроенных размеченных отзывах: тогда отзывы из БД — «чужие» данные для модели,
        и ИИ может заметить расхождение «оценка 5, а текст ругает». use_db=True добавит отзывы из БД (метка по звёздам)."""
        rows = list(datasets.TRAIN_REVIEWS); self.n_builtin, self.n_db = len(rows), 0
        for r in db_reviews if use_db else ():
            if r["rating"] != 3: rows.append((r["text"], 1 if r["rating"] >= 4 else 0)); self.n_db += 1
        self.vec = _vec(); X = self.vec.fit_transform([t for t, _ in rows])
        self.clf = LogisticRegression(C=30, max_iter=3000).fit(X, [y for _, y in rows])
        return self

    def p_pos(self, text):
        X = self.vec.transform([text])
        return 0.5 if X.nnz == 0 else float(self.clf.predict_proba(X)[0][1])

    def predict(self, text):
        p = self.p_pos(text)
        label = "Положительный" if p >= POS_T else "Отрицательный" if p <= NEG_T else "Нейтральный / не уверен"
        label_id = 1 if p >= 0.5 else 0
        return dict(p_pos=p, label=label, label_id=label_id,
                    why=explain(self.vec, self.clf, text, label_id), unknown=self.vec.transform([text]).nnz == 0)
