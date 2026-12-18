"""Лента: горячесть поста (упрощённый hot-score OASIS) и интерес агента.

OASIS ранжирует ленту тремя сигналами: интерес, горячесть, граф TWHIN.
Здесь остаются первые два. TWHIN — матрица на миллион агентов, в прототип
не входит.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Post:
    id: str
    round_no: int
    author: str
    text: str
    stance: float
    likes: int = 0
    replies: int = 0
    reposts: int = 0

    def hot(self, now: int) -> float:
        engagement = self.likes + 2 * self.reposts + self.replies
        age = max(1, now - self.round_no + 1)
        return (1.0 + engagement) / (age**1.2)

    def interest(self, stance: float) -> float:
        """Насколько пост близко к позиции агента. 1 — совпал, 0 — противоположен."""
        return 1.0 - min(1.0, abs(self.stance - stance) / 2.0)

    def rank_for(self, stance: float, now: int) -> float:
        return self.hot(now) * (0.5 + self.interest(stance))


def top_posts(posts: list[Post], stance: float, now: int, k: int = 5) -> list[Post]:
    ranked = sorted(posts, key=lambda post: post.rank_for(stance, now), reverse=True)
    return ranked[:k]
