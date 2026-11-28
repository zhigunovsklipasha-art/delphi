"""Построение графа знаний: текст → онтология → сущности/связи → слияние."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..llm.base import LLMClient, truncate
from .ontology import Ontology, extract_chunk, extract_ontology, heuristic_extraction
from .resolver import batch_merge, resolve_entity
from .store import GraphStore, chunk_text


@dataclass
class BuildResult:
    """Итог построения графа."""

    ontology: dict[str, Any] = field(default_factory=dict)
    entities: int = 0
    edges: int = 0
    chunks: int = 0
    merges: list[dict[str, Any]] = field(default_factory=list)
    elapsed_s: float = 0.0
    db_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ontology": self.ontology,
            "entities": self.entities,
            "edges": self.edges,
            "chunks": self.chunks,
            "merges": self.merges,
            "elapsed_s": round(self.elapsed_s, 2),
            "db_path": self.db_path,
        }


class GraphBuilder:
    """Строит граф знаний из текста документа."""

    def __init__(
        self,
        llm: LLMClient,
        store: GraphStore,
        *,
        chunk_chars: int = 4000,
        chunk_overlap: int = 300,
        resolve_threshold: float = 0.86,
        use_llm: bool = True,
    ) -> None:
        self.llm = llm
        self.store = store
        self.chunk_chars = chunk_chars
        self.chunk_overlap = chunk_overlap
        self.resolve_threshold = resolve_threshold
        self.use_llm = use_llm

    def build(self, text: str, *, name: str = "document") -> BuildResult:
        started = time.time()
        text = (text or "").strip()
        if not text:
            return BuildResult(db_path=str(self.store.path))

        ontology = (
            extract_ontology(self.llm, text)
            if self.use_llm
            else Ontology()
        )
        chunks = chunk_text(text, self.chunk_chars, self.chunk_overlap)

        name_to_id: dict[str, str] = {}
        for idx, chunk in enumerate(chunks):
            chunk_id = f"{name}#{idx}"
            extraction = (
                extract_chunk(self.llm, chunk, ontology)
                if self.use_llm
                else heuristic_extraction(chunk, ontology)
            )
            self._absorb(chunk_id, chunk, extraction)

        merges = batch_merge(
            self.llm if self.use_llm else None,
            self.store,
            auto_threshold=max(self.resolve_threshold, 0.95),
            ambiguous_low=min(self.resolve_threshold, 0.82),
            ambiguous_high=max(self.resolve_threshold, 0.95),
        )

        return BuildResult(
            ontology=ontology.to_dict(),
            entities=self.store.entity_count(),
            edges=self.store.edge_count(),
            chunks=len(chunks),
            merges=merges,
            elapsed_s=time.time() - started,
            db_path=str(self.store.path),
        )

    def _absorb(self, chunk_id: str, chunk: str, extraction: Any) -> None:
        """Заносит извлечённое в граф, разрешая дубли."""
        local_ids: dict[str, str] = {}
        for ent in extraction.entities:
            name = str(ent.get("name", "")).strip()
            if not name:
                continue
            type_ = str(ent.get("type") or "Unknown").strip().lower()
            summary = str(ent.get("summary") or "")
            attrs = ent.get("attributes") if isinstance(ent.get("attributes"), dict) else {}
            entity, _created = resolve_entity(
                self.llm if self.use_llm else None,
                self.store,
                name,
                type_=type_,
                summary=summary,
                attrs=attrs,
                threshold=self.resolve_threshold,
            )
            local_ids[name.lower()] = entity.id
            self.store.add_mention(entity.id, chunk_id, self._sentence_for(chunk, name))

        for rel in extraction.relations:
            src = local_ids.get(str(rel.get("src", "")).lower())
            dst = local_ids.get(str(rel.get("dst", "")).lower())
            if not src or not dst or src == dst:
                continue
            self.store.add_edge(
                src,
                dst,
                kind=str(rel.get("kind") or "related_to").strip().lower(),
                weight=float(rel.get("confidence") or 0.5),
                attrs={"evidence": truncate(str(rel.get("evidence", "")), 300)},
            )

    @staticmethod
    def _sentence_for(chunk: str, name: str) -> str:
        """Находит предложение текста, где встречается сущность."""
        import re

        for sentence in re.split(r"(?<=[.!?])\s+", chunk):
            if name.lower() in sentence.lower():
                return truncate(sentence.strip(), 400)
        return ""


def build_graph_from_file(
    llm: LLMClient,
    db_path: str | Path,
    file_path: str | Path,
    **kwargs: Any,
) -> BuildResult:
    """Удобная обёртка: файл → граф."""
    text = Path(file_path).read_text(encoding="utf-8", errors="replace")
    store = GraphStore(db_path)
    try:
        builder = GraphBuilder(llm, store, **kwargs)
        return builder.build(text, name=Path(file_path).stem)
    finally:
        store.close()


def export_graph(store: GraphStore, path: str | Path) -> Path:
    """Экспорт графа в JSON (для визуализации/анализа)."""
    data = {
        "stats": store.stats(),
        "entities": [e.to_dict() for e in store.all_entities()],
        "edges": [e.to_dict() for e in store.all_edges()],
    }
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p
