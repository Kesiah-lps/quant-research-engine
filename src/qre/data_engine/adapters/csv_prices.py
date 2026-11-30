"""Import de prix depuis un CSV local (repli si une API est indisponible).

Colonnes attendues (insensibles à la casse) : date|timestamp, open, high, low, close[, volume, adj_close]
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from .base import OHLCV_SCHEMA

_ALIASES = {"date": "ts", "timestamp": "ts", "time": "ts", "adj close": "adj_close", "adjclose": "adj_close"}


def read_price_csv(path: Path | str, source: str | None = None) -> pd.DataFrame:
    path = Path(path)
    df = pd.read_csv(path, sep=None, engine="python")
    df.columns = [_ALIASES.get(c.strip().lower(), c.strip().lower()) for c in df.columns]
    missing = {"ts", "open", "high", "low", "close"} - set(df.columns)
    if missing:
        raise ValueError(f"{path.name} : colonnes manquantes {sorted(missing)}")
    for c in OHLCV_SCHEMA:
        if c not in df.columns:
            df[c] = None
    df["source"] = source or f"csv:{path.name}"
    df["is_final"] = 1
    return df[OHLCV_SCHEMA]
