"""Память агента в духе Generative Agents (Park et al.).

У каждой записи три веса: свежесть, важность, близость к запросу.
Близость считается по словам, без эмбеддингов и без внешних библиотек.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass


_WORD = re.compile(r"[a-zA-Zа-яА-ЯёЁ0-9]{3,}")


def tokens(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


@dataclass
class Memory:
    """Одна запись в потоке памяти."""

    round_no: int
    text: str
    stance: float
    importance: float = 1.0

    def score(self, *, now: int, query: set[str], decay: float = 0.85) -> float:
        age = max(0, now - self.round_no)
        recency = decay**age
        overlap = len(query & tokens(self.text))
        relevance = overlap / math.sqrt(len(query) + 1)
        return recency + self.importance / 10.0 + relevance


def retrieve(
    stream: list[Memory],
    query: str,
    *,
    now: int,
    k: int = 3,
) -> list[Memory]:
    """Возвращает до ``k`` самых уместных записей на раунд ``now``."""
    if not stream or k <= 0:
        return []
    words = tokens(query)
    ranked = sorted(
        stream,
        key=lambda item: item.score(now=now, query=words),
        reverse=True,
    )
    return ranked[:k]


def reflect(stream: list[Memory], *, now: int, stance: float) -> Memory | None:
    """Сжатая рефлексия раз в несколько записей. Важнее одиночного поста."""
    if len(stream) < 4 or len(stream) % 4 != 0:
        return None
    recent = stream[-4:]
    mean = sum(item.stance for item in recent) / len(recent)
    blended = max(-1.0, min(1.0, 0.5 * stance + 0.5 * mean))
    return Memory(
        round_no=now,
        text=f"рефлексия: устойчивая позиция {blended:+.2f}",
        stance=blended,
        importance=6.0,
    )
