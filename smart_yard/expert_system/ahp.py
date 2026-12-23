"""Метод анализа иерархий (AHP, Т. Саати): веса критериев из парных сравнений."""
from __future__ import annotations
from math import prod
from typing import List, Sequence, Tuple

# Случайный индекс согласованности (Саати) для n = 1..10
RANDOM_INDEX = {1: 0.0, 2: 0.0, 3: 0.58, 4: 0.90, 5: 1.12, 6: 1.24,
                7: 1.32, 8: 1.41, 9: 1.45, 10: 1.49}
CR_LIMIT = 0.10
SAATY_VALUES = [1 / 9, 1 / 8, 1 / 7, 1 / 6, 1 / 5, 1 / 4, 1 / 3, 1 / 2,
                1, 2, 3, 4, 5, 6, 7, 8, 9]

Matrix = List[List[float]]


def identity_matrix(n: int) -> Matrix:
    return [[1.0] * n for _ in range(n)]


def matrix_from_upper(n: int, upper: dict) -> Matrix:
    """Строит обратно-симметричную матрицу из значений a[i][j], i<j."""
    m = [[1.0] * n for _ in range(n)]
    for (i, j), v in upper.items():
        if v <= 0:
            raise ValueError("Значения парных сравнений должны быть > 0")
        m[i][j] = float(v)
        m[j][i] = 1.0 / float(v)
    return m


def validate_matrix(m: Matrix, tol: float = 1e-6) -> None:
    n = len(m)
    for i in range(n):
        if len(m[i]) != n:
            raise ValueError("Матрица должна быть квадратной")
        if abs(m[i][i] - 1) > tol:
            raise ValueError("Диагональ матрицы должна состоять из единиц")
        for j in range(n):
            if m[i][j] <= 0:
                raise ValueError("Элементы матрицы должны быть положительными")
            if abs(m[i][j] * m[j][i] - 1) > 1e-4:
                raise ValueError("Нарушена обратная симметричность a[i][j]·a[j][i]=1")


def priority_vector(m: Matrix, iterations: int = 500, eps: float = 1e-12
                    ) -> Tuple[List[float], float]:
    """Главный собственный вектор (метод степеней) и λmax."""
    n = len(m)
    w = [1.0 / n] * n
    for _ in range(iterations):
        aw = [sum(m[i][j] * w[j] for j in range(n)) for i in range(n)]
        s = sum(aw)
        new_w = [x / s for x in aw]
        done = max(abs(a - b) for a, b in zip(new_w, w)) < eps
        w = new_w
        if done:
            break
    aw = [sum(m[i][j] * w[j] for j in range(n)) for i in range(n)]
    lam = sum(aw[i] / w[i] for i in range(n)) / n
    return w, lam


def consistency(lam: float, n: int) -> Tuple[float, float]:
    """Индекс согласованности CI и отношение согласованности CR."""
    if n <= 2:
        return 0.0, 0.0
    ci = (lam - n) / (n - 1)
    return ci, ci / RANDOM_INDEX.get(n, 1.49)


def analyze_matrix(m: Matrix) -> Tuple[List[float], float, float, float]:
    """Возвращает (веса, λmax, CI, CR)."""
    validate_matrix(m)
    w, lam = priority_vector(m)
    ci, cr = consistency(lam, len(m))
    return w, lam, ci, cr


def aggregate_geometric(matrices: Sequence[Matrix],
                        expert_weights: Sequence[float] | None = None) -> Matrix:
    """Агрегирование суждений экспертов (AIJ): взвешенное геометрическое среднее."""
    k = len(matrices)
    if k == 0:
        raise ValueError("Нет матриц для агрегирования")
    if expert_weights is None:
        expert_weights = [1.0 / k] * k
    total = sum(expert_weights)
    ew = [x / total for x in expert_weights]
    n = len(matrices[0])
    return [[prod(matrices[e][i][j] ** ew[e] for e in range(k))
             for j in range(n)] for i in range(n)]
