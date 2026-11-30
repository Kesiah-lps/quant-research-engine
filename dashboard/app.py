"""Dashboard personnel QRE (Streamlit). Lancement : python -m qre.cli dashboard  (http://127.0.0.1:8501)

Règle : aucun calcul financier ici — l'interface appelle les services (portfolio_engine, risk_engine...).
Chaque chiffre important affiche sa devise, sa date de référence, sa source et son statut.
"""
from __future__ import annotations

import hmac
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from qre.common.config import get_settings  # noqa: E402
from qre.database import db  # noqa: E402
from qre.data_engine.pipeline import freshness  # noqa: E402
from qre.portfolio_engine import performance as perf  # noqa: E402
from qre.portfolio_engine.importer import load_transactions  # noqa: E402
from qre.portfolio_engine.valuation import snapshot, value_history  # noqa: E402
from qre.risk_engine import risk  # noqa: E402
from qre.statistical_engine import stats as stx  # noqa: E402

st.set_page_config(page_title="Quant Research Engine", page_icon="📈", layout="wide")
S = get_settings()
REP = S.reporting_currency

# ------------------------------------------------------------------ authentification (si mot de passe défini)
pwd = os.environ.get("QRE_DASHBOARD_PASSWORD", "")
if pwd and not st.session_state.get("auth"):
    st.title("🔒 Quant Research Engine")
    p = st.text_input("Mot de passe", type="password")
    if p and hmac.compare_digest(p, pwd):
        st.session_state["auth"] = True
        st.rerun()
    elif p:
        st.error("Mot de passe incorrect.")
    st.stop()


# ------------------------------------------------------------------ helpers
def conn():
    c = db.connect(S.db_path)
    db.init_db(c)
    return c


def eur(x, d=0):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "n/d"
    return f"{x:,.{d}f} {REP}".replace(",", " ")


def pct(x, d=2):
    return "n/d" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:.{d}%}"


def meta(date=None, source=None, status=None):
    parts = [f"Devise : {REP}"]
    if date is not None:
        parts.append(f"Date : {pd.Timestamp(date):%Y-%m-%d}")
    if source:
        parts.append(f"Source : {source}")
    if status:
        parts.append(f"Statut : **{status}**")
    st.caption(" · ".join(parts))


@st.cache_data(ttl=300, show_spinner=False)
def load_snapshot(accounts: tuple):
    with db.open_db(S.db_path) as c:
        return snapshot(c, S, accounts=list(accounts) or None)


@st.cache_data(ttl=300, show_spinner=False)
def load_history(accounts: tuple):
    with db.open_db(S.db_path) as c:
        return value_history(c, S, accounts=list(accounts) or None)


@st.cache_data(ttl=300, show_spinner=False)
def load_tx(accounts: tuple):
    with db.open_db(S.db_path) as c:
        return load_transactions(c, list(accounts) or None)


def accounts_list():
    with db.open_db(S.db_path) as c:
        return [r["name"] for r in c.execute("SELECT name FROM account WHERE universe='real' ORDER BY name")]


# ------------------------------------------------------------------ barre latérale
st.sidebar.title("📈 QRE")
st.sidebar.caption("Quant Research Engine — usage personnel")
PAGES = ["Vue d'ensemble", "Patrimoine", "Transactions", "Revenus", "Performance", "Stratégies", "Risque",
         "Modèles", "Données & système"]
page = st.sidebar.radio("Navigation", PAGES)
accs = accounts_list()
sel = st.sidebar.multiselect("Comptes", accs, default=accs)
acc_key = tuple(sel) if sel and len(sel) < len(accs) else tuple()
if st.sidebar.button("🔄 Rafraîchir les calculs"):
    st.cache_data.clear()
st.sidebar.caption(f"Base : `{S.db_path.name}` · Méthode de coût : {S.cost_method}")
st.sidebar.caption(f"Affiché le {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC")

if not accs and page not in ("Données & système", "Transactions", "Modèles", "Stratégies"):
    st.info("Aucun compte ni transaction. Importez un CSV (page **Transactions**) ou chargez la démo : "
            "`python -m qre.cli demo` (base séparée conseillée).")
    st.stop()

snap = load_snapshot(acc_key) if accs else None
if snap is not None and snap.totals.get("is_demo"):
    st.warning("⚠️ DONNÉES DE DÉMONSTRATION SYNTHÉTIQUES — ces chiffres ne correspondent à aucun compte réel.")


# ================================================================== VUE D'ENSEMBLE
if page == "Vue d'ensemble":
    st.title("Vue d'ensemble")
    T = snap.totals
    hist = load_history(acc_key)
    status = "simulé" if T["is_demo"] else ("dégradé" if snap.warnings else "importé")
    src = ", ".join(sorted(set(snap.positions.get("price_source", pd.Series(dtype=str)).dropna()))) or "—"
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Valeur totale", eur(T["total_value"]))
    c2.metric("Apports nets (dépôts − retraits)", eur(T["net_contributions"]), help="Ce n'est pas un profit.")
    c3.metric("P&L global (valeur − apports)", eur(T["total_pnl"]),
              pct(T["total_pnl"] / T["net_contributions"]) if T["net_contributions"] else None)
    c4.metric("Revenus encaissés (nets)", eur(T["income_net"]), help="Dividendes, intérêts, distributions reçus.")
    c5, c6, c7, c8 = st.columns(4)
    c5.metric("P&L réalisé", eur(T["realized_pnl"]), help=f"Méthode {T['cost_method']}")
    c6.metric("P&L latent", eur(T["unrealized_pnl"]), help="Valeur positions ouvertes − coût restant")
    c7.metric("Cash", eur(T["cash_value"]))
    c8.metric("Frais payés", eur(T["fees"]))
    meta(snap.as_of, src, status)
    if snap.warnings:
        with st.expander(f"⚠️ {len(snap.warnings)} avertissement(s) de données"):
            for w in snap.warnings[:50]:
                st.write("•", w)

    if not hist.empty:
        s = perf.summarize(hist["total_value"], hist["external_flow"])
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("TWR depuis l'origine", pct(s["twr_total"]))
        k2.metric("MWR / IRR annualisé", pct(s["mwr_annualized"]))
        k3.metric("Volatilité annualisée", pct(s["volatility_annualized"]))
        k4.metric("Max drawdown (TWR)", pct(s["max_drawdown"]))
        r = perf.twr_daily_returns(hist["total_value"], hist["external_flow"])
        last = r.index[-1]
        def chain(since):
            x = r[r.index > since]
            return (1 + x).prod() - 1 if len(x) else None
        p1, p2, p3, p4 = st.columns(4)
        p1.metric("Performance du jour", pct(r.iloc[-1]))
        p2.metric("Mois en cours", pct(chain(last.replace(day=1) - pd.Timedelta(days=1))))
        p3.metric("Année en cours", pct(chain(pd.Timestamp(year=last.year, month=1, day=1, tz="UTC") - pd.Timedelta(days=1))))
        p4.metric("12 mois glissants", pct(chain(last - pd.Timedelta(days=365))))
        meta(last, "valorisation journalière (clôtures)", status)

        fig = go.Figure()
        fig.add_scatter(x=hist.index, y=hist["total_value"], name="Valeur du portefeuille", line=dict(width=2))
        fig.add_scatter(x=hist.index, y=hist["net_contributions"], name="Apports nets cumulés",
                        line=dict(dash="dash"))
        fig.update_layout(height=380, margin=dict(l=10, r=10, t=30, b=10), yaxis_title=REP,
                          legend=dict(orientation="h"), title="Valeur vs capital investi net")
        st.plotly_chart(fig, width="stretch")

    if not snap.positions.empty:
        a1, a2, a3 = st.columns(3)
        pos = snap.positions.copy()
        cash = snap.cash.copy()
        alloc = pd.concat([pos[["symbol", "value"]].rename(columns={"symbol": "élément"}),
                           pd.DataFrame({"élément": ["Cash " + c for c in cash["currency"]], "value": cash["value"]})])
        a1.plotly_chart(px.pie(alloc, names="élément", values="value", hole=.5, title="Par actif")
                        .update_layout(height=320, margin=dict(t=40, b=0)), width="stretch")
        cls = pos.groupby("asset_class")["value"].sum().reset_index()
        cls = pd.concat([cls, pd.DataFrame({"asset_class": ["cash"], "value": [cash["value"].sum()]})])
        a2.plotly_chart(px.pie(cls, names="asset_class", values="value", hole=.5, title="Par classe")
                        .update_layout(height=320, margin=dict(t=40, b=0)), width="stretch")
        pos["devise"] = pos["currency"].replace({"USDT": "USD (USDT)", "USDC": "USD (USDC)"})
        cur = pos.groupby("devise")["value"].sum().reset_index()
        a3.plotly_chart(px.pie(cur, names="devise", values="value", hole=.5, title="Positions par devise")
                        .update_layout(height=320, margin=dict(t=40, b=0)), width="stretch")
        acc = pd.concat([pos.groupby("account")["value"].sum(), cash.groupby("account")["value"].sum()],
                        axis=1).fillna(0).sum(axis=1).rename("valeur").reset_index()
        st.plotly_chart(px.bar(acc, x="account", y="valeur", title=f"Par compte ({REP})")
                        .update_layout(height=280, margin=dict(t=40, b=0)), width="stretch")

# ================================================================== PATRIMOINE
elif page == "Patrimoine":
    st.title("Patrimoine — positions ouvertes")
    pos = snap.positions
    if pos.empty:
        st.info("Aucune position ouverte.")
    else:
        view = pos[["account", "symbol", "asset_class", "quantity", "currency", "price", "price_ts", "value_local",
                    "fx_rate", "value", "cost_rep", "avg_cost", "unrealized_pnl", "unrealized_pct", "weight",
                    "price_source", "status"]].copy()
        view["price_ts"] = view["price_ts"].dt.strftime("%Y-%m-%d")
        st.dataframe(view.rename(columns={
            "account": "Compte", "symbol": "Actif", "asset_class": "Classe", "quantity": "Quantité",
            "currency": "Devise", "price": "Prix (local)", "price_ts": "Date prix", "value_local": "Valeur locale",
            "fx_rate": f"Taux {REP}→devise", "value": f"Valeur {REP}", "cost_rep": f"Coût {REP}",
            "avg_cost": "PRU (local)", "unrealized_pnl": f"P&L latent {REP}", "unrealized_pct": "P&L latent %",
            "weight": "Poids", "price_source": "Source prix", "status": "Statut"}),
            width="stretch", hide_index=True,
            column_config={"P&L latent %": st.column_config.NumberColumn(format="%.2f%%"),
                           "Poids": st.column_config.NumberColumn(format="%.2f")})
        st.caption("Coût en devise de reporting converti au taux du jour de chaque achat : le P&L latent "
                   f"inclut donc l'effet de change. Méthode de coût : {S.cost_method}.")
    st.subheader("Cash")
    st.dataframe(snap.cash, width="stretch", hide_index=True)
    meta(snap.as_of, "journal des transactions + derniers prix", "simulé" if snap.totals["is_demo"] else "importé")

# ================================================================== TRANSACTIONS
elif page == "Transactions":
    st.title("Transactions")
    with st.expander("📥 Importer un CSV de transactions (idempotent)"):
        st.markdown("Colonnes : `date, account, type, symbol, quantity, price, amount, fees, currency, "
                    "tax_withheld, split_ratio, reference, description` — modèle : "
                    "`data/samples/transactions_template.csv`.")
        up = st.file_uploader("Fichier CSV", type=["csv"])
        if up is not None and st.button("Importer"):
            from qre.portfolio_engine.importer import ImportError_, import_transactions_csv
            tmp = ROOT / "data" / "raw" / f"upload_{datetime.now():%Y%m%d_%H%M%S}_{Path(up.name).name}"
            tmp.write_bytes(up.getvalue())
            try:
                with db.open_db(S.db_path) as c:
                    r = import_transactions_csv(c, tmp, source=f"csv:{up.name}", base_currency=REP)
                st.success(f"{r['inserted']} transaction(s) ajoutée(s), {r['skipped']} déjà présente(s).")
                st.cache_data.clear()
            except ImportError_ as e:
                st.error(str(e))
    tx = load_tx(acc_key)
    if tx.empty:
        st.info("Aucune transaction.")
    else:
        types = st.multiselect("Types", sorted(tx["type"].unique()), default=sorted(tx["type"].unique()))
        t = tx[tx["type"].isin(types)].copy()
        t["date"] = t["ts"].dt.strftime("%Y-%m-%d")
        st.dataframe(t[["date", "account", "type", "symbol", "quantity", "price", "amount", "fees", "tax_withheld",
                        "currency", "description", "source", "status", "reference"]].iloc[::-1],
                     width="stretch", hide_index=True, height=520)
        st.caption(f"{len(t)} opérations. Le journal est la source de vérité : positions et cash en sont déduits.")
        led = snap.ledger
        if not led.realized.empty:
            st.subheader(f"Cessions — P&L réalisé ({S.cost_method})")
            rz = led.realized.copy(); rz["ts"] = rz["ts"].dt.strftime("%Y-%m-%d")
            st.dataframe(rz, width="stretch", hide_index=True)
            st.caption("Le moteur de suivi n'est pas un calculateur fiscal officiel.")

# ================================================================== REVENUS
elif page == "Revenus":
    st.title("Revenus encaissés")
    inc = snap.ledger.income.copy()
    if inc.empty:
        st.info("Aucun revenu encaissé enregistré.")
    else:
        c1, c2, c3 = st.columns(3)
        c1.metric("Revenus bruts", eur(inc["gross_rep"].sum(), 2))
        c2.metric("Retenues à la source", eur(inc["gross_rep"].sum() - inc["net_rep"].sum(), 2))
        c3.metric("Revenus nets encaissés", eur(inc["net_rep"].sum(), 2))
        meta(inc["ts"].max(), "journal (flux effectivement reçus)", "simulé" if snap.totals["is_demo"] else "importé")
        inc["mois"] = inc["ts"].dt.strftime("%Y-%m")
        inc["année"] = inc["ts"].dt.year.astype(str)
        st.plotly_chart(px.bar(inc.groupby(["mois", "type"])["net_rep"].sum().reset_index(), x="mois", y="net_rep",
                               color="type", title=f"Revenus nets par mois ({REP})")
                        .update_layout(height=340, yaxis_title=REP), width="stretch")
        a, b = st.columns(2)
        a.dataframe(inc.pivot_table(index="année", columns="type", values="net_rep", aggfunc="sum", margins=True,
                                    margins_name="Total").round(2), width="stretch")
        b.dataframe(inc.groupby(["symbol", "currency"])[["gross", "tax_withheld", "net", "net_rep"]].sum().round(2),
                    width="stretch")
        st.caption("Seuls les montants effectivement versés sont comptés (pas les montants annoncés). "
                   "Un gain latent ou un résultat de stratégie simulée n'est jamais un revenu.")

# ================================================================== PERFORMANCE
elif page == "Performance":
    st.title("Performance")
    hist = load_history(acc_key)
    if hist.empty:
        st.info("Historique insuffisant.")
    else:
        s = perf.summarize(hist["total_value"], hist["external_flow"])
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("TWR cumulé", pct(s["twr_total"]), help="Neutralise les apports/retraits externes.")
        c2.metric("TWR annualisé", pct(s["twr_annualized"]) if s["twr_annualized"] is not None else "< 1 an")
        c3.metric("MWR / IRR annualisé", pct(s["mwr_annualized"]), help="Tient compte du calendrier des apports.")
        c4.metric("Max drawdown", pct(s["max_drawdown"]))
        meta(hist.index[-1], "valorisation journalière", "simulé" if snap.totals["is_demo"] else "importé")
        with db.open_db(S.db_path) as c:
            bench_syms = [r["symbol"] for r in c.execute("SELECT symbol FROM instrument ORDER BY symbol")]
        dflt = S.section("benchmarks").get("default")
        bsym = st.selectbox("Benchmark", bench_syms, index=bench_syms.index(dflt) if dflt in bench_syms else 0)
        with db.open_db(S.db_path) as c:
            b = db.close_matrix(c, [bsym])
        idx = hist["twr_index"]
        fig = go.Figure()
        fig.add_scatter(x=idx.index, y=idx / idx.iloc[0] * 100, name="Portefeuille (TWR)")
        if not b.empty:
            bb = b[bsym].reindex(idx.index).ffill().dropna()
            fig.add_scatter(x=bb.index, y=bb / bb.iloc[0] * 100, name=f"{bsym} (prix, devise locale)",
                            line=dict(dash="dot"))
        fig.update_layout(height=380, title="Base 100", legend=dict(orientation="h"))
        st.plotly_chart(fig, width="stretch")
        dd = perf.drawdown(idx)
        st.plotly_chart(px.area(x=dd.index, y=dd.values, title="Drawdown du TWR")
                        .update_layout(height=260, yaxis_tickformat=".0%", yaxis_title=""), width="stretch")
        r = perf.twr_daily_returns(hist["total_value"], hist["external_flow"])
        m = perf.period_returns(r, "ME")
        y = perf.period_returns(r, "YE")
        a, bcol = st.columns([2, 1])
        mt = pd.DataFrame({"r": m.values}, index=m.index)
        mt["année"], mt["mois"] = mt.index.year, mt.index.month
        heat = mt.pivot(index="année", columns="mois", values="r")
        a.plotly_chart(px.imshow(heat, text_auto=".1%", color_continuous_scale="RdYlGn", zmin=-.15, zmax=.15,
                                 aspect="auto", title="Rendements mensuels (TWR)").update_layout(height=320),
                       width="stretch")
        bcol.dataframe(pd.DataFrame({"Année": y.index.year, "TWR": [f"{v:.2%}" for v in y.values]}),
                       hide_index=True, width="stretch")
        st.caption("Convention TWR : flux externe du jour disponible en début de journée, "
                   "r_t = V_t / (V_{t−1} + F_t) − 1. Le benchmark est affiché en devise locale, sans frais.")

# ================================================================== STRATÉGIES
elif page == "Stratégies":
    st.title("Stratégies — backtests et paper trading")
    st.info("Résultats SIMULÉS (backtest) ou FICTIFS (paper trading) : jamais des revenus réels, aucun ordre réel.")
    tab1, tab2, tab3 = st.tabs(["Nouveau backtest", "Backtests enregistrés", "Paper trading"])
    with db.open_db(S.db_path) as c:
        syms = [r["symbol"] for r in c.execute("SELECT DISTINCT i.symbol FROM instrument i JOIN price_bar p "
                                               "ON p.instrument_id=i.id ORDER BY i.symbol")]
    with tab1:
        from qre.backtesting.engine import Assumptions, run_backtest, save_backtest, sensitivity, split_in_out
        from qre.strategy_engine.strategies import STRATEGIES, build
        if not syms:
            st.info("Aucune donnée de prix.")
        else:
            c1, c2, c3, c4 = st.columns(4)
            sym = c1.selectbox("Actif", syms)
            sname = c2.selectbox("Stratégie", [k for k in STRATEGIES if k != "buy_and_hold"])
            fee = c3.number_input("Frais (bps)", 0.0, 200.0, float(S.section("backtest").get("fee_bps", 10)))
            slip = c4.number_input("Slippage (bps)", 0.0, 200.0, float(S.section("backtest").get("slippage_bps", 5)))
            params = {}
            if sname == "sma_crossover":
                p1, p2 = st.columns(2)
                params = {"fast": p1.slider("SMA rapide", 5, 100, 20), "slow": p2.slider("SMA lente", 20, 300, 100)}
            elif sname == "ts_momentum":
                p1, p2 = st.columns(2)
                params = {"lookback": p1.slider("Fenêtre momentum (j)", 20, 365, 90),
                          "vol_cap": p2.slider("Plafond de volatilité", 0.2, 3.0, 1.5)}
            elif sname == "vol_target":
                params = {"target_vol": st.slider("Volatilité cible annuelle", 0.05, 1.0, 0.30)}
            if st.button("▶️ Lancer le backtest"):
                with db.open_db(S.db_path) as c:
                    bars = db.load_prices(c, sym)
                    strat = build(sname, **params)
                    asm = Assumptions(fee_bps=fee, slippage_bps=slip,
                                      initial_capital=S.section("backtest").get("initial_capital", 10000))
                    res = run_backtest(bars, strat, asm)
                    rid = save_backtest(c, res, db.instrument_id(c, sym), sym)
                    oos = split_in_out(bars, strat, 0.6, asm)
                    sens = sensitivity(bars, strat)
                st.success(f"Backtest #{rid} enregistré — {strat.describe()}")
                fig = go.Figure()
                fig.add_scatter(x=res.equity.index, y=res.equity, name=sname)
                fig.add_scatter(x=res.benchmark_equity.index, y=res.benchmark_equity, name="Buy & hold",
                                line=dict(dash="dot"))
                fig.update_layout(height=360, title="Courbe de capital simulée", legend=dict(orientation="h"))
                st.plotly_chart(fig, width="stretch")
                mt = pd.DataFrame({"Stratégie": res.metrics, "Buy & hold": res.benchmark_metrics}).drop(
                    ["periods_per_year", "start", "end"], errors="ignore")
                a, b = st.columns(2)
                a.dataframe(mt.astype(str), width="stretch")
                b.markdown(f"**Validation hors échantillon** (après {oos['split_date']}, paramètres figés)")
                b.dataframe(pd.DataFrame({"In-sample": oos["in_sample"], "Out-of-sample": oos["out_of_sample"],
                                          "OOS buy&hold": oos["oos_benchmark"]})
                            .loc[["annualized_return", "sharpe", "max_drawdown"]].astype(str), width="stretch")
                b.markdown("**Sensibilité aux coûts**")
                b.dataframe(sens.round(4), hide_index=True, width="stretch")
                st.plotly_chart(px.area(x=res.exposure.index, y=res.exposure.values, title="Exposition")
                                .update_layout(height=220, yaxis_tickformat=".0%"), width="stretch")
                st.dataframe(res.trades.tail(50), width="stretch", hide_index=True)
                st.caption("Exécution : décision en clôture t, ordre à l'ouverture t+1, frais et slippage appliqués, "
                           "long uniquement, sans levier. Attention au multiple testing : chaque essai est enregistré.")
    with tab2:
        with db.open_db(S.db_path) as c:
            runs = pd.read_sql_query("SELECT b.id, b.strategy, b.strategy_version, i.symbol, b.period_start, "
                                     "b.period_end, b.metrics_json, b.assumptions_json, b.created_at "
                                     "FROM backtest_run b LEFT JOIN instrument i ON i.id=b.instrument_id "
                                     "ORDER BY b.id DESC", c)
        if runs.empty:
            st.info("Aucun backtest enregistré.")
        else:
            m = runs["metrics_json"].apply(json.loads)
            for k in ["cumulative_return", "sharpe", "max_drawdown", "n_trades", "total_fees"]:
                runs[k] = m.apply(lambda d: d.get(k))
            st.dataframe(runs.drop(columns=["metrics_json"]), width="stretch", hide_index=True)
            st.caption(f"{len(runs)} essais enregistrés — plus on teste de variantes, plus le meilleur résultat "
                       "risque d'être dû au hasard (multiple testing).")
    with tab3:
        from qre.paper.paper_engine import paper_equity
        with db.open_db(S.db_path) as c:
            books = pd.read_sql_query("SELECT b.*, i.symbol FROM paper_book b JOIN instrument i "
                                      "ON i.id=b.instrument_id", c)
            sigs = pd.read_sql_query("SELECT s.ts, s.strategy, s.strategy_version, i.symbol, s.target_weight, "
                                     "s.justification, s.risk_check, s.status FROM signal s JOIN instrument i "
                                     "ON i.id=s.instrument_id WHERE s.universe='paper' ORDER BY s.ts DESC LIMIT 200", c)
            ptr = pd.read_sql_query("SELECT * FROM paper_trade ORDER BY ts DESC LIMIT 200", c)
            curves = {f"{b.strategy} / {b.symbol}": paper_equity(c, b.strategy, b.symbol) for b in books.itertuples()}
        if books.empty:
            st.info("Aucune stratégie suivie. Lancez `python -m qre.cli paper` (tâche planifiée quotidienne conseillée).")
        else:
            if st.button("▶️ Avancer le paper trading maintenant"):
                from qre.paper.paper_engine import step
                from qre.strategy_engine.strategies import build
                with db.open_db(S.db_path) as c:
                    for it in S.section("paper").get("strategies", []):
                        step(c, build(it["strategy"], **(it.get("params") or {})), it["symbol"], it.get("capital", 10000))
                st.rerun()
            fig = go.Figure()
            for k, e in curves.items():
                if not e.empty:
                    fig.add_scatter(x=e.index, y=e["value"], name=k)
            fig.update_layout(height=320, title="Valeur des portefeuilles fictifs", legend=dict(orientation="h"))
            st.plotly_chart(fig, width="stretch")
            st.dataframe(books, hide_index=True, width="stretch")
            st.subheader("Journal des signaux (append-only)")
            st.dataframe(sigs, hide_index=True, width="stretch")
            st.subheader("Exécutions fictives")
            st.dataframe(ptr, hide_index=True, width="stretch")

# ================================================================== RISQUE
elif page == "Risque":
    st.title("Risque")
    hist = load_history(acc_key)
    cfg = S.section("risk")
    pos = snap.positions
    if hist.empty or len(hist) < 60:
        st.info("Historique insuffisant (≥ 60 jours requis).")
    else:
        r = perf.twr_daily_returns(hist["total_value"], hist["external_flow"])
        lvl = st.select_slider("Niveau", [0.90, 0.95, 0.975, 0.99], value=cfg.get("var_level", 0.95))
        hz = st.select_slider("Horizon (jours)", [1, 5, 10, 20], value=cfg.get("var_horizon_days", 1))
        V = snap.totals["total_value"]
        rows = []
        for mth in ["historical", "parametric", "student", "cornish-fisher"]:
            v = risk.var_es(r, lvl, hz, mth, V)
            rows.append({"Méthode": mth, "VaR %": v["var"], f"VaR {REP}": v["var_amount"], "ES %": v["es"],
                         f"ES {REP}": v["es_amount"]})
        st.dataframe(pd.DataFrame(rows).style.format({"VaR %": "{:.2%}", "ES %": "{:.2%}",
                                                      f"VaR {REP}": "{:,.0f}", f"ES {REP}": "{:,.0f}"}),
                     hide_index=True, width="stretch")
        v0 = risk.var_es(r, lvl, hz)
        st.caption(f"Niveau {lvl:.1%} · horizon {hz} j · échantillon {v0['n_obs']} rendements TWR journaliers "
                   f"({v0['sample_start']} → {v0['sample_end']}) {('· ' + v0['note']) if v0['note'] else ''}. "
                   "La VaR est un quantile de perte selon un modèle, pas une perte maximale.")
        bt = risk.var_backtest(r, lvl)
        if bt.get("n"):
            st.caption(f"Backtest de VaR historique glissante : {bt['exceedances']} dépassements observés pour "
                       f"{bt['expected']:.1f} attendus (Kupiec p = {bt['p_value']:.3f}).")
        c1, c2, c3 = st.columns(3)
        vol = stx.rolling_vol(r, 30, 365)
        c1.metric("Volatilité 30 j annualisée", pct(vol.iloc[-1]))
        mdd = risk.max_drawdown(hist["twr_index"])
        c2.metric("Drawdown actuel", pct(mdd["current_drawdown"]))
        c3.metric("Max drawdown", pct(mdd["max_drawdown"]))
        st.plotly_chart(px.line(x=vol.index, y=vol.values, title="Volatilité glissante 30 j (annualisée)")
                        .update_layout(height=260, yaxis_tickformat=".0%", xaxis_title="", yaxis_title=""), width="stretch")
        if not pos.empty:
            conc = risk.concentration(pos.groupby("symbol")["weight"].sum(), normalize=False)
            st.subheader("Concentration et exposition")
            k1, k2, k3 = st.columns(3)
            k1.metric("Poids max (part du total, cash inclus)", f"{conc['max_weight']:.1%} ({conc['max_weight_asset']})")
            k2.metric("Top 3 (part du total)", pct(conc["top3_weight"]))
            k3.metric("Nombre effectif d'actifs risqués (1/HHI)", f"{conc['effective_n']:.1f}")
            for al in risk.risk_alerts(snap.totals, pos, mdd, cfg):
                st.error("🔔 " + al)
            with db.open_db(S.db_path) as c:
                m = db.close_matrix(c, list(pos["symbol"].unique()))
            lr = stx.log_returns(m.ffill()).dropna()
            if lr.shape[1] > 1:
                st.plotly_chart(px.imshow(lr.tail(365).corr(), text_auto=".2f", zmin=-1, zmax=1,
                                          color_continuous_scale="RdBu_r",
                                          title="Corrélations des rendements (365 derniers jours communs)")
                                .update_layout(height=420), width="stretch")
                st.caption("Corrélations historiques : elles peuvent changer fortement en période de crise.")
            st.subheader("Stress tests (scénarios hypothétiques, pas des prévisions)")
            stt = risk.stress_test(pos, snap.totals["cash_value"])
            st.dataframe(stt.style.format({"impact": "{:,.0f}", "impact_pct": "{:.1%}", "valeur_après": "{:,.0f}"}),
                         hide_index=True, width="stretch")

# ================================================================== MODÈLES
elif page == "Modèles":
    st.title("Modèles de prévision — évaluation chronologique")
    with db.open_db(S.db_path) as c:
        syms = [r["symbol"] for r in c.execute("SELECT DISTINCT i.symbol FROM instrument i JOIN price_bar p "
                                               "ON p.instrument_id=i.id ORDER BY i.symbol")]
    if syms:
        from qre.prediction_engine.datasets import TargetSpec
        from qre.prediction_engine.evaluation import evaluate_all, save_runs
        c1, c2, c3 = st.columns(3)
        sym = c1.selectbox("Actif", syms)
        kind = c2.selectbox("Cible", ["variance", "return", "direction"],
                            format_func={"variance": "Volatilité (variance J+1)", "return": "Rendement J+h",
                                         "direction": "Probabilité de hausse"}.get)
        hz = c3.number_input("Horizon (jours)", 1, 20, 1)
        if st.button("▶️ Évaluer (walk-forward)"):
            with db.open_db(S.db_path) as c:
                p = db.load_prices(c, sym)
                close = p["adj_close"].fillna(p["close"])
                try:
                    ev = evaluate_all(close, TargetSpec(sym, kind, int(hz)))
                    save_runs(c, ev, db.instrument_id(c, sym))
                except ValueError as e:
                    st.error(str(e)); st.stop()
            st.markdown(f"**Cible :** {ev['spec'].describe()} · test {ev['test_start']} → {ev['test_end']} · "
                        f"réentraînement tous les {ev['step']} jours (fenêtre {ev['window']})")
            tab = pd.DataFrame({n: {**{k: v for k, v in r['metrics'].items() if k != 'calibration'},
                                    "skill vs baseline": r["skill_vs_baseline"]} for n, r in ev["results"].items()}).T
            st.dataframe(tab, width="stretch")
            st.caption(f"Skill = 1 − {ev['key_metric']}(modèle) / {ev['key_metric']}({ev['baseline']}). "
                       "Un skill ≤ 0 signifie : pas mieux que la référence naïve.")
            pr = ev["predictions"]
            fig = go.Figure()
            if kind == "variance":
                fig.add_scatter(x=pr.index, y=np.sqrt(ev["y"].loc[pr.index] * 365), name="|r| réalisé annualisé",
                                line=dict(color="lightgray"))
                for col in pr:
                    fig.add_scatter(x=pr.index, y=np.sqrt(pr[col] * 365), name=col)
                fig.update_layout(yaxis_tickformat=".0%")
            else:
                for col in pr:
                    fig.add_scatter(x=pr.index, y=pr[col], name=col)
            fig.update_layout(height=380, title="Prévisions hors échantillon", legend=dict(orientation="h"))
            st.plotly_chart(fig, width="stretch")
            if kind == "direction":
                cal = ev["results"]["logistic"]["metrics"]["calibration"]
                st.dataframe(pd.DataFrame(cal), hide_index=True)
                st.caption("Calibration : une prévision à 55 % devrait se réaliser environ 55 % du temps.")
    with db.open_db(S.db_path) as c:
        runs = pd.read_sql_query("SELECT m.id, m.model, m.version, m.target, m.test_start, m.test_end, m.metrics_json, "
                                 "m.data_hash, m.created_at FROM model_run m ORDER BY m.id DESC LIMIT 200", c)
    st.subheader("Historique des ModelRun")
    st.dataframe(runs, width="stretch", hide_index=True)

# ================================================================== DONNÉES & SYSTÈME
elif page == "Données & système":
    st.title("Données & système")
    with db.open_db(S.db_path) as c:
        fr = freshness(c, S)
        runs = pd.read_sql_query("SELECT * FROM collection_run ORDER BY id DESC LIMIT 100", c)
        issues = pd.read_sql_query("SELECT q.created_at, i.symbol, q.ts, q.check_name, q.severity, q.detail "
                                   "FROM data_quality_issue q LEFT JOIN instrument i ON i.id=q.instrument_id "
                                   "ORDER BY q.id DESC LIMIT 300", c)
        bk = pd.read_sql_query("SELECT * FROM backup_log ORDER BY id DESC LIMIT 20", c)
        counts = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in
                  ["instrument", "price_bar", "fx_rate", "account", "transactions", "signal", "backtest_run",
                   "model_run", "paper_trade"]}
    a, b, cc, d = st.columns(4)
    a.metric("Instruments", counts["instrument"])
    b.metric("Bougies stockées", f"{counts['price_bar']:,}".replace(",", " "))
    cc.metric("Transactions", counts["transactions"])
    last_ok = runs[runs["status"] == "success"]["finished_at"].max() if not runs.empty else None
    d.metric("Dernière collecte réussie", str(last_ok)[:16] if last_ok else "jamais")
    if st.button("⬇️ Collecter maintenant (prix + FX)"):
        from qre.data_engine.pipeline import collect_all
        with st.spinner("Collecte en cours…"):
            with db.open_db(S.db_path) as c:
                res = collect_all(c, S)
        st.dataframe(pd.DataFrame(res), hide_index=True)
        st.cache_data.clear()
    st.subheader("Fraîcheur des données")
    if not fr.empty:
        st.dataframe(fr.style.apply(lambda r: ["background-color: #fde2e2" if r["status"] != "frais" else ""
                                                for _ in r], axis=1), hide_index=True, width="stretch")
        st.caption("Actualisation périodique (pas du temps réel). Âge mesuré depuis la clôture de la dernière "
                   "bougie journalière ; au-delà du seuil configuré, la donnée est marquée « périmé ».")
    st.subheader("Jobs récents")
    st.dataframe(runs, hide_index=True, width="stretch", height=300)
    st.subheader("Anomalies de qualité")
    if issues.empty:
        st.success("Aucune anomalie enregistrée.")
    else:
        st.dataframe(issues, hide_index=True, width="stretch", height=300)
    st.subheader("Sauvegardes")
    if bk.empty:
        st.warning("Aucune sauvegarde. Lancez `python -m qre.cli backup` puis `python -m qre.cli restore-test`.")
    else:
        st.dataframe(bk, hide_index=True, width="stretch")
    st.caption(f"Base : {S.db_path} · Tables : {counts}")
