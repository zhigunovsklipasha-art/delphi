"""Бинарный рынок Hanson LMSR.

Цена YES — вероятность в (0, 1). Ликвидность ``b`` задаёт, насколько
крупная сделка двигает цену. Это отдельный механизм от CPMM в
``delphi.sim.market``: там цена = доля пула, здесь цена = softmax запасов.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass
class LMSR:
    """Два исхода: YES и NO. Запасы ``q`` стартуют с нуля, цена 0.5."""

    b: float = 20.0
    q_yes: float = 0.0
    q_no: float = 0.0
    trades: list[dict[str, float | str]] = field(default_factory=list)

    def _cost(self, q_yes: float, q_no: float) -> float:
        b = self.b
        m = max(q_yes, q_no) / b
        return b * (m + math.log(math.exp(q_yes / b - m) + math.exp(q_no / b - m)))

    @property
    def price(self) -> float:
        b = self.b
        ey = math.exp(self.q_yes / b)
        en = math.exp(self.q_no / b)
        return ey / (ey + en)

    def buy(self, agent_id: str, side: str, shares: float) -> float:
        """Покупает ``shares`` долей. Возвращает уплаченную стоимость."""
        shares = max(0.0, float(shares))
        if shares <= 0:
            return 0.0
        before = self._cost(self.q_yes, self.q_no)
        if side.upper() == "YES":
            self.q_yes += shares
        else:
            self.q_no += shares
        cost = self._cost(self.q_yes, self.q_no) - before
        self.trades.append(
            {
                "agent_id": agent_id,
                "side": side.upper(),
                "shares": round(shares, 4),
                "cost": round(cost, 4),
                "price_after": round(self.price, 4),
            }
        )
        return cost
