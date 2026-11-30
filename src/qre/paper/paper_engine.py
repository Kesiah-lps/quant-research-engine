"""Paper trading : suivi PROSPECTIF de stratégies avec de l'argent fictif. Aucun ordre réel.

À chaque exécution (`qre paper`) :
  1. les signaux paper en attente sont exécutés à l'ouverture de la première bougie finale postérieure
     au signal (même convention que le backtest : décision en t, exécution à t+1) ;
  2. un nouveau signal est calculé sur la dernière bougie close et enregistré (statut « paper »).
Le journal est append-only : les signaux passés ne sont jamais recalculés a posteriori.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from qre.database import db
from qre.strategy_engine.strategies import Strategy


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_book(conn, strategy: str, iid: int, capital: float) -> dict:
    row = conn.execute("SELECT * FROM paper_book WHERE strategy=? AND instrument_id=?", (strategy, iid)).fetchone()
    if row:
        return dict(row)
    conn.execute("INSERT INTO paper_book VALUES (?,?,?,?,?,?,?)", (strategy, iid, capital, 0.0, capital, _now(), _now()))
    return {"strategy": strategy, "instrument_id": iid, "cash": capital, "quantity": 0.0, "initial_capital": capital}


def step(conn, strategy: Strategy, symbol: str, capital: float = 10_000.0, fee_bps: float = 10,
         slippage_bps: float = 5, rebalance_threshold: float = 0.05) -> dict:
    iid = db.instrument_id(conn, symbol)
    if iid is None:
        raise ValueError(f"instrument inconnu : {symbol}")
    key = f"{strategy.name}:{strategy.full_version}"
    bars = db.load_prices(conn, symbol, "1d", final_only=True)
    if len(bars) < 2:
        return {"status": "données insuffisantes"}
    book = ensure_book(conn, key, iid, capital)
    executed = 0
    # 1. exécution des signaux en attente
    pending = conn.execute(
        "SELECT * FROM signal WHERE strategy=? AND strategy_version=? AND instrument_id=? AND universe='paper' "
        "AND status='paper' AND id NOT IN (SELECT signal_id FROM paper_trade WHERE signal_id IS NOT NULL) "
        "ORDER BY ts", (strategy.name, strategy.full_version, iid)).fetchall()
    for s in pending:
        after = bars[bars.index > pd.Timestamp(s["ts"])]
        if after.empty:
            continue  # la bougie d'exécution n'existe pas encore
        ts, o = after.index[0], float(after["open"].iloc[0])
        value = book["cash"] + book["quantity"] * o
        cur_w = book["quantity"] * o / value if value > 0 else 0
        w = float(s["target_weight"])
        if abs(w - cur_w) >= rebalance_threshold or (w == 0 and book["quantity"] > 0):
            dq = w * value / o - book["quantity"]
            px = o * (1 + slippage_bps / 1e4) if dq > 0 else o * (1 - slippage_bps / 1e4)
            if dq > 0:
                dq = min(dq, book["cash"] / (px * (1 + fee_bps / 1e4)))
            fee = abs(dq) * px * fee_bps / 1e4
            book["cash"] -= dq * px + fee
            book["quantity"] += dq
            conn.execute(
                "INSERT INTO paper_trade(strategy,instrument_id,signal_id,ts,side,quantity,price,fees,cash_after,"
                "position_after,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (key, iid, s["id"], ts.strftime("%Y-%m-%dT%H:%M:%SZ"), "BUY" if dq > 0 else "SELL", abs(dq), px, fee,
                 book["cash"], book["quantity"], _now()))
            executed += 1
        else:
            conn.execute("INSERT INTO paper_trade(strategy,instrument_id,signal_id,ts,side,quantity,price,fees,"
                         "cash_after,position_after,created_at) VALUES (?,?,?,?,'HOLD',0,?,0,?,?,?)",
                         (key, iid, s["id"], ts.strftime("%Y-%m-%dT%H:%M:%SZ"), o, book["cash"], book["quantity"], _now()))
    conn.execute("UPDATE paper_book SET cash=?, quantity=?, updated_at=? WHERE strategy=? AND instrument_id=?",
                 (book["cash"], book["quantity"], _now(), key, iid))
    # 2. nouveau signal sur la dernière bougie close
    dec = strategy.decide(bars)
    t = bars.index[-1]
    inputs = {k: (None if pd.isna(v) else float(v)) for k, v in dec.inputs.loc[t].items()}
    cur = conn.execute(
        """INSERT OR IGNORE INTO signal(strategy,strategy_version,instrument_id,ts,direction,target_weight,horizon,
           model_version,inputs_json,justification,risk_check,universe,status,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,'paper','paper',?)""",
        (strategy.name, strategy.full_version, iid, t.strftime("%Y-%m-%dT%H:%M:%SZ"),
         int(np.sign(dec.target_weight.loc[t])), float(dec.target_weight.loc[t]), "1 barre", None,
         json.dumps(inputs), dec.justification.loc[t], dec.risk_check.loc[t], _now()))
    conn.commit()
    last_close = float(bars["close"].iloc[-1])
    value = book["cash"] + book["quantity"] * last_close
    return {"strategy": key, "symbol": symbol, "executed": executed, "new_signal": bool(cur.rowcount),
            "signal_ts": str(t), "target_weight": float(dec.target_weight.loc[t]),
            "value": value, "return_since_start": value / book["initial_capital"] - 1}


def paper_equity(conn, key: str, symbol: str) -> pd.DataFrame:
    """Courbe de valeur paper reconstruite à partir des transactions fictives et des clôtures."""
    iid = db.instrument_id(conn, symbol)
    trades = pd.read_sql_query("SELECT ts, side, quantity, price, fees, cash_after, position_after FROM paper_trade "
                               "WHERE strategy=? AND instrument_id=? ORDER BY ts, id", conn, params=[key, iid])
    book = conn.execute("SELECT * FROM paper_book WHERE strategy=? AND instrument_id=?", (key, iid)).fetchone()
    if book is None:
        return pd.DataFrame()
    bars = db.load_prices(conn, symbol)
    start = pd.Timestamp(book["started_at"]).normalize()
    if not trades.empty:
        trades["ts"] = pd.to_datetime(trades["ts"], utc=True)
        start = min(start, trades["ts"].min())
    c = bars["close"][bars.index >= start]
    if c.empty:
        return pd.DataFrame()
    cash = pd.Series(book["initial_capital"], index=c.index)
    qty = pd.Series(0.0, index=c.index)
    for t in trades.itertuples():
        cash[cash.index >= t.ts] = t.cash_after
        qty[qty.index >= t.ts] = t.position_after
    return pd.DataFrame({"close": c, "cash": cash, "quantity": qty, "value": cash + qty * c})
