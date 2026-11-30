"""Construction de jeux de données sans look-ahead.

Règle : la ligne datée t ne contient QUE des variables calculées avec des prix ≤ t ;
la cible est le rendement (ou la variance, ou la direction) de t → t+h.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class TargetSpec:
    instrument: str
    kind: str = "return"        # return | direction | variance
    horizon: int = 1            # en périodes
    frequency: str = "1d"

    def describe(self) -> str:
        what = {"return": "rendement log", "direction": "probabilité de hausse",
                "variance": "variance réalisée (r²)"}[self.kind]
        return f"{what} de {self.instrument} à horizon {self.horizon} × {self.frequency}"


def features(close: pd.Series) -> pd.DataFrame:
    r = np.log(close / close.shift(1))
    f = pd.DataFrame(index=close.index)
    for k in (1, 2, 3, 5):
        f[f"r_lag{k}"] = r.shift(k - 1)          # r_lag1 = rendement de t-1 → t (connu en t)
    f["mom_20"] = np.log(close / close.shift(20))
    f["vol_5"] = r.rolling(5).std()
    f["vol_22"] = r.rolling(22).std()
    f["dist_sma50"] = close / close.rolling(50).mean() - 1
    f["rv_d"] = r ** 2
    f["rv_w"] = (r ** 2).rolling(5).mean()
    f["rv_m"] = (r ** 2).rolling(22).mean()
    return f


def make_dataset(close: pd.Series, spec: TargetSpec) -> tuple[pd.DataFrame, pd.Series]:
    close = close.dropna().astype(float)
    r = np.log(close / close.shift(1))
    X = features(close)
    fwd = r.rolling(spec.horizon).sum().shift(-spec.horizon)  # Σ r_{t+1..t+h}
    if spec.kind == "return":
        y = fwd
    elif spec.kind == "direction":
        y = (fwd > 0).astype(float).where(fwd.notna())
    elif spec.kind == "variance":
        y = (r ** 2).rolling(spec.horizon).sum().shift(-spec.horizon)
    else:
        raise ValueError(spec.kind)
    d = pd.concat([X, y.rename("y")], axis=1).dropna()
    return d.drop(columns="y"), d["y"]


def assert_no_lookahead(close: pd.Series, spec: TargetSpec, at: int = -50) -> bool:
    """Test : modifier les prix APRÈS t ne doit pas changer les variables de la ligne t."""
    X1, _ = make_dataset(close, spec)
    t = X1.index[at]
    c2 = close.copy()
    c2.loc[c2.index > t] *= 1.5
    X2 = features(c2)
    return bool(np.allclose(X1.loc[t].values, X2.loc[t, X1.columns].values, equal_nan=True))
