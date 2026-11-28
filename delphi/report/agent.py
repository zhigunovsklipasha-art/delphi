"""Отчёт-агент (ReACT).

Агент планирует структуру отчёта, затем пишет секции, попутно вызывая
инструменты над реальными артефактами симуляции: граф знаний, результаты
опроса, ленту, состояние рынка, траектории позиций, интервью с агентами.

Никаких «цифр из воздуха»: числа в отчёте берутся из инструментов.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from ..graph.search import SearchIndex
from ..graph.store import GraphStore
from ..llm.base import LLMClient, extract_json, truncate
from ..sim.social import SocialSim
from ..prompts import fill

REPORT_SYSTEM = (
    "Ты — аналитик-исследователь. Пишешь отчёты на основе только тех данных, "
    "которые получил из инструментов. Отвечай ТОЛЬКО валидным JSON."
)

PLAN_PROMPT = """Материалы исследования:
{context}

Задача: {goal}

Составь план отчёта: 3-6 секций. Для каждой — заголовок и одна строка о том, что в ней будет (со ссылкой на данные, которые нужно получить).

Верни JSON: {"sections": [{"title": "...", "plan": "...", "tools": ["graph_search|survey_result|feed|market_state|belief_trajectory|interview_agent"]}]}"""

SECTION_PROMPT = """Ты пишешь секцию отчёта: «{title}».
План секции: {plan}

История рассуждений и результаты инструментов:
{trace}

Требования:
- Опирайся ТОЛЬКО на полученные данные. Нет данных — напиши «данных нет».
- Указывай конкретные числа и формулировки из инструментов.
- Не выдумывай методологию и не делай выводов о причинности без данных.
- Язык — русский, тон деловой. 2-5 абзацев или маркированный список.

Верни JSON: {"content": "<текст секции в markdown>"}"""

REACT_SYSTEM = (
    "Ты — агент с инструментами. Думай шаг за шагом и вызывай инструменты, "
    "чтобы собрать факты. Отвечай ТОЛЬКО валидным JSON."
)

REACT_PROMPT = """Секция отчёта: {title}
План: {plan}

Доступные инструменты:
{tools}

История:
{history}

Что делать дальше? Варианты ответа:
1) {"thought": "<рассуждение>", "tool": "<имя инструмента>", "args": {...}}
2) {"thought": "<рассуждение>", "final": "<черновик секции в markdown>"}

Если данных достаточно — верни final. Иначе вызови инструмент."""


@dataclass
class Tool:
    """Инструмент отчёт-агента."""

    name: str
    description: str
    schema: dict[str, Any]
    fn: Callable[..., Any]

    def spec(self) -> str:
        return f"- {self.name}: {self.description} (аргументы: {json.dumps(self.schema, ensure_ascii=False)})"


@dataclass
class ReportResult:
    title: str
    goal: str
    sections: list[dict[str, Any]] = field(default_factory=list)
    text: str = ""
    elapsed_s: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "goal": self.goal,
            "sections": self.sections,
            "text": self.text,
            "elapsed_s": round(self.elapsed_s, 2),
        }


class ReportAgent:
    """ReACT-агент над артефактами симуляции."""

    def __init__(
        self,
        llm: LLMClient,
        *,
        store: GraphStore | None = None,
        sim: SocialSim | None = None,
        survey_results: Sequence[dict[str, Any]] = (),
        max_tool_calls: int = 6,
    ) -> None:
        self.llm = llm
        self.store = store
        self.sim = sim
        self.survey_results = list(survey_results)
        self.max_tool_calls = max_tool_calls
        self.index = SearchIndex(store) if store else None
        self.tools = self._build_tools()

    # ── инструменты ──────────────────────────────────────────────────────
    def _build_tools(self) -> dict[str, Tool]:
        tools: list[Tool] = []

        def add(name: str, desc: str, schema: dict[str, Any], fn: Callable[..., Any]) -> None:
            tools.append(Tool(name, desc, schema, fn))

        if self.store:
            add(
                "graph_search",
                "Ищет сущности и их связи в графе знаний.",
                {"query": "string", "limit": "int"},
                self._tool_graph_search,
            )
        if self.survey_results:
            add(
                "survey_result",
                "Возвращает распределение ответов синтетической панели по вопросу.",
                {"question_id": "string"},
                self._tool_survey_result,
            )
        if self.sim:
            add(
                "feed",
                "Возвращает последние посты из ленты симуляции.",
                {"limit": "int"},
                self._tool_feed,
            )
            add(
                "market_state",
                "Возвращает состояние рынка предсказаний: цена, дрейф, сделки.",
                {},
                self._tool_market,
            )
            add(
                "belief_trajectory",
                "Возвращает сводку позиций агентов и динамику belief-state.",
                {},
                self._tool_beliefs,
            )
            add(
                "interview_agent",
                "Задаёт вопрос конкретному агенту и получает ответ от первого лица.",
                {"agent_id": "string", "question": "string"},
                self._tool_interview,
            )
        return {t.name: t for t in tools}

    def _tool_graph_search(self, query: str = "", limit: int = 6) -> Any:
        if not self.store or not self.index:
            return {"error": "граф недоступен"}
        hits = self.index.search(query or "тема", limit=limit)
        return {"hits": [h.to_dict() for h in hits], "stats": self.store.stats()}

    def _tool_survey_result(self, question_id: str = "") -> Any:
        for r in self.survey_results:
            if not question_id or r.get("question", {}).get("id") == question_id:
                return r
        return {"error": "вопрос не найден", "available": [r.get("question", {}).get("id") for r in self.survey_results]}

    def _tool_feed(self, limit: int = 8) -> Any:
        if not self.sim:
            return {"error": "симуляция недоступна"}
        return {"items": [i.to_dict() for i in self.sim.feed[-int(limit) :]]}

    def _tool_market(self) -> Any:
        if not self.sim:
            return {"error": "симуляция недоступна"}
        return self.sim.market.state()

    def _tool_beliefs(self) -> Any:
        if not self.sim:
            return {"error": "симуляция недоступна"}
        return {"summary": self.sim.belief_summary(), "agents": [a.state() for a in self.sim.agents]}

    def _tool_interview(self, agent_id: str = "", question: str = "") -> Any:
        if not self.sim:
            return {"error": "симуляция недоступна"}
        return self.sim.interview(agent_id, question or "Что ты думаешь по основной теме?")

    # ── планирование ─────────────────────────────────────────────────────
    def plan(self, goal: str, context: str) -> list[dict[str, Any]]:
        prompt = fill(PLAN_PROMPT, context=truncate(context, 4000), goal=goal)
        resp = self.llm.complete(prompt, system=REPORT_SYSTEM, json_mode=True)
        data = extract_json(resp.text, default={}) or {}
        raw = data.get("sections") if isinstance(data, dict) else None
        sections: list[dict[str, Any]] = []
        for item in raw or []:
            if isinstance(item, dict) and item.get("title"):
                sections.append(
                    {
                        "title": str(item["title"]),
                        "plan": str(item.get("plan", "")),
                        "tools": [str(t) for t in (item.get("tools") or [])],
                    }
                )
        if not sections:
            sections = [
                {"title": "Что произошло", "plan": "Описание результатов симуляции", "tools": []},
                {"title": "Как двигались позиции", "plan": "Динамика мнений", "tools": ["belief_trajectory"]},
                {"title": "Ограничения вывода", "plan": "Что данные позволяют и не позволяют", "tools": []},
            ]
        return sections

    # ── генерация ────────────────────────────────────────────────────────
    def write_section(self, section: dict[str, Any]) -> dict[str, Any]:
        """Пишет одну секцию через ReACT-цикл."""
        title = section.get("title", "Секция")
        plan = section.get("plan", "")
        history: list[str] = []
        tools_spec = "\n".join(t.spec() for t in self.tools.values()) or "- (нет инструментов)"

        for _ in range(self.max_tool_calls):
            prompt = fill(REACT_PROMPT,
                title=title,
                plan=plan,
                tools=tools_spec,
                history="\n".join(history) or "(пока ничего нет)",
            )
            resp = self.llm.complete(prompt, system=REACT_SYSTEM, json_mode=True)
            data = extract_json(resp.text, default={}) or {}
            if not isinstance(data, dict):
                break
            thought = str(data.get("thought", "")).strip()
            if "final" in data and data.get("final"):
                content = str(data["final"]).strip()
                return {"title": title, "plan": plan, "content": content, "trace": history}
            tool_name = str(data.get("tool", "")).strip()
            if tool_name not in self.tools:
                history.append(f"[thought] {thought}\n[error] неизвестный инструмент {tool_name!r}")
                continue
            args = data.get("args") if isinstance(data.get("args"), dict) else {}
            try:
                observation = self.tools[tool_name].fn(**args)
            except TypeError as exc:
                observation = {"error": f"неверные аргументы: {exc}"}
            except Exception as exc:  # pragma: no cover — защитный контур
                observation = {"error": str(exc)}
            history.append(
                f"[thought] {thought}\n[tool] {tool_name}({json.dumps(args, ensure_ascii=False)})\n"
                f"[observation] {json.dumps(observation, ensure_ascii=False)[:3000]}"
            )

        prompt = fill(SECTION_PROMPT,
            title=title,
            plan=plan,
            trace="\n".join(history) or "(инструменты недоступны)",
        )
        resp = self.llm.complete(prompt, system=REPORT_SYSTEM, json_mode=True)
        data = extract_json(resp.text, default={}) or {}
        content = str(data.get("content", "")) if isinstance(data, dict) else ""
        if not content:
            content = resp.text.strip()
        return {"title": title, "plan": plan, "content": content, "trace": history}

    def run(self, *, goal: str, title: str = "Отчёт", context: str = "") -> ReportResult:
        started = time.time()
        if not context:
            context = self._default_context()
        sections = self.plan(goal, context)
        written: list[dict[str, Any]] = []
        for section in sections:
            written.append(self.write_section(section))
        text_parts = [f"# {title}", f"\n*Задача: {goal}*\n"]
        for s in written:
            text_parts.append(f"## {s['title']}\n\n{s['content']}\n")
        return ReportResult(
            title=title,
            goal=goal,
            sections=written,
            text="\n".join(text_parts),
            elapsed_s=time.time() - started,
        )

    def _default_context(self) -> str:
        parts: list[str] = []
        if self.store:
            stats = self.store.stats()
            parts.append(f"Граф знаний: сущностей {stats['entities']}, связей {stats['edges']}.")
            parts.append("Типы сущностей: " + ", ".join(t["type"] for t in stats["entity_types"][:8]))
        for r in self.survey_results:
            q = r.get("question", {})
            shares = ", ".join(f"{k}={v:.2f}" for k, v in (r.get("shares") or {}).items())
            parts.append(f"Опрос «{q.get('text', '')[:120]}»: {shares}")
        if self.sim:
            parts.append(f"Симуляция: раундов {self.sim.actions_count} действий, постов {len(self.sim.feed)}.")
            parts.append("Позиции: " + json.dumps(self.sim.belief_summary(), ensure_ascii=False)[:800])
        return "\n".join(parts)
