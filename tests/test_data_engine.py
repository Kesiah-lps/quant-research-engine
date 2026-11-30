import json
from datetime import datetime, timezone

import pandas as pd
import pytest

from conftest import FIX
from qre.data_engine.adapters.binance import parse_klines
from qre.data_engine.adapters.fx import parse_frankfurter
from qre.data_engine.adapters.yahoo import parse_chart
from qre.data_engine.validation import compare_overlap, validate_ohlcv
from qre.database import db

NOW = datetime(2026, 1, 10, tzinfo=timezone.utc)


def bars(rows):
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"]).assign(source="t")


def test_valid_bars_pass():
    df = bars([["2026-01-01", 10, 11, 9, 10.5, 100], ["2026-01-02", 10.5, 12, 10, 11, 120]])
    clean, rep = validate_ohlcv(df, "1d", now=NOW)
    assert len(clean) == 2 and not rep.errors


def test_high_below_low_rejected():
    df = bars([["2026-01-01", 10, 9, 11, 10, 100], ["2026-01-02", 10, 11, 9, 10, 100]])
    clean, rep = validate_ohlcv(df, "1d", now=NOW)
    assert len(clean) == 1
    assert any(i.check == "ohlc_incoherent" for i in rep.errors)


def test_negative_volume_nonpositive_price_missing_rejected():
    df = bars([["2026-01-01", 10, 11, 9, 10, -1], ["2026-01-02", 0, 11, 0, 10, 1],
               ["2026-01-03", None, 11, 9, 10, 1], ["2026-01-04", "abc", 11, 9, 10, 1]])
    clean, rep = validate_ohlcv(df, "1d", now=NOW)
    assert clean.empty
    assert {i.check for i in rep.errors} >= {"volume_negatif", "prix_non_positif", "valeur_manquante"}


def test_duplicates_and_order():
    df = bars([["2026-01-02", 10, 11, 9, 10, 1], ["2026-01-01", 10, 11, 9, 10, 1], ["2026-01-02", 10, 12, 9, 11, 1]])
    clean, rep = validate_ohlcv(df, "1d", now=NOW)
    assert list(clean["ts"]) == ["2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z"]
    assert clean.iloc[1]["close"] == 11  # dernière version conservée
    assert any(i.check == "doublon" for i in rep.warnings)


def test_future_timestamp_rejected_and_in_progress_not_final():
    df = bars([["2026-01-09", 10, 11, 9, 10, 1], ["2026-01-10", 10, 11, 9, 10, 1], ["2026-02-01", 10, 11, 9, 10, 1]])
    clean, rep = validate_ohlcv(df, "1d", now=NOW.replace(hour=12))
    assert len(clean) == 2
    assert clean.set_index("ts").loc["2026-01-10T00:00:00Z", "is_final"] == 0  # bougie en formation
    assert clean.set_index("ts").loc["2026-01-09T00:00:00Z", "is_final"] == 1


def test_weekend_not_a_gap_for_exchange_but_gap_for_crypto():
    df = bars([["2026-01-09", 10, 11, 9, 10, 1], ["2026-01-12", 10, 11, 9, 10, 1]])  # vendredi → lundi
    _, rep_ex = validate_ohlcv(df, "1d", calendar="exchange", now=NOW.replace(month=2))
    _, rep_cr = validate_ohlcv(df, "1d", calendar="24/7", now=NOW.replace(month=2))
    assert not any(i.check == "trou" for i in rep_ex.issues)
    assert any(i.check == "trou" for i in rep_cr.issues)


def test_binance_parser_recorded_response():
    payload = json.loads((FIX / "binance_klines.json").read_text())
    df = parse_klines(payload, now_ms=1700200000000)
    assert list(df["ts"]) == ["2023-11-14T22:13:20Z", "2023-11-15T22:13:20Z", "2023-11-16T22:13:20Z"]
    assert df["is_final"].tolist() == [1, 1, 0]  # la 3e bougie n'est pas close
    clean, rep = validate_ohlcv(df, "1d", now=datetime(2023, 11, 17, tzinfo=timezone.utc))
    assert len(clean) == 3 and not rep.errors
    assert float(clean["close"].iloc[1]) == 37900.0


def test_yahoo_parser_recorded_response():
    df, info = parse_chart(json.loads((FIX / "yahoo_chart.json").read_text()))
    assert info["currency"] == "USD" and info["dividends"][0]["amount"] == 0.24
    assert df["ts"].iloc[0] == "2023-11-15T00:00:00Z"  # jour de cotation local
    assert df["adj_close"].iloc[0] == 187.1


def test_frankfurter_parser():
    df = parse_frankfurter(json.loads((FIX / "frankfurter.json").read_text()))
    assert len(df) == 3 and set(df["quote"]) == {"USD"} and df["base"].iloc[0] == "EUR"


def test_store_is_idempotent_and_final_not_overwritten(conn):
    iid = db.upsert_instrument(conn, "XYZ", "crypto", "USDT")
    df = bars([["2026-01-01", 10, 11, 9, 10, 1], ["2026-01-02", 10, 11, 9, 10.5, 1]])
    clean, _ = validate_ohlcv(df, "1d", now=NOW)
    db.store_price_bars(conn, iid, "1d", clean)
    db.store_price_bars(conn, iid, "1d", clean)  # relance
    assert conn.execute("SELECT COUNT(*) FROM price_bar").fetchone()[0] == 2
    # une bougie finale n'est pas écrasée par une version non finale
    nf = clean.copy(); nf["is_final"] = 0; nf["close"] = 99
    db.store_price_bars(conn, iid, "1d", nf)
    assert db.load_prices(conn, "XYZ")["close"].tolist() == [10, 10.5]


def test_provider_correction_detected(conn):
    iid = db.upsert_instrument(conn, "XYZ", "crypto", "USDT")
    clean, _ = validate_ohlcv(bars([["2026-01-01", 10, 11, 9, 10, 1]]), "1d", now=NOW)
    db.store_price_bars(conn, iid, "1d", clean)
    stored = db.load_prices(conn, "XYZ", final_only=False)
    new, _ = validate_ohlcv(bars([["2026-01-01", 10, 11, 9, 10.2, 1]]), "1d", now=NOW)
    assert compare_overlap(stored, new)[0].check == "correction_fournisseur"
