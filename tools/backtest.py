"""Backtest the chart rules on real Coinbase prices to pick the best settings.

Downloads hourly prices for the coins the bot watches, then replays the buy-the-dip
rules with many setting combinations. Settings are chosen on the OLDER part of the
data ("train") and then checked on the NEWER part they never saw ("test"), so the
result is not just a lucky fit. News is not replayed (old headlines are not available),
and the 5,000-scenario check is left out, so this only tunes the chart and exit rules.

Run: python tools/backtest.py --config papertest.yaml --days 120
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tradebot.chart import rsi_series  # noqa: E402
from tradebot.config import load_config  # noqa: E402
from tradebot.market import MarketData  # noqa: E402
from tradebot.universe import coin_universe  # noqa: E402

GRID = {
    "entry": ["dip", "turn"],  # buy while RSI is low, or when it turns back up from low
    "dip_rsi": [25, 30, 35],
    "stop_loss_pct": [3.0, 6.0, 10.0],
    "trail_start_pct": [2.0, 4.0],
    "trail_pct": [1.5, 3.0],
    "horizon_hours": [24, 72],
    "sell_on_spike": [True, False],
}
SHORT_GRID = {
    "entry": ["spike", "turn"],  # short while RSI is high, or when it turns back down from high
    "spike_rsi": [70, 75, 80],
    "stop_loss_pct": [3.0, 6.0, 10.0],
    "trail_start_pct": [2.0, 4.0],
    "trail_pct": [1.5, 3.0],
    "horizon_hours": [24, 72],
    "cover_on_dip": [True, False],
}
CURRENT = {"entry": "dip", "dip_rsi": 35, "stop_loss_pct": 2.5, "trail_start_pct": 2.0,
           "trail_pct": 1.5, "horizon_hours": 24, "sell_on_spike": True}


def trades_for(closes, rsi, s, *, lo, hi, tp_pct, fee_pct, spike_rsi, cooldown, dip_rsi=30):
    """Net % return of each trade the rules would make between hours lo and hi.

    Long settings have "dip_rsi"; short settings have "spike_rsi" (bet on a fall)."""
    out = []
    i = max(lo, 1)
    fee = 2 * fee_pct / 100
    short = "spike_rsi" in s
    while i < hi - 1:
        r, prev = rsi[i], rsi[i - 1]
        if np.isnan(r) or np.isnan(prev):
            i += 1
            continue
        if short:
            go = r >= s["spike_rsi"] if s["entry"] == "spike" else (prev >= s["spike_rsi"] > r)
        else:
            go = r <= s["dip_rsi"] if s["entry"] == "dip" else (prev <= s["dip_rsi"] < r)
        if not go:
            i += 1
            continue
        entry = closes[i]
        end = min(i + s["horizon_hours"], hi - 1, len(closes) - 1)
        path = closes[i + 1:end + 1] / entry
        if len(path) == 0:
            break
        gain = (1 - path) if short else (path - 1)  # gross gain as a fraction
        best = np.maximum.accumulate(gain)
        hit = (gain >= tp_pct / 100) | (gain <= -s["stop_loss_pct"] / 100)
        hit |= (best >= s["trail_start_pct"] / 100) & (gain <= best - s["trail_pct"] / 100 * (1 + best))
        if short and s["cover_on_dip"]:
            hit |= (rsi[i + 1:end + 1] <= dip_rsi) & (gain >= fee)
        if not short and s["sell_on_spike"]:
            hit |= (rsi[i + 1:end + 1] >= spike_rsi) & (gain >= fee)
        k = int(np.argmax(hit)) if hit.any() else len(path) - 1
        out.append((gain[k] - fee) * 100)
        i = i + 1 + k + cooldown
    return out


def summarize(rets):
    a = np.asarray(rets)
    if len(a) == 0:
        return {"trades": 0, "win_rate": 0.0, "avg_pct": 0.0, "total_pct": 0.0}
    return {"trades": int(len(a)), "win_rate": round(float((a > 0).mean()), 3),
            "avg_pct": round(float(a.mean()), 3), "total_pct": round(float(a.sum()), 1)}


def evaluate(data, s, part, cfg):
    rets = []
    for closes, rsi in data.values():
        cut = int(len(closes) * 0.6)
        lo, hi = (0, cut) if part == "train" else (cut, len(closes))
        rets += trades_for(closes, rsi, s, lo=lo, hi=hi, tp_pct=cfg.simulation.take_profit_pct,
                           fee_pct=cfg.simulation.fee_pct_per_side, spike_rsi=cfg.chart.spike_rsi,
                           cooldown=int(cfg.risk.cooldown_hours), dip_rsi=cfg.chart.dip_rsi)
    return summarize(rets)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="papertest.yaml")
    ap.add_argument("--days", type=int, default=120)
    ap.add_argument("--take-profit", type=float, default=50.0)
    ap.add_argument("--side", choices=["long", "short"], default="long")
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    cfg.simulation.take_profit_pct = args.take_profit
    market = MarketData()
    data = {}
    for coin, _ in coin_universe(cfg, market).items():
        try:
            closes = market.hourly_closes(f"{coin}-{cfg.quote_currency}", args.days * 24)
        except Exception as exc:
            print(f"skip {coin}: {exc}")
            continue
        if len(closes) > 24 * 30:
            data[coin] = (closes, rsi_series(closes, cfg.chart.rsi_period))
    print(f"{len(data)} coins, {args.days} days of hourly prices")

    hold = []
    for closes, _ in data.values():
        cut = int(len(closes) * 0.6)
        hold.append((closes[-1] / closes[cut] - 1) * 100)

    results = []
    grid = SHORT_GRID if args.side == "short" else GRID
    for combo in itertools.product(*grid.values()):
        s = dict(zip(grid, combo))
        results.append({"settings": s, "train": evaluate(data, s, "train", cfg)})
    ok = [r for r in results if r["train"]["trades"] >= 30]
    ok.sort(key=lambda r: r["train"]["avg_pct"], reverse=True)
    top = ok[:5]
    for r in top:
        r["test"] = evaluate(data, r["settings"], "test", cfg)
    base = CURRENT if args.side == "long" else {"entry": "spike", "spike_rsi": 70, "stop_loss_pct": 10.0,
                                                 "trail_start_pct": 4.0, "trail_pct": 3.0, "horizon_hours": 72,
                                                 "cover_on_dip": False}
    current = {"settings": base, "train": evaluate(data, base, "train", cfg),
               "test": evaluate(data, base, "test", cfg)}
    report = {"coins": len(data), "days": args.days, "take_profit_pct": args.take_profit,
              "hold_test_avg_pct": round(float(np.mean(hold)), 2) if hold else 0.0,
              "side": args.side, "current": current, "best": top}
    print("BACKTEST_JSON " + json.dumps(report))

    lines = [f"## Backtest ({args.side}s): {len(data)} coins, {args.days} days, take profit {args.take_profit}%",
             "Settings picked on the older 60% of the data, then checked on the newer 40%.",
             f"Just holding every coin through the newer 40%: {report['hold_test_avg_pct']:+.2f}% on average.", "",
             "| Settings | Older data: trades, win rate, avg per trade | Newer data: trades, win rate, avg per trade |",
             "|---|---|---|"]
    for name, r in [("old settings", current)] + [(f"best #{i + 1}", r) for i, r in enumerate(top)]:
        tr, te = r["train"], r["test"]
        lines.append(f"| {name}: {json.dumps(r['settings'])} | {tr['trades']}, {tr['win_rate']:.0%}, {tr['avg_pct']:+.2f}% "
                     f"| {te['trades']}, {te['win_rate']:.0%}, {te['avg_pct']:+.2f}% |")
    text = "\n".join(lines)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text + "\n")


if __name__ == "__main__":
    main()
