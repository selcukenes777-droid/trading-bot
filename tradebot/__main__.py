"""Command line: python -m tradebot <command>

  run     run forever (every cycle_minutes)
  once    run a single cycle
  scan    read news + run simulations, show what it would buy, never trades
  status  show open positions and today's P/L
  halt    stop opening new trades (exits still managed)
  resume  undo halt
  app     run the bot AND the phone app (http://127.0.0.1:8080 by default)
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from .agent import Agent
from .approval import AutoApprover
from .broker import PaperBroker
from .config import load_config, load_dotenv, load_overrides
from .market import MarketData
from .risk import State, RiskManager, utcnow


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="tradebot", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["run", "once", "scan", "status", "halt", "resume", "app"])
    parser.add_argument("-c", "--config", default="config.yaml")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--host", default="127.0.0.1", help="app: address to listen on (0.0.0.0 = whole network)")
    parser.add_argument("--port", type=int, default=8080, help="app: port")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    load_dotenv()
    cfg = load_overrides(load_config(args.config))  # settings changed in the app win
    state_path = Path(cfg.state_dir) / f"state-{cfg.mode}.json"

    if args.command in ("halt", "resume", "status"):
        state = State.load(state_path)
        if args.command == "status":
            risk = RiskManager(cfg, state)
            print(f"mode={cfg.mode} halted={state.halted}")
            print(f"realized P/L today: {risk.realized_today(utcnow()):+.2f} {cfg.quote_currency}")
            for coin, p in state.positions.items():
                print(f"  {coin}: {p.size:.8f} @ {p.entry_price:,.4f} cost {p.cost:.2f} "
                      f"TP {p.take_profit_price:,.4f} SL {p.stop_loss_price:,.4f} until {p.expires_at}")
            if not state.positions:
                print("  no open positions")
            return
        state.halted = args.command == "halt"
        state.save(state_path)
        print("halted: no new trades" if state.halted else "resumed")
        return

    if args.command == "scan":
        market = MarketData()
        agent = Agent(cfg, market=market, broker=PaperBroker(market, cfg.simulation.fee_pct_per_side),
                      approver=AutoApprover())
        cands = agent.evaluate(utcnow())
        if not cands:
            print("No coins with clearly positive news right now.")
        for c in cands:
            verdict = "WOULD BUY" if c.passes else f"skip ({c.fail_reason})"
            print(f"\n{c.product_id}: news {c.sentiment.score:+.2f} ({c.sentiment.articles} articles) "
                  f"| {c.sim.scenarios:,} scenarios: expected {c.sim.expected_return_pct:+.2f}%, "
                  f"P(profit) {c.sim.prob_profit:.0%}, worst-5% {c.sim.cvar95_pct:.2f}% -> {verdict}")
            for h in c.sentiment.headlines:
                print(f"   - {h}")
        return

    if cfg.mode == "live":
        logging.warning("LIVE MODE: real money. Budget %.2f, max daily loss %.2f %s",
                        cfg.risk.budget, cfg.risk.max_daily_loss, cfg.quote_currency)
    if args.command == "app":
        from .app import serve

        serve(cfg, args.host, args.port)
        return
    agent = Agent(cfg)
    if args.command == "once":
        agent.run_cycle()
    else:
        agent.run_forever()


if __name__ == "__main__":
    main()
