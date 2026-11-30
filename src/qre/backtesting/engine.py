"""Backtesting reproductible (doc. technique §10).

Chronologie stricte :
  1. en clôture de t, la stratégie fixe une exposition cible w_t (données ≤ t) ;
  2. l'ordre est exécuté à l'OUVERTURE de t+1, au prix open × (1 ± slippage), frais en bps du notionnel ;
  3. le portefeuille est valorisé à la clôture de chaque barre.
Aucun ordre réel n'est jamais envoyé.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from qre.strategy_engine.strategies import BuyAndHold, Strategy


@dataclass
class Assumptions:
    initial_capital: float = 10_000.0
    fee_bps: float = 10.0
    slippage_bps: float = 5.0
    rebalance_threshold: float = 0.05     # ignore les ajustements < 5 points d'exposition
    execution: str = "next_open"
    risk_free_rate: float = 0.0           # annuel
    allow_fractional: bool = True


@dataclass
class BacktestResult:
    strategy: str
    version: str
    params: dict
    assumptions: Assumptions
    equity: pd.Series
    exposure: pd.Series
    trades: pd.DataFrame
    decisions: pd.DataFrame
    metrics: dict
    benchmark_equity: pd.Series | None = None
    benchmark_metrics: dict = field(default_factory=dict)


def run_backtest(bars: pd.DataFrame, strategy: Strategy, a: Assumptions | None = None,
                 with_benchmark: bool = True) -> BacktestResult:
    a = a or Assumptions()
    bars = bars[["open", "high", "low", "close"]].astype(float).dropna().sort_index()
    dec = strategy.decide(bars)
    target = dec.target_weight.reindex(bars.index).fillna(0.0)
    fee, slip = a.fee_bps / 1e4, a.slippage_bps / 1e4
    cash, qty = a.initial_capital, 0.0
    eq, expo, trades = [], [], []
    opens, closes, idx = bars["open"].values, bars["close"].values, bars.index
    for i in range(len(bars)):
        if i > 0:  # exécution à l'ouverture de i de la décision prise en i-1
            w = target.iloc[i - 1]
            value_open = cash + qty * opens[i]
            cur_w = qty * opens[i] / value_open if value_open > 0 else 0.0
            if abs(w - cur_w) >= a.rebalance_threshold or (w == 0 and qty > 0):
                desired_qty = w * value_open / opens[i]
                dq = desired_qty - qty
                if dq > 0:
                    px = opens[i] * (1 + slip)
                    dq = min(dq, cash / (px * (1 + fee)))   # pas de levier
                else:
                    px = opens[i] * (1 - slip)
                if abs(dq) > 1e-12:
                    notional = abs(dq) * px
                    f = notional * fee
                    cash -= dq * px + f
                    qty += dq
                    trades.append({"ts": idx[i], "side": "BUY" if dq > 0 else "SELL", "quantity": abs(dq),
                                   "price": px, "fees": f, "slippage": abs(px - opens[i]) * abs(dq),
                                   "target_weight": w, "justification": dec.justification.iloc[i - 1]})
        value = cash + qty * closes[i]
        eq.append(value)
        expo.append(qty * closes[i] / value if value > 0 else 0.0)
    equity = pd.Series(eq, index=idx, name="equity")
    exposure = pd.Series(expo, index=idx, name="exposure")
    tr = pd.DataFrame(trades, columns=["ts", "side", "quantity", "price", "fees", "slippage", "target_weight",
                                       "justification"])
    decisions = pd.concat([dec.target_weight.rename("target_weight"), dec.justification.rename("justification"),
                           dec.risk_check.rename("risk_check"), dec.inputs], axis=1)
    m = compute_metrics(equity, tr, a, exposure)
    res = BacktestResult(strategy.name, strategy.full_version, strategy.params, a, equity, exposure, tr, decisions, m)
    if with_benchmark and strategy.name != "buy_and_hold":
        b = run_backtest(bars, BuyAndHold(), a, with_benchmark=False)
        res.benchmark_equity, res.benchmark_metrics = b.equity, b.metrics
    return res


def _ppy(index) -> int:
    return 365 if np.mean(pd.DatetimeIndex(index).dayofweek >= 5) > 0.2 else 252


def compute_metrics(equity: pd.Series, trades: pd.DataFrame, a: Assumptions, exposure: pd.Series | None = None) -> dict:
    r = equity.pct_change().dropna()
    ppy = _ppy(equity.index)
    years = len(r) / ppy if len(r) else np.nan
    total = float(equity.iloc[-1] / equity.iloc[0] - 1)
    rf = a.risk_free_rate / ppy
    ex = r - rf
    downside = np.sqrt(np.mean(np.minimum(ex, 0) ** 2)) if len(ex) else np.nan
    dd = equity / equity.cummax() - 1
    # P&L par aller-retour (achats → ventes) pour win rate / profit factor
    rt = _round_trips(trades)
    gains, losses = rt[rt > 0].sum(), -rt[rt < 0].sum()
    traded = float((trades["quantity"] * trades["price"]).sum()) if len(trades) else 0.0
    return {
        "cumulative_return": total,
        "annualized_return": float((1 + total) ** (1 / years) - 1) if years and years > 0 else None,
        "annualized_volatility": float(r.std(ddof=1) * np.sqrt(ppy)) if len(r) > 2 else None,
        "sharpe": float(ex.mean() / r.std(ddof=1) * np.sqrt(ppy)) if len(r) > 2 and r.std() > 0 else None,
        "sortino": float(ex.mean() / downside * np.sqrt(ppy)) if downside and downside > 0 else None,
        "max_drawdown": float(dd.min()),
        "n_trades": int(len(trades)),
        "n_round_trips": int(len(rt)),
        "win_rate": float((rt > 0).mean()) if len(rt) else None,
        "profit_factor": float(gains / losses) if losses > 0 else None,
        "turnover_annual": float(traded / equity.mean() / years) if years and years > 0 else None,
        "total_fees": float(trades["fees"].sum()) if len(trades) else 0.0,
        "total_slippage": float(trades["slippage"].sum()) if len(trades) else 0.0,
        "avg_exposure": float(exposure.mean()) if exposure is not None else None,
        "periods_per_year": ppy, "years": years,
        "start": str(equity.index[0].date()), "end": str(equity.index[-1].date()),
    }


def _round_trips(trades: pd.DataFrame) -> pd.Series:
    """P&L par cycle complet ouverture → retour à zéro (coût moyen, frais inclus)."""
    out, qty, cost = [], 0.0, 0.0
    realized = 0.0
    for t in trades.itertuples():
        if t.side == "BUY":
            qty += t.quantity; cost += t.quantity * t.price + t.fees
        else:
            avg = cost / qty if qty else 0
            realized += t.quantity * t.price - t.fees - avg * t.quantity
            cost -= avg * t.quantity; qty -= t.quantity
            if qty <= 1e-9:
                out.append(realized); realized, qty, cost = 0.0, 0.0, 0.0
    return pd.Series(out, dtype=float)


def sensitivity(bars: pd.DataFrame, strategy: Strategy, fee_grid=(0, 10, 25, 50), slip_grid=(0, 5, 20)) -> pd.DataFrame:
    """Robustesse aux hypothèses de coûts : la stratégie survit-elle à des coûts conservateurs ?"""
    rows = []
    for f in fee_grid:
        for s in slip_grid:
            m = run_backtest(bars, strategy, Assumptions(fee_bps=f, slippage_bps=s), with_benchmark=False).metrics
            rows.append({"fee_bps": f, "slippage_bps": s, "annualized_return": m["annualized_return"],
                         "sharpe": m["sharpe"], "max_drawdown": m["max_drawdown"]})
    return pd.DataFrame(rows)


def split_in_out(bars: pd.DataFrame, strategy: Strategy, split: float = 0.6, a: Assumptions | None = None) -> dict:
    """Validation hors échantillon : métriques séparées in-sample / out-of-sample (paramètres figés)."""
    k = int(len(bars) * split)
    warm = 250  # historique de chauffe pour les indicateurs, exclu de l'évaluation OOS
    ins = run_backtest(bars.iloc[:k], strategy, a, with_benchmark=True)
    oos_full = run_backtest(bars.iloc[max(0, k - warm):], strategy, a, with_benchmark=True)
    eq = oos_full.equity.iloc[min(warm, k):]
    oos_m = compute_metrics(eq / eq.iloc[0] * (a or Assumptions()).initial_capital,
                            oos_full.trades[oos_full.trades["ts"] >= eq.index[0]], a or Assumptions(),
                            oos_full.exposure.loc[eq.index])
    beq = oos_full.benchmark_equity.loc[eq.index] if oos_full.benchmark_equity is not None else None
    b_m = compute_metrics(beq, pd.DataFrame(columns=["quantity", "price", "fees", "slippage", "side"]),
                          a or Assumptions()) if beq is not None else {}
    return {"in_sample": ins.metrics, "out_of_sample": oos_m, "oos_benchmark": b_m,
            "split_date": str(bars.index[k].date())}


def save_backtest(conn, res: BacktestResult, instrument_id: int | None, symbol: str) -> int:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    h = hashlib.sha1(pd.util.hash_pandas_object(res.equity).values.tobytes()).hexdigest()[:16]
    eq_json = json.dumps({"ts": [d.strftime("%Y-%m-%d") for d in res.equity.index],
                          "equity": [round(v, 4) for v in res.equity.values],
                          "benchmark": [round(v, 4) for v in res.benchmark_equity.values]
                          if res.benchmark_equity is not None else None})
    cur = conn.execute(
        """INSERT INTO backtest_run(strategy,strategy_version,instrument_id,period_start,period_end,assumptions_json,
           metrics_json,benchmark_metrics_json,equity_json,data_hash,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (res.strategy, res.version, instrument_id, res.metrics["start"], res.metrics["end"],
         json.dumps({**asdict(res.assumptions), "params": res.params, "symbol": symbol}),
         json.dumps(res.metrics), json.dumps(res.benchmark_metrics), eq_json, h, now))
    rid = int(cur.lastrowid)
    conn.executemany("INSERT INTO backtest_trade(run_id,ts,side,quantity,price,fees,slippage) VALUES (?,?,?,?,?,?,?)",
                     [(rid, t.ts.strftime("%Y-%m-%dT%H:%M:%SZ"), t.side, t.quantity, t.price, t.fees, t.slippage)
                      for t in res.trades.itertuples()])
    # signaux de backtest (changements d'exposition seulement), statut « simulé »
    d = res.decisions
    changes = d[d["target_weight"].diff().abs().fillna(1) > 1e-9]
    conn.executemany(
        """INSERT OR IGNORE INTO signal(strategy,strategy_version,instrument_id,ts,direction,target_weight,horizon,
           model_version,inputs_json,justification,risk_check,universe,status,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,'backtest','simulé',?)""",
        [(res.strategy, res.version, instrument_id, ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
          int(np.sign(r.target_weight)), float(r.target_weight), "jusqu'au prochain signal", None,
          json.dumps({k: (None if pd.isna(v) else float(v)) for k, v in r.items()
                      if k not in ("target_weight", "justification", "risk_check")}),
          r.justification, r.risk_check, now) for ts, r in changes.iterrows()])
    conn.commit()
    return rid
