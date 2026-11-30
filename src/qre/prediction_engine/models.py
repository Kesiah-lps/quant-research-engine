"""Modèles : baselines d'abord, puis modèles plus riches (doc. technique §7.2).

Interface commune : fit(X_train, y_train) puis predict(X_test) — X ne contient que de l'information passée.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize


class Model:
    name = "base"
    version = "1.0"
    kind = "return"

    def params(self) -> dict:
        return {}

    def fit(self, X: pd.DataFrame, y: pd.Series):
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        raise NotImplementedError


# ------------------------------------------------------------------ rendements
class ZeroReturn(Model):
    name, kind = "naive_zero", "return"

    def predict(self, X):
        return np.zeros(len(X))


class HistoricalMean(Model):
    name, kind = "historical_mean", "return"

    def fit(self, X, y):
        self.mu = float(y.mean()); return self

    def predict(self, X):
        return np.full(len(X), self.mu)


class LinearReturn(Model):
    name, kind = "ridge_regression", "return"

    def __init__(self, alpha: float = 1.0, cols: list[str] | None = None):
        self.alpha = alpha
        self.cols = cols or ["r_lag1", "r_lag2", "r_lag5", "mom_20", "vol_22", "dist_sma50"]

    def params(self):
        return {"alpha": self.alpha, "features": self.cols}

    def fit(self, X, y):
        from sklearn.linear_model import Ridge
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
        # le scaler est ajusté sur le TRAIN uniquement (pas de data leakage)
        self.m = make_pipeline(StandardScaler(), Ridge(alpha=self.alpha)).fit(X[self.cols], y)
        return self

    def predict(self, X):
        return self.m.predict(X[self.cols])


class ARReturn(Model):
    """AR(p) sur les rendements (cas particulier d'ARIMA(p,0,0) — rendements ≈ stationnaires)."""
    name, kind = "ar", "return"

    def __init__(self, p: int = 2):
        self.p = p

    def params(self):
        return {"p": self.p}

    def fit(self, X, y):
        cols = [f"r_lag{k}" for k in (1, 2, 3, 5)][: self.p]
        self.cols = cols
        A = np.c_[np.ones(len(X)), X[cols].values]
        self.beta = np.linalg.lstsq(A, y.values, rcond=None)[0]
        return self

    def predict(self, X):
        return np.c_[np.ones(len(X)), X[self.cols].values] @ self.beta


# ------------------------------------------------------------------ direction (probabilités)
class BaseRateDirection(Model):
    name, kind = "base_rate", "direction"

    def fit(self, X, y):
        self.p = float(np.clip(y.mean(), 0.01, 0.99)); return self

    def predict(self, X):
        return np.full(len(X), self.p)


class LogisticDirection(Model):
    name, kind = "logistic", "direction"

    def __init__(self, C: float = 0.5, cols: list[str] | None = None):
        self.C = C
        self.cols = cols or ["r_lag1", "r_lag2", "mom_20", "vol_22", "dist_sma50"]

    def params(self):
        return {"C": self.C, "features": self.cols}

    def fit(self, X, y):
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
        if y.nunique() < 2:
            self.const = float(y.iloc[0]); self.m = None; return self
        self.m = make_pipeline(StandardScaler(), LogisticRegression(C=self.C, max_iter=500)).fit(X[self.cols], y)
        return self

    def predict(self, X):
        if self.m is None:
            return np.full(len(X), self.const)
        return self.m.predict_proba(X[self.cols])[:, 1]


# ------------------------------------------------------------------ variance
class RollingVariance(Model):
    name, kind = "rolling_variance", "variance"

    def __init__(self, window: int = 22):
        self.window = window

    def params(self):
        return {"window": self.window}

    def predict(self, X):
        col = "rv_m" if self.window == 22 else "rv_w"
        return X[col].values


class EWMAVariance(Model):
    """RiskMetrics : σ²_{t+1} = λσ²_t + (1−λ) r²_t ; l'état est reconstruit à partir du passé seul."""
    name, kind = "ewma_riskmetrics", "variance"

    def __init__(self, lam: float = 0.94):
        self.lam = lam

    def params(self):
        return {"lambda": self.lam}

    def fit(self, X, y):
        self._train_r2 = X["rv_d"]; return self

    def predict(self, X):
        r2 = pd.concat([self._train_r2, X["rv_d"]])
        r2 = r2[~r2.index.duplicated(keep="last")]
        ew = r2.ewm(alpha=1 - self.lam, adjust=False).mean()
        return ew.reindex(X.index).values


def garch11_fit(r: np.ndarray) -> dict:
    """GARCH(1,1) par maximum de vraisemblance gaussienne (quasi-MV), contrainte α+β<1."""
    r = np.asarray(r, float) - np.mean(r)
    v0 = np.var(r)

    def nll(th):
        w, a, b = th
        if w <= 0 or a < 0 or b < 0 or a + b >= 0.999:
            return 1e10
        h = np.empty_like(r); h[0] = v0
        for t in range(1, len(r)):
            h[t] = w + a * r[t - 1] ** 2 + b * h[t - 1]
        return 0.5 * np.sum(np.log(h) + r ** 2 / h)

    res = minimize(nll, x0=[v0 * 0.05, 0.08, 0.88], method="Nelder-Mead",
                   options={"maxiter": 3000, "xatol": 1e-10, "fatol": 1e-8})
    w, a, b = res.x
    return {"omega": float(w), "alpha": float(a), "beta": float(b), "persistence": float(a + b),
            "long_run_var": float(w / (1 - a - b)) if a + b < 1 else None, "converged": bool(res.success),
            "mean": float(np.mean(r))}


class GARCH11(Model):
    name, kind = "garch11", "variance"

    def params(self):
        return getattr(self, "theta", {})

    def fit(self, X, y):
        self.theta = garch11_fit(X["r_lag1"].values)
        self._train = X["r_lag1"]
        return self

    def predict(self, X):
        w, a, b = self.theta["omega"], self.theta["alpha"], self.theta["beta"]
        r = pd.concat([self._train, X["r_lag1"]])
        r = r[~r.index.duplicated(keep="last")].values - self.theta["mean"]
        h = np.empty(len(r)); h[0] = np.var(r)
        for t in range(1, len(r)):
            h[t] = w + a * r[t - 1] ** 2 + b * h[t - 1]
        # prévision de t+1 faite en t : w + a r_t² + b h_t
        h_next = w + a * r ** 2 + b * h
        return h_next[-len(X):]


class HARRV(Model):
    """HAR-RV (Corsi 2009) : RV_{t+1} = β0 + βd RV_d + βw RV_w + βm RV_m (proxy RV = r² journalier)."""
    name, kind = "har_rv", "variance"

    def fit(self, X, y):
        A = np.c_[np.ones(len(X)), X[["rv_d", "rv_w", "rv_m"]].values]
        self.beta = np.linalg.lstsq(A, y.values, rcond=None)[0]
        return self

    def params(self):
        return {"beta": [float(b) for b in getattr(self, "beta", [])]}

    def predict(self, X):
        p = np.c_[np.ones(len(X)), X[["rv_d", "rv_w", "rv_m"]].values] @ self.beta
        return np.maximum(p, 1e-12)


MODELS = {
    "return": [ZeroReturn, HistoricalMean, ARReturn, LinearReturn],
    "direction": [BaseRateDirection, LogisticDirection],
    "variance": [RollingVariance, EWMAVariance, GARCH11, HARRV],
}
BASELINE = {"return": "naive_zero", "direction": "base_rate", "variance": "rolling_variance"}
