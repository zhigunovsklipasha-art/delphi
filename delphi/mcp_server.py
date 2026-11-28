"""MCP-сервер Delphi (stdio, JSON-RPC 2.0).

Даёт Claude/Codex/другим агентам доступ к движку: поиск по графу,
опрос синтетической панели, прогон симуляции, интервью с агентом,
состояние рынка.

Запуск: ``python -m delphi mcp --workspace ./ws``
"""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any, Callable

from .config import Config
from .graph.search import SearchIndex
from .graph.store import GraphStore
from .llm.factory import build_llm
from .personas.generator import PersonaGenerator
from .sim.social import SocialSim
from .survey.engine import Question, SurveyEngine

PROTOCOL_VERSION = "2024-11-05"


class MCPServer:
    """Минимальный MCP-сервер поверх движка."""

    def __init__(self, cfg: Config, paths: dict[str, Path]) -> None:
        self.cfg = cfg
        self.paths = paths
        self.llm = build_llm(cfg, workspace=paths["workspace"])
        self.store = GraphStore(paths["graph"])
        self.index = SearchIndex(self.store)
        self._personas: list = []
        self._sim: SocialSim | None = None
        self._survey_results: list[dict[str, Any]] = []
        self._load_state()

    # ── состояние ────────────────────────────────────────────────────────
    def _load_state(self) -> None:
        p = self.paths["personas"]
        if p.exists():
            try:
                self._personas = PersonaGenerator.load(p)
            except Exception:
                self._personas = []
        sim_path = self.paths["sim"]
        if sim_path.exists():
            try:
                state = json.loads(sim_path.read_text(encoding="utf-8"))
                self._sim = SocialSim.from_state(self.llm, self._personas, state, store=self.store)
            except Exception:
                self._sim = None
        s = self.paths["survey"]
        if s.exists():
            try:
                self._survey_results = json.loads(s.read_text(encoding="utf-8")).get("results", [])
            except Exception:
                self._survey_results = []

    @property
    def personas(self) -> list:
        return self._personas

    # ── инструменты ──────────────────────────────────────────────────────
    def tool_defs(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "delphi_graph_search",
                "description": (
                    "Поиск сущностей и связей в графе знаний по документу. "
                    "Возвращает профили сущностей, связи и статистику графа."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "поисковый запрос"},
                        "limit": {"type": "integer", "description": "сколько результатов (по умолчанию 6)"},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "delphi_survey_ask",
                "description": (
                    "Опросить синтетическую панель: вернуть распределение ответов "
                    "по заданному вопросу с вариантами."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "question": {"type": "string"},
                        "options": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "варианты ответа (2-7 шт.)",
                        },
                        "n": {"type": "integer", "description": "сколько респондентов опрашивать"},
                        "mode": {"type": "string", "enum": ["individual", "population"]},
                    },
                    "required": ["question", "options"],
                },
            },
            {
                "name": "delphi_simulate",
                "description": (
                    "Прогнать соцсимуляцию: агенты с персоной публикуют, "
                    "спорят и меняют позиции; вернуть ленту, позиции и рынок."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "topic": {"type": "string"},
                        "rounds": {"type": "integer"},
                        "market_question": {"type": "string"},
                    },
                    "required": ["topic"],
                },
            },
            {
                "name": "delphi_interview",
                "description": "Задать вопрос конкретному агенту и получить ответ от первого лица.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "agent_id": {"type": "string"},
                        "question": {"type": "string"},
                    },
                    "required": ["question"],
                },
            },
            {
                "name": "delphi_market_state",
                "description": "Текущее состояние рынка предсказаний: цена, дрейф, сделки.",
                "inputSchema": {"type": "object", "properties": {}},
            },
        ]

    def call_tool(self, name: str, args: dict[str, Any]) -> Any:
        if name == "delphi_graph_search":
            hits = self.index.search(str(args.get("query", "")), limit=int(args.get("limit", 6)))
            return {
                "stats": self.store.stats(),
                "hits": [h.to_dict() for h in hits],
            }

        if name == "delphi_survey_ask":
            options = [str(o) for o in (args.get("options") or [])]
            if len(options) < 2:
                return {"error": "нужно минимум 2 варианта ответа"}
            if not self.personas:
                return {"error": "персоны не сгенерированы: сначала выполните `personas`"}
            q = Question(id="q", text=str(args.get("question", "")), options=options)
            engine = SurveyEngine(self.llm, self.personas)
            res = engine.ask(
                q,
                n=int(args["n"]) if args.get("n") else None,
                mode=str(args.get("mode", "individual")),
            )
            self._survey_results.append(res.to_dict())
            return res.to_dict()

        if name == "delphi_simulate":
            if not self.personas:
                return {"error": "персоны не сгенерированы"}
            sim = SocialSim(
                self.llm,
                self.personas,
                store=self.store,
                topic=str(args.get("topic", "Обсуждение")),
                market_question=str(args.get("market_question", "")),
            )
            result = sim.run(rounds=int(args.get("rounds", 3)))
            self._sim = sim
            return result.to_dict()

        if name == "delphi_interview":
            if self._sim is None:
                return {"error": "сначала выполните delphi_simulate"}
            agent_id = str(args.get("agent_id") or (self.personas[0].id if self.personas else ""))
            return self._sim.interview(agent_id, str(args.get("question", "Что ты думаешь?")))

        if name == "delphi_market_state":
            if self._sim is None:
                return {"error": "симуляция не выполнялась"}
            return self._sim.market.state()

        return {"error": f"неизвестный инструмент {name}"}

    # ── протокол ─────────────────────────────────────────────────────────
    def handle(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        method = msg.get("method")
        mid = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            result: Any = {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "delphi", "version": "0.1.0"},
            }
        elif method in {"notifications/initialized", "initialized"}:
            return None
        elif method == "tools/list":
            result = {"tools": self.tool_defs()}
        elif method == "tools/call":
            name = str(params.get("name", ""))
            args = params.get("arguments") or {}
            try:
                payload = self.call_tool(name, args)
                is_error = isinstance(payload, dict) and "error" in payload
            except Exception as exc:  # pragma: no cover
                payload = {"error": str(exc), "traceback": traceback.format_exc()}
                is_error = True
            result = {
                "content": [
                    {"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}
                ],
                "isError": bool(is_error),
            }
        elif method == "ping":
            result = {}
        else:
            if mid is None:
                return None
            return {
                "jsonrpc": "2.0",
                "id": mid,
                "error": {"code": -32601, "message": f"method not found: {method}"},
            }

        if mid is None:
            return None
        return {"jsonrpc": "2.0", "id": mid, "result": result}


def serve(cfg: Config, paths: dict[str, Path]) -> None:
    """Читает JSON-RPC из stdin, пишет ответы в stdout."""
    server = MCPServer(cfg, paths)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        response = server.handle(msg)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":  # pragma: no cover
    from .cli import _paths, load_config

    _cfg = load_config()
    serve(_cfg, _paths(_cfg))
