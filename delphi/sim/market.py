"""Рынок предсказаний (AMM) внутри симуляции.

Простая константная модель цены: ``y = k / x``. Реальные деньги не
участвуют — состояние рынка нужно, чтобы агенты могли «делать ставки» и
чтобы в отчёте появлялся агрегированный сигнал (консенсус/дисперсия).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Market:
    """Рынок предсказаний по одному вопросу."""

    question: str
    yes_shares: float = 100.0
    no_shares: float = 100.0
    initial_price: float = 0.5
    trades: list[dict[str, Any]] = field(default_factory=list)

    @property
    def k(self) -> float:
        return self.yes_shares * self.no_shares

    @property
    def price(self) -> float:
        """Цена YES (0..1)."""
        total = self.yes_shares + self.no_shares
        if total <= 0:
            return 0.5
        return self.yes_shares / total

    def buy(self, agent_id: str, side: str, amount: float, *, reason: str = "") -> float:
        """Покупает ``amount`` долей. Возвращает цену исполнения."""
        amount = max(0.0, float(amount))
        if amount <= 0:
            return self.price
        if side.upper() == "YES":
            # покупатель отдаёт NO-токены, получает YES
            cost = self.no_shares - self.k / (self.yes_shares + amount)
            self.yes_shares += amount
        else:
            cost = self.yes_shares - self.k / (self.no_shares + amount)
            self.no_shares += amount
        self.trades.append(
            {
                "agent_id": agent_id,
                "side": side.upper(),
                "amount": round(amount, 4),
                "cost": round(cost, 4),
                "price_after": round(self.price, 4),
                "reason": reason[:200],
            }
        )
        return self.price

    def pnl(self, agent_id: str, *, shares_yes: float, shares_no: float) -> float:
        """Бумажный P&L относительно цены входа."""
        entry = self.initial_price
        value_yes = shares_yes * self.price
        value_no = shares_no * (1 - self.price)
        cost = shares_yes * entry + shares_no * (1 - entry)
        return value_yes + value_no - cost

    def state(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "price": round(self.price, 4),
            "initial_price": round(self.initial_price, 4),
            "drift": round(self.price - self.initial_price, 4),
            "yes_shares": round(self.yes_shares, 2),
            "no_shares": round(self.no_shares, 2),
            "trades": len(self.trades),
            "recent_trades": self.trades[-10:],
        }

    def to_dict(self) -> dict[str, Any]:
        return self.state()


def consensus(stance_values: list[float]) -> dict[str, float]:
    """Агрегат позиций: среднее, дисперсия, доля поддержки."""
    if not stance_values:
        return {"mean": 0.0, "std": 0.0, "support": 0.0, "n": 0}
    mean = sum(stance_values) / len(stance_values)
    var = sum((v - mean) ** 2 for v in stance_values) / len(stance_values)
    return {
        "mean": round(mean, 4),
        "std": round(math.sqrt(var), 4),
        "support": round(sum(1 for v in stance_values if v > 0.1) / len(stance_values), 4),
        "n": len(stance_values),
    }


def dump_market(market: Market, path: str) -> str:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(market.state(), fh, ensure_ascii=False, indent=2)
    return path
