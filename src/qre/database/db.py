"""Accès SQLite : connexion, initialisation du schéma, helpers d'upsert idempotent."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

import pandas as pd

SCHEMA_VERSION = 1
_SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: Path | str) -> sqlite3.Connection:
    db_path = Path(db_path)
    if str(db_path) != ":memory:":
        db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), detect_types=0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL") if str(db_path) != ":memory:" else None
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA_FILE.read_text(encoding="utf-8"))
    conn.execute(
        "INSERT OR IGNORE INTO schema_version(version, applied_at) VALUES (?, ?)",
        (SCHEMA_VERSION, utcnow_iso()),
    )
    conn.commit()


@contextmanager
def open_db(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    if db_path is None:
        from qre.common.config import get_settings
        db_path = get_settings().db_path
    conn = connect(db_path)
    try:
        init_db(conn)
        yield conn
        conn.commit()
    finally:
        conn.close()


# --------------------------------------------------------------------------- instruments / comptes
def upsert_instrument(conn, symbol: str, asset_class: str, currency: str, name: str | None = None,
                      exchange: str | None = None, provider: str | None = None,
                      provider_symbol: str | None = None) -> int:
    row = conn.execute("SELECT id FROM instrument WHERE symbol = ?", (symbol,)).fetchone()
    if row:
        conn.execute(
            "UPDATE instrument SET name=COALESCE(?,name), asset_class=?, currency=?, "
            "exchange=COALESCE(?,exchange), provider=COALESCE(?,provider), "
            "provider_symbol=COALESCE(?,provider_symbol) WHERE id=?",
            (name, asset_class, currency, exchange, provider, provider_symbol, row["id"]),
        )
        return int(row["id"])
    cur = conn.execute(
        "INSERT INTO instrument(symbol,name,asset_class,currency,exchange,provider,provider_symbol,created_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (symbol, name, asset_class, currency, exchange, provider, provider_symbol or symbol, utcnow_iso()),
    )
    return int(cur.lastrowid)


def instrument_id(conn, symbol: str) -> int | None:
    row = conn.execute("SELECT id FROM instrument WHERE symbol = ?", (symbol,)).fetchone()
    return int(row["id"]) if row else None


def upsert_account(conn, name: str, provider: str | None = None, base_currency: str = "EUR",
                   type_: str | None = None, universe: str = "real") -> int:
    row = conn.execute("SELECT id FROM account WHERE name = ?", (name,)).fetchone()
    if row:
        return int(row["id"])
    cur = conn.execute(
        "INSERT INTO account(name,provider,base_currency,type,universe,created_at) VALUES (?,?,?,?,?,?)",
        (name, provider, base_currency, type_, universe, utcnow_iso()),
    )
    return int(cur.lastrowid)


# --------------------------------------------------------------------------- prix
PRICE_COLS = ["ts", "open", "high", "low", "close", "volume", "adj_close", "source", "is_final"]


def store_price_bars(conn, instrument_id_: int, interval: str, df: pd.DataFrame) -> int:
    """Upsert idempotent : clé (instrument, intervalle, ts). Relancer n'ajoute pas de doublon.
    Une bougie finale n'est jamais écrasée par une bougie non finale."""
    if df.empty:
        return 0
    now = utcnow_iso()
    rows = []
    for r in df.itertuples(index=False):
        rows.append((
            instrument_id_, interval, r.ts, float(r.open), float(r.high), float(r.low), float(r.close),
            None if pd.isna(r.volume) else float(r.volume),
            None if pd.isna(getattr(r, "adj_close", float("nan"))) else float(r.adj_close),
            r.source, int(r.is_final), now,
        ))
    conn.executemany(
        """INSERT INTO price_bar(instrument_id,interval,ts,open,high,low,close,volume,adj_close,source,is_final,collected_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(instrument_id,interval,ts) DO UPDATE SET
             open=excluded.open, high=excluded.high, low=excluded.low, close=excluded.close,
             volume=excluded.volume, adj_close=excluded.adj_close, source=excluded.source,
             is_final=excluded.is_final, collected_at=excluded.collected_at
           WHERE price_bar.is_final = 0 OR excluded.is_final = 1""",
        rows,
    )
    return len(rows)


def load_prices(conn, symbol: str, interval: str = "1d", final_only: bool = True,
                start: str | None = None, end: str | None = None) -> pd.DataFrame:
    q = ("SELECT p.ts, p.open, p.high, p.low, p.close, p.volume, p.adj_close, p.source, p.is_final "
         "FROM price_bar p JOIN instrument i ON i.id = p.instrument_id "
         "WHERE i.symbol = ? AND p.interval = ?")
    args: list = [symbol, interval]
    if final_only:
        q += " AND p.is_final = 1"
    if start:
        q += " AND p.ts >= ?"; args.append(start)
    if end:
        q += " AND p.ts <= ?"; args.append(end)
    q += " ORDER BY p.ts"
    df = pd.read_sql_query(q, conn, params=args)
    if df.empty:
        return df
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    for c in ["open", "high", "low", "close", "volume", "adj_close"]:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return df.set_index("ts")


def close_matrix(conn, symbols: Iterable[str], interval: str = "1d", adjusted: bool = True) -> pd.DataFrame:
    """Matrice de clôtures. adjusted=True (analyse de rendements) utilise adj_close si disponible ;
    adjusted=False (valorisation d'un portefeuille dont les splits/dividendes sont dans le journal) : close brut."""
    frames = {}
    for s in symbols:
        df = load_prices(conn, s, interval)
        if not df.empty:
            px = df["adj_close"].fillna(df["close"]) if adjusted else df["close"]
            frames[s] = px
    if not frames:
        return pd.DataFrame()
    m = pd.DataFrame(frames)
    m.index = m.index.normalize()
    return m.groupby(level=0).last().sort_index()


# --------------------------------------------------------------------------- FX
def store_fx(conn, df: pd.DataFrame, source: str) -> int:
    now = utcnow_iso()
    rows = [(r.date, r.base, r.quote, float(r.rate), source, now) for r in df.itertuples(index=False)]
    conn.executemany(
        "INSERT INTO fx_rate(date,base,quote,rate,source,collected_at) VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(date,base,quote) DO UPDATE SET rate=excluded.rate, source=excluded.source, "
        "collected_at=excluded.collected_at",
        rows,
    )
    return len(rows)


def start_run(conn, job: str, target: str | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO collection_run(job,target,started_at,status) VALUES (?,?,?, 'running')",
        (job, target, utcnow_iso()),
    )
    conn.commit()
    return int(cur.lastrowid)


def finish_run(conn, run_id: int, status: str, rows_in: int = 0, rows_stored: int = 0,
               rows_rejected: int = 0, last_data_ts: str | None = None, message: str | None = None) -> None:
    row = conn.execute("SELECT started_at FROM collection_run WHERE id=?", (run_id,)).fetchone()
    started = datetime.fromisoformat(row["started_at"]) if row else datetime.now(timezone.utc)
    dur = (datetime.now(timezone.utc) - started).total_seconds()
    conn.execute(
        "UPDATE collection_run SET finished_at=?, status=?, rows_in=?, rows_stored=?, rows_rejected=?, "
        "last_data_ts=?, duration_s=?, message=? WHERE id=?",
        (utcnow_iso(), status, rows_in, rows_stored, rows_rejected, last_data_ts, dur, message, run_id),
    )
    conn.commit()


def log_issue(conn, run_id: int | None, check: str, severity: str, detail: str,
              instrument_id_: int | None = None, ts: str | None = None) -> None:
    conn.execute(
        "INSERT INTO data_quality_issue(run_id,instrument_id,ts,check_name,severity,detail,created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (run_id, instrument_id_, ts, check, severity, detail, utcnow_iso()),
    )
