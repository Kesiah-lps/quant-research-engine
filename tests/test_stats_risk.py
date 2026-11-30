import numpy as np
import pandas as pd
import pytest

from qre.risk_engine import risk
from qre.statistical_engine import stats as st


def test_returns_known_series():
    p = pd.Series([100.0, 110.0, 99.0], index=pd.date_range("2026-01-01", periods=3))
    assert st.simple_returns(p).tolist() == pytest.approx([0.10, -0.10])
    g = st.log_returns(p)
    assert g.sum() == pytest.approx(np.log(99 / 100))  # Σ g_t = ln(P_T/P_0)


def test_annualized_vol_convention():
    r = pd.Series([0.01, -0.01] * 50, index=pd.date_range("2026-01-01", periods=100))
    assert st.annualized_vol(r, 365) == pytest.approx(r.std(ddof=1) * np.sqrt(365))
    assert st.periods_per_year(r.index) == 365
    assert st.periods_per_year(pd.bdate_range("2026-01-01", periods=100)) == 252


def test_normality_rejected_for_student_t():
    rng = np.random.default_rng(0)
    r = pd.Series(rng.standard_t(3, 2000) * 0.01, index=pd.date_range("2020-01-01", periods=2000))
    res = st.normality_tests(r)
    assert all(t.p_value < 0.01 for t in res)
    assert "p" in res[0].reading


def test_adf_on_random_walk_vs_returns():
    rng = np.random.default_rng(1)
    rw = pd.Series(np.cumsum(rng.normal(size=1000)))
    assert st.adf_test(rw).p_value > 0.05
    assert st.adf_test(rw.diff()).p_value < 0.01


def test_drawdown_known():
    v = pd.Series([100, 120, 90, 130, 117], index=pd.date_range("2026-01-01", periods=5), dtype=float)
    dd = risk.drawdown_series(v)
    assert dd.min() == pytest.approx(90 / 120 - 1)
    m = risk.max_drawdown(v)
    assert m["max_drawdown"] == pytest.approx(-0.25) and m["current_drawdown"] == pytest.approx(117 / 130 - 1)
    assert m["recovery"] == v.index[3]


def test_var_es_historical_and_parametric():
    rng = np.random.default_rng(2)
    r = pd.Series(rng.normal(0, 0.01, 100_000), index=pd.date_range("2000-01-01", periods=100_000, freq="h"))
    h = risk.var_es(r, 0.95, 1, "historical")
    p = risk.var_es(r, 0.95, 1, "parametric")
    assert h["var"] == pytest.approx(1.645 * 0.01, rel=0.03)
    assert p["es"] == pytest.approx(2.063 * 0.01, rel=0.03)
    assert h["es"] > h["var"]
    assert risk.var_es(r, 0.95, 10)["var"] == pytest.approx(h["var"] * np.sqrt(10))


def test_var_requires_sample():
    with pytest.raises(ValueError):
        risk.var_es(pd.Series([0.01] * 10, index=pd.date_range("2026-01-01", periods=10)))


def test_concentration():
    c = risk.concentration(pd.Series({"A": 50.0, "B": 50.0}))
    assert c["hhi"] == pytest.approx(0.5) and c["effective_n"] == pytest.approx(2)
    c2 = risk.concentration(pd.Series({"A": 0.6, "B": 0.2}), normalize=False)
    assert c2["max_weight"] == pytest.approx(0.6)


def test_stress_test_fx_and_class():
    pos = pd.DataFrame({"value": [1000.0, 500.0], "asset_class": ["crypto", "etf"], "currency": ["USDT", "EUR"]})
    out = risk.stress_test(pos, 0.0, {"x": {"crypto": -0.5, "fx:USD": -0.1}}).iloc[0]
    assert out["impact"] == pytest.approx(1000 * (0.5 * 0.9 - 1))
