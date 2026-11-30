"""Taux de change de référence BCE via Frankfurter (sans clé).

Convention interne : fx_rate(base='EUR', quote='USD', rate=1.08) signifie 1 EUR = 1,08 USD.
Pour convertir un montant en USD vers EUR : montant / rate.
Les taux BCE sont publiés les jours ouvrés (~16h CET) : week-ends/fériés → dernier taux connu (statut estimé).
"""
from __future__ import annotations

from datetime import date

import pandas as pd

from .base import SourceError, http_get_json

URLS = ["https://api.frankfurter.dev/v1/{start}..{end}", "https://api.frankfurter.app/{start}..{end}"]


def parse_frankfurter(payload: dict) -> pd.DataFrame:
    base = payload.get("base", "EUR")
    rows = []
    for d, rates in (payload.get("rates") or {}).items():
        for quote, rate in rates.items():
            rows.append({"date": d, "base": base, "quote": quote, "rate": float(rate)})
    return pd.DataFrame(rows, columns=["date", "base", "quote", "rate"])


def fetch_fx(start: date, end: date, base: str = "EUR", quotes: list[str] | None = None,
             timeout: float = 20, retries: int = 3) -> pd.DataFrame:
    params = {"from": base}
    if quotes:
        params["to"] = ",".join(quotes)
    last = None
    for url in URLS:
        try:
            return parse_frankfurter(http_get_json(url.format(start=start.isoformat(), end=end.isoformat()),
                                                   params, timeout=timeout, retries=retries))
        except SourceError as e:
            last = e
    raise SourceError(f"FX indisponible : {last}")
