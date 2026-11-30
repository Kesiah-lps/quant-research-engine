"""Rapport statistique interprété (Markdown) pour un ou plusieurs instruments."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from qre.database import db
from qre.risk_engine import risk
from qre.statistical_engine import stats as st


def _pct(x):
    return "n/d" if x is None or pd.isna(x) else f"{x:.2%}"


def instrument_report(conn, symbol: str, interval: str = "1d") -> str:
    px = db.load_prices(conn, symbol, interval)
    if px.empty or len(px) < 60:
        return f"## {symbol}\n\nDonnées insuffisantes ({len(px)} bougies).\n"
    close = px["adj_close"].fillna(px["close"])
    r = st.simple_returns(close)
    g = st.log_returns(close)
    d = st.describe(r)
    src = ", ".join(sorted(px["source"].unique()))
    lines = [f"## {symbol}", "",
             f"*Source : {src} — période {d['start']} → {d['end']} — {d['n']} rendements {interval} "
             f"— annualisation N = {d['periods_per_year']}*", "",
             "### Statistiques descriptives (rendements simples)", "",
             "| Mesure | Valeur |", "|---|---|",
             f"| Moyenne / période | {d['mean']:.4%} (IC95 {d['mean_ci95'][0]:.4%} ; {d['mean_ci95'][1]:.4%}) |",
             f"| Médiane | {d['median']:.4%} |",
             f"| Écart-type / période | {d['std']:.4%} |",
             f"| Volatilité annualisée (σ×√N) | {d['ann_vol']:.2%} |",
             f"| Asymétrie | {d['skew']:.3f} |",
             f"| Kurtosis en excès | {d['excess_kurtosis']:.3f} |",
             f"| Min / Max | {d['min']:.2%} / {d['max']:.2%} |",
             f"| Quantiles 1 % / 5 % / 95 % | {d['q01']:.2%} / {d['q05']:.2%} / {d['q95']:.2%} |",
             f"| Part de périodes positives | {d['share_positive']:.1%} |",
             f"| Rendement log cumulé Σg = ln(P_T/P_0) | {g.sum():.4f} |", "",
             "### Tests statistiques", "", "| Test | Statistique | p-value | H0 | Lecture |", "|---|---|---|---|---|"]
    tests = st.normality_tests(r) + [st.mean_test(r), st.ljung_box(r), st.ljung_box(r, squared=True),
                                     st.adf_test(np.log(close), label="log-prix"),
                                     st.adf_test(r, label="rendements")]
    for t in tests:
        lines.append(f"| {t.test} | {t.statistic:.4f} | {t.p_value:.4f} | {t.h0} | {t.reading} |")
    lines += ["", "*Limites :* " + " ".join(sorted({t.caveat for t in tests})), "",
              "### Ajustement de distributions", "", st.fit_distributions(r).to_markdown(index=False), ""]
    v = risk.var_es(r, 0.95, 1, "historical")
    vt = risk.var_es(r, 0.95, 1, "student")
    mdd = risk.max_drawdown(close)
    lines += ["### Risque", "",
              f"- VaR 95 % 1 jour (historique) : **{_pct(v['var'])}**, ES : **{_pct(v['es'])}** "
              f"(échantillon {v['n_obs']} obs.)",
              f"- VaR 95 % 1 jour (Student-t) : {_pct(vt['var'])}, ES : {_pct(vt['es'])}",
              f"- Maximum drawdown : **{_pct(mdd['max_drawdown'])}** (sommet {mdd['peak'].date()} → creux "
              f"{mdd['trough'].date()}) ; drawdown actuel {_pct(mdd['current_drawdown'])}", "",
              "### Interprétation", "",
              _interpret(d, tests), ""]
    return "\n".join(lines)


def _interpret(d: dict, tests: list) -> str:
    out = []
    if d["excess_kurtosis"] > 1:
        out.append("Les queues sont plus épaisses qu'une loi normale : les mouvements extrêmes sont plus "
                   "fréquents que ce que suppose une VaR gaussienne, d'où l'intérêt des VaR historique/Student.")
    lo, hi = d["mean_ci95"]
    if lo < 0 < hi:
        out.append("L'intervalle de confiance de la moyenne contient zéro : l'échantillon ne permet pas "
                   "d'affirmer un rendement moyen non nul.")
    arch = next((t for t in tests if "carré" in t.test), None)
    if arch and arch.p_value < 0.05:
        out.append("Les rendements au carré sont autocorrélés : la volatilité forme des grappes, ce qui "
                   "justifie des modèles de volatilité conditionnelle (GARCH, HAR).")
    out.append("Rappel : significativité statistique ≠ intérêt économique ; aucun de ces résultats n'est "
               "une recommandation d'investissement.")
    return " ".join(out)


def correlation_section(conn, symbols: list[str]) -> str:
    m = db.close_matrix(conn, symbols)
    if m.shape[1] < 2:
        return ""
    r = st.log_returns(m).dropna()
    c = st.correlation(r)
    return ("## Corrélations des rendements log (dates communes)\n\n"
            f"*{len(r)} observations communes ; co-mouvement ≠ causalité ; instable en crise.*\n\n"
            + c.round(3).to_markdown() + "\n")


def full_report(conn, symbols: list[str], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    parts = [f"# Rapport statistique QRE", "", f"Généré le {now:%Y-%m-%d %H:%M} UTC.", "",
             "> Ce rapport décrit des données passées. Il ne constitue ni un conseil ni une prévision.", ""]
    for s in symbols:
        parts.append(instrument_report(conn, s))
    parts.append(correlation_section(conn, symbols))
    path = out_dir / f"rapport_stats_{now:%Y%m%d_%H%M}.md"
    path.write_text("\n".join(parts), encoding="utf-8")
    return path
