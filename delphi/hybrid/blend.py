"""Симбиоз трёх техник в одну вероятность.

0.50 × цена LMSR после короткого роя
0.30 × доля «да» на панели, если опрос уже есть
0.20 × прямой шанс: либо один ответ модели, либо стартовая позиция персон

Если какой-то части нет, её вес делится между оставшимися.
Рой считается правилами и не требует видеокарты.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from ..llm.base import LLMClient, extract_json
from ..personas.generator import Persona
from .population import HybridAgent
from .signals import brier
from .world import HybridWorld, demo_population

WEIGHTS = {"market": 0.50, "panel": 0.30, "direct": 0.20}

_YES = ("да", "yes", "за", "поддержу", "согласен", "согласна", "поддерживаю")

DIRECT_SYSTEM = (
    "Ты даёшь одну вероятность будущего события. "
    "Отвечай только JSON вида {\"probability\": 0.5, \"reason\": \"...\"}."
)


def blend(parts: dict[str, float | None]) -> tuple[float | None, dict[str, float]]:
    """Смешивает имеющиеся части. Веса имеющихся частей нормируются к 1."""
    active = {
        name: float(value)
        for name, value in parts.items()
        if value is not None and name in WEIGHTS
    }
    if not active:
        return None, {}
    total = sum(WEIGHTS[name] for name in active)
    weights = {name: WEIGHTS[name] / total for name in active}
    probability = sum(weights[name] * active[name] for name in active)
    probability = max(0.0, min(1.0, probability))
    return probability, weights


def panel_probability(survey: dict[str, Any] | None) -> float | None:
    """Доля ответа «да» в первом вопросе опроса. Иначе части нет."""
    if not survey:
        return None
    results = survey.get("results") or []
    if not results:
        return None
    first = results[0]
    shares = first.get("shares") or {}
    texts = (first.get("question") or {}).get("option_texts") or {}
    for key, share in shares.items():
        label = str(texts.get(key, key)).strip().lower()
        if label in _YES or label.startswith("да"):
            return max(0.0, min(1.0, float(share)))
    return None


def parse_direct(text: str) -> tuple[float | None, str]:
    data = extract_json(text, default={})
    if not isinstance(data, dict) or "probability" not in data:
        return None, ""
    try:
        probability = float(data["probability"])
    except (TypeError, ValueError):
        return None, ""
    reason = str(data.get("reason") or "")[:300]
    return max(0.0, min(1.0, probability)), reason


def prior_from_stances(stances: Sequence[float]) -> float:
    if not stances:
        return 0.5
    mean = sum(stances) / len(stances)
    return max(0.0, min(1.0, (mean + 1.0) / 2.0))


def agents_from_personas(personas: Sequence[Persona]) -> list[HybridAgent]:
    """До четырёх самых резких персон — лидеры, остальные идут за ними."""
    if not personas:
        return demo_population()
    scored = [(persona, _persona_stance(persona)) for persona in personas]
    order = sorted(range(len(scored)), key=lambda i: abs(scored[i][1]), reverse=True)
    slow_n = min(4, len(scored))
    slow_ids = {order[i] for i in range(slow_n)}
    slows: list[HybridAgent] = []
    agents: list[HybridAgent] = []
    for index, (persona, stance) in enumerate(scored):
        tier = "slow" if index in slow_ids else "fast"
        agent = HybridAgent(
            id=persona.id,
            name=persona.name or persona.id,
            tier=tier,
            stance=stance,
        )
        agents.append(agent)
        if tier == "slow":
            slows.append(agent)
    for index, agent in enumerate(agents):
        if agent.tier == "fast" and slows:
            agent.leader_id = slows[index % len(slows)].id
    return agents


def _persona_stance(persona: Persona) -> float:
    seeds = persona.stance_seeds or {}
    if not seeds:
        return 0.0
    mean = sum(float(value) for value in seeds.values()) / len(seeds)
    return max(-1.0, min(1.0, mean))


def ask_model(llm: LLMClient, question: str, topic: str) -> tuple[float | None, str]:
    prompt = (
        f"Тема: {topic}\n"
        f"Вопрос: {question}\n"
        "Дай вероятность, что ответ «да», числом от 0 до 1, и одну фразу причины.\n"
        'JSON: {"probability": 0.5, "reason": "..."}'
    )
    response = llm.complete(prompt, system=DIRECT_SYSTEM, temperature=0.2, json_mode=True)
    return parse_direct(response.text)


def run_forecast(
    *,
    topic: str,
    question: str,
    agents: list[HybridAgent],
    rounds: int = 6,
    seed: int = 7,
    forks: bool = False,
    survey: dict[str, Any] | None = None,
    direct: float | None = None,
    direct_reason: str = "",
    direct_source: str = "prior",
) -> dict[str, Any]:
    """Короткий рой + смесь. Агенты уже собраны, модель здесь не вызывается."""
    stances = [agent.stance for agent in agents]
    if direct is None:
        direct = prior_from_stances(stances)
        direct_source = "prior"
        direct_reason = direct_reason or "стартовая позиция персон, без вызова модели"
    world = HybridWorld(
        topic=topic,
        agents=agents,
        rounds=rounds,
        seed=seed,
        max_forks=1 if forks else 0,
    )
    report = world.run()
    market = float(report["trunk"]["final_price"])
    panel = panel_probability(survey)
    probability, weights = blend({"market": market, "panel": panel, "direct": direct})
    return {
        "topic": topic,
        "question": question,
        "probability": None if probability is None else round(probability, 4),
        "weights": {name: round(weight, 4) for name, weight in weights.items()},
        "parts": {
            "market": round(market, 4),
            "panel": None if panel is None else round(panel, 4),
            "direct": round(direct, 4),
        },
        "direct_source": direct_source,
        "direct_reason": direct_reason,
        "swarm": report,
    }


def remember(db_path: Path, forecast: dict[str, Any], outcome: int | None = None) -> dict[str, Any]:
    """Пишет прогноз в SQLite. Если исход известен, рядом лежит Brier."""
    probability = forecast.get("probability")
    score = None
    if outcome is not None and probability is not None:
        score = round(brier(float(probability), outcome), 4)
        forecast["outcome"] = int(outcome)
        forecast["brier"] = score
    db_path.parent.mkdir(parents=True, exist_ok=True)
    parts = forecast.get("parts") or {}
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS forecasts (
                id INTEGER PRIMARY KEY,
                ts TEXT,
                question TEXT,
                probability REAL,
                market REAL,
                panel REAL,
                direct_p REAL,
                outcome INTEGER,
                brier REAL,
                payload TEXT
            )
            """
        )
        con.execute(
            """
            INSERT INTO forecasts
                (ts, question, probability, market, panel, direct_p, outcome, brier, payload)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
                forecast.get("question") or "",
                probability,
                parts.get("market"),
                parts.get("panel"),
                parts.get("direct"),
                outcome,
                score,
                json.dumps(forecast, ensure_ascii=False),
            ),
        )
        con.commit()
    finally:
        con.close()
    return forecast
