"""Сигналы, которых нет в текущем прогоне Delphi.

Энтропия позиций — повод открыть ветку мира (урезанный форк).
Brier — сверка вероятности с уже известным исходом.
"""

from __future__ import annotations

import math


def stance_entropy(stances: list[float], bins: int = 5) -> float:
    """Шенноновская энтропия гистограммы позиций. 0 — все в одной корзине."""
    if not stances:
        return 0.0
    counts = [0] * bins
    for stance in stances:
        index = int((stance + 1.0) / 2.0 * bins)
        index = min(bins - 1, max(0, index))
        counts[index] += 1
    total = float(len(stances))
    entropy = 0.0
    for count in counts:
        if count:
            p = count / total
            entropy -= p * math.log(p)
    return entropy


def should_fork(
    *,
    round_no: int,
    price: float,
    prev_price: float,
    entropy: float,
    forks_used: int,
    max_forks: int,
) -> bool:
    """Форк после второго раунда, если цена рванула или мнения разъехались."""
    if forks_used >= max_forks or round_no < 2:
        return False
    velocity = abs(price - prev_price)
    spread = entropy > 1.15
    # 0.02 — порог на ликвидности b=20 и популяции ~12 агентов.
    # Крупнее b или меньше сделок — цена стоит, форк не открывается.
    return velocity >= 0.02 or spread


def brier(probability: float, outcome: int) -> float:
    """Квадрат ошибки. 0 — угадал наверняка, 0.25 — монета против факта."""
    p = max(0.0, min(1.0, probability))
    y = 1.0 if outcome else 0.0
    return (p - y) ** 2
