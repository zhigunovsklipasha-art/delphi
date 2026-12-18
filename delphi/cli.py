"""CLI движка Delphi.

Примеры::

    python -m delphi init --workspace ./ws
    python -m delphi build ./ws/document.txt --workspace ./ws
    python -m delphi personas --audience "жители крупного города 25-45" --workspace ./ws
    python -m delphi survey --questions ./ws/questions.json --workspace ./ws
    python -m delphi simulate --topic "новый закон" --rounds 3 --workspace ./ws
    python -m delphi forecast --topic "новый закон" --question "Закон примут?"
    python -m delphi report --goal "Как изменится доверие?" --workspace ./ws
    python -m delphi mcp --workspace ./ws
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import Config, load_config
from .graph.builder import GraphBuilder, export_graph
from .graph.store import GraphStore
from .llm.factory import build_llm
from .personas.generator import PersonaGenerator, calibrate_population
from .report.agent import ReportAgent
from .sim.social import SocialSim
from .survey.engine import Question, SurveyEngine, load_questions


# ── утилиты ──────────────────────────────────────────────────────────────

def _paths(cfg: Config) -> dict[str, Path]:
    ws = cfg.ensure_workspace()
    return {
        "workspace": ws,
        "graph": ws / "graph" / "graph.db",
        "personas": ws / "personas" / "personas.json",
        "ontology": ws / "graph" / "ontology.json",
        "survey": ws / "runs" / "survey.json",
        "sim": ws / "runs" / "simulation.json",
        "forecast": ws / "runs" / "forecast.json",
        "report": ws / "runs" / "report.md",
    }


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_personas(path: Path):
    if not path.exists():
        raise SystemExit(f"Персоны не найдены: {path}. Сначала выполните `personas`.")
    return PersonaGenerator.load(path)


def _echo(msg: str) -> None:
    print(msg, flush=True)


# ── команды ─────────────────────────────────────────────────────────────

def cmd_init(args: argparse.Namespace) -> int:
    cfg = load_config(args.workspace)
    ws = cfg.ensure_workspace()
    env = ws / ".env.example"
    env.write_text(
        "# LLM-бэкенд: bridge | openai | mock\n"
        "DELPHI_LLM_BACKEND=bridge\n"
        "\n# MiniMax (M Plan API key), OpenAI-совместимый формат\n"
        "DELPHI_BASE_URL=https://api.minimax.io/v1\n"
        "DELPHI_MODEL=MiniMax-M3.1-Flash\n"
        "DELPHI_API_KEY=\n"
        "\n# Мост к живому оператору (папка очереди запросов)\n"
        "DELPHI_BRIDGE_DIR=./llm-bridge\n",
        encoding="utf-8",
    )
    _echo(f"Рабочая директория: {ws}")
    _echo(f"Пример конфигурации: {env}")
    _echo("Дальше: build → personas → survey/simulate → forecast → report")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    cfg = load_config(args.workspace)
    paths = _paths(cfg)
    llm = build_llm(cfg, workspace=paths["workspace"])
    text = Path(args.file).read_text(encoding="utf-8", errors="replace")
    store = GraphStore(paths["graph"])
    try:
        builder = GraphBuilder(
            llm,
            store,
            chunk_chars=cfg.chunk_chars,
            chunk_overlap=cfg.chunk_overlap,
            resolve_threshold=cfg.entity_resolve_threshold,
            use_llm=not args.offline,
        )
        result = builder.build(text, name=Path(args.file).stem)
        _write_json(paths["ontology"], result.ontology)
        export_graph(store, paths["workspace"] / "graph" / "graph.json")
        _echo(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    finally:
        store.close()
    return 0


def cmd_personas(args: argparse.Namespace) -> int:
    cfg = load_config(args.workspace)
    paths = _paths(cfg)
    llm = build_llm(cfg, workspace=paths["workspace"])
    store = GraphStore(paths["graph"])
    try:
        gen = PersonaGenerator(llm, store)
        personas = gen.generate(
            audience=args.audience,
            limit=args.limit,
        )
        if not personas:
            _echo("Сущностей в графе нет — сначала выполните `build`.")
            return 1
        gen.save(personas, paths["personas"])
        spec: dict[str, Any] = {}
        if args.age_range:
            lo, hi = args.age_range.split("-")
            spec["age_range"] = [int(lo), int(hi)]
        report = calibrate_population(personas, spec) if spec else {}
        _echo(f"Персон: {len(personas)} → {paths['personas']}")
        if report:
            _echo(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        store.close()
    return 0


def cmd_survey(args: argparse.Namespace) -> int:
    cfg = load_config(args.workspace)
    paths = _paths(cfg)
    llm = build_llm(cfg, workspace=paths["workspace"])
    personas = _load_personas(paths["personas"])
    questions = (
        load_questions(args.questions)
        if args.questions
        else [Question(id="q1", text="Что вы думаете о главной теме?", options=["да", "нет", "не знаю"])]
    )
    engine = SurveyEngine(llm, personas, batch_size=args.batch_size)
    results = []
    for q in questions:
        res = engine.ask(q, n=args.n, mode=args.mode)
        results.append(res.to_dict())
        shares = ", ".join(f"{k}={v:.3f}" for k, v in res.shares.items())
        _echo(f"[{q.id}] {shares}  (n={res.n_respondents}, {res.mode})")
        if res.metrics:
            _echo("  метрики: " + json.dumps(res.metrics, ensure_ascii=False))
    _write_json(paths["survey"], {"results": results})
    _echo(f"Результаты: {paths['survey']}")
    return 0


def cmd_simulate(args: argparse.Namespace) -> int:
    cfg = load_config(args.workspace)
    paths = _paths(cfg)
    llm = build_llm(cfg, workspace=paths["workspace"])
    personas = _load_personas(paths["personas"])
    store = GraphStore(paths["graph"])
    try:
        sim = SocialSim(
            llm,
            personas,
            store=store,
            topic=args.topic,
            market_question=args.market_question or args.topic,
        )
        result = sim.run(rounds=args.rounds)
        _write_json(paths["sim"], result.to_dict())
        _echo(
            f"Раундов {result.rounds}, агентов {result.agents}, постов {result.items}, "
            f"действий {result.actions}"
        )
        _echo("Позиции: " + json.dumps(result.belief_summary, ensure_ascii=False)[:400])
        _echo(f"Результат: {paths['sim']}")
    finally:
        store.close()
    return 0


def cmd_forecast(args: argparse.Namespace) -> int:
    """Одна вероятность: рой на правилах, панель и прямой шанс."""
    from .hybrid.blend import agents_from_personas, ask_model, remember, run_forecast

    cfg = load_config(args.workspace)
    paths = _paths(cfg)
    question = args.question or args.topic
    if paths["personas"].exists():
        agents = agents_from_personas(_load_personas(paths["personas"]))
    else:
        from .hybrid.world import demo_population

        agents = demo_population()
        _echo("Персон нет — рой на учебном населении из 12 агентов.")
    survey = None
    if paths["survey"].exists():
        survey = json.loads(paths["survey"].read_text(encoding="utf-8"))
    direct = None
    reason = ""
    source = "prior"
    if args.ask_model:
        llm = build_llm(cfg, workspace=paths["workspace"])
        try:
            direct, reason = ask_model(llm, question, args.topic)
            source = "model" if direct is not None else "prior"
            if direct is None:
                _echo("Модель не вернула probability — беру стартовую позицию персон.")
        except Exception as exc:  # noqa: BLE001 — прогноз должен закончиться
            _echo(f"Вызов модели не удался ({exc}) — беру стартовую позицию персон.")
    forecast = run_forecast(
        topic=args.topic,
        question=question,
        agents=agents,
        rounds=args.rounds,
        seed=args.seed,
        forks=args.forks,
        survey=survey,
        direct=direct,
        direct_reason=reason,
        direct_source=source,
    )
    outcome = None if args.outcome is None else int(args.outcome)
    remember(paths["workspace"] / "runs" / "forecasts.db", forecast, outcome)
    out = paths["workspace"] / "runs" / "forecast.json"
    _write_json(out, forecast)
    parts = forecast["parts"]
    _echo(f"Вероятность: {forecast['probability']}")
    _echo(
        "Части: рынок {market}, панель {panel}, прямой {direct} ({source})".format(
            market=parts["market"],
            panel=parts["panel"],
            direct=parts["direct"],
            source=forecast["direct_source"],
        )
    )
    _echo("Веса: " + json.dumps(forecast["weights"], ensure_ascii=False))
    if forecast.get("brier") is not None:
        _echo(f"Brier по известному исходу: {forecast['brier']}")
    for branch in forecast["swarm"]["branches"]:
        _echo(f"{branch['name']}: {branch['final_price']} — {branch['injection']}")
    _echo(f"Результат: {out}")
    return 0


def cmd_interview(args: argparse.Namespace) -> int:
    cfg = load_config(args.workspace)
    paths = _paths(cfg)
    llm = build_llm(cfg, workspace=paths["workspace"])
    personas = _load_personas(paths["personas"])
    store = GraphStore(paths["graph"])
    try:
        sim = SocialSim(llm, personas, store=store, topic=args.topic)
        sim_path = paths["sim"]
        if sim_path.exists():
            data = json.loads(sim_path.read_text(encoding="utf-8"))
            for item in data.get("feed", []):
                sim.feed.append(_make_item(item))
        agent_id = args.agent or personas[0].id
        out = sim.interview(agent_id, args.question)
        _echo(json.dumps(out, ensure_ascii=False, indent=2))
    finally:
        store.close()
    return 0


def _make_item(item: dict[str, Any]):
    from .sim.social import FeedItem

    return FeedItem(
        id=item["id"],
        round_no=item.get("round", 0),
        author=item.get("author", ""),
        content=item.get("content", ""),
        topic=item.get("topic", ""),
        stance=item.get("stance", 0.0),
        confidence=item.get("confidence", 0.5),
    )


def cmd_report(args: argparse.Namespace) -> int:
    cfg = load_config(args.workspace)
    paths = _paths(cfg)
    llm = build_llm(cfg, workspace=paths["workspace"])
    store = GraphStore(paths["graph"])
    try:
        sim = None
        survey_results = []
        if paths["sim"].exists():
            state = json.loads(paths["sim"].read_text(encoding="utf-8"))
            personas = []
            if paths["personas"].exists():
                personas = PersonaGenerator.load(paths["personas"])
            sim = SocialSim.from_state(llm, personas, state, store=store)
        if paths["survey"].exists():
            survey_results = json.loads(paths["survey"].read_text(encoding="utf-8")).get("results", [])
        agent = ReportAgent(llm, store=store, sim=sim, survey_results=survey_results)
        result = agent.run(goal=args.goal, title=args.title)
        paths["report"].parent.mkdir(parents=True, exist_ok=True)
        paths["report"].write_text(result.text, encoding="utf-8")
        _echo(result.text)
        _echo(f"\nОтчёт сохранён: {paths['report']}")
    finally:
        store.close()
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from .mcp_server import serve

    cfg = load_config(args.workspace)
    paths = _paths(cfg)
    serve(cfg, paths)
    return 0


def cmd_bridge(args: argparse.Namespace) -> int:
    from .llm.agent_bridge import watch

    watch(args.dir, once=args.once)
    return 0


def cmd_app(args: argparse.Namespace) -> int:
    """Локальная панель управления (веб-приложение)."""
    from .app import serve

    serve(
        args.workspace or "./delphi-workspace",
        host=args.host,
        port=args.port,
        open_browser=args.open,
    )
    return 0


# ── точка входа ──────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="delphi", description="Delphi — движок синтетических популяций")
    ap.add_argument("--workspace", default=None, help="рабочая директория движка")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="создать рабочую директорию")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("build", help="построить граф знаний из документа")
    p.add_argument("file")
    p.add_argument("--offline", action="store_true", help="эвристическое извлечение без LLM")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("personas", help="сгенерировать персон по графу")
    p.add_argument("--audience", default="Взрослое население, говорящее по-русски")
    p.add_argument("--limit", type=int, default=40)
    p.add_argument("--age-range", default=None, help="например 25-45")
    p.set_defaults(func=cmd_personas)

    p = sub.add_parser("survey", help="опросить синтетическую панель")
    p.add_argument("--questions", default=None)
    p.add_argument("--n", type=int, default=None, help="сколько респондентов опрашивать")
    p.add_argument("--mode", choices=["individual", "population"], default="individual")
    p.add_argument("--batch-size", type=int, default=8)
    p.set_defaults(func=cmd_survey)

    p = sub.add_parser("simulate", help="прогнать соцсимуляцию")
    p.add_argument("--topic", default="Обсуждаемый вопрос")
    p.add_argument("--market-question", default="")
    p.add_argument("--rounds", type=int, default=3)
    p.set_defaults(func=cmd_simulate)

    p = sub.add_parser("forecast", help="одна вероятность: рой, панель и прямой шанс")
    p.add_argument("--topic", default="Обсуждаемый вопрос")
    p.add_argument("--question", default="", help="вопрос, на который отвечаем да/нет")
    p.add_argument("--rounds", type=int, default=6)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--forks", action="store_true", help="две ветки «что если»")
    p.add_argument("--ask-model", action="store_true", help="один вызов модели за прямой шанс")
    p.add_argument("--outcome", type=int, choices=[0, 1], default=None, help="известный исход для Brier")
    p.set_defaults(func=cmd_forecast)

    p = sub.add_parser("interview", help="опросить конкретного агента")
    p.add_argument("--agent", default=None)
    p.add_argument("--question", default="Что ты думаешь по основной теме?")
    p.add_argument("--topic", default="Обсуждаемый вопрос")
    p.set_defaults(func=cmd_interview)

    p = sub.add_parser("report", help="собрать отчёт")
    p.add_argument("--goal", default="Описать, что произошло")
    p.add_argument("--title", default="Отчёт по симуляции")
    p.add_argument("--topic", default="Обсуждаемый вопрос")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("mcp", help="запустить MCP-сервер (stdio)")
    p.set_defaults(func=cmd_mcp)

    p = sub.add_parser("bridge", help="показать очередь запросов LLM-моста")
    p.add_argument("--dir", default="./llm-bridge")
    p.add_argument("--once", action="store_true")
    p.set_defaults(func=cmd_bridge)

    p = sub.add_parser("app", help="локальная панель управления (веб-приложение)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--open", action="store_true", help="открыть панель в браузере")
    p.set_defaults(func=cmd_app)

    return ap


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        _echo("\nПрервано.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
