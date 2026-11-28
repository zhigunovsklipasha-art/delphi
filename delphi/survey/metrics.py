"""Метрики ошибки для синтетических распределений.

Реализованы те же величины, что и в опубликованных оценках Aaru/Artificial
Societies, чтобы результаты движка можно было сравнивать с их бенчмарками:

* **TVD** (total variation distance) — ½Σ|Pᵢ − Qᵢ|, мера расхождения
  целых распределений;
* **MAE** — средний модуль отклонения по долям ответов;
* корреляции Пирсона/Спирмена — согласованность ранжирования вариантов;
* **sampling adjustment** — вычитание ожидаемой ошибки выборки опроса
  (b = 100·√(2p(1−p)/(πn))), по методике Aaru.
"""

from __future__ import annotations

import math
from typing import Sequence


def _norm(dist: dict[str, float]) -> dict[str, float]:
    total = sum(max(0.0, float(v)) for v in dist.values())
    if total <= 0:
        return {k: 0.0 for k in dist}
    return {k: max(0.0, float(v)) / total for k, v in dist.items()}


def tvd(pred: dict[str, float], actual: dict[str, float]) -> float:
    """Total variation distance, 0..1."""
    p, q = _norm(pred), _norm(actual)
    keys = set(p) | set(q)
    return 0.5 * sum(abs(p.get(k, 0.0) - q.get(k, 0.0)) for k in keys)


def mae(pred: dict[str, float], actual: dict[str, float]) -> float:
    """Средняя абсолютная ошибка по долям (в процентах — умножить на 100)."""
    p, q = _norm(pred), _norm(actual)
    keys = set(p) | set(q)
    if not keys:
        return 0.0
    return sum(abs(p.get(k, 0.0) - q.get(k, 0.0)) for k in keys) / len(keys)


def _aligned(a: dict[str, float], b: dict[str, float]) -> tuple[list[float], list[float]]:
    keys = [k for k in a if k in b]
    return [float(a[k]) for k in keys], [float(b[k]) for k in keys]


def pearson(a: dict[str, float], b: dict[str, float]) -> float | None:
    """Коэффициент корреляции Пирсона по общим ключам."""
    xs, ys = _aligned(a, b)
    n = len(xs)
    if n < 2:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0 or dy == 0:
        return None
    return num / (dx * dy)


def _ranks(values: Sequence[float]) -> list[float]:
    """Средние ранги на случай джойнов (как в scipy)."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def spearman(a: dict[str, float], b: dict[str, float]) -> float | None:
    """Корреляция рангов Спирмена."""
    xs, ys = _aligned(a, b)
    if len(xs) < 2:
        return None
    return pearson(dict(zip(range(len(xs)), _ranks(xs))), dict(zip(range(len(ys)), _ranks(ys))))


def sampling_error(share: float, n: int) -> float:
    """Ожидаемая ошибка выборки в процентных пунктах (b по Aaru)."""
    if n <= 0:
        return 0.0
    p = min(max(float(share), 0.0), 1.0)
    return 100.0 * math.sqrt(2 * p * (1 - p) / (math.pi * n))


def sampling_adjust(
    pred: dict[str, float], actual: dict[str, float], n: int | None
) -> tuple[float, float]:
    """Скорректированные MAE и TVD с вычетом ожидаемой ошибки выборки.

    Возвращает ``(adj_mae, adj_tvd)`` в процентных пунктах.
    """
    p, q = _norm(pred), _norm(actual)
    keys = set(p) | set(q)
    if not keys:
        return 0.0, 0.0
    adj_mae = 0.0
    adj_tvd = 0.0
    for k in keys:
        diff = p.get(k, 0.0) - q.get(k, 0.0)
        if n:
            b = sampling_error(q.get(k, 0.0), n)
            adj_mae += max(0.0, abs(diff) * 100 - b)
            adj_tvd += max(0.0, abs(diff) * 100 - b)
        else:
            adj_mae += abs(diff) * 100
            adj_tvd += abs(diff) * 100
    return adj_mae / len(keys), adj_tvd / len(keys)


def uniform_distribution(options: Sequence[str]) -> dict[str, float]:
    n = max(1, len(options))
    return {opt: 1.0 / n for opt in options}


def agreement(a: dict[str, float], b: dict[str, float]) -> float:
    """Доля ответов, где выбран один и тот же вариант (для категориальных)."""
    pa, pb = _norm(a), _norm(b)
    return sum(min(pa.get(k, 0.0), pb.get(k, 0.0)) for k in set(pa) | set(pb))


def bootstrap_ci(
    samples: Sequence[dict[str, float]], *, iterations: int = 400, alpha: float = 0.05
) -> dict[str, float]:
    """Простой bootstrap по репликам выборки респондентов.

    ``samples`` — распределения, полученные из независимых подвыборок.
    Возвращает нижнюю и верхнюю границы TVD к среднему по ним.
    """
    import random

    if len(samples) < 2:
        return {"tvd_mean": 0.0, "ci_low": 0.0, "ci_high": 0.0}
    mean = sum(samples) / len(samples)
    values = [tvd(mean, s) for s in samples]
    rng = random.Random(17)
    boots: list[float] = []
    for _ in range(iterations):
        sample = [rng.choice(values) for _ in values]
        boots.append(sum(sample) / len(sample))
    boots.sort()
    lo = boots[int(alpha / 2 * len(boots))]
    hi = boots[int((1 - alpha / 2) * len(boots)) - 1]
    return {
        "tvd_mean": round(sum(values) / len(values), 4),
        "ci_low": round(lo, 4),
        "ci_high": round(hi, 4),
    }
