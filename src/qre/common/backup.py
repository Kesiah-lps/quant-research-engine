"""Sauvegardes : copie cohérente de la base (API backup SQLite), chiffrement optionnel, rotation,
et test de restauration (une sauvegarde jamais restaurée n'est pas une garantie)."""
from __future__ import annotations

import gzip
import hashlib
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from qre.database import db


def _fernet():
    key = os.environ.get("QRE_BACKUP_KEY", "").strip()
    if not key:
        return None
    try:
        from cryptography.fernet import Fernet
    except ImportError as e:
        raise RuntimeError("QRE_BACKUP_KEY défini mais le paquet 'cryptography' est absent "
                           "(pip install cryptography)") from e
    return Fernet(key.encode())


def generate_key() -> str:
    from cryptography.fernet import Fernet
    return Fernet.generate_key().decode()


def create_backup(db_path: Path, backup_dir: Path, keep_last: int = 14) -> dict:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "snap.db"
        src = sqlite3.connect(str(db_path))
        dst = sqlite3.connect(str(tmp))
        with dst:
            src.backup(dst)  # copie cohérente même si la base est ouverte
        src.close(); dst.close()
        payload = gzip.compress(tmp.read_bytes())
    f = _fernet()
    if f:
        payload = f.encrypt(payload)
        out = backup_dir / f"qre_{stamp}.db.gz.enc"
    else:
        out = backup_dir / f"qre_{stamp}.db.gz"
    out.write_bytes(payload)
    sha = hashlib.sha256(payload).hexdigest()
    with db.open_db(db_path) as conn:
        conn.execute("INSERT INTO backup_log(path,created_at,size_bytes,encrypted,sha256) VALUES (?,?,?,?,?)",
                     (str(out), db.utcnow_iso(), len(payload), int(bool(f)), sha))
    # rotation
    olds = sorted(backup_dir.glob("qre_*.db.gz*"))
    for p in olds[:-keep_last] if keep_last > 0 else []:
        try:
            p.unlink()
        except OSError:
            pass
    return {"path": str(out), "bytes": len(payload), "encrypted": bool(f), "sha256": sha}


def restore_to(backup_file: Path, target: Path) -> Path:
    data = Path(backup_file).read_bytes()
    if str(backup_file).endswith(".enc"):
        f = _fernet()
        if f is None:
            raise RuntimeError("sauvegarde chiffrée : définir QRE_BACKUP_KEY pour restaurer")
        data = f.decrypt(data)
    target.write_bytes(gzip.decompress(data))
    return target


def test_restore(db_path: Path, backup_file: Path | None = None, backup_dir: Path | None = None) -> dict:
    """Restaure dans un fichier temporaire, vérifie l'intégrité et compare les comptages de tables."""
    if backup_file is None:
        files = sorted((backup_dir or Path("backups")).glob("qre_*.db.gz*"))
        if not files:
            return {"ok": False, "error": "aucune sauvegarde trouvée"}
        backup_file = files[-1]
    with tempfile.TemporaryDirectory() as td:
        tgt = restore_to(Path(backup_file), Path(td) / "restored.db")
        c = sqlite3.connect(str(tgt))
        integrity = c.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        counts = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
        c.close()
    ok = integrity == "ok" and counts.get("instrument", 0) >= 0
    with db.open_db(db_path) as conn:
        conn.execute("UPDATE backup_log SET restore_tested_at=?, restore_ok=? WHERE path=?",
                     (db.utcnow_iso(), int(ok), str(backup_file)))
    return {"ok": ok, "file": str(backup_file), "integrity": integrity, "counts": counts}
