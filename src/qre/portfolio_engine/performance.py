"""Performance : TWR (neutralise les apports/retraits) et MWR/IRR (tient compte de leur calendrier).

Convention TWR journalière : un flux externe du jour t est supposé disponible en début de journée,
  r_t = V_t / (V_{t-1} + F_t) − 1,  TWR = Π(1 + r_t) − 1.
Exemple du cahier des charges : 1 000 € → dépôt 200 € → 1 230 € : la hausse liée au marché est 30 €,
  r = 1230 / (1000 + 200) − 1 = 2,5 %.
"""
from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd
from scipy.optimize import brentq


def twr_daily_returns(values: pd.Series, flows: pd.Series) -> pd.Series:
    v = values.astype(float)
    f = flows.reindex(v.index).fillna(0.0).astype(float)
    base = v.shift(1) + f
    r = v / base - 1
    r[(base <= 0) | base.isna()] = np.nan
    return r.iloc[1:].fillna(0.0)


def twr(values: pd.Series, flows: pd.Series) -> float:
    r = twr_daily_returns(values, flows)
    return float((1 + r).prod() - 1) if len(r) else 0.0


def period_returns(daily: pd.Series, freq: str = "ME") -> pd.Series:
    """Chaînage des rendements journaliers par période (ME = mois, YE = année)."""
    if daily.empty:
        return daily
    idx = daily.index.tz_localize(None) if daily.index.tz is not None else daily.index
    s = pd.Series(daily.values, index=idx)
    return s.groupby(pd.Grouper(freq=freq)).apply(lambda x: (1 + x).prod() - 1)


def xnpv(rate: float, cashflows: list[tuple[datetime, float]]) -> float:
    t0 = cashflows[0][0]
    return sum(cf / (1 + rate) ** ((t - t0).days / 365.25) for t, cf in cashflows)


def xirr(cashflows: list[tuple[datetime, float]]) -> float | None:
    """IRR annualisé de flux datés (perspective investisseur : apport < 0, retrait/valeur finale > 0)."""
    cfs = sorted([(pd.Timestamp(t).to_pydatetime(), float(v)) for t, v in cashflows if abs(v) > 1e-12])
    if len(cfs) < 2 or not (any(v < 0 for _, v in cfs) and any(v > 0 for _, v in cfs)):
        return None
    try:
        return float(brentq(lambda r: xnpv(r, cfs), -0.9999, 100.0, maxiter=500))
    except ValueError:
        return None


def mwr(values: pd.Series, flows: pd.Series) -> float | None:
    """MWR sur la période de la série : valeur initiale = apport, flux externes, valeur finale = retrait."""
    if values.empty:
        return None
    cfs = [(values.index[0], -float(values.iloc[0]))] if values.iloc[0] > 0 else []
    f = flows.reindex(values.index).fillna(0.0)
    for t, x in f.iloc[1:].items():
        if x:
            cfs.append((t, -float(x)))
    if not cfs and values.iloc[0] == 0:  # portefeuille démarré par un dépôt le premier jour
        x = float(f.iloc[0])
        if x:
            cfs.append((values.index[0], -x))
    cfs.append((values.index[-1], float(values.iloc[-1])))
    return xirr(cfs)


def drawdown(values: pd.Series) -> pd.Series:
    """DD_t = V_t / max(V_0..V_t) − 1."""
    peak = values.cummax()
    return values / peak - 1


def summarize(values: pd.Series, flows: pd.Series, periods_per_year: int = 365) -> dict:
    r = twr_daily_returns(values, flows)
    idx = (1 + r).cumprod()
    years = max((values.index[-1] - values.index[0]).days / 365.25, 1e-9) if len(values) > 1 else np.nan
    total = float(idx.iloc[-1] - 1) if len(idx) else 0.0
    return {
        "twr_total": total,
        "twr_annualized": (1 + total) ** (1 / years) - 1 if years and years >= 1 else None,
        "mwr_annualized": mwr(values, flows),
        "volatility_annualized": float(r.std(ddof=1) * np.sqrt(periods_per_year)) if len(r) > 2 else None,
        "max_drawdown": float(drawdown(idx).min()) if len(idx) else None,
        "years": years,
    }
