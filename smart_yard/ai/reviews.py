"""Анализ отзывов: сводка по мастерам на основе тональности, предсказанной моделью по ТЕКСТУ отзыва."""
NOISE = {"через", "как", "всё", "все", "кое", "большое", "очень", "были", "было", "был", "его", "она", "они", "мне",
         "нам", "только", "даже", "что", "так", "ещё", "еще"}


def _useful(w):
    return len(w) > 3 and w not in NOISE


def summarize(sent, reviews, master_names):
    """Возвращает {мастер: сводка}. Для мастеров без отзывов сводка пустая (n=0)."""
    out = {}
    for name in master_names:
        rs = [r for r in reviews if r["master"] == name]  # уже отсортированы по дате
        n = len(rs)
        if not n:
            out[name] = dict(note="", n=0, verdict="Нет отзывов", level="none", praise=[], complaints=[], mismatches=[], items=[])
            continue
        items = []
        for r in rs:
            p = sent.p_pos(r["text"]); items.append(dict(r, p_pos=p, tone=sent.predict(r["text"])["label"]))
        pos_share = sum(i["p_pos"] >= 0.5 for i in items) / n
        avg = sum(r["rating"] for r in rs) / n
        trend = "мало данных"
        if n >= 4:
            h = n // 2; d = sum(i["p_pos"] for i in items[h:]) / (n - h) - sum(i["p_pos"] for i in items[:h]) / h
            neg_late = sum(i["p_pos"] < 0.5 for i in items[h:])  # ухудшение — только если свежих негативных отзывов минимум два
            trend = "ухудшается" if d < -0.25 and neg_late >= 2 else "улучшается" if d > 0.25 else "стабильно"
        mism = [i for i in items if (i["rating"] >= 4 and i["p_pos"] < 0.4) or (i["rating"] <= 2 and i["p_pos"] > 0.6)]
        # слова: суммарный вклад каждого слова в «положительный» класс по всем отзывам мастера
        agg = {}
        for r in rs:
            for w, c in _signed(sent, r["text"]): agg[w] = agg.get(w, 0) + c
        praise = [w for w, c in sorted(agg.items(), key=lambda t: -t[1]) if c > 0 and _useful(w)][:5]
        compl = [w for w, c in sorted(agg.items(), key=lambda t: t[1]) if c < 0 and _useful(w)][:5]
        if n < 3: verdict, level = "Мало отзывов для вывода (нужно хотя бы 3)", "few"
        elif avg < 3.5 or pos_share < 0.5: verdict, level = "Требует внимания: много негативных отзывов", "bad"
        elif trend == "ухудшается": verdict, level = "Растёт число жалоб: качество падает", "warn"
        else: verdict, level = "Работает хорошо", "good"
        note = ("Есть отзывы, где текст расходится с оценкой (например, высокая оценка, но текст ругает) — "
                "проверьте их вручную.") if mism else ""
        out[name] = dict(note=note, n=n, avg=round(avg, 2), pos_share=pos_share, trend=trend, verdict=verdict, level=level,
                         praise=praise, complaints=compl, mismatches=mism, items=items)
    return out


def _signed(sent, text):
    """[(слово, вклад в положительный класс)] — со знаком (минус = тянет к отрицательному)."""
    from ai.text import display_map
    X = sent.vec.transform([text]); names = sent.vec.get_feature_names_out(); disp = display_map(text); c = X.tocoo()
    return [(disp.get(names[j], names[j]), float(v * sent.clf.coef_[0][j])) for j, v in zip(c.col, c.data)]
