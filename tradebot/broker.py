"""Brokers: PaperBroker (fake money, real prices) and CoinbaseBroker (real money)."""

from __future__ import annotations

import logging
import os
import time
import uuid
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from .market import MarketData

log = logging.getLogger(__name__)

LIVE_CONFIRM_ENV = "TRADEBOT_LIVE_CONFIRMED"


@dataclass
class Fill:
    order_id: str
    size: float  # base currency amount (e.g. BTC)
    price: float  # average fill price
    quote: float  # quote currency spent (buy, incl. fees) or received (sell, after fees)
    fees: float


class PaperBroker:
    """Simulated trading at live Coinbase prices. No API key needed."""

    def __init__(self, market: MarketData, fee_pct_per_side: float):
        self.market = market
        self.fee = fee_pct_per_side / 100

    def price(self, product_id: str) -> float:
        return self.market.price(product_id)

    def buy(self, product_id: str, quote_amount: float) -> Fill:
        price = self.price(product_id)
        fees = quote_amount * self.fee / (1 + self.fee)
        size = (quote_amount - fees) / price
        return Fill(f"paper-{uuid.uuid4().hex[:12]}", size, price, quote_amount, fees)

    def sell(self, product_id: str, size: float) -> Fill:
        price = self.price(product_id)
        gross = size * price
        fees = gross * self.fee
        return Fill(f"paper-{uuid.uuid4().hex[:12]}", size, price, gross - fees, fees)

    def cover(self, product_id: str, size: float, entry_price: float) -> Fill:
        """Close a paper short: keep the stake plus (entry - now) per coin, minus the fee."""
        price = self.price(product_id)
        fees = size * price * self.fee
        return Fill(f"paper-{uuid.uuid4().hex[:12]}", size, price, size * (2 * entry_price - price) - fees, fees)


class CoinbaseBroker:
    """Real orders through the official Coinbase Advanced Trade API.

    Needs COINBASE_API_KEY and COINBASE_API_SECRET in the environment, AND
    TRADEBOT_LIVE_CONFIRMED=yes as a second safety switch.
    """

    def __init__(self, market: MarketData):
        if os.getenv(LIVE_CONFIRM_ENV, "").lower() != "yes":
            raise RuntimeError(
                f"Live trading needs {LIVE_CONFIRM_ENV}=yes in the environment as a safety switch."
            )
        key, secret = os.getenv("COINBASE_API_KEY"), os.getenv("COINBASE_API_SECRET")
        if secret and "\\n" in secret:  # key pasted on one line with \n escapes (as in the downloaded JSON)
            secret = secret.replace("\\n", "\n")
        if not key or not secret:
            raise RuntimeError("COINBASE_API_KEY and COINBASE_API_SECRET must be set for live mode.")
        from coinbase.rest import RESTClient  # imported lazily: not needed for paper mode

        self.client = RESTClient(api_key=key, api_secret=secret)
        self.market = market
        self._increments: dict[str, Decimal] = {}

    def price(self, product_id: str) -> float:
        return self.market.price(product_id)

    def balances(self) -> dict[str, float]:
        """Available balance per currency on the Coinbase account (non-zero only)."""
        out: dict[str, float] = {}
        cursor = None
        while True:
            data = self.client.get_accounts(limit=250, cursor=cursor).to_dict()
            for acc in data.get("accounts", []):
                val = float((acc.get("available_balance") or {}).get("value") or 0)
                if val:
                    out[acc["currency"]] = out.get(acc["currency"], 0) + val
            if not data.get("has_next"):
                return out
            cursor = data.get("cursor")

    def _wait_filled(self, order_id: str, timeout_s: float = 30) -> dict:
        deadline = time.time() + timeout_s
        while True:
            order = self.client.get_order(order_id=order_id).to_dict()["order"]
            if order.get("status") in ("FILLED", "CANCELLED", "EXPIRED", "FAILED"):
                return order
            if time.time() > deadline:
                raise TimeoutError(f"Order {order_id} not filled after {timeout_s}s: {order.get('status')}")
            time.sleep(1)

    def _place(self, resp) -> dict:
        data = resp.to_dict()
        if not data.get("success"):
            raise RuntimeError(f"Order rejected: {data.get('failure_reason') or data.get('error_response')}")
        order_id = data.get("order_id") or data["success_response"]["order_id"]
        order = self._wait_filled(order_id)
        if order.get("status") != "FILLED":
            raise RuntimeError(f"Order {order_id} ended as {order.get('status')}")
        return order

    def buy(self, product_id: str, quote_amount: float) -> Fill:
        resp = self.client.market_order_buy(
            client_order_id=str(uuid.uuid4()),
            product_id=product_id,
            quote_size=f"{quote_amount:.2f}",
        )
        o = self._place(resp)
        fees = float(o.get("total_fees") or 0)
        return Fill(
            order_id=o["order_id"],
            size=float(o["filled_size"]),
            price=float(o["average_filled_price"]),
            quote=float(o.get("filled_value") or 0) + fees,
            fees=fees,
        )

    def _round_size(self, product_id: str, size: float) -> str:
        if product_id not in self._increments:
            prod = self.client.get_product(product_id).to_dict()
            self._increments[product_id] = Decimal(prod["base_increment"])
        inc = self._increments[product_id]
        return str(Decimal(str(size)).quantize(inc, rounding=ROUND_DOWN))

    def sell(self, product_id: str, size: float) -> Fill:
        resp = self.client.market_order_sell(
            client_order_id=str(uuid.uuid4()),
            product_id=product_id,
            base_size=self._round_size(product_id, size),
        )
        o = self._place(resp)
        fees = float(o.get("total_fees") or 0)
        return Fill(
            order_id=o["order_id"],
            size=float(o["filled_size"]),
            price=float(o["average_filled_price"]),
            quote=float(o.get("filled_value") or 0) - fees,
            fees=fees,
        )
