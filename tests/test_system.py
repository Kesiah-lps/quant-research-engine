import re
import shutil
from pathlib import Path

import pytest

from conftest import ROOT
from qre.common.backup import create_backup, test_restore as run_restore_test
from qre.database import db


def test_backup_and_restore(demo_db, tmp_path):
    work = tmp_path / "w.db"
    shutil.copy(demo_db, work)
    b = create_backup(work, tmp_path / "bk", keep_last=2)
    r = run_restore_test(work, Path(b["path"]))
    assert r["ok"] and r["integrity"] == "ok" and r["counts"]["transactions"] > 0
    with db.open_db(work) as c:
        assert c.execute("SELECT restore_ok FROM backup_log").fetchone()[0] == 1


def test_backup_encrypted(demo_db, tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    from qre.common.backup import generate_key
    monkeypatch.setenv("QRE_BACKUP_KEY", generate_key())
    work = tmp_path / "w.db"; shutil.copy(demo_db, work)
    b = create_backup(work, tmp_path / "bk")
    assert b["encrypted"] and b["path"].endswith(".enc")
    assert run_restore_test(work, Path(b["path"]))["ok"]


def test_paper_trading_append_only(demo_db, tmp_path):
    from qre.paper.paper_engine import step
    from qre.strategy_engine.strategies import VolatilityTarget
    work = tmp_path / "p.db"; shutil.copy(demo_db, work)
    with db.open_db(work) as c:
        r1 = step(c, VolatilityTarget(), "BTCUSDT")
        r2 = step(c, VolatilityTarget(), "BTCUSDT")
        n = c.execute("SELECT COUNT(*) FROM signal WHERE universe='paper'").fetchone()[0]
    assert r1["new_signal"] and not r2["new_signal"] and n == 1


def test_secrets_not_in_code_and_env_ignored():
    gi = (ROOT / ".gitignore").read_text()
    assert ".env" in gi.splitlines()
    pat = re.compile(r"(?i)(api[_-]?key|secret|password)\s*=\s*['\"][A-Za-z0-9/+=]{12,}['\"]")
    for p in list((ROOT / "src").rglob("*.py")) + list((ROOT / "dashboard").rglob("*.py")):
        assert not pat.search(p.read_text(encoding="utf-8")), f"secret potentiel dans {p}"


def test_log_redaction():
    import logging
    from qre.common.logging_setup import _Redact
    rec = logging.LogRecord("qre", 20, "", 0, "api_key=ABCDEF123456 ok", None, None)
    _Redact().filter(rec)
    assert "ABCDEF" not in rec.msg
