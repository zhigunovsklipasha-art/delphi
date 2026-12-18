"""Два яруса популяции.

Медленный агент двигает позицию сам: лента, память, факты Game Master.
Быстрый агент не думает: он сдвигается к своему лидеру. Так массовка
не требует отдельного вызова модели на каждого человека.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .feed import Post, top_posts
from .memory import Memory, reflect, retrieve


def clamp(value: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


@dataclass
class HybridAgent:
    id: str
    name: str
    tier: str
    stance: float
    leader_id: str = ""
    memory: list[Memory] = field(default_factory=list)

    def belief_probability(self) -> float:
        """Позиция -1..1 → вероятность YES."""
        return (self.stance + 1.0) / 2.0


def _mean(values: list[float], default: float) -> float:
    if not values:
        return default
    return sum(values) / len(values)


def step_agent(
    agent: HybridAgent,
    *,
    peers: list[HybridAgent],
    posts: list[Post],
    facts: list[tuple[str, float]],
    topic: str,
    now: int,
    rng_noise: float = 0.0,
) -> str:
    """Один шаг агента. Возвращает короткое имя действия."""
    visible = top_posts(posts, agent.stance, now, k=4)
    recalled = retrieve(agent.memory, topic, now=now, k=3)
    fact_push = _mean([push for _text, push in facts], 0.0)

    if agent.tier == "fast":
        leader = next((peer for peer in peers if peer.id == agent.leader_id), None)
        if leader is None:
            slows = [peer for peer in peers if peer.tier == "slow"]
            leader = slows[0] if slows else None
        target = leader.stance if leader is not None else agent.stance
        agent.stance = clamp(0.62 * agent.stance + 0.38 * target + rng_noise)
        action = "herd"
    else:
        feed_signal = _mean([post.stance for post in visible], agent.stance)
        memory_signal = _mean([item.stance for item in recalled], agent.stance)
        agent.stance = clamp(
            0.45 * agent.stance
            + 0.25 * feed_signal
            + 0.15 * memory_signal
            + 0.15 * fact_push
            + rng_noise
        )
        action = "reason"

    if visible:
        picked = visible[0]
        if abs(picked.stance - agent.stance) < 0.6:
            picked.likes += 1
            action = "like"
        agent.memory.append(
            Memory(
                round_no=now,
                text=picked.text,
                stance=picked.stance,
                importance=min(8.0, 1.0 + picked.likes / 3.0),
            )
        )
    note = reflect(agent.memory, now=now, stance=agent.stance)
    if note is not None:
        agent.memory.append(note)
    return action
