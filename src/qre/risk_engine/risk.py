"""Risk Engine : drawdown, VaR, Expected Shortfall, concentration, stress tests (doc. technique §9).

Toute mesure est renvoyée avec son niveau, son horizon, sa méthode et son échantillon.
Ce sont des descriptions statistiques du passé ou de scénarios — jamais des limites garanties.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats as sps


def drawdown_series(values: pd.Series) -> pd.Series:
    """M_t = max(V_0..V_t) ; DD_t = V_t / M_t − 1."""
    return values / values.cummax() - 1


def max_drawdown(values: pd.Series) -> dict:
    dd = drawdown_series(values)
    if dd.empty:
        return {"max_drawdown": None}
    trough = dd.idxmin()
    peak = values.loc[:trough].idxmax()
    after = values.loc[trough:]
    rec = after[after >= values.loc[peak]]
    return {"max_drawdown": float(dd.min()), "peak": peak, "trough": trough,
            "recovery": rec.index[0] if len(rec) else None, "current_drawdown": float(dd.iloc[-1])}


def var_es(returns: pd.Series, level: float = 0.95, horizon: int = 1, method: str = "historical",
           value: float | None = None) -> dict:
    """VaR et ES exprimées en perte positive (fraction ; en devise si value fourni).

    historical : quantile empirique ; parametric : normale ; student : loi t ajustée ;
    cornish-fisher : quantile corrigé de l'asymétrie et de la kurtosis.
    Horizon > 1 : mise à l'échelle √h (hypothèse i.i.d., signalée).
    """
    r = returns.dropna()
    a = 1 - level
    if len(r) < 30:
        raise ValueError("échantillon trop court pour une VaR (< 30 observations)")
    if method == "historical":
        q = float(np.quantile(r, a))
        es = float(r[r <= q].mean())
    elif method == "parametric":
        mu, sd = r.mean(), r.std(ddof=1)
        z = sps.norm.ppf(a)
        q = float(mu + z * sd)
        es = float(mu - sd * sps.norm.pdf(z) / a)
    elif method == "student":
        df_, loc, sc = sps.t.fit(r)
        t = sps.t.ppf(a, df_)
        q = float(loc + sc * t)
        es = float(loc - sc * (sps.t.pdf(t, df_) / a) * (df_ + t ** 2) / (df_ - 1))
    elif method == "cornish-fisher":
        mu, sd = r.mean(), r.std(ddof=1)
        s, k = sps.skew(r), sps.kurtosis(r)
        z = sps.norm.ppf(a)
        zc = z + (z ** 2 - 1) * s / 6 + (z ** 3 - 3 * z) * k / 24 - (2 * z ** 3 - 5 * z) * s ** 2 / 36
        q = float(mu + zc * sd)
        es = float(r[r <= q].mean()) if (r <= q).any() else q
    else:
        raise ValueError(f"méthode inconnue : {method}")
    scale = np.sqrt(horizon)
    out = {"level": level, "horizon_days": horizon, "method": method, "n_obs": len(r),
           "sample_start": str(r.index.min().date()), "sample_end": str(r.index.max().date()),
           "var": -q * scale, "es": -es * scale,
           "note": "mise à l'échelle √h (hypothèse i.i.d.)" if horizon > 1 else ""}
    if value is not None:
        out["var_amount"], out["es_amount"] = out["var"] * value, out["es"] * value
    return out


def var_backtest(returns: pd.Series, level: float = 0.95, window: int = 250) -> dict:
    """Test de Kupiec : la fréquence des dépassements de VaR historique glissante est-elle cohérente ?"""
    r = returns.dropna()
    var = -r.rolling(window).quantile(1 - level).shift(1)
    m = var.notna()
    exc = (r[m] < -var[m])
    n, x = int(m.sum()), int(exc.sum())
    p = 1 - level
    if n == 0:
        return {"n": 0}
    phat = x / n
    def ll(pp):
        pp = min(max(pp, 1e-12), 1 - 1e-12)
        return (n - x) * np.log(1 - pp) + x * np.log(pp)
    lr = -2 * (ll(p) - ll(phat))
    return {"n": n, "exceedances": x, "expected": n * p, "rate": phat, "kupiec_lr": float(lr),
            "p_value": float(1 - sps.chi2.cdf(lr, 1))}


def concentration(weights: pd.Series, normalize: bool = True) -> dict:
    """Poids = valeur actif / valeur totale ; HHI = Σ w² (sur les poids renormalisés des actifs risqués) ;
    nombre effectif = 1 / HHI. normalize=False : poids max/top 3 exprimés en part du TOTAL (cash inclus)."""
    w = weights.dropna()
    w = w[w > 0]
    if w.empty:
        return {}
    wn = w / w.sum()
    hhi = float((wn ** 2).sum())
    if normalize:
        w = wn
    return {"hhi": hhi, "effective_n": 1 / hhi, "max_weight": float(w.max()), "max_weight_asset": w.idxmax(),
            "top3_weight": float(w.nlargest(3).sum())}


DEFAULT_SCENARIOS = {
    "Krach crypto (−50 % crypto)": {"crypto": -0.50},
    "Krach actions (−30 % actions/ETF)": {"equity": -0.30, "etf": -0.30},
    "Crise généralisée (2008/2020)": {"crypto": -0.60, "equity": -0.35, "etf": -0.35},
    "USD −10 % vs EUR": {"fx:USD": -0.10},
    "Rebond (+20 % partout)": {"crypto": 0.20, "equity": 0.20, "etf": 0.20},
}


def stress_test(positions: pd.DataFrame, cash_value: float, scenarios: dict | None = None,
                stable_as_usd: tuple = ("USDT", "USDC")) -> pd.DataFrame:
    """Scénarios hypothétiques (pas des prévisions). positions : colonnes value, asset_class, currency."""
    scenarios = scenarios or DEFAULT_SCENARIOS
    total = float(positions["value"].sum()) + cash_value
    rows = []
    for name, shocks in scenarios.items():
        pnl = 0.0
        for p in positions.itertuples():
            shock = shocks.get(p.asset_class, 0.0)
            ccy = "USD" if p.currency in stable_as_usd else p.currency
            fxs = shocks.get(f"fx:{ccy}", 0.0)
            pnl += p.value * ((1 + shock) * (1 + fxs) - 1)
        rows.append({"scénario": name, "impact": pnl, "impact_pct": pnl / total if total else np.nan,
                     "valeur_après": total + pnl})
    return pd.DataFrame(rows)


def risk_alerts(snapshot_totals: dict, positions: pd.DataFrame, dd: dict, cfg: dict) -> list[str]:
    alerts = []
    thr_w = cfg.get("concentration_alert_weight", 0.4)
    if not positions.empty and "weight" in positions:
        for p in positions.itertuples():
            if p.weight and p.weight > thr_w:
                alerts.append(f"Concentration : {p.symbol} pèse {p.weight:.0%} (> {thr_w:.0%})")
    thr_dd = cfg.get("drawdown_alert", -0.2)
    if dd.get("current_drawdown") is not None and dd["current_drawdown"] < thr_dd:
        alerts.append(f"Drawdown actuel {dd['current_drawdown']:.1%} (< {thr_dd:.0%})")
    return alerts
