"""Public Coinbase market data (no API key needed)."""

from __future__ import annotations

import time

import numpy as np
import requests

BASE = "https://api.coinbase.com/api/v3/brokerage/market/products"
MAX_CANDLES = 300  # Coinbase allows up to 350 per request


class MarketData:
    def __init__(self, session: requests.Session | None = None):
        self.session = session or requests.Session()

    def _get(self, url: str, params: dict | None = None) -> dict:
        resp = self.session.get(url, params=params, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def hourly_closes(self, product_id: str, hours: int) -> np.ndarray:
        """Hourly close prices, oldest first."""
        end = int(time.time())
        start_all = end - hours * 3600
        candles: dict[int, float] = {}
        chunk_end = end
        while chunk_end > start_all:
            chunk_start = max(start_all, chunk_end - MAX_CANDLES * 3600)
            data = self._get(
                f"{BASE}/{product_id}/candles",
                {"start": str(chunk_start), "end": str(chunk_end), "granularity": "ONE_HOUR"},
            )
            for c in data.get("candles", []):
                candles[int(c["start"])] = float(c["close"])
            chunk_end = chunk_start
        if not candles:
            raise ValueError(f"No candles for {product_id}")
        return np.array([candles[k] for k in sorted(candles)], dtype=float)

    def products(self) -> list[dict]:
        """All spot products (public, no key)."""
        data = self._get(BASE, {"product_type": "SPOT", "limit": "1000"})
        return data.get("products", [])

    def price(self, product_id: str) -> float:
        data = self._get(f"{BASE}/{product_id}")
        return float(data["price"])
