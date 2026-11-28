"""Сопоставление сущностей (entity resolution).

Три уровня уверенности:

1. Нормализованное имя совпало — это тот же узел.
2. Высокое сходство (fuzzy + общие токены) — вероятно тот же узел,
   подтверждаем LLM.
3. Иначе — разные узлы.

Слияние помечает старые связи как недействительные (``invalid_at``),
чтобы в графе не осталось «фантомных» дублей.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from typing import Any

from ..llm.base import LLMClient, extract_json
from .store import Entity, GraphStore, normalize_name
from ..prompts import fill

RESOLVE_SYSTEM = (
    "Ты — специалист по дедупликации сущностей. Отвечай ТОЛЬКО валидным JSON."
)

RESOLVE_PROMPT = """Сущность A: {a}
Сущность B: {b}

Это одна и та же сущность (например, разные написания одного имени, псевдоним, «компания X» и «X Corp»)?

Верни JSON: {"same": true|false, "canonical": "<каноническое имя>", "reason": "<коротко>"}"""

BATCH_RESOLVE_PROMPT = """Нужно проверить, являются ли перечисленные пары сущностей одним и тем же объектом.

{pairs}

Для каждой пары (по порядку) верни: same (true/false), canonical (каноническое имя, если same=true, иначе пустая строка), reason (кратко).

Верни JSON: {"decisions": [{"same": true, "canonical": "...", "reason": "..."}, ...]}"""


@dataclass
class MatchCandidate:
    keep: Entity
    drop: Entity
    score: float
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "keep": self.keep.to_dict(),
            "drop": self.drop.to_dict(),
            "score": round(self.score, 4),
            "reason": self.reason,
        }


def similarity(a: str, b: str) -> float:
    """Комбинированная мера сходства имён (0..1)."""
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    seq = difflib.SequenceMatcher(None, na, nb).ratio()
    ta, tb = set(na.split()), set(nb.split())
    jaccard = len(ta & tb) / max(1, len(ta | tb))
    contains = 1.0 if (na in nb or nb in na) else 0.0
    return max(0.65 * seq + 0.35 * jaccard, 0.9 * contains)


def find_candidates(
    store: GraphStore, name: str, *, threshold: float = 0.86, limit: int = 5
) -> list[MatchCandidate]:
    """Ищет в графе сущности, похожие на ``name``."""
    norm = normalize_name(name)
    if not norm:
        return []
    rows = store.conn.execute(
        "SELECT * FROM entities WHERE norm_name = ? OR norm_name LIKE ? LIMIT ?",
        (norm, f"%{norm}%", limit * 4),
    ).fetchall()
    out: list[MatchCandidate] = []
    for row in rows:
        ent = store._row_to_entity(row)  # noqa: SLF001 — внутренний хелпер стора
        score = similarity(name, ent.name)
        if score >= threshold:
            out.append(MatchCandidate(keep=ent, drop=ent, score=score))
    out.sort(key=lambda c: -c.score)
    return out[:limit]


def resolve_entity(
    llm: LLMClient | None,
    store: GraphStore,
    name: str,
    *,
    type_: str = "Unknown",
    summary: str = "",
    attrs: dict[str, Any] | None = None,
    source: str = "llm",
    threshold: float = 0.86,
    llm_check: bool = False,
) -> tuple[Entity, bool]:
    """Находит или создаёт сущность.

    Возвращает ``(entity, created)``.

    ``llm_check`` включает подтверждение неоднозначных совпадений через LLM.
    По умолчанию выключено: при построении графа дедупликация выполняется
    отдельным батчевым проходом (:func:`batch_merge`), иначе число запросов
    к LLM растёт как O(n²).
    """
    candidates = find_candidates(store, name, threshold=threshold)
    if candidates:
        best = candidates[0]
        same = best.score >= 0.97
        canonical = best.keep.name
        if not same and llm_check and llm is not None and best.score >= 0.80:
            prompt = fill(RESOLVE_PROMPT, a=name, b=best.keep.name)
            resp = llm.complete(prompt, system=RESOLVE_SYSTEM, json_mode=True)
            data = extract_json(resp.text, default={}) or {}
            same = bool(data.get("same"))
            canonical = str(data.get("canonical") or best.keep.name)
        if same:
            merged = dict(best.keep.attrs)
            merged.update(attrs or {})
            updated = store.upsert_entity(
                canonical,
                type_=type_ or best.keep.type,
                summary=summary or best.keep.summary,
                attrs=merged,
                source=source,
                entity_id=best.keep.id,
                bump_mentions=1,
            )
            return updated, False

    created = store.upsert_entity(
        name,
        type_=type_,
        summary=summary,
        attrs=attrs or {},
        source=source,
        bump_mentions=1,
    )
    return created, True


def merge_all(
    llm: LLMClient | None,
    store: GraphStore,
    *,
    threshold: float = 0.9,
) -> list[dict[str, Any]]:
    """Проход по всем сущностям: склеивает заведомые дубли.

    Без LLM склеиваются только очень близкие имена (>0.97) — безопасно.
    """
    merges: list[dict[str, Any]] = []
    entities = store.all_entities()
    by_norm: dict[str, Entity] = {}
    for ent in entities:
        norm = normalize_name(ent.name)
        if norm in by_norm:
            store.merge_entities(by_norm[norm].id, ent.id)
            merges.append(
                {
                    "keep": by_norm[norm].name,
                    "drop": ent.name,
                    "score": 1.0,
                    "reason": "exact normalized match",
                }
            )
            continue
        dup = find_candidates(store, ent.name, threshold=threshold, limit=1)
        if dup and dup[0].score >= 0.97:
            store.merge_entities(dup[0].keep.id, ent.id)
            merges.append(
                {
                    "keep": dup[0].keep.name,
                    "drop": ent.name,
                    "score": round(dup[0].score, 4),
                    "reason": "normalized match",
                }
            )
            continue
        by_norm[norm] = ent
    return merges


def collect_ambiguous_pairs(
    store: GraphStore,
    *,
    low: float = 0.80,
    high: float = 0.97,
    limit: int = 40,
) -> list[tuple[Entity, Entity, float]]:
    """Пары-кандидаты на слияние, которые нужно подтвердить."""
    entities = store.all_entities()
    pairs: list[tuple[Entity, Entity, float]] = []
    for i, a in enumerate(entities):
        for b in entities[i + 1 :]:
            if a.type != b.type:
                continue
            score = similarity(a.name, b.name)
            if low <= score < high:
                pairs.append((a, b, score))
    pairs.sort(key=lambda t: -t[2])
    return pairs[:limit]


def batch_merge(
    llm: LLMClient | None,
    store: GraphStore,
    *,
    auto_threshold: float = 0.97,
    ambiguous_low: float = 0.80,
    ambiguous_high: float = 0.97,
    max_pairs: int = 40,
) -> list[dict[str, Any]]:
    """Склеивает дубли: автоматически + одним батчевым запросом к LLM.

    В отличие от :func:`merge_all`, неоднозначные пары проверяются одним
    запросом, а не по одному на пару.
    """
    merges: list[dict[str, Any]] = []
    entities = store.all_entities()

    # 1. Точные совпадения по нормализованному имени.
    by_norm: dict[str, Entity] = {}
    for ent in entities:
        norm = normalize_name(ent.name)
        if norm in by_norm:
            store.merge_entities(by_norm[norm].id, ent.id)
            merges.append(
                {
                    "keep": by_norm[norm].name,
                    "drop": ent.name,
                    "score": 1.0,
                    "reason": "exact normalized match",
                }
            )
        else:
            by_norm[norm] = ent

    # 2. Очень близкие имена — безопасно склеиваем.
    entities = store.all_entities()
    for i, a in enumerate(entities):
        for b in entities[i + 1 :]:
            if a.type != b.type:
                continue
            score = similarity(a.name, b.name)
            if score >= auto_threshold:
                store.merge_entities(a.id, b.id)
                merges.append(
                    {
                        "keep": a.name,
                        "drop": b.name,
                        "score": round(score, 4),
                        "reason": "near-exact match",
                    }
                )

    # 3. Неоднозначные пары — одним запросом к LLM.
    pairs = collect_ambiguous_pairs(
        store, low=ambiguous_low, high=ambiguous_high, limit=max_pairs
    )
    if llm is not None and pairs:
        lines = []
        for idx, (a, b, score) in enumerate(pairs, 1):
            lines.append(
                f"Пара {idx}: A = «{a.name}» (тип {a.type}), B = «{b.name}» (тип {b.type}), "
                f"сходство {score:.2f}"
            )
        prompt = fill(BATCH_RESOLVE_PROMPT, pairs="\n".join(lines))
        resp = llm.complete(prompt, system=RESOLVE_SYSTEM, json_mode=True)
        data = extract_json(resp.text, default={}) or {}
        decisions = data.get("decisions") if isinstance(data, dict) else None
        if not isinstance(decisions, list):
            decisions = []
        for (a, b, score), decision in zip(pairs, decisions):
            if not isinstance(decision, dict):
                continue
            if not decision.get("same"):
                continue
            canonical = str(decision.get("canonical") or a.name)
            keep = a
            drop = b
            if canonical.lower() == b.name.lower():
                keep, drop = b, a
            store.merge_entities(keep.id, drop.id)
            merges.append(
                {
                    "keep": keep.name,
                    "drop": drop.name,
                    "score": round(score, 4),
                    "reason": str(decision.get("reason", "llm confirmed")),
                }
            )
    return merges
