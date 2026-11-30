"""Adaptateur Binance — endpoint public /api/v3/klines (aucune clé, lecture seule).

Doc : https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints
Limite : 1000 bougies par appel ; poids d'appel limité → pagination avec pause.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

import pandas as pd

from .base import PriceAdapter, SourceError, http_get_json

BASE_URL = "https://api.binance.com/api/v3/klines"
# miroir public officiel des données de marché, utilisé si l'endpoint principal est indisponible ou restreint
FALLBACK_URL = "https://data-api.binance.vision/api/v3/klines"
INTERVALS = {"1m", "5m", "15m", "1h", "4h", "1d", "1w"}


def parse_klines(payload: list, now_ms: int | None = None) -> pd.DataFrame:
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    rows = []
    for k in payload:
        open_time, o, h, l, c, v, close_time = k[0], k[1], k[2], k[3], k[4], k[5], k[6]
        rows.append({
            "ts": datetime.fromtimestamp(open_time / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "open": o, "high": h, "low": l, "close": c, "volume": v, "adj_close": None,
            "source": "binance", "is_final": int(close_time < now_ms),
        })
    return pd.DataFrame(rows, columns=PriceAdapter.empty().columns)


class BinanceAdapter(PriceAdapter):
    name = "binance"
    calendar = "24/7"

    def __init__(self, timeout: float = 20, retries: int = 3, pause_s: float = 0.25):
        self.timeout, self.retries, self.pause_s = timeout, retries, pause_s
        self.url = BASE_URL

    def fetch_ohlcv(self, symbol: str, interval: str, start: datetime, end: datetime) -> pd.DataFrame:
        if interval not in INTERVALS:
            raise ValueError(f"intervalle non supporté par Binance : {interval}")
        start_ms, end_ms = int(start.timestamp() * 1000), int(end.timestamp() * 1000)
        frames = []
        while start_ms < end_ms:
            params = {"symbol": symbol, "interval": interval, "startTime": start_ms, "endTime": end_ms, "limit": 1000}
            try:
                payload = http_get_json(self.url, params, timeout=self.timeout, retries=self.retries)
            except SourceError:
                if self.url == FALLBACK_URL:
                    raise
                self.url = FALLBACK_URL
                payload = http_get_json(self.url, params, timeout=self.timeout, retries=self.retries)
            if not payload:
                break
            frames.append(parse_klines(payload))
            next_start = int(payload[-1][0]) + 1
            if next_start <= start_ms or len(payload) < 1000:
                break
            start_ms = next_start
            time.sleep(self.pause_s)
        return pd.concat(frames, ignore_index=True) if frames else self.empty()
