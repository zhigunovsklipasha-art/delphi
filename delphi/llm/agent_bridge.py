"""Файловый мост к живому LLM-агенту.

Схема работы:

1. Движок записывает в ``<dir>/requests/<id>.json`` файл с одним или
   несколькими промптами.
2. Оператор (например, Mavis) читает запрос, выполняет его своей моделью и
   записывает в ``<dir>/responses/<id>.json`` файл с ответами.
3. Движок забирает ответ и продолжает пайплайн.

Это позволяет прогонять движок без API-ключей и без внешних денег — LLM
выступает «через оператора».
"""

from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from .base import LLMClient, LLMError, LLMResponse, LLMTimeout, Usage


@dataclass
class BridgeRequest:
    """Файл запроса."""

    id: str
    created_at: float
    model_hint: str
    items: list[dict[str, Any]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "model_hint": self.model_hint,
            "items": self.items,
            "meta": self.meta,
        }

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "BridgeRequest":
        return BridgeRequest(
            id=data["id"],
            created_at=float(data.get("created_at", 0.0)),
            model_hint=data.get("model_hint", ""),
            items=list(data.get("items", [])),
            meta=dict(data.get("meta", {})),
        )


@dataclass
class BridgeResponse:
    """Файл ответа: список строк, по одной на запрос."""

    id: str
    texts: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "texts": self.texts, "meta": self.meta}


class AgentBridgeClient(LLMClient):
    """LLM-бэкенд, обслуживаемый внешним оператором."""

    name = "bridge"

    def __init__(
        self,
        bridge_dir: str | Path,
        *,
        timeout: float = 900.0,
        poll_interval: float = 1.0,
        model: str = "operator",
        **_: Any,
    ) -> None:
        super().__init__(model=model)
        self.dir = Path(bridge_dir).expanduser().resolve()
        self.requests_dir = self.dir / "requests"
        self.responses_dir = self.dir / "responses"
        self.requests_dir.mkdir(parents=True, exist_ok=True)
        self.responses_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self.poll_interval = poll_interval

    # ── служебное ────────────────────────────────────────────────────────
    def _write_request(self, req: BridgeRequest) -> Path:
        path = self.requests_dir / f"{req.id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(req.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return path

    def _wait_response(self, req_id: str) -> BridgeResponse:
        path = self.responses_dir / f"{req_id}.json"
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            if path.exists():
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    time.sleep(self.poll_interval)
                    continue
                resp = BridgeResponse(
                    id=data.get("id", req_id),
                    texts=list(data.get("texts", [])),
                    meta=dict(data.get("meta", {})),
                )
                # ответ прочитан — убираем и запрос, и ответ, чтобы не копить мусор
                for stale in (path, self.requests_dir / f"{req_id}.json"):
                    try:
                        stale.unlink()
                    except OSError:
                        pass
                return resp
            time.sleep(self.poll_interval)
        raise LLMTimeout(
            f"Оператор не ответил на запрос {req_id} за {self.timeout:.0f}с. "
            f"Очередь: {self.requests_dir}"
        )

    def pending_requests(self) -> list[Path]:
        return sorted(self.requests_dir.glob("*.json"))

    # ── публичный контракт ───────────────────────────────────────────────
    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        return self.complete_many(
            [
                {
                    "prompt": prompt,
                    "system": system,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "json_mode": json_mode,
                }
            ]
        )[0]

    def complete_many(
        self,
        items: Sequence[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> list[LLMResponse]:
        req = BridgeRequest(
            id=uuid.uuid4().hex[:16],
            created_at=time.time(),
            model_hint=self.model,
            items=[
                {
                    "prompt": item["prompt"],
                    "system": item.get("system"),
                    "temperature": item.get("temperature", temperature),
                    "max_tokens": item.get("max_tokens", max_tokens),
                    "json_mode": item.get("json_mode", json_mode),
                }
                for item in items
            ],
        )
        self._write_request(req)
        resp = self._wait_response(req.id)
        if len(resp.texts) < len(req.items):
            raise LLMError(
                f"Оператор вернул {len(resp.texts)} ответов на {len(req.items)} запросов"
            )
        out: list[LLMResponse] = []
        for text in resp.texts[: len(req.items)]:
            usage = Usage()
            out.append(LLMResponse(text=text, usage=usage, model=self.model))
            self.total_usage.add(usage)
        return out


def watch(bridge_dir: str | Path, *, once: bool = False, timeout: float | None = None) -> None:
    """CLI-помощник: показывает ожидающие запросы моста."""
    client = AgentBridgeClient(bridge_dir)
    deadline = None if timeout is None else time.time() + timeout
    while True:
        pending = client.pending_requests()
        if pending:
            for path in pending:
                req = BridgeRequest.from_dict(json.loads(path.read_text(encoding="utf-8")))
                print(f"=== запрос {req.id} ({len(req.items)} шт) ===")
                for i, item in enumerate(req.items, 1):
                    print(f"--- [{i}] system: {item.get('system') or ''}")
                    print(item.get("prompt", ""))
            if once:
                return
        if deadline is not None and time.time() > deadline:
            return
        time.sleep(1.5)


if __name__ == "__main__":  # pragma: no cover
    import argparse

    ap = argparse.ArgumentParser(description="Просмотр очереди LLM-моста")
    ap.add_argument("--dir", default=os.environ.get("DELPHI_BRIDGE_DIR", "./llm-bridge"))
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()
    watch(args.dir, once=args.once)
