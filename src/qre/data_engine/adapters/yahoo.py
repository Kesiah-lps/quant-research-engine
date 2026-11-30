"""Adaptateur Yahoo Finance (endpoint chart v8, non officiel, sans clé) pour actions et ETF.

Limites documentées : API non contractuelle, données parfois différées (≥15 min) et susceptibles de
changer. Fournit close brut + adjclose (ajusté splits/dividendes) + événements dividendes/splits.
En cas d'indisponibilité, utiliser l'import CSV (adapters/csv_prices.py).
"""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from .base import PriceAdapter, SourceError, http_get_json

BASE_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
_INTERVAL_MAP = {"1d": "1d", "1h": "60m", "1w": "1wk", "15m": "15m", "5m": "5m", "1m": "1m"}


def parse_chart(payload: dict, now: datetime | None = None) -> tuple[pd.DataFrame, dict]:
    res = (payload.get("chart") or {}).get("result")
    err = (payload.get("chart") or {}).get("error")
    if err or not res:
        raise SourceError(f"Yahoo : réponse vide ou erreur {err}")
    r = res[0]
    meta = r.get("meta", {})
    ts = r.get("timestamp") or []
    q = (r.get("indicators", {}).get("quote") or [{}])[0]
    adj = ((r.get("indicators", {}).get("adjclose") or [{}])[0]).get("adjclose")
    gmtoffset = int(meta.get("gmtoffset", 0))
    rows = []
    for i, t in enumerate(ts):
        # bougies journalières : on date par le jour de cotation local, minuit UTC
        local = datetime.fromtimestamp(t + gmtoffset, tz=timezone.utc)
        day = local.strftime("%Y-%m-%dT00:00:00Z")
        rows.append({
            "ts": day, "open": q.get("open", [None])[i], "high": q.get("high", [None])[i],
            "low": q.get("low", [None])[i], "close": q.get("close", [None])[i],
            "volume": q.get("volume", [None])[i], "adj_close": adj[i] if adj else None,
            "source": "yahoo", "is_final": 1,
        })
    df = pd.DataFrame(rows, columns=PriceAdapter.empty().columns)
    events = r.get("events", {}) or {}
    info = {
        "currency": meta.get("currency"),
        "exchange": meta.get("exchangeName"),
        "name": meta.get("longName") or meta.get("shortName"),
        "dividends": [{"date": datetime.fromtimestamp(int(k), tz=timezone.utc).date().isoformat(),
                       "amount": v.get("amount")} for k, v in (events.get("dividends") or {}).items()],
        "splits": [{"date": datetime.fromtimestamp(int(k), tz=timezone.utc).date().isoformat(),
                    "ratio": v.get("numerator", 1) / max(v.get("denominator", 1), 1)}
                   for k, v in (events.get("splits") or {}).items()],
    }
    return df, info


class YahooAdapter(PriceAdapter):
    name = "yahoo"
    calendar = "exchange"

    def __init__(self, timeout: float = 20, retries: int = 3):
        self.timeout, self.retries = timeout, retries
        self.last_info: dict = {}

    def fetch_ohlcv(self, symbol: str, interval: str, start: datetime, end: datetime) -> pd.DataFrame:
        payload = http_get_json(
            BASE_URL.format(symbol=symbol),
            {"period1": int(start.timestamp()), "period2": int(end.timestamp()),
             "interval": _INTERVAL_MAP.get(interval, "1d"), "events": "div,split", "includeAdjustedClose": "true"},
            timeout=self.timeout, retries=self.retries,
            headers={"User-Agent": "Mozilla/5.0 (QRE personal research)"},
        )
        df, self.last_info = parse_chart(payload)
        return df
