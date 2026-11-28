"""Соцсимуляция: агенты с персоной, belief-state, лента, раунды, рынок.

Один LLM-вызов на раунд: агенты видят своё окружение (своя лента, свои
позиции, цена рынка) и решают, что делать. Решения применяются
детерминированными правилами, belief-state обновляется эвристиками — так
поведение остаётся объяснимым, а не «магией» модели.

Действия: ``post``, ``reply``, ``like``, ``repost``, ``follow``, ``mute``,
``trade``, ``search``.
"""

from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass, field
from typing import Any, Sequence

from ..graph.store import GraphStore
from ..llm.base import LLMClient, extract_json, truncate
from ..personas.generator import Persona
from .market import Market, consensus
from ..prompts import fill

SIM_SYSTEM = (
    "Ты — диспетчер социальной симуляции. Управляешь действиями нескольких "
    "агентов. Отвечай ТОЛЬКО валидным JSON."
)

SIM_PROMPT = """Раунд {round_no} симуляции. Тема: {topic}
{market_line}

Агенты и их текущее состояние:
{agents}

Лента (последние посты):
{feed}

Для каждого агента реши одно действие. Правила:
- Действия: post (новый пост), reply (ответ на существующий пост, укажи target_item), like, repost, follow, mute, trade (купить долю YES/NO рынка), search.
- Каждый агент реагирует исходя из своей персоны, позиций (stance) и того, что он видит. Не делай все агенты одинаковыми.
- Если агент реагирует на пост — оцени его позицию по теме (stance от -1 до 1) и свою уверенность (0..1).
- Если агент торгует — укажи side (YES/NO) и amount (0.1..3.0).
- Пост — короткий, 1-2 предложения, на языке агента.

Верни JSON ровно такого вида:
{"actions": [{"agent_id": "<id>", "action": "post|reply|like|repost|follow|mute|trade|search", "content": "<текст поста, если post/reply>", "target_item": "<id поста для reply/like/repost>", "target_agent": "<id агента для follow/mute>", "topic": "<тема>", "stance": -1.0..1.0, "confidence": 0.0..1.0, "side": "YES|NO", "amount": 0.0, "reason": "<коротко>"}]}"""


@dataclass
class FeedItem:
    """Пост в ленте."""

    id: str
    round_no: int
    author: str
    content: str
    topic: str = ""
    stance: float = 0.0
    confidence: float = 0.5
    likes: int = 0
    replies: int = 0
    reposts: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "round": self.round_no,
            "author": self.author,
            "content": self.content,
            "topic": self.topic,
            "stance": round(self.stance, 3),
            "confidence": round(self.confidence, 3),
            "likes": self.likes,
            "replies": self.replies,
            "reposts": self.reposts,
        }


@dataclass
class Agent:
    """Агент симуляции."""

    persona: Persona
    beliefs: dict[str, dict[str, float]] = field(default_factory=dict)
    trust: dict[str, float] = field(default_factory=dict)
    seen: list[str] = field(default_factory=list)
    portfolio: dict[str, float] = field(default_factory=lambda: {"yes": 0.0, "no": 0.0})
    actions_taken: int = 0

    @property
    def id(self) -> str:
        return self.persona.id

    def belief(self, topic: str) -> tuple[float, float]:
        b = self.beliefs.get(topic)
        if not b:
            seed = self.persona.stance_seeds.get(topic)
            if seed is not None:
                return float(seed), 0.4
            return 0.0, 0.3
        return float(b.get("stance", 0.0)), float(b.get("confidence", 0.3))

    def set_belief(self, topic: str, stance: float, confidence: float) -> None:
        cur_stance, cur_conf = self.belief(topic)
        self.beliefs[topic] = {
            "stance": max(-1.0, min(1.0, stance)),
            "confidence": max(0.0, min(1.0, confidence)),
            "prev_stance": cur_stance,
            "prev_confidence": cur_conf,
        }

    def state(self) -> dict[str, Any]:
        return {
            "agent_id": self.id,
            "name": self.persona.name,
            "persona": self.persona.brief(limit=420),
            "stance_seeds": self.persona.stance_seeds,
            "beliefs": {k: v for k, v in self.beliefs.items()},
            "trust": dict(self.trust),
            "portfolio": dict(self.portfolio),
        }


@dataclass
class SimResult:
    """Итог симуляции."""

    rounds: int
    agents: int
    items: int
    actions: int
    topic: str
    market: dict[str, Any] = field(default_factory=dict)
    belief_summary: dict[str, Any] = field(default_factory=dict)
    feed: list[dict[str, Any]] = field(default_factory=list)
    agent_states: list[dict[str, Any]] = field(default_factory=list)
    elapsed_s: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "rounds": self.rounds,
            "agents": self.agents,
            "items": self.items,
            "actions": self.actions,
            "topic": self.topic,
            "market": self.market,
            "belief_summary": self.belief_summary,
            "feed": self.feed,
            "agent_states": self.agent_states,
            "elapsed_s": round(self.elapsed_s, 2),
        }


class SocialSim:
    """Мультиплатформенная (упрощённая) соцсимуляция."""

    def __init__(
        self,
        llm: LLMClient,
        personas: Sequence[Persona],
        *,
        store: GraphStore | None = None,
        topic: str = "Обсуждение",
        seed: int = 17,
        market_question: str = "",
    ) -> None:
        self.llm = llm
        self.store = store
        self.topic = topic
        self.rng = random.Random(seed)
        self.agents = [Agent(persona=p) for p in personas]
        self.feed: list[FeedItem] = []
        self.market = Market(question=market_question or topic)
        self.actions_count = 0
        self._counter = 0

    # ── публичный API ────────────────────────────────────────────────────
    @classmethod
    def from_state(
        cls,
        llm: LLMClient,
        personas: Sequence[Persona],
        state: dict[str, Any],
        *,
        store: GraphStore | None = None,
        seed: int = 17,
    ) -> "SocialSim":
        """Восстанавливает симуляцию из сохранённого результата.

        Нужен, чтобы отчёт-агент и MCP-сервер работали с уже прогнанной
        симуляцией, не перезапуская её.
        """
        topic = str(state.get("topic", "Обсуждение"))
        sim = cls(
            llm,
            personas,
            store=store,
            topic=topic,
            seed=seed,
            market_question=str(state.get("market", {}).get("question", topic)),
        )
        for item in state.get("feed", []):
            sim.feed.append(
                FeedItem(
                    id=str(item.get("id", "")),
                    round_no=int(item.get("round", 0)),
                    author=str(item.get("author", "")),
                    content=str(item.get("content", "")),
                    topic=str(item.get("topic", "")),
                    stance=float(item.get("stance", 0.0)),
                    confidence=float(item.get("confidence", 0.5)),
                    likes=int(item.get("likes", 0)),
                    replies=int(item.get("replies", 0)),
                    reposts=int(item.get("reposts", 0)),
                )
            )
        market_state = state.get("market") or {}
        sim.market.question = str(market_state.get("question", topic))
        sim.market.initial_price = float(market_state.get("initial_price", 0.5))
        sim.market.yes_shares = float(market_state.get("yes_shares", 100.0))
        sim.market.no_shares = float(market_state.get("no_shares", 100.0))
        sim.market.trades = list(market_state.get("recent_trades") or [])
        # восстанавливаем belief-state, доверие и портфели агентов
        by_id = {a.id: a for a in sim.agents}
        for saved in state.get("agent_states", []):
            agent = by_id.get(str(saved.get("agent_id", "")))
            if agent is None:
                continue
            agent.beliefs = {
                str(k): dict(v) for k, v in (saved.get("beliefs") or {}).items()
            }
            agent.trust = {str(k): float(v) for k, v in (saved.get("trust") or {}).items()}
            agent.portfolio = {
                str(k): float(v) for k, v in (saved.get("portfolio") or {}).items()
            }
        sim.actions_count = int(state.get("actions", len(sim.feed)))
        return sim

    def run(self, *, rounds: int = 3, active_ratio: float = 0.7) -> SimResult:
        started = time.time()
        for round_no in range(1, rounds + 1):
            self._run_round(round_no, active_ratio)
        return SimResult(
            rounds=rounds,
            agents=len(self.agents),
            items=len(self.feed),
            actions=self.actions_count,
            topic=self.topic,
            market=self.market.state(),
            belief_summary=self.belief_summary(),
            feed=[i.to_dict() for i in self.feed[-40:]],
            agent_states=[a.state() for a in self.agents],
            elapsed_s=time.time() - started,
        )

    def belief_summary(self) -> dict[str, Any]:
        """Сводка позиций и динамики по темам."""
        topics: dict[str, list[float]] = {}
        for agent in self.agents:
            for topic, b in agent.beliefs.items():
                topics.setdefault(topic, []).append(float(b.get("stance", 0.0)))
        summary = {t: consensus(v) for t, v in topics.items()}
        if not summary:
            summary = {self.topic: consensus([0.0])}
        summary["_market_price"] = self.market.price
        return summary

    def interview(self, agent_id: str, question: str, *, context_items: int = 6) -> dict[str, Any]:
        """Задаёт агенту вопрос «от первого лица» с учётом его состояния."""
        agent = self._agent(agent_id)
        if agent is None:
            return {"error": f"Агент {agent_id} не найден"}
        items = [i.to_dict() for i in self.feed[-context_items:]]
        prompt = (
            f"Ты — {agent.persona.name}. Профиль: {agent.persona.brief(limit=700)}\n"
            f"Твои позиции: {json.dumps(agent.beliefs, ensure_ascii=False)}\n"
            f"Что ты видел в ленте: {json.dumps(items, ensure_ascii=False)}\n"
            f"Вопрос исследователя: {question}\n\n"
            "Ответь от первого лица, своими словами, в соответствии с профилем и позициями. "
            "Не выдумывай факты о мире, которых нет в твоём контексте."
        )
        resp = self.llm.complete(prompt, system="Ты — синтетический респондент.", json_mode=False)
        answer = resp.text.strip()
        if self.store:
            self.store.add_episode(
                "interview",
                answer,
                agent_id=agent_id,
                topic=self.topic,
                meta={"question": question},
            )
        return {
            "agent_id": agent_id,
            "name": agent.persona.name,
            "question": question,
            "answer": answer,
            "beliefs": agent.beliefs,
        }

    # ── внутреннее ───────────────────────────────────────────────────────
    def _run_round(self, round_no: int, active_ratio: float) -> None:
        active = self._active_agents(round_no, active_ratio)
        if not active:
            return
        prompt = fill(SIM_PROMPT,
            round_no=round_no,
            topic=self.topic,
            market_line=(
                f"Рынок предсказаний: «{self.market.question}», текущая цена YES = "
                f"{self.market.price:.3f}"
            ),
            agents="\n".join(json.dumps(a.state(), ensure_ascii=False) for a in active),
            feed=json.dumps([i.to_dict() for i in self.feed[-8:]], ensure_ascii=False)
            or "(пусто)",
        )
        resp = self.llm.complete(prompt, system=SIM_SYSTEM, json_mode=True)
        data = extract_json(resp.text, default={}) or {}
        raw_actions = data.get("actions") if isinstance(data, dict) else None
        if not isinstance(raw_actions, list):
            raw_actions = []
        by_id = {a.id: a for a in active}
        for raw in raw_actions:
            if not isinstance(raw, dict):
                continue
            agent = by_id.get(str(raw.get("agent_id", "")))
            if agent is None:
                continue
            self._apply(agent, raw, round_no)

    def _apply(self, agent: Agent, raw: dict[str, Any], round_no: int) -> None:
        action = str(raw.get("action", "")).strip().lower()
        content = str(raw.get("content", "")).strip()
        topic = str(raw.get("topic", "") or self.topic).strip()
        try:
            stance = float(raw.get("stance", 0.0))
        except (TypeError, ValueError):
            stance = 0.0
        try:
            confidence = float(raw.get("confidence", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        stance = max(-1.0, min(1.0, stance))
        confidence = max(0.0, min(1.0, confidence))

        self.actions_count += 1
        agent.actions_taken += 1

        if action in {"post", "reply"}:
            item = FeedItem(
                id=self._new_id(),
                round_no=round_no,
                author=agent.id,
                content=content or "(без текста)",
                topic=topic,
                stance=stance,
                confidence=confidence,
            )
            target = str(raw.get("target_item", "") or "")
            if action == "reply" and target:
                item.content = f"→ {content}"
                for existing in self.feed:
                    if existing.id == target:
                        existing.replies += 1
                        self._react(agent, existing, topic)
                        break
            self.feed.append(item)
            if self.store:
                self.store.add_episode(
                    action,
                    item.content,
                    agent_id=agent.id,
                    platform="social",
                    topic=topic,
                    stance=stance,
                    confidence=confidence,
                    meta={"round": round_no},
                )
            return

        if action in {"like", "repost"}:
            target = str(raw.get("target_item", "") or "")
            for existing in self.feed:
                if existing.id == target:
                    if action == "like":
                        existing.likes += 1
                    else:
                        existing.reposts += 1
                    self._react(agent, existing, topic)
                    break
            return

        if action == "follow":
            target_agent = str(raw.get("target_agent", "") or "")
            if target_agent and target_agent != agent.id:
                agent.trust[target_agent] = agent.trust.get(target_agent, 0.3) + 0.15
            return

        if action == "mute":
            target_agent = str(raw.get("target_agent", "") or "")
            if target_agent:
                agent.trust[target_agent] = max(0.0, agent.trust.get(target_agent, 0.3) - 0.4)
            return

        if action == "trade":
            side = str(raw.get("side", "YES")).upper()
            try:
                amount = float(raw.get("amount", 1.0))
            except (TypeError, ValueError):
                amount = 1.0
            amount = max(0.1, min(3.0, amount))
            self.market.buy(agent.id, side, amount, reason=str(raw.get("reason", "")))
            agent.portfolio["yes" if side == "YES" else "no"] += amount
            if self.store:
                self.store.add_episode(
                    "trade",
                    f"Купил {amount:.2f} {side} по цене {self.market.price:.3f}",
                    agent_id=agent.id,
                    platform="market",
                    topic=topic,
                    stance=stance,
                    confidence=confidence,
                    meta={"round": round_no},
                )
            return

        if action == "search":
            if self.store:
                self.store.add_episode(
                    "search",
                    str(raw.get("reason", "поиск по теме")),
                    agent_id=agent.id,
                    platform="social",
                    topic=topic,
                    meta={"round": round_no},
                )

    def _react(self, agent: Agent, item: FeedItem, topic: str) -> None:
        """Обновляет belief-state и доверие после реакции на пост."""
        trust = agent.trust.get(item.author, 0.35)
        shift = item.stance * item.confidence * trust * 0.35
        cur_stance, cur_conf = agent.belief(item.topic or topic)
        new_stance = max(-1.0, min(1.0, cur_stance + shift))
        new_conf = min(1.0, cur_conf + 0.05 * item.confidence)
        agent.set_belief(item.topic or topic, new_stance, new_conf)
        agent.trust[item.author] = min(1.0, trust + 0.03)
        if item.id not in agent.seen:
            agent.seen.append(item.id)

    def _active_agents(self, round_no: int, active_ratio: float) -> list[Agent]:
        if not self.agents:
            return []
        n = max(1, int(len(self.agents) * active_ratio))
        return self.rng.sample(self.agents, min(n, len(self.agents)))

    def _agent(self, agent_id: str) -> Agent | None:
        for a in self.agents:
            if a.id == agent_id:
                return a
        return None

    def _new_id(self) -> str:
        self._counter += 1
        return f"i{self._counter:04d}"
