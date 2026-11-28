"""Генерация персон из графа знаний.

Каждая персона собирается из пяти слоёв контекста:

1. атрибуты узла графа;
2. связи (кто/что связан с сущностью);
3. соседи по графу (семантическое окружение);
4. фрагменты исходного текста (mentions);
5. явные параметры аудитории (возраст, доход, регион…).

Один LLM-вызов на пачку сущностей — иначе на 30 персон уйдёт 30 запросов.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Sequence

from ..graph.search import SearchIndex, context_for_persona
from ..graph.store import Entity, GraphStore
from ..llm.base import LLMClient, extract_json, truncate
from ..prompts import fill

PERSONA_SYSTEM = (
    "Ты — социолог-исследователь и сценарист. Создаёшь правдоподобные "
    "профили людей для симуляции. Отвечай ТОЛЬКО валидным JSON без markdown."
)

PERSONA_PROMPT = """Ты строишь синтетическую популяцию для моделирования поведения.

Целевая аудитория (общие параметры для всех): {audience}

Для каждой сущности дай один профиль реального человека, которому эта сущность соответствует (например, сущность-компания → её сотрудник/клиент; сущность-город → житель; тема → неравнодушный участник).

Контексты сущностей:
{contexts}

Для каждого профиля верни:
- name — правдоподобное имя
- age (18-85), gender, location, occupation, income_band, education
- household ("одиночка"/"семья с детьми"/"пожилая пара"/...), mbti
- values (3-5 ключевых ценностей, короткие фразы)
- traits (3-5 черт характера)
- communication_style (1-2 предложения: как пишет, какой тон)
- interests (3-6 тем)
- goals (2-4 цели)
- pain_points (2-4)
- purchase_behavior (1 предложение)
- risk_tolerance (0..1)
- stance_seeds: 2-4 пары "тема: число от -1 до 1" (насколько сильно он за/против)
- confidence (0..1) — насколько уверенно заполнен профиль

Строго верни JSON: {"personas": [ ... ]} — массив той же длины и в том же порядке, что и список сущностей.
Ничего кроме JSON не выводи."""

PERSONA_BATCH_SIZE = 6


@dataclass
class Persona:
    """Профиль синтетического респондента."""

    id: str
    entity_id: str
    entity_name: str
    entity_type: str
    name: str = ""
    age: int | None = None
    gender: str = ""
    location: str = ""
    occupation: str = ""
    income_band: str = ""
    education: str = ""
    household: str = ""
    mbti: str = ""
    values: list[str] = field(default_factory=list)
    traits: list[str] = field(default_factory=list)
    communication_style: str = ""
    interests: list[str] = field(default_factory=list)
    goals: list[str] = field(default_factory=list)
    pain_points: list[str] = field(default_factory=list)
    purchase_behavior: str = ""
    risk_tolerance: float = 0.5
    stance_seeds: dict[str, float] = field(default_factory=dict)
    confidence: float = 0.5
    context: dict[str, Any] = field(default_factory=dict)

    def brief(self, *, limit: int = 900) -> str:
        """Компактное описание для промптов."""
        stance = ", ".join(f"{k}={v:+.2f}" for k, v in self.stance_seeds.items())
        parts = [
            f"Имя: {self.name}",
            f"Возраст: {self.age}, пол: {self.gender}, локация: {self.location}",
            f"Профессия: {self.occupation}, доход: {self.income_band}, образование: {self.education}",
            f"Семья: {self.household}, MBTI: {self.mbti}",
            f"Ценности: {', '.join(self.values)}",
            f"Черты: {', '.join(self.traits)}",
            f"Интересы: {', '.join(self.interests)}",
            f"Цели: {', '.join(self.goals)}",
            f"Боли: {', '.join(self.pain_points)}",
            f"Поведение при покупке: {self.purchase_behavior}",
            f"Склонность к риску: {self.risk_tolerance:.2f}",
            f"Позиции: {stance}",
        ]
        return truncate("; ".join(p for p in parts if p.strip("; ")), limit)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Persona":
        data = dict(data)
        stance = data.get("stance_seeds") or {}
        if isinstance(stance, list):
            converted: dict[str, float] = {}
            for item in stance:
                if isinstance(item, dict):
                    topic = str(item.get("topic") or item.get("key") or "").strip()
                    try:
                        val = float(item.get("stance", item.get("value", 0.0)))
                    except (TypeError, ValueError):
                        val = 0.0
                    if topic:
                        converted[topic] = max(-1.0, min(1.0, val))
            stance = converted
        data["stance_seeds"] = {str(k): float(v) for k, v in dict(stance).items()}
        allowed = {f for f in Persona.__dataclass_fields__}  # type: ignore[attr-defined]
        return Persona(**{k: v for k, v in data.items() if k in allowed})


class PersonaGenerator:
    """Генератор персон по графу."""

    def __init__(self, llm: LLMClient, store: GraphStore) -> None:
        self.llm = llm
        self.store = store
        self.index = SearchIndex(store)

    def generate(
        self,
        *,
        audience: str = "Общая взрослая аудитория",
        entities: Sequence[Entity] | None = None,
        limit: int = 40,
        batch_size: int = PERSONA_BATCH_SIZE,
    ) -> list[Persona]:
        """Строит персоны по сущностям графа (по умолчанию — все)."""
        ents = list(entities) if entities is not None else self.store.list_entities(limit=limit)
        if not ents:
            return []

        personas: list[Persona] = []
        for batch in range(0, len(ents), batch_size):
            chunk = ents[batch : batch + batch_size]
            contexts = []
            for ent in chunk:
                ctx = context_for_persona(self.store, self.index, ent)
                contexts.append(
                    f"### Сущность: {ent.name} (тип: {ent.type})\n"
                    f"Атрибуты: {json.dumps(ctx['graph_attributes'], ensure_ascii=False)}\n"
                    f"Связи: {json.dumps(ctx['relationships'], ensure_ascii=False)}\n"
                    f"Соседи: {json.dumps([n['name'] for n in ctx['semantic_neighbors']], ensure_ascii=False)}\n"
                    f"Из текста: {json.dumps(ctx['document_mentions'], ensure_ascii=False)[:900]}"
                )
            prompt = fill(PERSONA_PROMPT,
                audience=truncate(audience, 800), contexts="\n\n".join(contexts)
            )
            resp = self.llm.complete(prompt, system=PERSONA_SYSTEM, json_mode=True)
            data = extract_json(resp.text, default={}) or {}
            raw_list = data.get("personas") if isinstance(data, dict) else None
            if not isinstance(raw_list, list):
                raw_list = []
            for ent, raw in zip(chunk, raw_list):
                if not isinstance(raw, dict):
                    continue
                raw = dict(raw)
                raw.setdefault("id", f"p_{ent.id}")
                raw.setdefault("entity_id", ent.id)
                raw.setdefault("entity_name", ent.name)
                raw.setdefault("entity_type", ent.type)
                personas.append(Persona.from_dict(raw))
        return personas

    def save(self, personas: Sequence[Persona], path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps([p_.to_dict() for p_ in personas], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return p

    @staticmethod
    def load(path: str | Path) -> list[Persona]:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return [Persona.from_dict(item) for item in data]


def calibrate_population(
    personas: Sequence[Persona], spec: dict[str, Any]
) -> dict[str, Any]:
    """Сверяет популяцию с целевыми параметрами аудитории.

    Возвращает отчёт о расхождениях и веса, которые можно применить к
    выборке респондентов.
    """
    report: dict[str, Any] = {"target": spec, "actual": {}, "mismatch": {}, "ok": True}

    def mean(values: list[float]) -> float:
        return sum(values) / len(values) if values else 0.0

    ages = [float(p.age) for p in personas if p.age]
    if ages:
        report["actual"]["age_mean"] = round(mean(ages), 1)
    risks = [float(p.risk_tolerance) for p in personas]
    report["actual"]["risk_mean"] = round(mean(risks), 3)
    report["actual"]["n"] = len(personas)

    for key, target in spec.items():
        if key == "age_range" and ages:
            lo, hi = float(target[0]), float(target[1])
            share = sum(1 for a in ages if lo <= a <= hi) / len(ages)
            report["actual"]["age_in_range_share"] = round(share, 3)
            if share < 0.6:
                report["mismatch"]["age_range"] = {
                    "target": [lo, hi],
                    "actual_share": round(share, 3),
                }
        elif key == "gender_mix" and isinstance(target, dict):
            counts: dict[str, int] = {}
            for p in personas:
                key_g = (p.gender or "unknown").lower()
                counts[key_g] = counts.get(key_g, 0) + 1
            total = max(1, len(personas))
            actual_mix = {k: round(v / total, 3) for k, v in counts.items()}
            report["actual"]["gender_mix"] = actual_mix
            for g, share in target.items():
                if abs(actual_mix.get(g.lower(), 0.0) - float(share)) > 0.15:
                    report["mismatch"]["gender_mix"] = {
                        "target": target,
                        "actual": actual_mix,
                    }
    report["ok"] = not report["mismatch"]
    return report
