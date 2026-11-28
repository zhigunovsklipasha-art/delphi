"""Граф знаний на SQLite.

Намеренно без внешних БД: для личного использования одного процесса
SQLite даёт нужные индексы, полнотекстовый поиск и нулевые зависимости.
Интерфейс ``GraphStore`` — тонкий, чтобы позже подставить Neo4j.

Схема:

* ``entities`` — узлы (персоны, организации, события, темы…)
* ``edges``    — связи с временной валидностью (``valid_at``/``invalid_at``)
* ``episodes`` — эпизодическая память (что случилось в симуляции)
* ``mentions`` — в каких фрагментах текста встречалась сущность
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS entities (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    norm_name    TEXT NOT NULL,
    type         TEXT NOT NULL DEFAULT 'Unknown',
    summary      TEXT NOT NULL DEFAULT '',
    attrs        TEXT NOT NULL DEFAULT '{}',
    mentions     INTEGER NOT NULL DEFAULT 0,
    source       TEXT NOT NULL DEFAULT 'llm',
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_entities_norm ON entities(norm_name);
CREATE INDEX IF NOT EXISTS idx_entities_type ON entities(type);

CREATE TABLE IF NOT EXISTS edges (
    id           TEXT PRIMARY KEY,
    src          TEXT NOT NULL,
    dst          TEXT NOT NULL,
    kind         TEXT NOT NULL DEFAULT 'related_to',
    weight       REAL NOT NULL DEFAULT 1.0,
    attrs        TEXT NOT NULL DEFAULT '{}',
    source       TEXT NOT NULL DEFAULT 'llm',
    valid_at     REAL,
    invalid_at   REAL,
    created_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst);
CREATE INDEX IF NOT EXISTS idx_edges_kind ON edges(kind);

CREATE TABLE IF NOT EXISTS mentions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id    TEXT NOT NULL,
    chunk_id     TEXT NOT NULL,
    sentence     TEXT NOT NULL DEFAULT '',
    created_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mentions_entity ON mentions(entity_id);
CREATE INDEX IF NOT EXISTS idx_mentions_chunk ON mentions(chunk_id);

CREATE TABLE IF NOT EXISTS episodes (
    id           TEXT PRIMARY KEY,
    kind         TEXT NOT NULL,
    text         TEXT NOT NULL,
    agent_id     TEXT,
    platform     TEXT,
    topic        TEXT,
    stance       REAL,
    confidence   REAL,
    meta         TEXT NOT NULL DEFAULT '{}',
    created_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_episodes_agent ON episodes(agent_id);
CREATE INDEX IF NOT EXISTS idx_episodes_topic ON episodes(topic);
"""


@dataclass
class Entity:
    id: str
    name: str
    type: str = "Unknown"
    summary: str = ""
    attrs: dict[str, Any] = field(default_factory=dict)
    mentions: int = 0
    source: str = "llm"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "summary": self.summary,
            "attrs": self.attrs,
            "mentions": self.mentions,
            "source": self.source,
        }


@dataclass
class Edge:
    id: str
    src: str
    dst: str
    kind: str = "related_to"
    weight: float = 1.0
    attrs: dict[str, Any] = field(default_factory=dict)
    source: str = "llm"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "src": self.src,
            "dst": self.dst,
            "kind": self.kind,
            "weight": self.weight,
            "attrs": self.attrs,
            "source": self.source,
        }


def normalize_name(name: str) -> str:
    """Нормализация имени для сопоставления сущностей."""
    import re
    import unicodedata

    if not name:
        return ""
    text = unicodedata.normalize("NFKD", name.lower())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[«»\"'`,.:()\[\]]", " ", text)
    text = re.sub(r"\b(inc|llc|ltd|ooo|gmbh|corp|corporation|company|co|the|and)\b", " ", text)
    text = re.sub(r"[^a-z0-9а-яё]+", " ", text)
    return " ".join(text.split())


class GraphStore:
    """Хранилище графа знаний."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        with closing(self.conn.cursor()) as cur:
            cur.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "GraphStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ── сущности ─────────────────────────────────────────────────────────
    def upsert_entity(
        self,
        name: str,
        *,
        type_: str = "Unknown",
        summary: str = "",
        attrs: dict[str, Any] | None = None,
        source: str = "llm",
        entity_id: str | None = None,
        bump_mentions: int = 0,
    ) -> Entity:
        now = time.time()
        norm = normalize_name(name)
        eid = entity_id or uuid.uuid4().hex[:12]
        row = self.conn.execute(
            "SELECT * FROM entities WHERE id = ?", (eid,)
        ).fetchone()
        if row is None:
            self.conn.execute(
                "INSERT INTO entities (id, name, norm_name, type, summary, attrs, mentions, source, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    eid,
                    name,
                    norm,
                    type_ or "Unknown",
                    summary or "",
                    json.dumps(attrs or {}, ensure_ascii=False),
                    bump_mentions,
                    source,
                    now,
                    now,
                ),
            )
        else:
            merged = dict(json.loads(row["attrs"] or "{}"))
            merged.update(attrs or {})
            self.conn.execute(
                "UPDATE entities SET name=?, norm_name=?, type=?, summary=?, attrs=?,"
                " mentions=?, source=?, updated_at=? WHERE id=?",
                (
                    name,
                    norm,
                    type_ or row["type"],
                    summary or row["summary"],
                    json.dumps(merged, ensure_ascii=False),
                    row["mentions"] + bump_mentions,
                    source,
                    now,
                    eid,
                ),
            )
        self.conn.commit()
        return self.get_entity(eid)  # type: ignore[return-value]

    def get_entity(self, entity_id: str) -> Entity | None:
        row = self.conn.execute(
            "SELECT * FROM entities WHERE id = ?", (entity_id,)
        ).fetchone()
        return self._row_to_entity(row) if row else None

    def get_entity_by_norm(self, norm: str) -> Entity | None:
        row = self.conn.execute(
            "SELECT * FROM entities WHERE norm_name = ? ORDER BY mentions DESC LIMIT 1",
            (norm,),
        ).fetchone()
        return self._row_to_entity(row) if row else None

    def list_entities(
        self, *, type_: str | None = None, limit: int = 500, offset: int = 0
    ) -> list[Entity]:
        if type_:
            rows = self.conn.execute(
                "SELECT * FROM entities WHERE type = ? ORDER BY mentions DESC, name LIMIT ? OFFSET ?",
                (type_, limit, offset),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM entities ORDER BY mentions DESC, name LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [self._row_to_entity(r) for r in rows]

    def all_entities(self) -> list[Entity]:
        return self.list_entities(limit=10**6)

    def entity_count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) c FROM entities").fetchone()["c"])

    def merge_entities(self, keep_id: str, drop_id: str) -> None:
        """Переносит связи и упоминания на ``keep_id`` и удаляет ``drop_id``."""
        keep = self.get_entity(keep_id)
        drop = self.get_entity(drop_id)
        if not keep or not drop or keep_id == drop_id:
            return
        self.conn.execute(
            "UPDATE edges SET src = ? WHERE src = ?", (keep_id, drop_id)
        )
        self.conn.execute(
            "UPDATE edges SET dst = ? WHERE dst = ?", (keep_id, drop_id)
        )
        self.conn.execute(
            "UPDATE mentions SET entity_id = ? WHERE entity_id = ?", (keep_id, drop_id)
        )
        merged = dict(keep.attrs)
        merged.update(drop.attrs)
        self.conn.execute(
            "UPDATE entities SET attrs=?, mentions=?, updated_at=? WHERE id=?",
            (
                json.dumps(merged, ensure_ascii=False),
                keep.mentions + drop.mentions,
                time.time(),
                keep_id,
            ),
        )
        self.conn.execute("DELETE FROM entities WHERE id = ?", (drop_id,))
        self.conn.commit()

    @staticmethod
    def _row_to_entity(row: sqlite3.Row) -> Entity:
        return Entity(
            id=row["id"],
            name=row["name"],
            type=row["type"],
            summary=row["summary"],
            attrs=json.loads(row["attrs"] or "{}"),
            mentions=int(row["mentions"]),
            source=row["source"],
        )

    # ── связи ───────────────────────────────────────────────────────────
    def add_edge(
        self,
        src: str,
        dst: str,
        *,
        kind: str = "related_to",
        weight: float = 1.0,
        attrs: dict[str, Any] | None = None,
        source: str = "llm",
    ) -> str:
        eid = uuid.uuid4().hex[:12]
        self.conn.execute(
            "INSERT INTO edges (id, src, dst, kind, weight, attrs, source, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (
                eid,
                src,
                dst,
                kind,
                weight,
                json.dumps(attrs or {}, ensure_ascii=False),
                source,
                time.time(),
            ),
        )
        self.conn.commit()
        return eid

    def edges_of(self, entity_id: str, *, limit: int = 100) -> list[Edge]:
        rows = self.conn.execute(
            "SELECT * FROM edges WHERE src = ? OR dst = ? LIMIT ?",
            (entity_id, entity_id, limit),
        ).fetchall()
        return [
            Edge(
                id=r["id"],
                src=r["src"],
                dst=r["dst"],
                kind=r["kind"],
                weight=float(r["weight"]),
                attrs=json.loads(r["attrs"] or "{}"),
                source=r["source"],
            )
            for r in rows
        ]

    def all_edges(self) -> list[Edge]:
        """Все связи графа."""
        rows = self.conn.execute("SELECT * FROM edges").fetchall()
        return [
            Edge(
                id=r["id"],
                src=r["src"],
                dst=r["dst"],
                kind=r["kind"],
                weight=float(r["weight"]),
                attrs=json.loads(r["attrs"] or "{}"),
                source=r["source"],
            )
            for r in rows
        ]

    def edge_count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) c FROM edges").fetchone()["c"])

    def invalidate_edges(self, entity_id: str) -> int:
        cur = self.conn.execute(
            "UPDATE edges SET invalid_at = ? WHERE (src = ? OR dst = ?) AND invalid_at IS NULL",
            (time.time(), entity_id, entity_id),
        )
        self.conn.commit()
        return cur.rowcount

    # ── упоминания и эпизоды ───────────────────────────────────────────
    def add_mention(self, entity_id: str, chunk_id: str, sentence: str = "") -> None:
        self.conn.execute(
            "INSERT INTO mentions (entity_id, chunk_id, sentence, created_at) VALUES (?,?,?,?)",
            (entity_id, chunk_id, sentence, time.time()),
        )
        self.conn.commit()

    def mentions_of(self, entity_id: str, *, limit: int = 20) -> list[str]:
        rows = self.conn.execute(
            "SELECT sentence FROM mentions WHERE entity_id = ? AND sentence != '' LIMIT ?",
            (entity_id, limit),
        ).fetchall()
        return [r["sentence"] for r in rows]

    def add_episode(
        self,
        kind: str,
        text: str,
        *,
        agent_id: str | None = None,
        platform: str | None = None,
        topic: str | None = None,
        stance: float | None = None,
        confidence: float | None = None,
        meta: dict[str, Any] | None = None,
    ) -> str:
        eid = uuid.uuid4().hex[:12]
        self.conn.execute(
            "INSERT INTO episodes (id, kind, text, agent_id, platform, topic, stance, confidence, meta, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                eid,
                kind,
                text,
                agent_id,
                platform,
                topic,
                stance,
                confidence,
                json.dumps(meta or {}, ensure_ascii=False),
                time.time(),
            ),
        )
        self.conn.commit()
        return eid

    def episodes(
        self,
        *,
        agent_id: str | None = None,
        platform: str | None = None,
        topic: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        if platform:
            clauses.append("platform = ?")
            params.append(platform)
        if topic:
            clauses.append("topic = ?")
            params.append(topic)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        rows = self.conn.execute(
            f"SELECT * FROM episodes {where} ORDER BY created_at DESC LIMIT ?", params
        ).fetchall()
        return [
            {
                "id": r["id"],
                "kind": r["kind"],
                "text": r["text"],
                "agent_id": r["agent_id"],
                "platform": r["platform"],
                "topic": r["topic"],
                "stance": r["stance"],
                "confidence": r["confidence"],
                "meta": json.loads(r["meta"] or "{}"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ── статистика ───────────────────────────────────────────────────────
    def stats(self) -> dict[str, Any]:
        types = [
            {"type": r["type"], "count": int(r["c"])}
            for r in self.conn.execute(
                "SELECT type, COUNT(*) c FROM entities GROUP BY type ORDER BY c DESC"
            ).fetchall()
        ]
        kinds = [
            {"kind": r["kind"], "count": int(r["c"])}
            for r in self.conn.execute(
                "SELECT kind, COUNT(*) c FROM edges GROUP BY kind ORDER BY c DESC LIMIT 30"
            ).fetchall()
        ]
        return {
            "entities": self.entity_count(),
            "edges": self.edge_count(),
            "episodes": int(
                self.conn.execute("SELECT COUNT(*) c FROM episodes").fetchone()["c"]
            ),
            "entity_types": types,
            "edge_kinds": kinds,
        }

    def iter_entities(self) -> Iterator[Entity]:
        for row in self.conn.execute("SELECT * FROM entities").fetchall():
            yield self._row_to_entity(row)


def chunk_text(text: str, size: int = 4000, overlap: int = 300) -> list[str]:
    """Режет текст на перекрывающиеся фрагменты по границам абзацев."""
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]

    paragraphs = text.split("\n\n")
    chunks: list[str] = []
    buf: list[str] = []
    length = 0
    for para in paragraphs:
        if length and length + len(para) > size:
            chunks.append("\n\n".join(buf))
            # перекрытие: удерживаем хвост
            tail: list[str] = []
            tail_len = 0
            for prev in reversed(buf):
                if tail_len + len(prev) > overlap:
                    break
                tail.insert(0, prev)
                tail_len += len(prev)
            buf = tail
            length = tail_len
        buf.append(para)
        length += len(para) + 2
    if buf:
        chunks.append("\n\n".join(buf))
    return chunks
