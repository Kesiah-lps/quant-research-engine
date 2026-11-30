"""Valorisation : Valeur = Σ quantité × prix de référence + cash, convertis dans la devise de reporting.

Chaque valeur porte sa date de prix, sa source et son statut (réel / importé / estimé / périmé).
Une position sans prix n'est PAS valorisée à zéro en silence : elle est signalée (statut dégradé).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from qre.common.config import Settings, get_settings
from qre.database import db
from qre.portfolio_engine.fx import FxConverter
from qre.portfolio_engine.importer import load_transactions
from qre.portfolio_engine.ledger import LedgerResult, holdings_timeline, replay
from qre.portfolio_engine import performance as perf


@dataclass
class Snapshot:
    as_of: pd.Timestamp
    reporting: str
    positions: pd.DataFrame
    cash: pd.DataFrame
    ledger: LedgerResult
    totals: dict
    warnings: list[str] = field(default_factory=list)


def _fx(conn, settings: Settings) -> FxConverter:
    stable = tuple(settings.section("fx").get("stablecoin_as_usd", ["USDT", "USDC"]))
    return FxConverter(conn, settings.reporting_currency, stable)


def _last_price(conn, symbol: str, as_of: pd.Timestamp):
    row = conn.execute(
        """SELECT p.ts, p.close, p.source FROM price_bar p JOIN instrument i ON i.id=p.instrument_id
           WHERE i.symbol=? AND p.interval='1d' AND p.is_final=1 AND p.ts <= ? ORDER BY p.ts DESC LIMIT 1""",
        (symbol, as_of.strftime("%Y-%m-%dT%H:%M:%SZ")),
    ).fetchone()
    return (pd.Timestamp(row["ts"]), float(row["close"]), row["source"]) if row else (None, None, None)


def snapshot(conn, settings: Settings | None = None, as_of: datetime | None = None,
             accounts: list[str] | None = None) -> Snapshot:
    settings = settings or get_settings()
    rep = settings.reporting_currency
    as_of = pd.Timestamp(as_of or datetime.now(timezone.utc))
    tx = load_transactions(conn, accounts)
    tx = tx[tx["ts"] <= as_of] if not tx.empty else tx
    fx = _fx(conn, settings)
    ledger = replay(tx, settings.cost_method, fx=fx, reporting=rep) if not tx.empty else replay(
        pd.DataFrame(columns=["id", "ts", "account", "type", "symbol", "quantity", "price", "amount", "fees",
                              "tax_withheld", "currency", "split_ratio", "description"]), settings.cost_method)
    warnings = list(ledger.warnings)
    lim = settings.section("collection").get("max_staleness_hours", {}) or {}
    pos = ledger.positions.copy()
    if not pos.empty:
        cls = dict(conn.execute("SELECT symbol, asset_class FROM instrument").fetchall())
        prices = [_last_price(conn, s, as_of) for s in pos["symbol"]]
        pos["price_ts"] = [p[0] for p in prices]
        pos["price"] = [p[1] for p in prices]
        pos["price_source"] = [p[2] for p in prices]
        pos["asset_class"] = pos["symbol"].map(cls)
        rates, exact = zip(*[fx.rate(c, as_of) if c else (np.nan, False) for c in pos["currency"]])
        pos["fx_rate"] = rates
        pos["value_local"] = pos["quantity"] * pos["price"]
        pos["value"] = pos["value_local"] / pos["fx_rate"]
        pos["unrealized_pnl"] = pos["value"] - pos["cost_rep"]
        pos["unrealized_pct"] = pos["unrealized_pnl"] / pos["cost_rep"]
        statuses = []
        for r in pos.itertuples():
            if r.price is None or np.isnan(r.price):
                statuses.append("dégradé"); warnings.append(f"{r.symbol} : aucun prix disponible → non valorisé")
                continue
            age_h = (as_of - (r.price_ts + pd.Timedelta(days=1))).total_seconds() / 3600  # depuis la clôture
            max_h = lim.get("crypto" if r.asset_class == "crypto" else "equity_etf", 96)
            if str(r.price_source).startswith("demo"):
                statuses.append("simulé")
            elif age_h > max_h:
                statuses.append("périmé"); warnings.append(f"{r.symbol} : dernier prix du {r.price_ts.date()} (périmé)")
            else:
                statuses.append("réel" if exact else "estimé")
        pos["status"] = statuses
    cash = ledger.cash.copy()
    if not cash.empty:
        cash["fx_rate"] = [fx.rate(c, as_of)[0] for c in cash["currency"]]
        cash["value"] = cash["amount"] / cash["fx_rate"]
    positions_value = float(pos["value"].sum(skipna=True)) if not pos.empty else 0.0
    cash_value = float(cash["value"].sum()) if not cash.empty else 0.0
    total = positions_value + cash_value
    if not pos.empty:
        pos["weight"] = pos["value"] / total if total else np.nan
    flows = ledger.external_flows
    totals = {
        "total_value": total,
        "positions_value": positions_value,
        "cash_value": cash_value,
        "net_contributions": float(flows["amount_rep"].sum()) if not flows.empty else 0.0,
        "deposits": float(flows.loc[flows["amount_rep"] > 0, "amount_rep"].sum()) if not flows.empty else 0.0,
        "withdrawals": float(-flows.loc[flows["amount_rep"] < 0, "amount_rep"].sum()) if not flows.empty else 0.0,
        "realized_pnl": float(ledger.realized["pnl_rep"].sum()) if not ledger.realized.empty else 0.0,
        "unrealized_pnl": float(pos["unrealized_pnl"].sum(skipna=True)) if not pos.empty else 0.0,
        "income_net": float(ledger.income["net_rep"].sum()) if not ledger.income.empty else 0.0,
        "income_gross": float(ledger.income["gross_rep"].sum()) if not ledger.income.empty else 0.0,
        "fees": float(ledger.fees["amount_rep"].sum()) if not ledger.fees.empty else 0.0,
        "cost_method": settings.cost_method,
        "is_demo": bool(not tx.empty and tx["source"].astype(str).str.startswith("demo").all()),
    }
    # P&L global = valeur − apports nets (inclut réalisé, latent, revenus, frais, change)
    totals["total_pnl"] = total - totals["net_contributions"]
    return Snapshot(as_of, rep, pos, cash, ledger, totals, warnings)


def value_history(conn, settings: Settings | None = None, accounts: list[str] | None = None,
                  end: datetime | None = None) -> pd.DataFrame:
    """Série journalière : valeur positions, cash, total, flux externes et revenus (devise de reporting)."""
    settings = settings or get_settings()
    tx = load_transactions(conn, accounts)
    if tx.empty:
        return pd.DataFrame()
    fx = _fx(conn, settings)
    qty, cash = holdings_timeline(tx)
    syms = sorted({s for _, s in qty.columns if s})
    px = db.close_matrix(conn, syms, adjusted=False)
    start = tx["ts"].min().normalize()
    last_px = px.index.max() if not px.empty else start
    end_ = pd.Timestamp(end).normalize() if end else max(last_px, tx["ts"].max().normalize())
    days = pd.date_range(start, end_, freq="D", tz="UTC")
    qty = qty.reindex(qty.index.union(days)).ffill().fillna(0.0).reindex(days)
    cash = cash.reindex(cash.index.union(days)).ffill().fillna(0.0).reindex(days)
    px = px.reindex(px.index.union(days)).ffill().reindex(days) if not px.empty else px
    ccy_of = dict(conn.execute("SELECT symbol, currency FROM instrument").fetchall())
    out = pd.DataFrame(index=days)
    pos_val = pd.Series(0.0, index=days)
    by_symbol = {}
    for (acc, sym) in qty.columns:
        if not sym or sym not in px.columns:
            continue
        v = qty[(acc, sym)] * px[sym].fillna(0.0) / fx.daily(ccy_of.get(sym, settings.reporting_currency), days)
        by_symbol[sym] = by_symbol.get(sym, 0) + v
        pos_val += v
    cash_val = pd.Series(0.0, index=days)
    for (acc, ccy) in cash.columns:
        cash_val += cash[(acc, ccy)] / fx.daily(ccy, days)
    out["positions_value"] = pos_val
    out["cash_value"] = cash_val
    out["total_value"] = pos_val + cash_val
    led = replay(tx, settings.cost_method, fx=fx, reporting=settings.reporting_currency)
    fl = led.external_flows
    out["external_flow"] = (fl.groupby(fl["ts"].dt.normalize())["amount_rep"].sum()
                            .reindex(days).fillna(0.0)) if not fl.empty else 0.0
    inc = led.income
    out["income"] = (inc.groupby(inc["ts"].dt.normalize())["net_rep"].sum()
                     .reindex(days).fillna(0.0)) if not inc.empty else 0.0
    out["net_contributions"] = out["external_flow"].cumsum()
    r = perf.twr_daily_returns(out["total_value"], out["external_flow"])
    out["twr_index"] = pd.concat([pd.Series([1.0], index=days[:1]), (1 + r).cumprod()])
    for sym, v in by_symbol.items():
        out[f"val:{sym}"] = v
    return out
