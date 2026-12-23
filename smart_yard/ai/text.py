"""Разбор русского текста: слова → «основы» (первые 4 буквы) + признаки отрицания («не_X»)."""
import re

_WORD = re.compile(r"[а-яёa-z0-9]+")
STOP = {"и", "в", "на", "у", "с", "со", "по", "из", "за", "от", "до", "для", "к", "о", "об", "при", "это", "то",
        "же", "бы", "уже", "еще", "ещё", "а", "во", "над", "под", "там", "тут"}


def raw_words(text):
    return _WORD.findall(text.lower())


def stem(word):
    w = word.replace("ё", "е")
    return w[:4] if len(w) > 4 else w


def tokens(text):
    """[(основа, исходное слово)] без стоп-слов."""
    return [(stem(w), w) for w in raw_words(text) if w not in STOP]


def analyzer(text):
    """Признаки для TF-IDF: основы слов и пары «не + слово» (чтобы «не плохо» ≠ «плохо»)."""
    toks = [t for t, _ in tokens(text)]
    out = []
    for i, t in enumerate(toks):
        out.append(t)
        if i and toks[i - 1] == "не":
            out.append("не_" + t)
    return out


def display_map(text):
    """признак → слово из текста пользователя (для объяснений)."""
    toks, m = tokens(text), {}
    for i, (t, w) in enumerate(toks):
        m.setdefault(t, w)
        if i and toks[i - 1][0] == "не":
            m.setdefault("не_" + t, "не " + w)
    return m
