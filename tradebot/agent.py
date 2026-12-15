"""The trading agent: one cycle = manage exits, read news, simulate, maybe trade."""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .approval import make_approver, needs_permission
from .chart import ChartView, read_chart, similar_moments
from .broker import CoinbaseBroker, PaperBroker
from .config import Config
from .market import MarketData
from .montecarlo import SimResult, simulate
from .news import fetch_news
from .risk import ClosedTrade, Position, RiskManager, State, utcnow
from .sentiment import CoinSentiment, score_coins
from .universe import coin_universe

log = logging.getLogger(__name__)


@dataclass
class Candidate:
    coin: str
    product_id: str
    sentiment: CoinSentiment
    sim: SimResult
    price: float
    fail_reason: str | None = None
    chart: "ChartView | None" = None
    side: str = "long"  # "short" = bet on a fall (paper only)

    @property
    def passes(self) -> bool:
        return self.fail_reason is None


class Agent:
    def __init__(self, cfg: Config, market: MarketData | None = None, broker=None, approver=None,
                 news_fetcher=fetch_news, app_approver=None):
        self.cfg = cfg
        self.market = market or MarketData()
        if broker is None:
            broker = (
                CoinbaseBroker(self.market)
                if cfg.mode == "live"
                else PaperBroker(self.market, cfg.simulation.fee_pct_per_side)
            )
        self.broker = broker
        self.approver = approver or make_approver(cfg.approval, app_approver)
        self.news_fetcher = news_fetcher
        self.state_path = Path(cfg.state_dir) / f"state-{cfg.mode}.json"
        self.journal_path = Path(cfg.state_dir) / f"journal-{cfg.mode}.jsonl"
        self.state = State.load(self.state_path)
        self.risk = RiskManager(cfg, self.state)
        self.lock = threading.RLock()  # guards state writes (bot loop vs app)
        self.last_cycle_at: str | None = None

    # ---------------------------------------------------------------- utils
    def _journal(self, event: str, **data) -> None:
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock, self.journal_path.open("a") as f:
            f.write(json.dumps({"ts": utcnow().isoformat(), "mode": self.cfg.mode, "event": event, **data}) + "\n")

    def _notify(self, msg: str) -> None:
        log.info(msg)
        notify = getattr(self.approver, "notify", None)
        if notify:
            notify(msg)

    def _save(self) -> None:
        with self.lock:
            self.state.save(self.state_path)

    # ---------------------------------------------------------------- exits
    def manage_exits(self, now: datetime) -> dict[str, float]:
        prices: dict[str, float] = {}
        for coin, pos in list(self.state.positions.items()):
            try:
                price = self.broker.price(pos.product_id)
            except Exception as exc:
                log.warning("Price check failed for %s: %s", coin, exc)
                continue
            prices[coin] = price
            ch = self.cfg.chart
            short = pos.side == "short"
            if pos.peak_price is None or (price < pos.peak_price if short else price > pos.peak_price):
                pos.peak_price = price  # best price so far: lowest for a short, highest for a long
                self._save()
            reason = None
            if short:
                if price <= pos.take_profit_price:
                    reason = "take-profit"
                elif price >= pos.stop_loss_price:
                    reason = "stop-loss"
                elif (ch.enabled and pos.peak_price <= pos.entry_price * (1 - ch.trail_start_pct / 100)
                      and price >= pos.peak_price * (1 + ch.trail_pct / 100)):
                    reason = "trailing stop (closed near the low)"
            elif price >= pos.take_profit_price:
                reason = "take-profit"
            elif price <= pos.stop_loss_price:
                reason = "stop-loss"
            elif (ch.enabled and pos.peak_price >= pos.entry_price * (1 + ch.trail_start_pct / 100)
                  and price <= pos.peak_price * (1 - ch.trail_pct / 100)):
                reason = "trailing stop (sold near the high)"
            elif now >= datetime.fromisoformat(pos.expires_at):
                reason = "time limit"
            if not reason:
                continue
            self._close(coin, reason, now)
            prices.pop(coin, None)
        return prices

    def _close(self, coin: str, reason: str, now: datetime) -> ClosedTrade | None:
        with self.lock:
            pos = self.state.positions.get(coin)
            if pos is None:  # already sold (e.g. from the app)
                return None
            if pos.side == "short":
                fill = self.broker.cover(pos.product_id, pos.size, pos.entry_price)
            else:
                fill = self.broker.sell(pos.product_id, pos.size)
            trade = ClosedTrade(
                coin=coin, cost=pos.cost, proceeds=fill.quote, pnl=fill.quote - pos.cost,
                reason=reason, opened_at=pos.opened_at, closed_at=now.isoformat(), side=pos.side,
            )
            self.state.closed.append(trade)
            del self.state.positions[coin]
            self._save()
        self._journal("sell", **asdict(trade), price=fill.price, order_id=fill.order_id)
        self._notify(
            f"[{self.cfg.mode.upper()}] {'CLOSED SHORT' if pos.side == 'short' else 'SOLD'} {coin} ({reason}) at {fill.price:,.4f}. "
            f"P/L {trade.pnl:+.2f} {self.cfg.quote_currency}"
        )
        return trade

    def sell_into_strength(self, now: datetime, prices: dict[str, float]) -> None:
        """Sell a winning trade when its chart says the price has spiked (RSI high)."""
        ch, fee = self.cfg.chart, self.cfg.simulation.fee_pct_per_side
        if not (ch.enabled and ch.sell_on_spike):
            return
        for coin, pos in list(self.state.positions.items()):
            if pos.side == "short":
                continue
            price = prices.get(coin)
            if price is None or price < pos.entry_price * (1 + 2 * fee / 100):
                continue  # only sell into strength when it's a profit after fees
            try:
                view = read_chart(self.market.hourly_closes(pos.product_id, 120), ch.rsi_period, ch.dip_rsi, ch.spike_rsi)
            except Exception:
                continue
            if view.setup == "spike":
                self._close(coin, f"sold high (RSI {view.rsi:.0f})", now)
                prices.pop(coin, None)

    def close_now(self, coin: str) -> ClosedTrade:
        """Sell a position immediately (the app's "Sell now" button)."""
        trade = self._close(coin, "manual", utcnow())
        if trade is None:
            raise KeyError(coin)
        return trade

    # ---------------------------------------------------------------- entries
    def evaluate(self, now: datetime) -> list[Candidate]:
        """Read news, then run the Monte Carlo check on every coin with positive news."""
        n, s, d = self.cfg.news, self.cfg.simulation, self.cfg.decision
        articles = self.news_fetcher(n.feeds, n.lookback_hours)
        universe = coin_universe(self.cfg, self.market)
        self.last_universe = list(universe)
        sentiments = score_coins(articles, universe, n.half_life_hours, now)
        self.last_sentiments = sentiments
        self.last_article_count = len(articles)
        ch = self.cfg.chart
        # Pick coins to check: clearly good news, or (if chart reading is on) a dip
        # without bad news. Never buy a coin whose price has just spiked.
        shorts = self.cfg.shorts.enabled and self.cfg.mode == "paper"
        picks: list[tuple[CoinSentiment, ChartView | None, str]] = []
        for coin in universe:
            cs = sentiments[coin]
            news_ok = cs.articles >= n.min_articles and cs.score >= n.min_sentiment
            news_bad = cs.articles > 0 and cs.score < 0
            news_very_bad = cs.articles >= n.min_articles and cs.score <= -n.min_sentiment
            view = None
            if ch.enabled:
                try:
                    view = read_chart(self.market.hourly_closes(self.cfg.product_id(coin), 120),
                                      ch.rsi_period, ch.dip_rsi, ch.spike_rsi)
                except Exception as exc:
                    log.debug("No chart for %s: %s", coin, exc)
                    if not (news_ok or (shorts and news_very_bad)):
                        continue
            if shorts and ((view and view.setup == "spike" and not news_ok)
                           or (news_very_bad and not (view and view.setup == "dip"))):
                picks.append((cs, view, "short"))  # bet on a fall
                continue
            if view and view.setup == "spike":
                if news_ok:
                    log.info("Skip %s: good news but price already spiked (RSI %.0f)", coin, view.rsi)
                continue
            if news_ok or (view and view.setup == "dip" and not news_bad):
                picks.append((cs, view, "long"))
        self.last_charts = {cs.coin: v for cs, v, _ in picks if v}
        log.info("Coins to check: %s",
                 [(cs.coin, round(cs.score, 2), v.setup if v else "-", side) for cs, v, side in picks] or "none")
        cands: list[Candidate] = []
        for cs, view, side in picks:
            pid = self.cfg.product_id(cs.coin)
            try:
                closes = self.market.hourly_closes(pid, s.history_hours)
            except Exception as exc:
                log.warning("No market data for %s: %s", pid, exc)
                continue
            if len(closes) < 100:
                continue
            setup_starts = None
            if view and view.setup == "dip":
                setup_starts = similar_moments(closes[:-1], ch.rsi_period, ch.dip_rsi, s.horizon_hours)
            elif view and view.setup == "spike":
                setup_starts = similar_moments(closes[:-1], ch.rsi_period, ch.dip_rsi, s.horizon_hours,
                                               spike_rsi=ch.spike_rsi)
            news_drift = (min(cs.score, 0) if side == "short" else max(cs.score, 0)) * s.news_drift_bps_per_hour
            sim = simulate(
                closes,
                scenarios=s.scenarios,
                horizon_hours=s.horizon_hours,
                block_size=s.block_size,
                take_profit_pct=s.take_profit_pct,
                stop_loss_pct=s.stop_loss_pct,
                fee_pct_per_side=s.fee_pct_per_side,
                drift_per_hour=news_drift / 10_000,
                trail_start_pct=ch.trail_start_pct if ch.enabled else 0,
                trail_pct=ch.trail_pct if ch.enabled else 0,
                setup_starts=setup_starts,
                seed=s.seed,
                side=side,
            )
            c = Candidate(cs.coin, pid, cs, sim, float(closes[-1]))
            c.chart, c.side = view, side
            if sim.prob_profit < d.min_prob_profit:
                c.fail_reason = f"P(profit) {sim.prob_profit:.0%} < {d.min_prob_profit:.0%}"
            elif sim.expected_return_pct < d.min_expected_return_pct:
                c.fail_reason = f"expected {sim.expected_return_pct:+.2f}% < {d.min_expected_return_pct}%"
            elif sim.cvar95_pct < -d.max_cvar_pct:
                c.fail_reason = f"worst-5% avg {sim.cvar95_pct:.2f}% beyond -{d.max_cvar_pct}%"
            matches = int(len(setup_starts)) if setup_starts is not None else 0
            self._journal("simulated", coin=cs.coin, side=side, sentiment=cs.score, articles=cs.articles,
                          headlines=cs.headlines, sim=sim.to_dict(), passed=c.passes, reason=c.fail_reason,
                          rsi=round(view.rsi, 1) if view else None, setup=view.setup if view else None,
                          similar_moments=matches)
            log.info("%s%s: news %+.2f, chart %s (RSI %s), %d scenarios%s: expected %+.2f%%, P(profit) %.0f%% -> %s",
                     cs.coin, " SHORT" if side == "short" else "", cs.score, view.setup if view else "-", f"{view.rsi:.0f}" if view else "-",
                     sim.scenarios, f" from {matches} similar past {view.setup}s" if matches >= 20 and view else "",
                     sim.expected_return_pct, sim.prob_profit * 100, "PASS" if c.passes else c.fail_reason)
            cands.append(c)
        # Most profitable first; ties broken by most likely.
        cands.sort(key=lambda c: (c.passes, c.sim.expected_return_pct, c.sim.prob_profit), reverse=True)
        return cands

    def _proposal_text(self, c: Candidate, amount: float) -> str:
        s, sim = self.cfg.simulation, c.sim
        return (
            f"[{self.cfg.mode.upper()}] Proposed {'SHORT' if c.side == 'short' else 'BUY'} {c.product_id}: {amount:.2f} {self.cfg.quote_currency} "
            f"at ~{c.price:,.4f}\n"
            f"News score {c.sentiment.score:+.2f} from {c.sentiment.articles} articles, e.g.:\n  - "
            + "\n  - ".join(c.sentiment.headlines[:2])
            + f"\n{sim.scenarios:,} simulated scenarios (next {s.horizon_hours}h, "
            f"TP +{s.take_profit_pct}%, SL -{s.stop_loss_pct}%, after fees):\n"
            f"  expected {sim.expected_return_pct:+.2f}%, P(profit) {sim.prob_profit:.0%}, "
            f"P(stop-loss) {sim.prob_stop_loss:.0%}, worst-5% avg {sim.cvar95_pct:.2f}%"
        )

    def try_enter(self, now: datetime, prices: dict[str, float]) -> Position | None:
        ask = needs_permission(self.cfg.approval, now)
        if ask is None:
            log.info("Outside trading hours and trade_at_night is off; no new trades.")
            return None
        if self.state.halted:
            log.info("Bot is halted; no new trades.")
            return None
        if self.risk.todays_loss(now, prices) >= self.cfg.risk.max_daily_loss:
            log.info("Daily loss limit reached; no new trades until tomorrow (UK time).")
            return None
        if len(self.state.positions) >= self.cfg.risk.max_open_positions:
            log.info("Max open positions reached.")
            return None

        for c in self.evaluate(now):
            if not c.passes:
                continue
            blocked = self.risk.block_reason(c.coin, now, prices)
            if blocked:
                log.info("Skip %s: %s", c.coin, blocked)
                continue
            amount = self.risk.position_size(now, prices)
            if amount <= 0:
                log.info("No room left in budget / daily loss limit for a new trade.")
                return None
            text = self._proposal_text(c, amount)
            if ask:
                timeout = self.cfg.approval.timeout_minutes * 60
                approved = self.approver.ask(text, timeout) is True
                self._journal("approval", coin=c.coin, amount=amount, approved=approved)
                if not approved:
                    log.info("Trade on %s not approved.", c.coin)
                    return None
            return self._buy(c, amount, now)
        log.info("No trade this cycle: nothing passed the news + simulation checks.")
        return None

    def _buy(self, c: Candidate, amount: float, now: datetime) -> Position:
        s = self.cfg.simulation
        short = c.side == "short"
        if short and not hasattr(self.broker, "cover"):
            raise RuntimeError("This broker can't short (paper trading only).")
        fill = self.broker.buy(c.product_id, amount)  # paper: a short puts up the same stake
        tp, sl = s.take_profit_pct / 100, s.stop_loss_pct / 100
        pos = Position(
            coin=c.coin, product_id=c.product_id, size=fill.size, entry_price=fill.price, cost=fill.quote,
            take_profit_price=fill.price * ((1 - tp) if short else (1 + tp)),
            stop_loss_price=fill.price * ((1 + sl) if short else (1 - sl)),
            opened_at=now.isoformat(), expires_at=(now + timedelta(hours=s.horizon_hours)).isoformat(),
            order_id=fill.order_id, side=c.side,
        )
        with self.lock:
            self.state.positions[c.coin] = pos
            self._save()
        self._journal("short" if short else "buy", **asdict(pos), sentiment=c.sentiment.score, sim=c.sim.to_dict())
        self._notify(
            f"[{self.cfg.mode.upper()}] {'SHORTED' if short else 'BOUGHT'} {c.coin}: {fill.size:.8f} at {fill.price:,.4f} "
            f"for {fill.quote:.2f} {self.cfg.quote_currency}. TP {pos.take_profit_price:,.4f}, "
            f"SL {pos.stop_loss_price:,.4f}"
        )
        return pos

    # ---------------------------------------------------------------- loop
    def run_cycle(self, now: datetime | None = None) -> None:
        now = now or utcnow()
        local = now.astimezone(ZoneInfo(self.cfg.approval.timezone))
        log.info("--- cycle %s (%s) mode=%s ---", local.strftime("%Y-%m-%d %H:%M %Z"), now.isoformat(), self.cfg.mode)
        self.last_cycle_at = now.isoformat()
        prices = self.manage_exits(now)
        self.sell_into_strength(now, prices)
        self.try_enter(now, prices)

    def run_forever(self) -> None:
        """Look for new trades every cycle_minutes; check stop-loss/take-profit every exit_check_minutes."""
        last_cycle = 0.0
        while True:
            try:
                if time.time() - last_cycle >= self.cfg.cycle_minutes * 60:
                    last_cycle = time.time()
                    self.run_cycle()
                elif self.state.positions:
                    self.manage_exits(utcnow())
            except KeyboardInterrupt:
                raise
            except Exception:
                log.exception("Cycle failed; will retry")
            time.sleep(self.cfg.exit_check_minutes * 60)
