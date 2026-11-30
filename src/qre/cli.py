"""Interface en ligne de commande du QRE.

Exemples :
  python -m qre.cli init                 # crée la base et enregistre l'univers
  python -m qre.cli demo                 # charge des données SYNTHÉTIQUES de démonstration (base séparée conseillée)
  python -m qre.cli collect              # collecte prix + FX (Binance, Yahoo, BCE)
  python -m qre.cli import-tx mon.csv    # importe des transactions (idempotent)
  python -m qre.cli stats BTCUSDT CW8.PA # rapport statistique interprété (reports/)
  python -m qre.cli models BTCUSDT --target variance
  python -m qre.cli backtest BTCUSDT --strategy sma_crossover
  python -m qre.cli paper                # avance le paper trading d'un pas
  python -m qre.cli backup / restore-test / status
  python -m qre.cli dashboard
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from qre.common.config import get_settings
from qre.common.logging_setup import setup_logging
from qre.database import db


def _fmt(x):
    if isinstance(x, float):
        return f"{x:.4f}"
    return x


def cmd_init(a, s):
    from qre.data_engine.pipeline import register_universe
    with db.open_db(s.db_path) as c:
        inst = register_universe(c, s)
    print(f"Base initialisée : {s.db_path} — {len(inst)} instruments enregistrés.")


def cmd_demo(a, s):
    from qre.data_engine.demo import load_demo
    with db.open_db(s.db_path) as c:
        n = c.execute("SELECT COUNT(*) n FROM transactions WHERE source NOT LIKE 'demo%'").fetchone()["n"]
        if n and not a.force:
            sys.exit("La base contient des transactions réelles : utilisez une base séparée "
                     "(QRE_DB_PATH=data/demo.db) ou --force.")
        r = load_demo(c, s.root)
    print(f"Démo chargée (données SYNTHÉTIQUES) : {r}")


def cmd_collect(a, s):
    from qre.data_engine.pipeline import collect_all
    with db.open_db(s.db_path) as c:
        res = collect_all(c, s, a.interval)
    for r in res:
        print(f"  {r.get('symbol'):10} {r.get('status'):8} stockées={r.get('stored', 0)} "
              f"{('erreur=' + r['error'][:120]) if r.get('error') else ''}")
    if any(r.get("status") == "failed" for r in res):
        sys.exit(2)


def cmd_import_tx(a, s):
    from qre.portfolio_engine.importer import import_transactions_csv
    with db.open_db(s.db_path) as c:
        print(import_transactions_csv(c, a.file, base_currency=s.reporting_currency))


def cmd_import_prices(a, s):
    from qre.data_engine.pipeline import import_price_csv
    with db.open_db(s.db_path) as c:
        print(import_price_csv(c, Path(a.file), a.symbol, a.asset_class, a.currency, a.interval))


def cmd_portfolio(a, s):
    from qre.portfolio_engine.valuation import snapshot
    with db.open_db(s.db_path) as c:
        sn = snapshot(c, s)
    print(f"Valorisation au {sn.as_of:%Y-%m-%d %H:%M} UTC ({sn.reporting}) — méthode de coût {s.cost_method}")
    for k, v in sn.totals.items():
        print(f"  {k:20} {_fmt(v)}")
    if not sn.positions.empty:
        print(sn.positions[["account", "symbol", "quantity", "price", "value", "unrealized_pnl", "weight", "status"]]
              .round(4).to_string(index=False))
    for w in sn.warnings[:20]:
        print("  ⚠", w)


def cmd_stats(a, s):
    from qre.statistical_engine.report import full_report
    with db.open_db(s.db_path) as c:
        syms = a.symbols or [r["symbol"] for r in c.execute("SELECT symbol FROM instrument ORDER BY symbol")]
        p = full_report(c, syms, s.root / "reports")
    print(f"Rapport écrit : {p}")


def cmd_models(a, s):
    from qre.prediction_engine.datasets import TargetSpec
    from qre.prediction_engine.evaluation import evaluate_all, save_runs
    with db.open_db(s.db_path) as c:
        px = db.load_prices(c, a.symbol)
        close = px["adj_close"].fillna(px["close"])
        ev = evaluate_all(close, TargetSpec(a.symbol, a.target, a.horizon), a.initial_train, a.step)
        ids = save_runs(c, ev, db.instrument_id(c, a.symbol))
    print(f"Cible : {ev['spec'].describe()} — test {ev['test_start']} → {ev['test_end']} (walk-forward)")
    for n, r in ev["results"].items():
        m = {k: _fmt(v) for k, v in r["metrics"].items() if k != "calibration"}
        print(f"  {n:20} {m} skill={_fmt(r['skill_vs_baseline'])}")
    print(f"ModelRun enregistrés : {ids}")


def cmd_backtest(a, s):
    from qre.backtesting.engine import Assumptions, run_backtest, save_backtest, sensitivity, split_in_out
    from qre.strategy_engine.strategies import build
    bt = s.section("backtest")
    params = json.loads(a.params) if a.params else {}
    with db.open_db(s.db_path) as c:
        bars = db.load_prices(c, a.symbol)
        strat = build(a.strategy, **params)
        asm = Assumptions(initial_capital=bt.get("initial_capital", 10000), fee_bps=bt.get("fee_bps", 10),
                          slippage_bps=bt.get("slippage_bps", 5))
        res = run_backtest(bars, strat, asm)
        rid = save_backtest(c, res, db.instrument_id(c, a.symbol), a.symbol)
        oos = split_in_out(bars, strat, 0.6, asm)
    print(f"Backtest #{rid} {strat.describe()} sur {a.symbol} — RÉSULTAT SIMULÉ")
    for k in ["cumulative_return", "annualized_return", "annualized_volatility", "sharpe", "sortino",
              "max_drawdown", "n_trades", "win_rate", "profit_factor", "turnover_annual", "total_fees"]:
        print(f"  {k:22} {_fmt(res.metrics[k])}   (benchmark : {_fmt(res.benchmark_metrics.get(k))})")
    print(f"  Hors échantillon depuis {oos['split_date']} : Sharpe {_fmt(oos['out_of_sample']['sharpe'])} "
          f"vs benchmark {_fmt(oos['oos_benchmark'].get('sharpe'))}")
    if a.sensitivity:
        print(sensitivity(bars, strat).round(4).to_string(index=False))


def cmd_paper(a, s):
    from qre.paper.paper_engine import step
    from qre.strategy_engine.strategies import build
    cfg = s.section("paper").get("strategies", [])
    with db.open_db(s.db_path) as c:
        for item in cfg:
            strat = build(item["strategy"], **(item.get("params") or {}))
            r = step(c, strat, item["symbol"], item.get("capital", 10000))
            print(f"  {r}")


def cmd_backup(a, s):
    from qre.common.backup import create_backup
    b = s.section("backup")
    print(create_backup(s.db_path, s.root / b.get("directory", "backups"), int(b.get("keep_last", 14))))


def cmd_restore_test(a, s):
    from qre.common.backup import test_restore
    b = s.section("backup")
    r = test_restore(s.db_path, Path(a.file) if a.file else None, s.root / b.get("directory", "backups"))
    print(json.dumps(r, indent=2, ensure_ascii=False))
    if not r.get("ok"):
        sys.exit(2)


def cmd_genkey(a, s):
    from qre.common.backup import generate_key
    print(generate_key())
    print("→ copiez cette valeur dans QRE_BACKUP_KEY (.env) ET dans votre gestionnaire de mots de passe.",
          file=sys.stderr)


def cmd_status(a, s):
    from qre.data_engine.pipeline import freshness
    with db.open_db(s.db_path) as c:
        f = freshness(c, s)
        runs = c.execute("SELECT job,target,status,finished_at,message FROM collection_run ORDER BY id DESC LIMIT 10").fetchall()
        bk = c.execute("SELECT path,created_at,restore_ok FROM backup_log ORDER BY id DESC LIMIT 1").fetchone()
    print(f.to_string(index=False) if not f.empty else "aucun instrument")
    print("\nDerniers jobs :")
    for r in runs:
        print(f"  {r['finished_at']}  {r['job']:22} {r['target'] or '':10} {r['status']:8} {r['message'] or ''}")
    print(f"\nDernière sauvegarde : {dict(bk) if bk else 'aucune'}")


def cmd_dashboard(a, s):
    app = s.root / "dashboard" / "app.py"
    subprocess.run([sys.executable, "-m", "streamlit", "run", str(app), "--server.address", "127.0.0.1",
                    "--server.port", str(a.port)], check=False)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # console Windows : éviter les erreurs d'encodage (accents, symboles)
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    s = get_settings()
    setup_logging(s.root / "logs", s.log_level)
    p = argparse.ArgumentParser(prog="qre", description="Quant Research Engine")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").set_defaults(f=cmd_init)
    d = sub.add_parser("demo"); d.add_argument("--force", action="store_true"); d.set_defaults(f=cmd_demo)
    c = sub.add_parser("collect"); c.add_argument("--interval"); c.set_defaults(f=cmd_collect)
    t = sub.add_parser("import-tx"); t.add_argument("file"); t.set_defaults(f=cmd_import_tx)
    ip = sub.add_parser("import-prices"); ip.add_argument("file"); ip.add_argument("symbol")
    ip.add_argument("--asset-class", default="equity"); ip.add_argument("--currency", default="EUR")
    ip.add_argument("--interval", default="1d"); ip.set_defaults(f=cmd_import_prices)
    sub.add_parser("portfolio").set_defaults(f=cmd_portfolio)
    st = sub.add_parser("stats"); st.add_argument("symbols", nargs="*"); st.set_defaults(f=cmd_stats)
    m = sub.add_parser("models"); m.add_argument("symbol")
    m.add_argument("--target", default="variance", choices=["return", "direction", "variance"])
    m.add_argument("--horizon", type=int, default=1); m.add_argument("--initial-train", type=int, default=500)
    m.add_argument("--step", type=int, default=21); m.set_defaults(f=cmd_models)
    b = sub.add_parser("backtest"); b.add_argument("symbol"); b.add_argument("--strategy", default="sma_crossover")
    b.add_argument("--params", help='JSON, ex. \'{"fast": 10, "slow": 50}\'')
    b.add_argument("--sensitivity", action="store_true"); b.set_defaults(f=cmd_backtest)
    sub.add_parser("paper").set_defaults(f=cmd_paper)
    sub.add_parser("backup").set_defaults(f=cmd_backup)
    r = sub.add_parser("restore-test"); r.add_argument("--file"); r.set_defaults(f=cmd_restore_test)
    sub.add_parser("gen-backup-key").set_defaults(f=cmd_genkey)
    sub.add_parser("status").set_defaults(f=cmd_status)
    da = sub.add_parser("dashboard"); da.add_argument("--port", type=int, default=8501); da.set_defaults(f=cmd_dashboard)
    a = p.parse_args(argv)
    a.f(a, s)


if __name__ == "__main__":
    main()
