"""Statistical Engine : rendements, descriptif, distributions, inférence, corrélations, régressions.

Chaque test renvoie la statistique, la p-value, l'hypothèse nulle et une lecture prudente :
une p-value faible signale une incompatibilité des données avec H0 sous les hypothèses du test ;
elle ne mesure ni la taille économique de l'effet, ni la qualité prédictive (doc. technique §6.4).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd
from scipy import stats as sps


def simple_returns(prices: pd.Series | pd.DataFrame):
    """r_t = P_t / P_(t−1) − 1"""
    return prices.pct_change(fill_method=None).iloc[1:]


def log_returns(prices: pd.Series | pd.DataFrame):
    """g_t = ln(P_t / P_(t−1)) ; Σ g_t = ln(P_T / P_0)"""
    return np.log(prices / prices.shift(1)).iloc[1:]


def periods_per_year(index: pd.DatetimeIndex) -> int:
    """365 pour une série 7j/7 (crypto), 252 pour une série jours ouvrés."""
    if len(index) < 10:
        return 252
    weekend_share = np.mean(pd.DatetimeIndex(index).dayofweek >= 5)
    return 365 if weekend_share > 0.2 else 252


def annualized_vol(r: pd.Series, ppy: int) -> float:
    """σ_période × √N — suppose une fréquence cohérente et une faible dépendance temporelle."""
    return float(r.std(ddof=1) * np.sqrt(ppy))


def rolling_vol(r: pd.Series, window: int = 30, ppy: int = 365) -> pd.Series:
    return r.rolling(window).std(ddof=1) * np.sqrt(ppy)


def describe(r: pd.Series, ppy: int | None = None) -> dict:
    r = r.dropna()
    ppy = ppy or periods_per_year(r.index)
    n = len(r)
    mean, sd = float(r.mean()), float(r.std(ddof=1))
    se = sd / np.sqrt(n) if n > 1 else np.nan
    tcrit = sps.t.ppf(0.975, n - 1) if n > 1 else np.nan
    return {
        "n": n, "start": str(r.index.min().date()) if n else None, "end": str(r.index.max().date()) if n else None,
        "mean": mean, "median": float(r.median()), "std": sd,
        "mean_ci95": (mean - tcrit * se, mean + tcrit * se),
        "min": float(r.min()), "max": float(r.max()),
        "skew": float(sps.skew(r, bias=False)), "excess_kurtosis": float(sps.kurtosis(r, bias=False)),
        "q01": float(r.quantile(0.01)), "q05": float(r.quantile(0.05)), "q95": float(r.quantile(0.95)),
        "ann_mean": mean * ppy, "ann_vol": sd * np.sqrt(ppy), "periods_per_year": ppy,
        "share_positive": float((r > 0).mean()),
    }


@dataclass
class TestResult:
    test: str
    statistic: float
    p_value: float
    h0: str
    reading: str
    caveat: str

    def to_dict(self):
        return asdict(self)


def _read(p: float, alpha: float, reject: str, keep: str) -> str:
    return (f"p = {p:.4f} < {alpha} : {reject}" if p < alpha else f"p = {p:.4f} ≥ {alpha} : {keep}")


def normality_tests(r: pd.Series, alpha: float = 0.05) -> list[TestResult]:
    r = r.dropna()
    out = []
    sample = r if len(r) <= 5000 else r.sample(5000, random_state=0)
    w, p = sps.shapiro(sample)
    out.append(TestResult("Shapiro–Wilk", float(w), float(p), "les rendements suivent une loi normale",
                          _read(p, alpha, "incompatibilité avec la normalité", "pas d'incompatibilité détectée"),
                          "Très sensible à la taille d'échantillon ; suppose l'indépendance des observations."))
    jb, p = sps.jarque_bera(r)
    out.append(TestResult("Jarque–Bera", float(jb), float(p), "asymétrie nulle et kurtosis de 3",
                          _read(p, alpha, "asymétrie et/ou queues épaisses", "pas d'écart détecté"),
                          "Asymptotique ; les queues épaisses sont fréquentes en finance."))
    return out


def mean_test(r: pd.Series, ref: float = 0.0, alpha: float = 0.05) -> TestResult:
    r = r.dropna()
    t, p = sps.ttest_1samp(r, ref)
    return TestResult("t de Student (1 échantillon)", float(t), float(p), f"moyenne = {ref}",
                      _read(p, alpha, "moyenne différente de la référence", "pas de différence détectée"),
                      "Suppose des observations indépendantes ; même significatif, l'effet peut être "
                      "inférieur aux frais.")


def mann_whitney(a: pd.Series, b: pd.Series, alpha: float = 0.05) -> TestResult:
    u, p = sps.mannwhitneyu(a.dropna(), b.dropna(), alternative="two-sided")
    return TestResult("Mann–Whitney U", float(u), float(p), "même distribution (rangs)",
                      _read(p, alpha, "distributions différentes par les rangs", "pas de différence détectée"),
                      "N'est pas simplement un test de différence de moyennes.")


def adf_test(series: pd.Series, alpha: float = 0.05, regression: str = "c", label: str = "") -> TestResult:
    import warnings
    from statsmodels.tsa.stattools import adfuller
    s = series.dropna()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FutureWarning)
        res = adfuller(s, regression=regression, autolag="AIC")
    return TestResult(f"ADF {label} (régression '{regression}', retards={res[2]})", float(res[0]), float(res[1]),
                      "la série possède une racine unitaire (non stationnaire)",
                      _read(res[1], alpha, "rejet de la racine unitaire (compatible avec stationnarité)",
                            "racine unitaire non rejetée"),
                      "Puissance limitée ; résultat dépendant de la spécification tendance/retards.")


def ljung_box(r: pd.Series, lags: int = 10, alpha: float = 0.05, squared: bool = False) -> TestResult:
    from statsmodels.stats.diagnostic import acorr_ljungbox
    x = r.dropna() ** 2 if squared else r.dropna()
    res = acorr_ljungbox(x, lags=[lags], return_df=True)
    stat, p = float(res["lb_stat"].iloc[0]), float(res["lb_pvalue"].iloc[0])
    what = "rendements au carré (clustering de volatilité)" if squared else "rendements"
    return TestResult(f"Ljung–Box ({what}, {lags} retards)", stat, p, "absence d'autocorrélation",
                      _read(p, alpha, "autocorrélation détectée", "pas d'autocorrélation détectée"),
                      "Autocorrélation ≠ prévisibilité exploitable après coûts.")


def correlation(df: pd.DataFrame, method: str = "pearson") -> pd.DataFrame:
    """Co-mouvement, pas causalité ; peut changer fortement en période de crise."""
    return df.corr(method=method)


def rolling_correlation(a: pd.Series, b: pd.Series, window: int = 60) -> pd.Series:
    return a.rolling(window).corr(b)


def regression(y: pd.Series, X: pd.DataFrame | pd.Series, hac_lags: int = 5) -> dict:
    """OLS avec erreurs standard robustes HAC (Newey–West) — adaptées aux séries temporelles."""
    import statsmodels.api as sm
    X = X.to_frame() if isinstance(X, pd.Series) else X
    d = pd.concat([y.rename("y"), X], axis=1).dropna()
    model = sm.OLS(d["y"], sm.add_constant(d.drop(columns="y"))).fit(cov_type="HAC",
                                                                       cov_kwds={"maxlags": hac_lags})
    ci = model.conf_int()
    return {
        "n": int(model.nobs), "r2": float(model.rsquared), "r2_adj": float(model.rsquared_adj),
        "coefficients": {k: {"coef": float(model.params[k]), "se": float(model.bse[k]),
                             "t": float(model.tvalues[k]), "p": float(model.pvalues[k]),
                             "ci95": (float(ci.loc[k, 0]), float(ci.loc[k, 1]))} for k in model.params.index},
        "summary": str(model.summary()),
    }


def beta_vs_benchmark(r: pd.Series, bench: pd.Series) -> dict:
    res = regression(r, bench.rename("benchmark"))
    c = res["coefficients"]
    return {"alpha_per_period": c["const"]["coef"], "beta": c["benchmark"]["coef"],
            "beta_ci95": c["benchmark"]["ci95"], "r2": res["r2"], "n": res["n"]}


def fit_distributions(r: pd.Series) -> pd.DataFrame:
    """Compare normale et Student-t par log-vraisemblance et AIC (plus petit = meilleur)."""
    r = r.dropna().values
    rows = []
    mu, sd = sps.norm.fit(r)
    ll = float(np.sum(sps.norm.logpdf(r, mu, sd)))
    rows.append({"distribution": "Normale", "params": f"μ={mu:.5f}, σ={sd:.5f}", "loglik": ll, "aic": 4 - 2 * ll})
    df_, loc, sc = sps.t.fit(r)
    ll = float(np.sum(sps.t.logpdf(r, df_, loc, sc)))
    rows.append({"distribution": "Student-t", "params": f"ν={df_:.2f}, loc={loc:.5f}, échelle={sc:.5f}",
                 "loglik": ll, "aic": 6 - 2 * ll})
    return pd.DataFrame(rows)
