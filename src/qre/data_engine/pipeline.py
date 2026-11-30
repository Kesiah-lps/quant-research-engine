"""Pipeline de collecte : source → adaptateur → validation → stockage traçable (doc. technique §4.2)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from qre.common.config import Settings, get_settings
from qre.common.logging_setup import get_logger
from qre.database import db
from qre.data_engine.adapters.base import PriceAdapter, SourceError
from qre.data_engine.adapters.binance import BinanceAdapter
from qre.data_engine.adapters.fx import fetch_fx
from qre.data_engine.adapters.yahoo import YahooAdapter
from qre.data_engine.validation import compare_overlap, validate_ohlcv

log = get_logger("data_engine.pipeline")


def get_adapter(provider: str, settings: Settings) -> PriceAdapter:
    c = settings.section("collection")
    kw = {"timeout": c.get("http_timeout_s", 20), "retries": c.get("retries", 3)}
    if provider == "binance":
        return BinanceAdapter(**kw)
    if provider == "yahoo":
        return YahooAdapter(**kw)
    raise ValueError(f"fournisseur inconnu : {provider}")


def register_universe(conn, settings: Settings | None = None) -> list[dict]:
    settings = settings or get_settings()
    out = []
    for it in settings.universe():
        ccy = it.get("currency") or it.get("quote") or "USD"
        iid = db.upsert_instrument(conn, it["symbol"], it.get("asset_class", "equity"), ccy,
                                   name=it.get("name"), provider=it.get("provider"))
        out.append({**it, "id": iid, "currency": ccy})
    conn.commit()
    return out


def collect_instrument(conn, inst: dict, interval: str = "1d", history_days: int = 1500,
                       adapter: PriceAdapter | None = None, settings: Settings | None = None,
                       now: datetime | None = None, save_raw: bool = True) -> dict:
    settings = settings or get_settings()
    now = now or datetime.now(timezone.utc)
    adapter = adapter or get_adapter(inst["provider"], settings)
    run_id = db.start_run(conn, f"collect:{adapter.name}", inst["symbol"])
    try:
        stored = db.load_prices(conn, inst["symbol"], interval, final_only=False)
        if stored.empty:
            start = now - timedelta(days=history_days)
        else:  # recouvrement de 3 périodes pour détecter les corrections fournisseur
            start = stored.index.max().to_pydatetime() - timedelta(days=3 if interval == "1d" else 1)
        raw = adapter.fetch_ohlcv(inst.get("provider_symbol") or inst["symbol"], interval, start, now)
        if save_raw and not raw.empty:
            raw_dir = settings.root / "data" / "raw" / adapter.name
            raw_dir.mkdir(parents=True, exist_ok=True)
            raw.to_csv(raw_dir / f"{inst['symbol']}_{interval}_run{run_id}.csv", index=False)
        clean, rep = validate_ohlcv(raw, interval, calendar=adapter.calendar, now=now)
        issues = rep.issues + compare_overlap(stored, clean)
        for i in issues:
            db.log_issue(conn, run_id, i.check, i.severity, i.detail, inst["id"], i.ts)
        n = db.store_price_bars(conn, inst["id"], interval, clean)
        last_ts = clean["ts"].max() if not clean.empty else None
        status = "success" if not rep.errors else "partial"
        if raw.empty:
            status, msg = "partial", "aucune nouvelle donnée reçue"
        else:
            msg = f"{len(rep.errors)} rejets, {len(rep.warnings)} avertissements"
        db.finish_run(conn, run_id, status, rep.rows_in, n, rep.rows_rejected, last_ts, msg)
        log.info(f"{inst['symbol']} {interval}: {n} bougies stockées ({msg})", extra={"task_id": run_id})
        return {"symbol": inst["symbol"], "status": status, "stored": n, "rejected": rep.rows_rejected,
                "last_ts": last_ts, "run_id": run_id}
    except Exception as e:  # statut dégradé visible, jamais de chiffres inventés
        db.finish_run(conn, run_id, "failed", message=str(e)[:500])
        log.error(f"collecte {inst['symbol']} échouée : {e}", extra={"task_id": run_id})
        return {"symbol": inst["symbol"], "status": "failed", "error": str(e), "run_id": run_id}


def needed_fx_quotes(conn, settings: Settings) -> list[str]:
    stable = set(settings.section("fx").get("stablecoin_as_usd", ["USDT", "USDC"]))
    rep = settings.reporting_currency
    ccys = {r["currency"] for r in conn.execute("SELECT DISTINCT currency FROM instrument")}
    ccys |= {r["currency"] for r in conn.execute("SELECT DISTINCT currency FROM transactions")}
    out = {"USD" if c in stable else c for c in ccys}
    out.discard(rep)
    return sorted(out)


def collect_fx(conn, settings: Settings | None = None, start: date | None = None) -> dict:
    settings = settings or get_settings()
    run_id = db.start_run(conn, "collect:fx", "frankfurter")
    try:
        quotes = needed_fx_quotes(conn, settings)
        if not quotes:
            db.finish_run(conn, run_id, "success", message="aucune devise étrangère")
            return {"status": "success", "stored": 0}
        last = conn.execute("SELECT MAX(date) d FROM fx_rate WHERE source='frankfurter'").fetchone()["d"]
        start = start or (date.fromisoformat(last) - timedelta(days=5) if last
                          else date.today() - timedelta(days=int(settings.section("collection").get("history_days", 1500))))
        df = fetch_fx(start, date.today(), settings.reporting_currency, quotes)
        n = db.store_fx(conn, df, "frankfurter")
        db.finish_run(conn, run_id, "success", len(df), n, 0, df["date"].max() if n else None)
        return {"status": "success", "stored": n}
    except (SourceError, Exception) as e:
        db.finish_run(conn, run_id, "failed", message=str(e)[:500])
        log.error(f"collecte FX échouée : {e}")
        return {"status": "failed", "error": str(e)}


def collect_all(conn, settings: Settings | None = None, interval: str | None = None) -> list[dict]:
    settings = settings or get_settings()
    c = settings.section("collection")
    interval = interval or c.get("interval", "1d")
    results = []
    for inst in register_universe(conn, settings):
        results.append(collect_instrument(conn, inst, interval, int(c.get("history_days", 1500)), settings=settings))
    results.append({"symbol": "FX", **collect_fx(conn, settings)})
    conn.commit()
    return results


def import_price_csv(conn, path: Path, symbol: str, asset_class: str, currency: str,
                     interval: str = "1d") -> dict:
    from qre.data_engine.adapters.csv_prices import read_price_csv
    iid = db.upsert_instrument(conn, symbol, asset_class, currency, provider="csv")
    run_id = db.start_run(conn, "import:csv_prices", symbol)
    raw = read_price_csv(path)
    clean, rep = validate_ohlcv(raw, interval, calendar="24/7" if asset_class == "crypto" else "exchange")
    for i in rep.issues:
        db.log_issue(conn, run_id, i.check, i.severity, i.detail, iid, i.ts)
    n = db.store_price_bars(conn, iid, interval, clean)
    db.finish_run(conn, run_id, "success" if not rep.errors else "partial", rep.rows_in, n, rep.rows_rejected,
                  clean["ts"].max() if n else None)
    conn.commit()
    return {"symbol": symbol, "stored": n, "rejected": rep.rows_rejected, "issues": len(rep.issues)}


def freshness(conn, settings: Settings | None = None, now: datetime | None = None) -> pd.DataFrame:
    """Fraîcheur par instrument : dernière bougie finale, âge, statut (frais / périmé / absent)."""
    settings = settings or get_settings()
    now = now or datetime.now(timezone.utc)
    lim = settings.section("collection").get("max_staleness_hours", {}) or {}
    q = """SELECT i.symbol, i.asset_class, i.currency, i.provider, MAX(p.ts) last_ts,
                  MAX(p.collected_at) last_collected, COUNT(p.ts) n_bars
           FROM instrument i LEFT JOIN price_bar p ON p.instrument_id = i.id AND p.is_final = 1
           GROUP BY i.id ORDER BY i.symbol"""
    df = pd.read_sql_query(q, conn)
    if df.empty:
        return df
    ages, statuses = [], []
    for r in df.itertuples():
        if not r.last_ts:
            ages.append(None); statuses.append("absent"); continue
        # âge mesuré depuis la CLÔTURE de la dernière bougie journalière (ts d'ouverture + 1 jour)
        age_h = (now - (pd.Timestamp(r.last_ts) + pd.Timedelta(days=1)).to_pydatetime()).total_seconds() / 3600
        max_h = lim.get("crypto" if r.asset_class == "crypto" else "equity_etf", 96)
        ages.append(round(age_h, 1))
        statuses.append("frais" if age_h <= max_h else "périmé")
    df["age_hours"], df["status"] = ages, statuses
    return df
