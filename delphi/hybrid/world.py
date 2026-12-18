"""Один прогон, в котором механики работают вместе.

Порядок раунда:
1. Game Master кладёт факты этого раунда (Concordia: общий мир, не мысль агента).
2. Медленные агенты обновляют позицию, быстрые тянутся к лидеру.
3. Уверенный агент пишет пост.
4. Агент покупает LMSR в сторону своей вероятности.
5. Если мнения разъехались — мир клонируется, в ветки вбрасываются разные факты.

Наблюдатель наружу не пишет в ленту. Он только читает цену и позиции.
"""

from __future__ import annotations

import copy
import random
from dataclasses import dataclass, field

from .feed import Post
from .lmsr import LMSR
from .population import HybridAgent, step_agent
from .signals import brier, should_fork, stance_entropy


@dataclass
class BranchReport:
    name: str
    injection: str
    rounds: int
    final_price: float
    mean_stance: float
    entropy: float
    posts: int
    trades: int

    def as_dict(self) -> dict[str, float | int | str]:
        return {
            "name": self.name,
            "injection": self.injection,
            "rounds": self.rounds,
            "final_price": round(self.final_price, 4),
            "mean_stance": round(self.mean_stance, 4),
            "entropy": round(self.entropy, 4),
            "posts": self.posts,
            "trades": self.trades,
        }


@dataclass
class HybridWorld:
    topic: str
    agents: list[HybridAgent]
    rounds: int = 6
    seed: int = 7
    max_forks: int = 1
    market: LMSR = field(default_factory=LMSR)
    posts: list[Post] = field(default_factory=list)
    facts: list[tuple[str, float]] = field(default_factory=list)
    shocks: dict[int, list[tuple[str, float]]] = field(default_factory=dict)
    injections: list[tuple[str, str, float]] = field(default_factory=list)
    round_no: int = 0
    forks_used: int = 0
    _prev_price: float = 0.5
    _rng: random.Random = field(init=False)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)
        if not self.injections:
            self.injections = [
                ("ветка-уступка", "регулятор отложил решение", -0.8),
                ("ветка-жёсткость", "решение вступило немедленно", 0.8),
            ]

    def clone(self) -> HybridWorld:
        twin = copy.deepcopy(self)
        twin._rng = random.Random(self.seed + 99 + self.round_no)
        return twin

    def _step(self) -> None:
        self.round_no += 1
        for text, push in self.shocks.get(self.round_no, []):
            self.facts.append((text, push))
        for agent in self.agents:
            noise = self._rng.uniform(-0.02, 0.02)
            action = step_agent(
                agent,
                peers=self.agents,
                posts=self.posts,
                facts=self.facts,
                topic=self.topic,
                now=self.round_no,
                rng_noise=noise,
            )
            if action != "herd" and abs(agent.stance) >= 0.28:
                self.posts.append(
                    Post(
                        id=f"p{self.round_no}-{agent.id}",
                        round_no=self.round_no,
                        author=agent.id,
                        text=f"{agent.name}: по «{self.topic}» позиция {agent.stance:+.2f}",
                        stance=agent.stance,
                    )
                )
            gap = agent.belief_probability() - self.market.price
            if abs(gap) >= 0.04:
                side = "YES" if gap > 0 else "NO"
                shares = min(2.5, 4.0 * abs(gap))
                if agent.tier == "fast":
                    shares *= 0.35
                self.market.buy(agent.id, side, shares)

    def _report(self, name: str, injection: str) -> BranchReport:
        stances = [agent.stance for agent in self.agents]
        mean = sum(stances) / len(stances) if stances else 0.0
        return BranchReport(
            name=name,
            injection=injection,
            rounds=self.round_no,
            final_price=self.market.price,
            mean_stance=mean,
            entropy=stance_entropy(stances),
            posts=len(self.posts),
            trades=len(self.market.trades),
        )

    def run(self) -> dict[str, object]:
        branches: list[BranchReport] = []
        opened = False
        while self.round_no < self.rounds:
            self._step()
            entropy = stance_entropy([agent.stance for agent in self.agents])
            if not opened and should_fork(
                round_no=self.round_no,
                price=self.market.price,
                prev_price=self._prev_price,
                entropy=entropy,
                forks_used=self.forks_used,
                max_forks=self.max_forks,
            ):
                opened = True
                self.forks_used += 1
                for name, text, push in self.injections:
                    child = self.clone()
                    child.max_forks = 0
                    child.facts.append((text, push))
                    while child.round_no < child.rounds:
                        child._step()
                    branches.append(child._report(name, text))
            self._prev_price = self.market.price
        trunk = self._report("ствол", "")
        prices = [trunk.final_price] + [branch.final_price for branch in branches]
        return {
            "topic": self.topic,
            "trunk": trunk.as_dict(),
            "branches": [branch.as_dict() for branch in branches],
            "price_span": round(max(prices) - min(prices), 4) if prices else 0.0,
        }


def demo_population() -> list[HybridAgent]:
    """Четыре лидера и восемь людей, которые за ними идут."""
    slows = [
        HybridAgent("s1", "редакция", "slow", 0.55),
        HybridAgent("s2", "управляющая", "slow", 0.72),
        HybridAgent("s3", "совет дома", "slow", -0.62),
        HybridAgent("s4", "юрист", "slow", -0.35),
    ]
    fast: list[HybridAgent] = []
    for index in range(8):
        leader = slows[index % len(slows)]
        fast.append(
            HybridAgent(
                f"f{index+1}",
                f"житель {index+1}",
                "fast",
                leader.stance * 0.2,
                leader_id=leader.id,
            )
        )
    return slows + fast


def demo() -> dict[str, object]:
    world = HybridWorld(
        topic="рост тарифа на воду",
        agents=demo_population(),
        rounds=6,
        seed=7,
        shocks={3: [("в ленте разошёлся проект решения", 0.35)]},
    )
    report = world.run()
    # Паспорт на стволе: если бы исход «тариф вырос» был истиной.
    report["brier_if_yes"] = round(brier(float(report["trunk"]["final_price"]), 1), 4)
    return report


def main() -> None:
    report = demo()
    trunk = report["trunk"]
    print(f"тема: {report['topic']}")
    print(
        f"ствол: цена {trunk['final_price']:.3f}, "
        f"позиция {trunk['mean_stance']:+.3f}, постов {trunk['posts']}"
    )
    for branch in report["branches"]:
        print(
            f"{branch['name']}: цена {branch['final_price']:.3f} "
            f"после «{branch['injection']}»"
        )
    print(f"размах цен веток: {report['price_span']}")
    print(f"brier, если тариф всё же вырос: {report['brier_if_yes']}")


if __name__ == "__main__":
    main()
