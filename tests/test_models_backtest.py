import numpy as np
import pandas as pd
import pytest

from qre.backtesting.engine import Assumptions, run_backtest
from qre.database import db
from qre.prediction_engine.datasets import TargetSpec, assert_no_lookahead, make_dataset
from qre.prediction_engine.evaluation import evaluate_all, walk_forward
from qre.prediction_engine.models import HistoricalMean, garch11_fit
from qre.strategy_engine.strategies import SMACrossover, Strategy, Decision, expected_value


def synthetic_bars(n=800, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2022-01-01", periods=n, freq="D", tz="UTC")
    c = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, n)))
    o = np.r_[100, c[:-1]]
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.01, "low": np.minimum(o, c) * 0.99, "close": c},
                        index=idx)


def test_features_have_no_lookahead():
    c = synthetic_bars()["close"]
    for k in ["return", "direction", "variance"]:
        assert assert_no_lookahead(c, TargetSpec("X", k))


def test_target_is_future_return():
    c = synthetic_bars()["close"]
    X, y = make_dataset(c, TargetSpec("X", "return", 1))
    t = X.index[100]
    nxt = c.index[c.index.get_loc(t) + 1]
    assert y.loc[t] == pytest.approx(np.log(c.loc[nxt] / c.loc[t]))


def test_walk_forward_trains_only_on_past():
    seen = []

    class Spy(HistoricalMean):
        def fit(self, X, y):
            seen.append(X.index.max()); return super().fit(X, y)

        def predict(self, X):
            assert seen[-1] < X.index.min()
            return super().predict(X)

    c = synthetic_bars()["close"]
    X, y = make_dataset(c, TargetSpec("X"))
    p = walk_forward(Spy(), X, y, 300, 50)
    assert p.index.min() == X.index[300]


def test_garch_recovers_parameters():
    rng = np.random.default_rng(5)
    n, w, a, b = 6000, 1e-6, 0.08, 0.9
    h, r = np.empty(n), np.empty(n)
    h[0] = w / (1 - a - b)
    for t in range(n):
        if t:
            h[t] = w + a * r[t - 1] ** 2 + b * h[t - 1]
        r[t] = np.sqrt(h[t]) * rng.normal()
    th = garch11_fit(r)
    assert th["alpha"] == pytest.approx(a, abs=0.03) and th["beta"] == pytest.approx(b, abs=0.04)


def test_evaluate_all_variance_runs(demo_db):
    with db.open_db(demo_db) as c:
        close = db.load_prices(c, "BTCUSDT")["close"]
    ev = evaluate_all(close, TargetSpec("BTCUSDT", "variance"))
    assert set(ev["results"]) == {"rolling_variance", "ewma_riskmetrics", "garch11", "har_rv"}
    assert ev["results"]["rolling_variance"]["skill_vs_baseline"] == pytest.approx(0)


def test_backtest_does_not_use_future_prices():
    bars = synthetic_bars()
    t = bars.index[500]
    r1 = run_backtest(bars, SMACrossover(fast=10, slow=50))
    b2 = bars.copy()
    b2.loc[b2.index > t, ["open", "high", "low", "close"]] *= 3
    r2 = run_backtest(b2, SMACrossover(fast=10, slow=50))
    pd.testing.assert_series_equal(r1.equity.loc[:t], r2.equity.loc[:t])


def test_execution_happens_next_open_and_costs_applied():
    bars = synthetic_bars(50)

    class OnceLong(Strategy):
        name = "once"

        def decide(self, b):
            w = pd.Series(0.0, index=b.index); w.iloc[10:] = 1.0
            return Decision(w, pd.Series("", index=b.index), pd.DataFrame(index=b.index),
                            pd.Series("ok", index=b.index))

    a = Assumptions(fee_bps=10, slippage_bps=5, initial_capital=1000)
    res = run_backtest(bars, OnceLong(), a, with_benchmark=False)
    tr = res.trades.iloc[0]
    assert tr["ts"] == bars.index[11]                                  # décision en 10 → exécution en 11
    assert tr["price"] == pytest.approx(bars["open"].iloc[11] * 1.0005)  # slippage
    assert tr["fees"] == pytest.approx(tr["quantity"] * tr["price"] * 0.001)
    free = run_backtest(bars, OnceLong(), Assumptions(fee_bps=0, slippage_bps=0, initial_capital=1000),
                        with_benchmark=False)
    assert free.equity.iloc[-1] > res.equity.iloc[-1]


def test_expected_value():
    assert expected_value(0.6, 100, 100, 5) == pytest.approx(15)
