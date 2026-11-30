"""Données de démonstration SYNTHÉTIQUES — pour tester le système sans connexion.

Tout est marqué source='demo-synthetic' et comptes préfixés 'DEMO-'. Le dashboard l'affiche clairement.
Ces prix ne sont PAS des prix de marché réels.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from qre.database import db

DEMO_SOURCE = "demo-synthetic"

# symbole, nom, classe, devise, prix initial, drift annuel, vol annuelle, calendrier
DEMO_UNIVERSE = [
    ("BTCUSDT", "Bitcoin (démo)", "crypto", "USDT", 30000, 0.35, 0.60, "24/7"),
    ("ETHUSDT", "Ethereum (démo)", "crypto", "USDT", 1800, 0.30, 0.75, "24/7"),
    ("SOLUSDT", "Solana (démo)", "crypto", "USDT", 25, 0.40, 1.00, "24/7"),
    ("CW8.PA", "MSCI World ETF (démo)", "etf", "EUR", 380, 0.08, 0.15, "bday"),
    ("AAPL", "Apple (démo)", "equity", "USD", 150, 0.12, 0.28, "bday"),
    ("SPY", "S&P 500 ETF (démo)", "etf", "USD", 400, 0.09, 0.17, "bday"),
]


def _gbm(rng, n, s0, mu, sigma, periods_per_year, df_t=5):
    """Prix log-normaux à volatilité GARCH(1,1) et innovations Student-t (queues épaisses)."""
    dt = 1 / periods_per_year
    z = rng.standard_t(df_t, n) / np.sqrt(df_t / (df_t - 2))
    var_lr = sigma ** 2 * dt
    alpha, beta = 0.08, 0.90
    omega = var_lr * (1 - alpha - beta)
    h, eps = np.empty(n), np.empty(n)
    h[0] = var_lr
    for t in range(n):
        if t:
            h[t] = omega + alpha * eps[t - 1] ** 2 + beta * h[t - 1]
        eps[t] = np.sqrt(h[t]) * z[t]
    r = (mu - 0.5 * sigma ** 2) * dt + eps
    return s0 * np.exp(np.cumsum(r))


def generate_prices(end: datetime | None = None, days: int = 1200, seed: int = 42) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    end = (end or datetime.now(timezone.utc)).replace(hour=0, minute=0, second=0, microsecond=0)
    end_ts = pd.Timestamp(end) - pd.Timedelta(days=1)  # dernière bougie close = hier
    out = {}
    for sym, _, cls, _, s0, mu, sig, cal in DEMO_UNIVERSE:
        idx = pd.date_range(end=end_ts, periods=days, freq="D", tz="UTC")
        if cal == "bday":
            idx = idx[idx.dayofweek < 5]
        ppy = 365 if cal == "24/7" else 252
        close = _gbm(rng, len(idx), s0, mu, sig, ppy)
        prev = np.r_[s0, close[:-1]]
        open_ = prev * (1 + rng.normal(0, sig / np.sqrt(ppy) * 0.1, len(idx)))
        hi = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, sig / np.sqrt(ppy) * 0.5, len(idx))))
        lo = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, sig / np.sqrt(ppy) * 0.5, len(idx))))
        vol = rng.lognormal(10, 0.5, len(idx))
        out[sym] = pd.DataFrame({
            "ts": idx.strftime("%Y-%m-%dT%H:%M:%SZ"), "open": open_, "high": hi, "low": lo, "close": close,
            "volume": vol, "adj_close": np.nan, "source": DEMO_SOURCE, "is_final": 1,
        })
    return out


def generate_fx(dates: pd.DatetimeIndex, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    bd = dates[dates.dayofweek < 5]
    x = np.zeros(len(bd))  # processus d'Ornstein-Uhlenbeck autour de 1,10 (réaliste pour EUR/USD)
    for i in range(1, len(bd)):
        x[i] = x[i - 1] * 0.995 + rng.normal(0, 0.004)
    rate = 1.10 * np.exp(x)
    return pd.DataFrame({"date": bd.strftime("%Y-%m-%d"), "base": "EUR", "quote": "USD", "rate": rate})


def build_demo_transactions(prices: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Journal cohérent avec les prix synthétiques : dépôts, achats, ventes, dividendes, intérêts, frais."""
    def px(sym, i):
        return float(prices[sym]["close"].iloc[i])

    def day(sym, i):
        return prices[sym]["ts"].iloc[i][:10]

    rows = []

    def add(d, acc, typ, sym="", q=0.0, p=0.0, amt=0.0, fees=0.0, ccy="EUR", tax=0.0, ratio=None, desc=""):
        rows.append({"date": d, "account": acc, "type": typ, "symbol": sym, "quantity": round(q, 8),
                     "price": round(p, 6), "amount": round(amt, 2), "fees": round(fees, 2), "currency": ccy,
                     "tax_withheld": round(tax, 2), "split_ratio": ratio, "reference": "", "description": desc})

    B, X = "DEMO-Courtier-PEA-CTO", "DEMO-Exchange-Crypto"
    n_cw8 = len(prices["CW8.PA"])
    # --- courtier
    add(day("CW8.PA", 0), B, "DEPOSIT", amt=10000, desc="Virement initial")
    add(day("CW8.PA", 1), B, "BUY", "CW8.PA", 12, px("CW8.PA", 1), fees=4.5)
    add(day("AAPL", 2), B, "BUY", "AAPL", 15, px("AAPL", 2), fees=2.0, ccy="USD")
    add(day("SPY", 3), B, "BUY", "SPY", 5, px("SPY", 3), fees=2.0, ccy="USD")
    add(day("AAPL", 1), B, "DEPOSIT", amt=5000, ccy="USD", desc="Dépôt USD")
    for k, i in enumerate(range(60, n_cw8 - 5, 63)):  # apports trimestriels + achats
        add(day("CW8.PA", i), B, "DEPOSIT", amt=600, desc="Apport programmé")
        add(day("CW8.PA", i + 1), B, "BUY", "CW8.PA", 1, px("CW8.PA", i + 1), fees=1.0)
        add(day("AAPL", min(i + 2, len(prices['AAPL']) - 1)), B, "DIVIDEND", "AAPL",
            amt=15 * 0.24, tax=15 * 0.24 * 0.15, ccy="USD", desc="Dividende trimestriel")
        if k % 2 == 1:
            add(day("SPY", min(i + 3, len(prices['SPY']) - 1)), B, "DIVIDEND", "SPY",
                amt=5 * 1.6, tax=5 * 1.6 * 0.15, ccy="USD", desc="Distribution")
    i_sell = n_cw8 // 2
    add(day("AAPL", i_sell), B, "SELL", "AAPL", 5, px("AAPL", i_sell), fees=2.0, ccy="USD", desc="Prise de bénéfices")
    add(day("CW8.PA", i_sell + 10), B, "FEE", amt=12, desc="Frais de tenue de compte")
    add(day("CW8.PA", i_sell + 20), B, "WITHDRAWAL", amt=500, desc="Retrait")
    # --- exchange crypto (cash en USDT)
    n_btc = len(prices["BTCUSDT"])
    add(day("BTCUSDT", 5), X, "DEPOSIT", amt=9000, ccy="USDT", desc="Dépôt stablecoin")
    add(day("BTCUSDT", 6), X, "BUY", "BTCUSDT", 0.1, px("BTCUSDT", 6), fees=0.001 * 0.1 * px("BTCUSDT", 6), ccy="USDT")
    add(day("ETHUSDT", 6), X, "BUY", "ETHUSDT", 1.0, px("ETHUSDT", 6), fees=0.001 * px("ETHUSDT", 6), ccy="USDT")
    add(day("SOLUSDT", 30), X, "BUY", "SOLUSDT", 20, px("SOLUSDT", 30), fees=0.001 * 20 * px("SOLUSDT", 30), ccy="USDT")
    add(day("BTCUSDT", 200), X, "BUY", "BTCUSDT", 0.05, px("BTCUSDT", 200), fees=0.001 * 0.05 * px("BTCUSDT", 200), ccy="USDT")
    for i in range(30, n_btc - 1, 30):
        add(day("BTCUSDT", i), X, "INTEREST", amt=1.5, ccy="USDT", desc="Intérêts staking/épargne")
    i_s = int(n_btc * 0.7)
    add(day("BTCUSDT", i_s), X, "SELL", "BTCUSDT", 0.08, px("BTCUSDT", i_s), fees=0.001 * 0.08 * px("BTCUSDT", i_s), ccy="USDT")
    df = pd.DataFrame(rows).sort_values(["date"], kind="stable").reset_index(drop=True)
    return df


def load_demo(conn, root: Path, seed: int = 42) -> dict:
    prices = generate_prices(seed=seed)
    for sym, name, cls, ccy, *_ in DEMO_UNIVERSE:
        iid = db.upsert_instrument(conn, sym, cls, ccy, name=name, provider="demo")
        db.store_price_bars(conn, iid, "1d", prices[sym])
    all_days = pd.to_datetime(prices["BTCUSDT"]["ts"], utc=True)
    db.store_fx(conn, generate_fx(pd.DatetimeIndex(all_days)), DEMO_SOURCE)
    tx = build_demo_transactions(prices)
    sample = root / "data" / "samples" / "demo_transactions.csv"
    sample.parent.mkdir(parents=True, exist_ok=True)
    tx.to_csv(sample, index=False)
    from qre.portfolio_engine.importer import import_transactions_csv
    res = import_transactions_csv(conn, sample, source=DEMO_SOURCE)
    run = db.start_run(conn, "demo:load", "synthetic")
    db.finish_run(conn, run, "success", rows_stored=sum(len(p) for p in prices.values()),
                  last_data_ts=prices["BTCUSDT"]["ts"].iloc[-1], message="données synthétiques de démonstration")
    conn.commit()
    return {"instruments": len(prices), "transactions": res}
