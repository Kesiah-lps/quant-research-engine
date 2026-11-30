"""Service de conversion de devises vers la devise de reporting.

Règles (docs/DECISIONS.md) :
- source : taux de référence BCE (table fx_rate, base = devise de reporting) ;
- jour sans taux publié (week-end, férié) : dernier taux connu → conversion marquée « estimée » ;
- stablecoins USDT/USDC traités comme USD (hypothèse explicite).
"""
from __future__ import annotations

from datetime import date

import pandas as pd


class FxConverter:
    def __init__(self, conn, reporting: str = "EUR", stable_as_usd: tuple[str, ...] = ("USDT", "USDC")):
        self.reporting = reporting
        self.stable = set(stable_as_usd)
        df = pd.read_sql_query("SELECT date, quote, rate, source FROM fx_rate WHERE base = ?", conn,
                               params=[reporting])
        if df.empty:
            self.table = pd.DataFrame()
        else:
            df["date"] = pd.to_datetime(df["date"])
            self.table = df.pivot_table(index="date", columns="quote", values="rate", aggfunc="last").sort_index()
        self.sources = set(df["source"]) if not df.empty else set()

    def norm(self, ccy: str) -> str:
        return "USD" if ccy in self.stable else ccy

    def rate(self, ccy: str, on: date | str | pd.Timestamp) -> tuple[float, bool]:
        """Retourne (taux, exact) avec 1 reporting = taux × ccy. exact=False si taux reporté (ffill)."""
        ccy = self.norm(ccy)
        if ccy == self.reporting:
            return 1.0, True
        if self.table.empty or ccy not in self.table.columns:
            raise KeyError(f"aucun taux {self.reporting}/{ccy} disponible")
        ts = pd.Timestamp(on).tz_localize(None).normalize() if pd.Timestamp(on).tzinfo else pd.Timestamp(on).normalize()
        s = self.table[ccy].dropna()
        s = s[s.index <= ts]
        if s.empty:  # avant le premier taux : on prend le premier (estimé)
            first = self.table[ccy].dropna()
            if first.empty:
                raise KeyError(f"aucun taux {self.reporting}/{ccy}")
            return float(first.iloc[0]), False
        return float(s.iloc[-1]), bool(s.index[-1] == ts)

    def to_reporting(self, amount: float, ccy: str, on) -> float:
        r, _ = self.rate(ccy, on)
        return amount / r

    def daily(self, ccy: str, index: pd.DatetimeIndex) -> pd.Series:
        """Série de taux alignée sur un calendrier journalier (ffill)."""
        ccy = self.norm(ccy)
        idx = index.tz_localize(None) if index.tz is not None else index
        if ccy == self.reporting:
            return pd.Series(1.0, index=index)
        if self.table.empty or ccy not in self.table.columns:
            raise KeyError(f"aucun taux {self.reporting}/{ccy}")
        s = self.table[ccy].dropna()
        s = s.reindex(s.index.union(idx)).ffill().bfill().reindex(idx)
        s.index = index
        return s
