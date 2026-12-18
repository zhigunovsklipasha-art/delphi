"""Прототип гибрида механик: каждая часть отдельно и один совместный прогон."""

from __future__ import annotations

import json
import unittest

from delphi.hybrid.blend import blend, panel_probability
from delphi.hybrid.feed import Post, top_posts
from delphi.hybrid.lmsr import LMSR
from delphi.hybrid.memory import Memory, retrieve
from delphi.hybrid.population import HybridAgent, step_agent
from delphi.hybrid.signals import brier, stance_entropy
from delphi.hybrid.world import HybridWorld, demo_population


class TestBlend(unittest.TestCase):
    def test_missing_panel_renormalizes_weights(self) -> None:
        probability, weights = blend({"market": 0.8, "panel": None, "direct": 0.4})
        self.assertAlmostEqual(weights["market"], 0.5 / 0.7)
        self.assertAlmostEqual(weights["direct"], 0.2 / 0.7)
        self.assertAlmostEqual(probability, 0.8 * (0.5 / 0.7) + 0.4 * (0.2 / 0.7))

    def test_panel_reads_yes_share(self) -> None:
        survey = {
            "results": [
                {
                    "shares": {"a": 0.25, "b": 0.75},
                    "question": {"option_texts": {"a": "да", "b": "нет"}},
                }
            ]
        }
        self.assertAlmostEqual(panel_probability(survey), 0.25)


class TestMemory(unittest.TestCase):
    def test_retrieve_prefers_relevant_and_recent(self) -> None:
        stream = [
            Memory(1, "тариф на воду вырастет в марте", 0.4, importance=2),
            Memory(1, "расписание автобуса изменили", -0.1, importance=2),
            Memory(5, "слушания по тарифу перенесли", -0.3, importance=3),
        ]
        got = retrieve(stream, "тариф вода", now=6, k=2)
        texts = [item.text for item in got]
        self.assertIn("слушания по тарифу перенесли", texts)
        self.assertNotIn("расписание автобуса изменили", texts)


class TestFeed(unittest.TestCase):
    def test_hot_post_outranks_fresh_quiet_one(self) -> None:
        viral = Post("a", 1, "s1", "тариф", 0.6, likes=12, reposts=4)
        quiet = Post("b", 3, "s2", "тариф", 0.6, likes=0)
        ranked = top_posts([quiet, viral], stance=0.6, now=3, k=2)
        self.assertEqual(ranked[0].id, "a")


class TestLMSR(unittest.TestCase):
    def test_price_starts_even_and_yes_buys_lift_it(self) -> None:
        market = LMSR(b=20)
        self.assertAlmostEqual(market.price, 0.5, places=6)
        cost = market.buy("s1", "YES", 10)
        self.assertGreater(cost, 0)
        self.assertGreater(market.price, 0.5)
        self.assertLess(market.price, 1.0)


class TestPopulation(unittest.TestCase):
    def test_fast_agent_moves_toward_leader(self) -> None:
        leader = HybridAgent("s1", "лидер", "slow", 0.8)
        follower = HybridAgent("f1", "житель", "fast", 0.0, leader_id="s1")
        for now in range(1, 8):
            step_agent(
                follower,
                peers=[leader, follower],
                posts=[],
                facts=[],
                topic="тариф",
                now=now,
            )
        self.assertGreater(follower.stance, 0.45)


class TestSignals(unittest.TestCase):
    def test_entropy_zero_when_unanimous(self) -> None:
        self.assertEqual(stance_entropy([0.4, 0.4, 0.42]), 0.0)

    def test_brier_coin_flip_against_fact(self) -> None:
        self.assertAlmostEqual(brier(0.5, 1), 0.25)
        self.assertAlmostEqual(brier(1.0, 1), 0.0)


class TestSymbiosis(unittest.TestCase):
    def test_run_opens_branches_with_different_prices(self) -> None:
        world = HybridWorld(
            topic="рост тарифа на воду",
            agents=demo_population(),
            rounds=5,
            seed=3,
        )
        report = world.run()
        self.assertGreaterEqual(len(report["branches"]), 2)
        prices = [branch["final_price"] for branch in report["branches"]]
        self.assertGreater(max(prices) - min(prices), 0.02)
        self.assertGreater(report["trunk"]["trades"], 0)
        self.assertGreater(report["trunk"]["posts"], 0)

    def test_forecast_command_writes_probability(self) -> None:
        import tempfile
        from pathlib import Path

        from delphi.cli import main

        with tempfile.TemporaryDirectory() as folder:
            code = main(
                [
                    "--workspace",
                    folder,
                    "forecast",
                    "--topic",
                    "тариф",
                    "--question",
                    "Тариф вырастет?",
                    "--rounds",
                    "4",
                    "--forks",
                    "--outcome",
                    "1",
                ]
            )
            self.assertEqual(code, 0)
            saved = json.loads((Path(folder) / "runs" / "forecast.json").read_text(encoding="utf-8"))
            self.assertGreater(saved["probability"], 0.0)
            self.assertLess(saved["probability"], 1.0)
            self.assertEqual(saved["direct_source"], "prior")
            self.assertIsNotNone(saved["brier"])
            self.assertTrue((Path(folder) / "runs" / "forecasts.db").exists())


if __name__ == "__main__":
    unittest.main()
