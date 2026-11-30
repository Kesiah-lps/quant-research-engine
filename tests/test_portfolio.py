from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from conftest import FIX
from qre.database import db
from qre.portfolio_engine import performance as perf
from qre.portfolio_engine.importer import ImportError_, import_transactions_csv, load_transactions
from qre.portfolio_engine.ledger import LedgerError, replay


@pytest.fixture
def tx(conn):
    import_transactions_csv(conn, FIX / "tx_basic.csv")
    return load_transactions(conn)


def test_import_is_idempotent(conn):
    r1 = import_transactions_csv(conn, FIX / "tx_basic.csv")
    r2 = import_transactions_csv(conn, FIX / "tx_basic.csv")
    assert r1["inserted"] == 7 and r2["inserted"] == 0 and r2["skipped"] == 7


def test_invalid_csv_refused_without_partial_write(conn, tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("date,account,type,symbol,quantity,price,amount,fees,currency\n"
                 "2026-01-01,A,DEPOSIT,,0,0,100,0,EUR\n2026-01-02,A,BUY,,1,10,0,0,EUR\n2026-01-03,A,FOO,,0,0,1,0,EUR\n")
    with pytest.raises(ImportError_):
        import_transactions_csv(conn, p)
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0


def test_fifo_realized_and_positions(tx):
    r = replay(tx, "FIFO")
    # coûts : 10×10+1 = 101 ; 10×20+1 = 201. Vente 15×30−1,5 = 448,5 ; coût FIFO = 101 + 5×20,1 = 201,5
    assert r.realized["pnl"].iloc[0] == pytest.approx(448.5 - 201.5)
    pos = r.positions.set_index("symbol").loc["ABC"]
    assert pos["quantity"] == pytest.approx(10)          # 5 restants × split 2
    assert pos["cost"] == pytest.approx(100.5)           # coût inchangé par le split
    assert pos["avg_cost"] == pytest.approx(10.05)


def test_average_cost_differs_from_fifo(tx):
    r = replay(tx, "AVERAGE")
    assert r.realized["pnl"].iloc[0] == pytest.approx(448.5 - 15 * 15.1)
    assert r.positions.set_index("symbol").loc["ABC", "cost"] == pytest.approx(5 * 15.1)


def test_cash_income_fees_and_flows(tx):
    r = replay(tx, "FIFO")
    cash = r.cash.set_index("currency").loc["EUR", "amount"]
    assert cash == pytest.approx(1000 - 101 - 201 + 448.5 + (10 - 1.5) - 2)
    assert r.income["net"].sum() == pytest.approx(8.5) and r.income["gross"].sum() == 10
    assert r.external_flows["amount"].sum() == 1000           # le dépôt n'est pas un profit
    assert r.fees["amount"].sum() == pytest.approx(1 + 1 + 1.5 + 2)


def test_oversell_raises(tx):
    bad = pd.concat([tx, tx[tx["type"] == "SELL"].assign(id=999, quantity=100)])
    with pytest.raises(LedgerError):
        replay(bad, "FIFO")


def test_twr_cahier_des_charges_example():
    # 1 000 € → dépôt de 200 € → 1 230 € : 30 € dus au marché, rendement 2,5 %
    idx = pd.date_range("2026-01-01", periods=2, freq="D")
    v = pd.Series([1000.0, 1230.0], index=idx)
    f = pd.Series([0.0, 200.0], index=idx)
    assert perf.twr(v, f) == pytest.approx(0.025)


def test_twr_neutral_to_deposits():
    idx = pd.date_range("2026-01-01", periods=4, freq="D")
    v1 = pd.Series([100, 110, 121, 133.1], index=idx, dtype=float)
    v2 = pd.Series([100, 110, 121 + 1000 * 1.0, (121 + 1000) * 1.1], index=idx, dtype=float)
    f2 = pd.Series([0, 0, 1000, 0], index=idx, dtype=float)
    # dépôt au jour 3 avec rendement nul ce jour-là dans v1 ? v1 a +10 % chaque jour : on construit v2 cohérent
    v2.iloc[2] = (110 + 1000) * 1.1
    v2.iloc[3] = v2.iloc[2] * 1.1
    assert perf.twr(v1, pd.Series(0.0, index=idx)) == pytest.approx(perf.twr(v2, f2))


def test_xirr_known_value():
    cfs = [(datetime(2025, 1, 1), -1000), (datetime(2026, 1, 1), 1100)]
    assert perf.xirr(cfs) == pytest.approx(0.1, abs=2e-3)


def test_demo_reconciliation(demo_db):
    """Réconciliation : valeur totale = Σ positions + cash ; P&L global = valeur − apports nets."""
    from qre.common.config import get_settings
    from qre.portfolio_engine.valuation import snapshot, value_history
    with db.open_db(demo_db) as c:
        s = snapshot(c, get_settings())
        h = value_history(c, get_settings())
    T = s.totals
    assert T["total_value"] == pytest.approx(s.positions["value"].sum() + s.cash["value"].sum())
    assert T["total_pnl"] == pytest.approx(T["total_value"] - T["net_contributions"])
    assert not s.warnings  # journal de démo cohérent : pas de cash négatif, prix disponibles
    # la dernière valeur historique correspond au snapshot (même prix de clôture)
    assert h["total_value"].iloc[-1] == pytest.approx(T["total_value"], rel=1e-6)
