"""Извлечение онтологии и сущностей/связей из текста.

Онтология задаёт словарь типов сущностей — дальше извлечение идёт строго
по ней, а не «как получится». Это заметно повышает стабильность графа
(меньше мусорных узлов, выше качество персон).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from ..llm.base import LLMClient, extract_json, truncate
from ..prompts import fill

ONTOLOGY_SYSTEM = (
    "Ты — лингвист-аналитик. Твоя задача — выделить схему сущностей для текста. "
    "Отвечай ТОЛЬКО валидным JSON без markdown и без пояснений."
)

ONTOLOGY_PROMPT = """Текст:
---
{text}
---

Определи типы сущностей (entity types), которые встречаются в тексте, и для каждого типа — 3-6 конкретных атрибутов, которые можно извлечь из этого текста.

Правила:
- Имена типов — на английском, в единственном числе, в нижнем регистре (например: person, organization, location, event, policy, product, topic, metric).
- Атрибуты — тоже на английском, snake_case.
- Не выдумывай типы, которых нет в тексте.
- От 3 до 8 типов.

Верни JSON ровно такого вида:
{"entity_types": [{"type": "person", "description": "люди, которых упоминают", "attributes": ["age", "role", "employer"]}]}"""

EXTRACTION_SYSTEM = (
    "Ты — информационный экстрактор. Извлекай сущности и связи строго по заданной схеме. "
    "Отвечай ТОЛЬКО валидным JSON без markdown."
)

EXTRACTION_PROMPT = """Схема сущностей:
{ontology}

Текст фрагмента:
---
{text}
---

Извлеки из текста сущности и связи между ними.

Правила:
- Используй ТОЛЬКО типы из схемы. Если сущность не соответствует ни одному типу — пропусти её.
- Для каждой сущности: name (как в тексте), type, summary (1 предложение о роли в тексте), attributes (только те атрибуты из схемы, которые реально видны в тексте).
- Связи: src, dst (имена сущностей, которые есть в entities этого ответа), kind (snake_case: например works_at, located_in, participates_in, mentions, opposes, supports), confidence (0..1).
- Не выдумывай связи, которых нет в тексте. Лучше меньше связей, чем фантомные.
- Не более 25 сущностей и 40 связей на фрагмент.

Верни JSON ровно такого вида:
{"entities": [{"name": "...", "type": "...", "summary": "...", "attributes": {"key": "value"}}],
 "relations": [{"src": "...", "dst": "...", "kind": "...", "confidence": 0.8}]}"""


@dataclass
class Ontology:
    """Схема сущностей."""

    entity_types: list[dict[str, Any]] = field(default_factory=list)

    def types(self) -> list[str]:
        return [t["type"] for t in self.entity_types]

    def attributes_for(self, type_: str) -> list[str]:
        for t in self.entity_types:
            if t.get("type") == type_:
                return list(t.get("attributes", []))
        return []

    def to_dict(self) -> dict[str, Any]:
        return {"entity_types": self.entity_types}

    def to_prompt(self) -> str:
        lines = []
        for t in self.entity_types:
            attrs = ", ".join(t.get("attributes", []))
            lines.append(f"- {t['type']}: {t.get('description', '')} | атрибуты: {attrs}")
        return "\n".join(lines)

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Ontology":
        raw = data.get("entity_types") or data.get("types") or []
        types: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            type_ = str(item.get("type") or item.get("name") or "").strip().lower()
            if not type_:
                continue
            types.append(
                {
                    "type": type_,
                    "description": str(item.get("description", "")),
                    "attributes": [str(a) for a in (item.get("attributes") or [])],
                }
            )
        return Ontology(entity_types=types)


def extract_ontology(llm: LLMClient, text: str, *, max_chars: int = 6000) -> Ontology:
    """Достаёт онтологию из текста. При неудаче — эвристический фолбэк."""
    prompt = fill(ONTOLOGY_PROMPT, text=truncate(text, max_chars))
    resp = llm.complete(prompt, system=ONTOLOGY_SYSTEM, json_mode=True)
    data = extract_json(resp.text, default=None)
    ontology = Ontology.from_dict(data) if isinstance(data, dict) else Ontology()
    if not ontology.entity_types:
        ontology = _fallback_ontology(text)
    return ontology


_COMMON_TYPES = {
    "person": ["role", "organization", "location", "age"],
    "organization": ["type", "location", "focus"],
    "location": ["country", "region", "kind"],
    "event": ["date", "place", "participants"],
    "policy": ["issuer", "date", "status"],
    "product": ["maker", "category", "price"],
    "topic": ["sentiment", "related_entities"],
    "metric": ["value", "unit", "period"],
    "product_brand": ["category", "market"],
    "date": [],
}

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "have", "has", "was",
    "were", "are", "been", "said", "says", "after", "before", "about", "into",
    "over", "than", "their", "they", "them", "but", "not", "who", "what",
    "when", "where", "which", "while", "also", "would", "could", "should",
}


def _fallback_ontology(text: str) -> Ontology:
    """Эвристическая онтология, если LLM недоступен или ответил мусором."""
    words = re.findall(r"[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё\-]{2,}", text)
    counter: dict[str, int] = {}
    for w in words:
        lw = w.lower()
        if lw in _STOPWORDS:
            continue
        counter[w] = counter.get(w, 0) + 1
    frequent = [w for w, _ in sorted(counter.items(), key=lambda kv: -kv[1])[:12]]
    types = [
        {"type": t, "description": "", "attributes": list(a)}
        for t, a in _COMMON_TYPES.items()
        if t in ("person", "organization", "location", "event", "topic")
    ]
    if frequent:
        types.append(
            {
                "type": "topic",
                "description": "Ключевые слова текста: " + ", ".join(frequent[:8]),
                "attributes": ["mentions"],
            }
        )
    return Ontology(entity_types=types)


@dataclass
class Extraction:
    """Результат извлечения из одного фрагмента."""

    entities: list[dict[str, Any]] = field(default_factory=list)
    relations: list[dict[str, Any]] = field(default_factory=list)


def extract_chunk(
    llm: LLMClient, text: str, ontology: Ontology, *, max_chars: int = 6000
) -> Extraction:
    """Извлекает сущности и связи из одного фрагмента."""
    prompt = fill(EXTRACTION_PROMPT,
        ontology=ontology.to_prompt(), text=truncate(text, max_chars)
    )
    resp = llm.complete(prompt, system=EXTRACTION_SYSTEM, json_mode=True)
    data = extract_json(resp.text, default=None)
    if not isinstance(data, dict):
        return Extraction()
    entities = [e for e in (data.get("entities") or []) if isinstance(e, dict) and e.get("name")]
    relations = [
        r for r in (data.get("relations") or []) if isinstance(r, dict) and r.get("src") and r.get("dst")
    ]
    return Extraction(entities=entities, relations=relations)


def heuristic_extraction(text: str, ontology: Ontology) -> Extraction:
    """Офлайн-фолбэк: именованные сущности + связи по совместным предложениям."""
    types = set(ontology.types())
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    entities: dict[str, dict[str, Any]] = {}
    relations: list[dict[str, Any]] = []

    for sentence in sentences:
        candidates = re.findall(
            r"\b(?:[A-ZА-ЯЁ][a-zа-яё]+(?:\s+[A-ZА-ЯЁ][a-zа-яё]+){0,3}|[A-Z]{2,})\b", sentence
        )
        seen: set[str] = set()
        for cand in candidates:
            cand = cand.strip()
            if not cand or cand.lower() in _STOPWORDS or cand in seen:
                continue
            seen.add(cand)
            key = cand.lower()
            if key in entities:
                entities[key]["mentions"] = entities[key].get("mentions", 1) + 1
            else:
                entities[key] = {
                    "name": cand,
                    "type": "topic" if "topic" in types else (types.pop() if types else "topic"),
                    "summary": sentence[:240],
                    "attributes": {},
                    "mentions": 1,
                }
        names = [c for c in seen]
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                relations.append(
                    {
                        "src": names[i],
                        "dst": names[j],
                        "kind": "co_occurs_with",
                        "confidence": 0.3,
                    }
                )
    for ent in entities.values():
        ent.pop("mentions", None)
    return Extraction(entities=list(entities.values()), relations=relations[:60])


def dumps_ontology(ontology: Ontology) -> str:
    return json.dumps(ontology.to_dict(), ensure_ascii=False, indent=2)
