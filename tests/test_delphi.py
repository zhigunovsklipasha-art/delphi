"""Тесты: метрики, хранилище, разбор JSON, разрешение дубликатов, скоринг."""

from __future__ import annotations

import unittest

from delphi.graph.resolver import similarity
from delphi.graph.store import GraphStore, chunk_text, normalize_name
from delphi.llm.base import extract_json, repair_truncated_json
from delphi.survey import metrics as M
from delphi.survey.engine import Answer, Question, SurveyResult, SurveyEngine


class TestMetrics(unittest.TestCase):
    def test_tvd_identical_is_zero(self) -> None:
        d = {"a": 0.5, "b": 0.5}
        self.assertAlmostEqual(M.tvd(d, d), 0.0)

    def test_tvd_disjoint_is_one(self) -> None:
        self.assertAlmostEqual(M.tvd({"a": 1.0}, {"b": 1.0}), 1.0)

    def test_tvd_half_shift(self) -> None:
        self.assertAlmostEqual(M.tvd({"a": 1.0, "b": 0.0}, {"a": 0.5, "b": 0.5}), 0.5)

    def test_mae_in_percent_points(self) -> None:
        mae = M.mae({"a": 0.6, "b": 0.4}, {"a": 0.5, "b": 0.5})
        self.assertAlmostEqual(mae, 0.1, places=6)

    def test_pearson_and_spearman(self) -> None:
        a = {"x": 1.0, "y": 2.0, "z": 3.0}
        b = {"x": 2.0, "y": 4.0, "z": 6.0}
        self.assertAlmostEqual(M.pearson(a, b), 1.0, places=6)
        self.assertAlmostEqual(M.spearman(a, b), 1.0, places=6)

    def test_spearman_monotone(self) -> None:
        a = {"x": 1.0, "y": 2.0, "z": 3.0}
        b = {"x": 3.0, "y": 2.0, "z": 1.0}
        self.assertAlmostEqual(M.spearman(a, b), -1.0, places=6)

    def test_sampling_adjust_reduces_error(self) -> None:
        pred = {"a": 0.55, "b": 0.45}
        act = {"a": 0.50, "b": 0.50}
        raw_mae, raw_tvd = M.sampling_adjust(pred, act, None)
        adj_mae, adj_tvd = M.sampling_adjust(pred, act, 1000)
        self.assertLess(adj_mae, raw_mae)
        self.assertLess(adj_tvd, raw_tvd)

    def test_uniform_baseline(self) -> None:
        u = M.uniform_distribution(["a", "b", "c"])
        self.assertAlmostEqual(sum(u.values()), 1.0, places=6)

    def test_agreement(self) -> None:
        self.assertAlmostEqual(M.agreement({"a": 0.6, "b": 0.4}, {"a": 0.5, "b": 0.5}), 0.9, places=6)


class TestJsonRepair(unittest.TestCase):
    def test_plain_json(self) -> None:
        self.assertEqual(extract_json('{"a": 1}'), {"a": 1})

    def test_fenced_json(self) -> None:
        self.assertEqual(extract_json('```json\n{"a": 1}\n```'), {"a": 1})

    def test_text_around_json(self) -> None:
        self.assertEqual(extract_json('Вот ответ: {"a": 1} — готово'), {"a": 1})

    def test_truncated_object(self) -> None:
        raw = '{"a": 1, "b": [2, 3'
        repaired = repair_truncated_json(raw)
        self.assertIsNotNone(repaired)
        self.assertEqual(extract_json(raw), {"a": 1, "b": [2, 3]})

    def test_truncated_in_string(self) -> None:
        raw = '{"a": "текст'
        self.assertEqual(extract_json(raw), {"a": "текст"})

    def test_invalid_returns_default(self) -> None:
        self.assertIsNone(extract_json("совсем не json", default=None))


class TestStore(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        from pathlib import Path

        self.tmp = tempfile.TemporaryDirectory()
        self.store = GraphStore(Path(self.tmp.name) / "g.db")

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def test_upsert_and_count(self) -> None:
        self.store.upsert_entity("Иван Петров", type_="person", summary="тест")
        self.store.upsert_entity("Мария Сидорова", type_="person")
        self.assertEqual(self.store.entity_count(), 2)

    def test_merge_entities(self) -> None:
        a = self.store.upsert_entity("Acme Corp")
        b = self.store.upsert_entity("Acme Corporation")
        self.store.add_edge(b.id, a.id, kind="related_to")
        self.store.merge_entities(a.id, b.id)
        self.assertEqual(self.store.entity_count(), 1)
        self.assertEqual(self.store.edge_count(), 1)

    def test_episodes_filter(self) -> None:
        self.store.add_episode("post", "текст", agent_id="p1", topic="t")
        self.store.add_episode("post", "другой", agent_id="p2", topic="t")
        self.assertEqual(len(self.store.episodes(agent_id="p1")), 1)
        self.assertEqual(len(self.store.episodes(topic="t")), 2)

    def test_stats(self) -> None:
        self.store.upsert_entity("X", type_="person")
        stats = self.store.stats()
        self.assertEqual(stats["entities"], 1)
        self.assertEqual(stats["entity_types"][0]["type"], "person")


class TestChunking(unittest.TestCase):
    def test_short_text_single_chunk(self) -> None:
        self.assertEqual(len(chunk_text("привет", 100, 10)), 1)

    def test_long_text_splits(self) -> None:
        text = "\n\n".join(["абзац " * 40 for _ in range(20)])
        chunks = chunk_text(text, 500, 100)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c) <= 700 for c in chunks))


class TestResolver(unittest.TestCase):
    def test_similarity_exact(self) -> None:
        self.assertAlmostEqual(similarity("Acme Corp", "Acme Corp"), 1.0)

    def test_similarity_legal_forms(self) -> None:
        self.assertGreater(similarity("Acme LLC", "Acme"), 0.8)

    def test_similarity_unrelated(self) -> None:
        self.assertLess(similarity("Мария", "Квантовая физика"), 0.5)

    def test_normalize(self) -> None:
        self.assertEqual(normalize_name("  «Acme, Inc.» "), "acme")


class TestSurveyEngine(unittest.TestCase):
    def _engine(self) -> SurveyEngine:
        from delphi.llm.mock import MockClient
        from delphi.personas.generator import Persona

        personas = [
            Persona(
                id=f"p{i}",
                entity_id=f"e{i}",
                entity_name=f"E{i}",
                entity_type="person",
                name=f"Человек {i}",
            )
            for i in range(4)
        ]
        return SurveyEngine(MockClient(), personas)

    def test_aggregate_shares(self) -> None:
        engine = self._engine()
        q = Question(id="q", text="?", options=["a", "b"])
        answers = [
            Answer("p0", "a"), Answer("p1", "a"), Answer("p2", "b"), Answer("p3", "b")
        ]
        shares = engine._aggregate(answers, q)
        self.assertAlmostEqual(shares["a"], 0.5)
        self.assertAlmostEqual(shares["b"], 0.5)

    def test_evaluate_metrics(self) -> None:
        engine = self._engine()
        q = Question(id="q", text="?", options=["a", "b"])
        res = SurveyResult(
            question=q.to_dict(),
            shares={"a": 0.6, "b": 0.4},
            n_respondents=10,
        )
        metrics = engine.evaluate(res, {"a": 0.5, "b": 0.5}, sample_n=500)
        self.assertIn("tvd", metrics)
        self.assertAlmostEqual(metrics["tvd"], 0.1, places=6)
        self.assertIn("sampling_adjusted_tvd_pp", metrics)

    def test_rake_moves_toward_target(self) -> None:
        engine = self._engine()
        q = Question(id="q", text="?", options=["a", "b"])
        answers = [Answer(f"p{i}", "a") for i in range(8)] + [
            Answer(f"p{8+i}", "b") for i in range(2)
        ]
        res = SurveyResult(question=q.to_dict(), shares=engine._aggregate(answers, q), n_respondents=10, answers=answers)
        calibrated = engine.rake(res, {"a": 0.5, "b": 0.5})
        self.assertLess(abs(calibrated["a"] - 0.5), abs(res.shares["a"] - 0.5))


if __name__ == "__main__":
    unittest.main()
