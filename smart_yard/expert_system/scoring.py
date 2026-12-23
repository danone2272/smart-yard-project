"""Балльная оценка альтернатив, нормализация, ранжирование, согласованность экспертов."""
from __future__ import annotations
from statistics import mean, stdev
from typing import List, Sequence

BENEFIT, COST = "benefit", "cost"
SCALE_MIN, SCALE_MAX = 1, 10


def normalize(score: float, direction: str) -> float:
    """Приводит балл к шкале «больше = лучше». Для критериев-затрат: 11 − балл."""
    if not SCALE_MIN <= score <= SCALE_MAX:
        raise ValueError(f"Балл {score} вне шкалы {SCALE_MIN}..{SCALE_MAX}")
    return score if direction == BENEFIT else (SCALE_MAX + SCALE_MIN) - score


def mean_score(scores: List[List[List[float]]], a: int, c: int) -> float:
    return mean(scores[e][a][c] for e in range(len(scores)))


def std_score(scores: List[List[List[float]]], a: int, c: int) -> float:
    vals = [scores[e][a][c] for e in range(len(scores))]
    return stdev(vals) if len(vals) > 1 else 0.0


def weighted_total(raw: Sequence[float], weights: Sequence[float],
                   directions: Sequence[str]) -> float:
    return sum(w * normalize(s, d) for s, w, d in zip(raw, weights, directions))


def contributions(raw: Sequence[float], weights: Sequence[float],
                  directions: Sequence[str]) -> List[float]:
    return [w * normalize(s, d) for s, w, d in zip(raw, weights, directions)]


def rank_desc(values: Sequence[float], decimals: int = 6) -> List[float]:
    """Ранги (1 = лучший); при равенстве — средний ранг."""
    rounded = [round(v, decimals) for v in values]
    order = sorted(range(len(values)), key=lambda i: -rounded[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and rounded[order[j + 1]] == rounded[order[i]]:
            j += 1
        avg = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def kendall_w(rank_table: Sequence[Sequence[float]]) -> float:
    """Коэффициент конкордации Кендалла W (0..1): m экспертов, n объектов.
    Поправка на связанные ранги не вводится (учебная версия)."""
    m = len(rank_table)
    n = len(rank_table[0])
    if m < 2 or n < 2:
        return 1.0
    sums = [sum(rank_table[e][i] for e in range(m)) for i in range(n)]
    mean_sum = sum(sums) / n
    s = sum((x - mean_sum) ** 2 for x in sums)
    return 12 * s / (m ** 2 * (n ** 3 - n))
