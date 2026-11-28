"""Поиск по графу знаний.

Гибридный поиск без внешних зависимостей:

* точное совпадение по нормализованному имени;
* лексический (BM25-подобный) поиск по summary/атрибутам;
* обход графа (BFS) от найденных узлов;
* семантический поиск — опционально, через LLM-перефразирование запроса.

Ранжирование сводит эти сигналы в одну оценку и возвращает контекст
для генерации персон.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from ..llm.base import LLMClient, extract_json, truncate
from .store import Entity, GraphStore, normalize_name
from ..prompts import fill

_TOKEN_RE = re.compile(r"[a-z0-9а-яё]+")


def tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower())


@dataclass
class SearchHit:
    entity: Entity
    score: float
    matched_on: list[str] = field(default_factory=list)
    context: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.entity.id,
            "name": self.entity.name,
            "type": self.entity.type,
            "score": round(self.score, 4),
            "matched_on": self.matched_on,
            "context": self.context[:5],
            "summary": self.entity.summary,
            "attrs": self.entity.attrs,
        }


class SearchIndex:
    """Индекс по сущностям конкретного стора."""

    def __init__(self, store: GraphStore) -> None:
        self.store = store
        self._tokens: dict[str, list[str]] = {}
        self._df: Counter[str] = Counter()
        self._rebuild()

    def _rebuild(self) -> None:
        self._tokens.clear()
        self._df.clear()
        for ent in self.store.all_entities():
            text = " ".join(
                [
                    ent.name,
                    ent.type,
                    ent.summary,
                    " ".join(f"{k} {v}" for k, v in ent.attrs.items()),
                ]
            )
            toks = tokenize(text)
            self._tokens[ent.id] = toks
            for tok in set(toks):
                self._df[tok] += 1

    def _bm25(self, query_tokens: list[str], doc_tokens: list[str], avg_len: float) -> float:
        n = max(1, len(self._tokens))
        score = 0.0
        tf = Counter(doc_tokens)
        for tok in query_tokens:
            if tok not in tf:
                continue
            df = self._df.get(tok, 0)
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            denom = tf[tok] + 1.5 * (0.25 + 0.75 * (len(doc_tokens) / max(avg_len, 1.0)))
            score += idf * (tf[tok] * 2.5) / max(denom, 1e-6)
        return score

    def search(self, query: str, *, limit: int = 8) -> list[SearchHit]:
        """Гибридный поиск сущностей по запросу."""
        q_tokens = tokenize(query)
        if not q_tokens:
            return []
        avg_len = sum(len(t) for t in self._tokens.values()) / max(1, len(self._tokens))
        q_norm = normalize_name(query)

        hits: list[SearchHit] = []
        for ent in self.store.all_entities():
            toks = self._tokens.get(ent.id, [])
            lexical = self._bm25(q_tokens, toks, avg_len)
            exact = 1.0 if q_norm and q_norm == normalize_name(ent.name) else 0.0
            contains = 0.6 if q_norm and q_norm and (q_norm in normalize_name(ent.name)) else 0.0
            score = lexical + 2.0 * exact + 1.0 * contains
            if score <= 0:
                continue
            matched = [t for t in q_tokens if t in toks]
            hits.append(
                SearchHit(
                    entity=ent,
                    score=score,
                    matched_on=matched[:6],
                    context=self.store.mentions_of(ent.id, limit=5),
                )
            )
        hits.sort(key=lambda h: -h.score)
        return hits[:limit]

    def expand(self, entity_ids: list[str], *, hops: int = 1, limit: int = 20) -> list[Entity]:
        """BFS-расширение от узлов."""
        seen: set[str] = set(entity_ids)
        frontier = list(entity_ids)
        out: list[Entity] = []
        for _ in range(max(0, hops)):
            nxt: list[str] = []
            for eid in frontier:
                for edge in self.store.edges_of(eid, limit=50):
                    other = edge.dst if edge.src == eid else edge.src
                    if other in seen:
                        continue
                    seen.add(other)
                    nxt.append(other)
                    ent = self.store.get_entity(other)
                    if ent:
                        out.append(ent)
                    if len(out) >= limit:
                        return out
            frontier = nxt
            if not frontier:
                break
        return out


SEMANTIC_SYSTEM = (
    "Ты — поисковый ассистент. Превращаешь запрос в набор поисковых терминов. "
    "Отвечай ТОЛЬКО валидным JSON."
)

SEMANTIC_PROMPT = """Запрос пользователя:
{query}

Выпиши до 8 ключевых терминов (слова или короткие фразы), по которым стоит искать сущности в графе знаний о тексте.
Верни JSON: {"terms": ["...", "..."]}"""


def expand_query(llm: LLMClient | None, query: str) -> list[str]:
    """Расширяет запрос терминами (если LLM доступен)."""
    if llm is None:
        return [query]
    resp = llm.complete(
        fill(SEMANTIC_PROMPT, query=truncate(query, 1000)),
        system=SEMANTIC_SYSTEM,
        json_mode=True,
    )
    data = extract_json(resp.text, default={}) or {}
    terms = [str(t) for t in (data.get("terms") or []) if str(t).strip()]
    return terms or [query]


def context_for_persona(
    store: GraphStore,
    index: SearchIndex,
    entity: Entity,
    *,
    neighbors: int = 8,
    mention_limit: int = 6,
) -> dict[str, Any]:
    """Собирает 5 слоёв контекста вокруг сущности."""
    edges = store.edges_of(entity.id, limit=40)
    related: list[dict[str, Any]] = []
    for edge in edges:
        other_id = edge.dst if edge.src == entity.id else edge.src
        other = store.get_entity(other_id)
        if not other:
            continue
        related.append(
            {
                "name": other.name,
                "type": other.type,
                "relation": edge.kind,
                "summary": other.summary,
            }
        )
    related.sort(key=lambda r: r["relation"])
    related = related[:neighbors]

    mention_texts = store.mentions_of(entity.id, limit=mention_limit)

    doc_terms = tokenize(entity.summary + " " + entity.name)
    semantic = [
        h.to_dict()
        for h in index.search(" ".join(doc_terms[:12]) or entity.name, limit=5)
        if h.entity.id != entity.id
    ]

    return {
        "entity": entity.to_dict(),
        "graph_attributes": entity.attrs,
        "relationships": related,
        "document_mentions": mention_texts,
        "semantic_neighbors": semantic,
        "degree": len(edges),
    }
