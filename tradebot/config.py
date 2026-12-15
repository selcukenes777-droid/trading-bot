"""Configuration: one YAML file for settings, environment variables for secrets.

Secrets (API keys, Telegram token) are NEVER read from the YAML file, only from
the environment (or a local, git-ignored .env file).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_COINS: dict[str, list[str]] = {
    "BTC": ["bitcoin", "btc"],
    "ETH": ["ethereum", "ether", "eth"],
    "SOL": ["solana", "sol"],
    "XRP": ["xrp", "ripple"],
    "ADA": ["cardano", "ada"],
    "DOGE": ["dogecoin", "doge"],
    "AVAX": ["avalanche", "avax"],
    "LINK": ["chainlink", "link"],
    "LTC": ["litecoin", "ltc"],
    "DOT": ["polkadot", "dot"],
}

DEFAULT_FEEDS = [
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "https://cointelegraph.com/rss",
    "https://decrypt.co/feed",
    "https://cryptoslate.com/feed/",
    "https://bitcoinist.com/feed/",
]


@dataclass
class NewsConfig:
    feeds: list[str] = field(default_factory=lambda: list(DEFAULT_FEEDS))
    lookback_hours: float = 24.0
    half_life_hours: float = 8.0  # older news counts less
    min_articles: int = 2  # need at least this many articles about a coin
    min_sentiment: float = 0.2  # only coins with clearly positive news (-1..1)


@dataclass
class SimulationConfig:
    scenarios: int = 5000
    horizon_hours: int = 72  # max time a position is held
    history_hours: int = 2160  # 90 days of hourly candles to learn from
    block_size: int = 6  # bootstrap blocks of 6h keep short-term momentum
    take_profit_pct: float = 50.0
    stop_loss_pct: float = 10.0
    fee_pct_per_side: float = 0.6  # Coinbase Advanced taker fee, check your tier
    # How much positive news is assumed to tilt the price, in basis points per
    # hour at a sentiment of +1.0. This is an ASSUMPTION, not a measured edge.
    news_drift_bps_per_hour: float = 2.0
    seed: int | None = None


@dataclass
class ChartConfig:
    enabled: bool = True
    rsi_period: int = 14
    dip_rsi: float = 25.0  # below this = a dip: may buy even without news (if news isn't bad)
    spike_rsi: float = 70.0  # above this = price spiked: never buy, and sell open winners
    trail_start_pct: float = 4.0  # once a trade is up this much...
    trail_pct: float = 3.0  # ...sell if it falls this much from its highest point
    sell_on_spike: bool = False  # sell a winner as soon as RSI spikes (backtest: better left off)


@dataclass
class ShortConfig:
    # Shorts bet on a price FALL: on clearly bad news, or when the chart has spiked (RSI high).
    # Paper trading only: Coinbase spot can't short, and UK retail can't use crypto derivatives.
    enabled: bool = False


@dataclass
class DecisionConfig:
    min_prob_profit: float = 0.5  # share of the 5,000 scenarios that must end in profit
    min_expected_return_pct: float = 0.1  # after fees
    max_cvar_pct: float = 15.0  # average loss in the worst 5% of scenarios (10% stop + gaps)


@dataclass
class RiskConfig:
    budget: float = 300.0  # total money the bot may have in trades, in quote currency
    max_position: float = 100.0  # per trade
    max_open_positions: int = 5
    max_daily_loss: float = 100.0  # stop opening trades once today's loss hits this
    cooldown_hours: float = 12.0  # don't re-buy a coin this soon after exiting


@dataclass
class ApprovalConfig:
    timezone: str = "Europe/London"
    day_start: str = "08:00"
    day_end: str = "22:00"
    method: str = "console"  # console | telegram | app | none
    timeout_minutes: float = 10.0  # no answer = no trade
    trade_at_night: bool = True  # outside daytime hours, trade without asking
    ask_during_day: bool = False  # True = ask you before each trade during day_start..day_end


@dataclass
class Config:
    mode: str = "paper"  # paper | live
    quote_currency: str = "GBP"
    # Currency shown in reports. Set GBP while trading USD pairs to read results as a £ account
    # (each trade's % gain is the same; GBP/USD moves during a trade are ignored).
    account_currency: str | None = None
    # "auto" = every coin Coinbase lists against quote_currency with enough daily trading
    # (see min_volume_24h). Or a fixed {SYMBOL: [names...]} list.
    coins: dict[str, list[str]] | str = "auto"
    min_volume_24h: float = 25_000.0  # in quote currency; skips tiny, illiquid coins
    max_coins: int = 80
    cycle_minutes: float = 30.0  # how often to look for new trades
    exit_check_minutes: float = 2.0  # how often to check stop-loss / take-profit
    state_dir: str = "state"
    news: NewsConfig = field(default_factory=NewsConfig)
    simulation: SimulationConfig = field(default_factory=SimulationConfig)
    chart: ChartConfig = field(default_factory=ChartConfig)
    shorts: ShortConfig = field(default_factory=ShortConfig)
    decision: DecisionConfig = field(default_factory=DecisionConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    approval: ApprovalConfig = field(default_factory=ApprovalConfig)

    def product_id(self, coin: str) -> str:
        return f"{coin}-{self.quote_currency}"

    def validate(self) -> None:
        if isinstance(self.coins, str) and self.coins != "auto":
            raise ValueError("coins must be 'auto' or a list of coins")
        if self.mode not in ("paper", "live"):
            raise ValueError("mode must be 'paper' or 'live'")
        if self.shorts.enabled and self.mode == "live":
            raise ValueError("shorts only work in paper mode (Coinbase spot can't short)")
        if self.approval.method not in ("console", "telegram", "app", "none"):
            raise ValueError("approval.method must be console, telegram, app or none")
        r = self.risk
        if min(r.budget, r.max_position, r.max_daily_loss) <= 0:
            raise ValueError("risk.budget, risk.max_position and risk.max_daily_loss must be > 0")
        if r.max_position > r.budget:
            raise ValueError("risk.max_position cannot exceed risk.budget")
        s = self.simulation
        if s.scenarios < 100 or s.horizon_hours < 1:
            raise ValueError("simulation.scenarios must be >= 100 and horizon_hours >= 1")
        if s.stop_loss_pct <= 0 or s.take_profit_pct <= 0:
            raise ValueError("take_profit_pct and stop_loss_pct must be > 0")


def _build(cls, data: dict[str, Any]):
    known = {f.name: f for f in fields(cls)}
    unknown = set(data) - set(known)
    if unknown:
        raise ValueError(f"Unknown {cls.__name__} keys: {sorted(unknown)}")
    kwargs = {}
    defaults = cls()
    for name, value in data.items():
        current = getattr(defaults, name)
        if is_dataclass(current) and isinstance(value, dict):
            kwargs[name] = _build(type(current), value)
        else:
            kwargs[name] = value
    return cls(**kwargs)


def load_config(path: str | os.PathLike | None) -> Config:
    data: dict[str, Any] = {}
    if path and Path(path).exists():
        data = yaml.safe_load(Path(path).read_text()) or {}
    cfg = _build(Config, data)
    cfg.validate()
    return cfg


def load_dotenv(path: str = ".env") -> None:
    """Minimal .env loader so secrets can live in a git-ignored file."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'").replace("\\n", "\n")
        os.environ.setdefault(key.strip(), value)


# Settings the app is allowed to change. Mode (paper/live) is deliberately NOT here:
# switching to real money must be done in config.yaml on the machine itself.
EDITABLE: dict[str, type] = {
    "risk.budget": float,
    "risk.max_position": float,
    "risk.max_open_positions": int,
    "risk.max_daily_loss": float,
    "risk.cooldown_hours": float,
    "approval.day_start": str,
    "approval.day_end": str,
    "approval.timeout_minutes": float,
    "approval.ask_during_day": bool,
    "approval.trade_at_night": bool,
    "simulation.take_profit_pct": float,
    "simulation.stop_loss_pct": float,
    "chart.enabled": bool,
    "chart.dip_rsi": float,
    "chart.spike_rsi": float,
    "chart.trail_start_pct": float,
    "chart.trail_pct": float,
    "chart.sell_on_spike": bool,
    "simulation.horizon_hours": int,
    "decision.min_prob_profit": float,
    "decision.min_expected_return_pct": float,
    "decision.max_cvar_pct": float,
}


def editable_values(cfg: Config) -> dict[str, Any]:
    out = {}
    for key in EDITABLE:
        section, name = key.split(".")
        out[key] = getattr(getattr(cfg, section), name)
    return out


def apply_overrides(cfg: Config, overrides: dict[str, Any]) -> Config:
    """Apply app-edited settings. Validates on a copy first so a bad value changes nothing."""
    import copy

    trial = copy.deepcopy(cfg)
    for key, value in overrides.items():
        if key not in EDITABLE:
            raise ValueError(f"{key} cannot be changed from the app")
        typ = EDITABLE[key]
        if typ is bool:
            if not isinstance(value, bool):
                raise ValueError(f"{key} must be true or false")
        elif typ is str:
            value = str(value)
            if key.startswith("approval.day_"):
                h, _, m = value.partition(":")
                if not (h.isdigit() and m.isdigit() and int(h) < 24 and int(m) < 60):
                    raise ValueError(f"{key} must look like 08:00")
        else:
            value = typ(value)
        section, name = key.split(".")
        setattr(getattr(trial, section), name, value)
    trial.validate()
    for key in overrides:
        section, name = key.split(".")
        setattr(getattr(cfg, section), name, getattr(getattr(trial, section), name))
    return cfg


def overrides_path(cfg: Config) -> Path:
    return Path(cfg.state_dir) / "settings.json"


def load_overrides(cfg: Config) -> Config:
    import json

    p = overrides_path(cfg)
    if p.exists():
        apply_overrides(cfg, json.loads(p.read_text()))
    return cfg


def save_overrides(cfg: Config, changes: dict[str, Any]) -> None:
    import json

    p = overrides_path(cfg)
    current = json.loads(p.read_text()) if p.exists() else {}
    current.update(changes)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(current, indent=2))
