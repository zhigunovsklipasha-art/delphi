"""Тесты: подстановка в шаблоны промптов и локальная панель приложения."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from delphi.app import App
from delphi.graph.ontology import EXTRACTION_PROMPT, ONTOLOGY_PROMPT
from delphi.graph.resolver import BATCH_RESOLVE_PROMPT, RESOLVE_PROMPT
from delphi.graph.search import SEMANTIC_PROMPT
from delphi.personas.generator import PERSONA_PROMPT
from delphi.prompts import fill
from delphi.report.agent import PLAN_PROMPT, REACT_PROMPT, SECTION_PROMPT
from delphi.sim.social import SIM_PROMPT
from delphi.survey.engine import POPULATION_PROMPT, SURVEY_PROMPT

# Шаблон промпта → ключи, которые в него подставляются
TEMPLATES = {
    "ONTOLOGY_PROMPT": (ONTOLOGY_PROMPT, ["text"]),
    "EXTRACTION_PROMPT": (EXTRACTION_PROMPT, ["ontology", "text"]),
    "RESOLVE_PROMPT": (RESOLVE_PROMPT, ["a", "b"]),
    "BATCH_RESOLVE_PROMPT": (BATCH_RESOLVE_PROMPT, ["pairs"]),
    "SEMANTIC_PROMPT": (SEMANTIC_PROMPT, ["query"]),
    "PERSONA_PROMPT": (PERSONA_PROMPT, ["audience", "contexts"]),
    "PLAN_PROMPT": (PLAN_PROMPT, ["context", "goal"]),
    "SECTION_PROMPT": (SECTION_PROMPT, ["title", "plan", "trace"]),
    "REACT_PROMPT": (REACT_PROMPT, ["title", "plan", "tools", "history"]),
    "SIM_PROMPT": (SIM_PROMPT, ["round_no", "topic", "market_line", "agents"]),
    "SURVEY_PROMPT": (SURVEY_PROMPT, ["question", "options", "extra", "personas"]),
    "POPULATION_PROMPT": (POPULATION_PROMPT, ["question", "options", "extra", "population"]),
}


class TestFill(unittest.TestCase):
    def test_replaces_placeholder(self) -> None:
        self.assertEqual(fill("Привет, {name}!", name="Паша"), "Привет, Паша!")

    def test_json_braces_survive(self) -> None:
        out = fill('Верни JSON: {"a": "{value}"}', value=1)
        self.assertIn('{"a": "1"}', out)

    def test_unknown_key_is_kept(self) -> None:
        self.assertEqual(fill("{a} и {b}", a="1"), "1 и {b}")

    def test_replaces_every_occurrence(self) -> None:
        self.assertEqual(fill("{x} и {x}", x="0"), "0 и 0")


class TestPromptTemplates(unittest.TestCase):
    def test_no_escaped_braces_left(self) -> None:
        # «{{» — остатки экранирования под format(); «}}» в nested JSON законен,
        # поэтому проверяем ещё и баланс скобок.
        for name, (template, _keys) in TEMPLATES.items():
            self.assertNotIn("{{", template, name)
            self.assertEqual(template.count("{"), template.count("}"), name)

    def test_every_placeholder_is_filled(self) -> None:
        for name, (template, keys) in TEMPLATES.items():
            out = fill(template, **{k: "ЗНАЧЕНИЕ" for k in keys})
            for key in keys:
                self.assertNotIn("{" + key + "}", out, f"{name}: не подставлен {key}")

    def test_batch_resolve_pairs(self) -> None:
        out = fill(BATCH_RESOLVE_PROMPT, pairs="Пара 1: A = «X», B = «Y»")
        self.assertIn("Пара 1", out)
        self.assertNotIn("{pairs}", out)

    def test_json_example_stays_readable(self) -> None:
        out = fill(RESOLVE_PROMPT, a="X", b="Y")
        self.assertIn('{"same": true|false', out)


class TestApp(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        self.app = App(self.ws)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_build_cmd_covers_all_steps(self) -> None:
        cases = {
            "build": "build",
            "personas": "personas",
            "survey": "survey",
            "simulate": "simulate",
            "forecast": "forecast",
            "report": "report",
            "interview": "interview",
            "init": "init",
        }
        for step, expected in cases.items():
            cmd = self.app.build_cmd(step, {})
            self.assertIn(expected, cmd, step)
            self.assertIn("--workspace", cmd, step)

    def test_build_cmd_uses_workspace_file(self) -> None:
        cmd = self.app.build_cmd("build", {"file": "document.txt"})
        self.assertIn(str(self.ws / "document.txt"), cmd)

    def test_build_cmd_offline_flag(self) -> None:
        self.assertIn("--offline", self.app.build_cmd("build", {"offline": True}))
        self.assertNotIn("--offline", self.app.build_cmd("build", {}))

    def test_unknown_step_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.app.build_cmd("нет-такого-шага", {})

    def test_save_document(self) -> None:
        res = self.app.save_text("document", "текст решения")
        self.assertTrue(res["ok"])
        self.assertEqual(
            (self.ws / "document.txt").read_text(encoding="utf-8"), "текст решения"
        )

    def test_save_questions_rejects_bad_json(self) -> None:
        res = self.app.save_text("questions", "{это не json}")
        self.assertFalse(res["ok"])
        self.assertFalse((self.ws / "questions.json").exists())

    def test_save_questions_ok(self) -> None:
        res = self.app.save_text("questions", '[{"id": "q1"}]')
        self.assertTrue(res["ok"])

    def test_result_missing_files(self) -> None:
        for kind in ("graph", "personas", "survey", "sim", "forecast", "report"):
            res = self.app.result(kind)
            self.assertFalse(res["ok"], kind)
            self.assertIn("error", res)

    def test_state_reports_readiness(self) -> None:
        state = self.app.state()
        self.assertFalse(any(state["ready"].values()))
        self.assertIn("workspace", state)
        self.assertIn("backend", state)

    def test_bridge_answer_writes_file(self) -> None:
        res = self.app.bridge_answer("abc123", ["ответ оператора"])
        self.assertTrue(res["ok"])
        path = self.app.bridge_dir() / "responses" / "abc123.json"
        self.assertTrue(path.exists())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["texts"], ["ответ оператора"])

    def test_bridge_answer_requires_id(self) -> None:
        self.assertFalse(self.app.bridge_answer("", ["текст"])["ok"])

    def test_bridge_requests_empty_at_start(self) -> None:
        self.assertEqual(self.app.bridge_requests(), [])
