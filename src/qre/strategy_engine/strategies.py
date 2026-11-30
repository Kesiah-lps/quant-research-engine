"""Strategy / Decision Engine : transforme des estimations en décisions explicites et traçables.

Une prévision n'est pas une stratégie. Chaque stratégie produit, pour chaque date t, une exposition cible
(0 = neutre, 1 = 100 % investi, long uniquement, sans levier) calculée avec les seules données ≤ t,
accompagnée d'une justification et d'un contrôle de risque. L'exécution a lieu au plus tôt à t+1.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd


def expected_value(p_win: float, gain: float, loss: float, costs: float = 0.0) -> float:
    """E[X] = pG − (1−p)L − coûts. Une espérance estimée positive ne garantit aucun profit."""
    return p_win * gain - (1 - p_win) * loss - costs


@dataclass
class Decision:
    target_weight: pd.Series            # exposition cible décidée en t (info ≤ t)
    justification: pd.Series            # texte par date
    inputs: pd.DataFrame                # snapshot des variables utilisées
    risk_check: pd.Series               # autorisation / blocage


@dataclass
class Strategy:
    name: str = "base"
    version: str = "1.0"
    max_weight: float = 1.0
    params: dict = field(default_factory=dict)

    def decide(self, bars: pd.DataFrame) -> Decision:
        raise NotImplementedError

    def _risk(self, w: pd.Series, vol: pd.Series | None = None, vol_cap: float | None = None) -> tuple[pd.Series, pd.Series]:
        chk = pd.Series("autorisé", index=w.index, dtype=object)
        over = w > self.max_weight
        chk[over] = f"plafonné à {self.max_weight:.0%} (exposition max)"
        w = w.clip(0, self.max_weight)
        if vol is not None and vol_cap is not None:
            blocked = vol > vol_cap
            chk[blocked & (w > 0)] = f"bloqué : volatilité > {vol_cap:.0%}"
            w = w.where(~blocked, 0.0)
        return w.fillna(0.0), chk

    @property
    def full_version(self) -> str:
        """Version + empreinte des paramètres : deux paramétrages différents ne se confondent jamais."""
        import hashlib, json
        h = hashlib.sha1(json.dumps(self.params, sort_keys=True).encode()).hexdigest()[:6]
        return f"{self.version}+{h}"

    def describe(self) -> str:
        return f"{self.name} v{self.version} {self.params}"


@dataclass
class BuyAndHold(Strategy):
    name: str = "buy_and_hold"

    def decide(self, bars):
        w = pd.Series(1.0, index=bars.index)
        w, chk = self._risk(w)
        return Decision(w, pd.Series("benchmark : exposition constante 100 %", index=bars.index),
                        pd.DataFrame({"close": bars["close"]}), chk)


@dataclass
class SMACrossover(Strategy):
    name: str = "sma_crossover"
    fast: int = 20
    slow: int = 100

    def __post_init__(self):
        self.params = {"fast": self.fast, "slow": self.slow}

    def decide(self, bars):
        c = bars["close"]
        f, s = c.rolling(self.fast).mean(), c.rolling(self.slow).mean()
        w = (f > s).astype(float).where(s.notna(), 0.0)
        just = np.where(s.isna(), "historique insuffisant",
                        np.where(f > s, f"SMA{self.fast} > SMA{self.slow} : tendance haussière → investi",
                                 f"SMA{self.fast} ≤ SMA{self.slow} → neutre"))
        w, chk = self._risk(w)
        return Decision(w, pd.Series(just, index=bars.index),
                        pd.DataFrame({"close": c, f"sma{self.fast}": f, f"sma{self.slow}": s}), chk)


@dataclass
class TimeSeriesMomentum(Strategy):
    """Momentum série temporelle : investi si le rendement sur `lookback` jours (hors dernier `skip`) > 0,
    avec un filtre de volatilité extrême."""
    name: str = "ts_momentum"
    lookback: int = 90
    skip: int = 5
    vol_cap: float = 1.5

    def __post_init__(self):
        self.params = {"lookback": self.lookback, "skip": self.skip, "vol_cap": self.vol_cap}

    def decide(self, bars):
        c = bars["close"]
        mom = c.shift(self.skip) / c.shift(self.lookback) - 1
        r = np.log(c / c.shift(1))
        ppy = 365 if np.mean(bars.index.dayofweek >= 5) > 0.2 else 252
        vol = r.rolling(22).std() * np.sqrt(ppy)
        w = (mom > 0).astype(float).where(mom.notna(), 0.0)
        just = np.where(mom.isna(), "historique insuffisant",
                        np.where(mom > 0, "momentum positif → investi", "momentum négatif → neutre"))
        w, chk = self._risk(w, vol, self.vol_cap)
        return Decision(w, pd.Series(just, index=bars.index),
                        pd.DataFrame({"close": c, "momentum": mom, "vol_ann": vol}), chk)


@dataclass
class VolatilityTarget(Strategy):
    """Exposition = min(max_weight, vol cible / vol prévue EWMA). Réduit l'exposition quand le risque monte."""
    name: str = "vol_target"
    target_vol: float = 0.30
    lam: float = 0.94

    def __post_init__(self):
        self.params = {"target_vol": self.target_vol, "lambda": self.lam}

    def decide(self, bars):
        c = bars["close"]
        r = np.log(c / c.shift(1))
        ppy = 365 if np.mean(bars.index.dayofweek >= 5) > 0.2 else 252
        ew_var = (r ** 2).ewm(alpha=1 - self.lam, adjust=False, min_periods=30).mean()
        vol = np.sqrt(ew_var * ppy)
        w = (self.target_vol / vol).where(vol > 0)
        just = [f"vol prévue {v:.0%} → exposition {min(x, self.max_weight):.0%}" if pd.notna(v) and pd.notna(x)
                else "historique insuffisant" for v, x in zip(vol, w)]
        w, chk = self._risk(w.fillna(0.0))
        return Decision(w, pd.Series(just, index=bars.index), pd.DataFrame({"close": c, "vol_ewma_ann": vol}), chk)


STRATEGIES = {"buy_and_hold": BuyAndHold, "sma_crossover": SMACrossover, "ts_momentum": TimeSeriesMomentum,
              "vol_target": VolatilityTarget}


def build(name: str, **params) -> Strategy:
    return STRATEGIES[name](**params)
