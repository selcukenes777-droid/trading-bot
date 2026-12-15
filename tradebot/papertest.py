"""1-week paper trading test, made to run every ~15 minutes from GitHub Actions.

    python -m tradebot.papertest [--config papertest.yaml] [--days 7]

Each run: manage exits and look for a trade (fully automatic, fake money, real
prices and news). After `days`, it sells everything at market price, marks the
test finished, and writes a final report. Every run writes the report to
results.md (and the GitHub Actions job summary).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .agent import Agent
from .approval import AutoApprover
from .config import load_config
from .risk import utcnow

log = logging.getLogger(__name__)


def _load_meta(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def _recent_checks(agent: Agent, limit: int = 10) -> list[dict]:
    out = []
    if agent.journal_path.exists():
        for line in agent.journal_path.read_text().splitlines()[-300:]:
            r = json.loads(line)
            if r.get("event") == "simulated":
                out.append({"ts": r["ts"], "coin": r["coin"], "side": r.get("side", "long"), "news": round(r["sentiment"], 2), "rsi": r.get("rsi"),
                            "setup": r.get("setup"), "exp": round(r["sim"]["expected_return_pct"], 2),
                            "prob": round(r["sim"]["prob_profit"], 3), "passed": r["passed"]})
    return out[-limit:][::-1]


def snapshot(agent: Agent, meta: dict, now: datetime) -> dict:
    """Machine-readable results (printed as one PAPERTEST_JSON line for the demo page)."""
    cfg, st = agent.cfg, agent.state
    start = cfg.risk.budget
    realized = sum(c.pnl for c in st.closed)
    open_rows, unrealized = [], 0.0
    for coin, p in st.positions.items():
        try:
            price = agent.broker.price(p.product_id)
        except Exception:
            price = p.entry_price
        val = p.value(price, cfg.simulation.fee_pct_per_side)
        unrealized += val - p.cost
        open_rows.append({"coin": coin, "side": p.side, "cost": round(p.cost, 2), "pnl": round(val - p.cost, 2), "opened_at": p.opened_at})
    sents = getattr(agent, "last_sentiments", {}) or {}
    return {
        "name": meta.get("name"), "start": start, "value": round(start + realized + unrealized, 2),
        "realized": round(realized, 2), "started_at": meta["started_at"], "days": meta["days"],
        "finished": bool(meta.get("finished")), "runs": meta.get("runs", 0), "checked_at": now.isoformat(),
        "open": open_rows,
        "closed": [{"coin": c.coin, "side": c.side, "cost": round(c.cost, 2), "pnl": round(c.pnl, 2), "reason": c.reason,
                    "opened_at": c.opened_at, "closed_at": c.closed_at} for c in st.closed],
        "news": [{"coin": c.coin, "score": round(c.score, 2), "articles": c.articles, "headline": (c.headlines or [""])[0][:140]}
                 for c in sorted(sents.values(), key=lambda c: -c.score) if c.articles],
        "headlines_total": getattr(agent, "last_article_count", 0),
        "coins_watched": getattr(agent, "last_universe", []),
        "checks": _recent_checks(agent),
    }


def report(agent: Agent, meta: dict, now: datetime) -> str:
    cfg, st = agent.cfg, agent.state
    tz = ZoneInfo(cfg.approval.timezone)
    q = "£" if (cfg.account_currency or cfg.quote_currency) == "GBP" else "$" if cfg.quote_currency in ("USD", "USDC") else ""
    money = lambda v: f"{'-' if v < 0 else ''}{q}{abs(v):,.2f}"  # noqa: E731
    signed = lambda v: ("+" if v >= 0 else "-") + f"{q}{abs(v):,.2f}"  # noqa: E731
    start = cfg.risk.budget
    realized = sum(c.pnl for c in st.closed)
    unrealized, open_rows = 0.0, []
    for coin, p in st.positions.items():
        try:
            price = agent.broker.price(p.product_id)
        except Exception:
            price = p.entry_price
        value = p.value(price, cfg.simulation.fee_pct_per_side)
        unrealized += value - p.cost
        open_rows.append(f"| {coin}{' (short)' if p.side == 'short' else ''} | {money(p.cost)} | {signed(value - p.cost)} | {datetime.fromisoformat(p.opened_at).astimezone(tz):%a %H:%M} |")
    value = start + realized + unrealized
    pl = value - start
    started = datetime.fromisoformat(meta["started_at"])
    ends = started + timedelta(days=meta["days"])
    wins = sum(1 for c in st.closed if c.pnl > 0)
    days = int(meta["days"]) if float(meta["days"]).is_integer() else meta["days"]
    status = "Finished" if meta.get("finished") else f"Running: day {min(days, (now - started).days + 1)} of {days}"
    btc = ""
    try:
        btc = f" · BTC now {q}{agent.market.price(cfg.product_id('BTC')):,.0f}"
    except Exception as exc:
        log.warning("Price check failed: %s", exc)
    lines = [
        f"# {meta.get('name', 'Paper test')}: {q}{start:,.0f} of fake money",
        "",
        f"**{status}** · started {started.astimezone(tz):%a %d %b %H:%M}, ends {ends.astimezone(tz):%a %d %b %H:%M} (UK time)",
        "",
        f"## Value now: {money(value)} ({signed(pl)}, {pl / start * 100:+.2f}%)",
        "",
        f"- Trades closed: **{len(st.closed)}**" + (f", won {wins} of {len(st.closed)}" if st.closed else ""),
        f"- Realised profit/loss: **{signed(realized)}**",
        f"- Open trades: **{len(st.positions)}**" + (f" (worth {signed(unrealized)} right now)" if st.positions else ""),
        f"- Last check: {now.astimezone(tz):%a %d %b %H:%M} UK time · runs so far: {meta.get('runs', 0)}{btc}",
        "",
    ]
    if open_rows:
        lines += ["## Open trades", "", "| Coin | In | Now | Bought |", "|---|---|---|---|", *open_rows, ""]
    if st.closed:
        lines += ["## Closed trades", "", "| Coin | In | Result | Why | Sold |", "|---|---|---|---|---|"]
        for c in reversed(st.closed):
            lines.append(f"| {c.coin}{' (short)' if c.side == 'short' else ''} | {money(c.cost)} | {signed(c.pnl)} | {c.reason} | "
                         f"{datetime.fromisoformat(c.closed_at).astimezone(tz):%a %H:%M} |")
        lines.append("")
    sents = getattr(agent, "last_sentiments", None)
    if sents:
        n = agent.cfg.news
        rows = sorted(sents.values(), key=lambda c: -c.score)
        lines += [f"## News right now ({getattr(agent, 'last_article_count', 0)} headlines from the last {n.lookback_hours:.0f}h)", "",
                  "| Coin | Score (-1 to +1) | Articles | Top headline |", "|---|---|---|---|"]
        for c in rows:
            if c.articles:
                head = (c.headlines[0] if c.headlines else "").replace("|", "/")[:90]
                lines.append(f"| {c.coin} | {c.score:+.2f} | {c.articles} | {head} |")
        lines += ["", f"_A coin needs a score of at least {n.min_sentiment:+.2f} from {n.min_articles}+ articles before the 5,000-scenario check runs._", ""]
    sims = []
    if agent.journal_path.exists():
        for line in agent.journal_path.read_text().splitlines()[-200:]:
            rec = json.loads(line)
            if rec.get("event") == "simulated":
                sims.append(rec)
    if sims:
        lines += ["## Latest news checks (5,000 scenarios each)", "",
                  "| Time | Coin | News | Expected | Profit chance | Result |", "|---|---|---|---|---|---|"]
        for r in reversed(sims[-8:]):
            t = datetime.fromisoformat(r["ts"]).astimezone(tz)
            short = r.get("side") == "short"
            lines.append(f"| {t:%a %H:%M} | {r['coin']}{' (short)' if short else ''} | {r['sentiment']:+.2f} ({r['articles']}) | "
                         f"{r['sim']['expected_return_pct']:+.2f}% | {r['sim']['prob_profit']:.0%} | "
                         f"{('shorted' if short else 'bought') if r['passed'] else 'skipped'} |")
        lines.append("")
    lines.append("_Paper trading: real Coinbase prices and real news, no real money. Fees of 0.6% per side are included._")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="papertest.yaml")
    ap.add_argument("--days", type=float, default=7)
    ap.add_argument("--name", default="Paper test")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    cfg = load_config(args.config)
    if cfg.mode != "paper":
        raise SystemExit("The tester only runs in paper mode.")
    now = utcnow()
    meta_path = Path(cfg.state_dir) / "test.json"
    meta = _load_meta(meta_path) or {"started_at": now.isoformat(), "days": args.days, "runs": 0}
    meta["name"] = args.name
    agent = Agent(cfg, approver=AutoApprover())

    if not meta.get("finished"):
        meta["runs"] = meta.get("runs", 0) + 1
        if now >= datetime.fromisoformat(meta["started_at"]) + timedelta(days=meta["days"]):
            for coin in list(agent.state.positions):
                agent._close(coin, "test ended", now)
            meta["finished"] = True
            meta["finished_at"] = now.isoformat()
            log.info("Test finished.")
        else:
            agent.run_cycle(now)
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(json.dumps(meta, indent=2))

    text = report(agent, meta, now)
    (Path(cfg.state_dir) / "results.md").write_text(text)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(text + "\n")
    print(text)
    print("PAPERTEST_JSON " + json.dumps(snapshot(agent, meta, now), separators=(",", ":")))
    out = os.getenv("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"finished={'true' if meta.get('finished') else 'false'}\n")


if __name__ == "__main__":
    main()
