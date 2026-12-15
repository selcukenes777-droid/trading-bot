"""Bot state (open positions, closed trades) and hard risk limits."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import Config


@dataclass
class Position:
    coin: str
    product_id: str
    size: float
    entry_price: float
    cost: float  # quote currency spent incl. fees
    take_profit_price: float
    stop_loss_price: float
    opened_at: str
    expires_at: str
    order_id: str
    peak_price: float | None = None  # best price so far (highest for a long, lowest for a short)
    side: str = "long"  # "short" = bet on a fall (paper trading only)

    def value(self, price: float, fee_pct: float) -> float:
        """What the position would be worth if closed at this price, after the closing fee."""
        if self.side == "short":
            return self.size * (2 * self.entry_price - price) - self.size * price * fee_pct / 100
        return self.size * price * (1 - fee_pct / 100)


@dataclass
class ClosedTrade:
    coin: str
    cost: float
    proceeds: float
    pnl: float
    reason: str
    opened_at: str
    closed_at: str
    side: str = "long"


@dataclass
class State:
    positions: dict[str, Position] = field(default_factory=dict)
    closed: list[ClosedTrade] = field(default_factory=list)
    halted: bool = False  # set by a human with `python -m tradebot halt`

    @classmethod
    def load(cls, path: Path) -> "State":
        if not path.exists():
            return cls()
        raw = json.loads(path.read_text())
        return cls(
            positions={k: Position(**v) for k, v in raw.get("positions", {}).items()},
            closed=[ClosedTrade(**c) for c in raw.get("closed", [])],
            halted=raw.get("halted", False),
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "positions": {k: asdict(v) for k, v in self.positions.items()},
                    "closed": [asdict(c) for c in self.closed],
                    "halted": self.halted,
                },
                indent=2,
            )
        )
        tmp.replace(path)


class RiskManager:
    def __init__(self, cfg: Config, state: State):
        self.cfg = cfg
        self.state = state
        self.tz = ZoneInfo(cfg.approval.timezone)

    def invested(self) -> float:
        return sum(p.cost for p in self.state.positions.values())

    def realized_today(self, now: datetime) -> float:
        today = now.astimezone(self.tz).date()
        return sum(
            c.pnl
            for c in self.state.closed
            if datetime.fromisoformat(c.closed_at).astimezone(self.tz).date() == today
        )

    def todays_loss(self, now: datetime, prices: dict[str, float]) -> float:
        """Today's realized loss plus any open (unrealized) losses, as a positive number."""
        unrealized = 0.0
        for coin, p in self.state.positions.items():
            if coin in prices:
                unrealized += min(0.0, p.value(prices[coin], 0.0) - p.cost)
        return max(0.0, -(self.realized_today(now) + unrealized))

    def block_reason(self, coin: str, now: datetime, prices: dict[str, float]) -> str | None:
        r = self.cfg.risk
        if self.state.halted:
            return "bot is halted"
        if coin in self.state.positions:
            return "already holding"
        if len(self.state.positions) >= r.max_open_positions:
            return "max open positions reached"
        if self.todays_loss(now, prices) >= r.max_daily_loss:
            return "daily loss limit reached"
        for c in reversed(self.state.closed):
            if c.coin == coin:
                if now - datetime.fromisoformat(c.closed_at) < timedelta(hours=r.cooldown_hours):
                    return "cooldown after recent exit"
                break
        return None

    def position_size(self, now: datetime, prices: dict[str, float]) -> float:
        """Biggest trade allowed so that even a stop-loss hit stays inside today's loss limit."""
        r, s = self.cfg.risk, self.cfg.simulation
        room_budget = r.budget - self.invested()
        room_loss = r.max_daily_loss - self.todays_loss(now, prices)
        loss_per_unit = (s.stop_loss_pct + 2 * s.fee_pct_per_side) / 100
        # Use 1.5x the stop distance: market stops can slip in fast moves.
        by_loss = room_loss / (loss_per_unit * 1.5)
        size = min(r.max_position, room_budget, by_loss)
        return round(size, 2) if size >= 1.0 else 0.0


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
