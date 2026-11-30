"""Chargement de la configuration : settings.yaml (non secret) + variables d'environnement (.env)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None


def project_root() -> Path:
    """Racine du projet : variable QRE_HOME, sinon dossier contenant pyproject.toml."""
    env = os.environ.get("QRE_HOME")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").exists():
            return parent
    return Path.cwd()


@dataclass
class Settings:
    root: Path
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def reporting_currency(self) -> str:
        return self.raw.get("reporting_currency", "EUR")

    @property
    def cost_method(self) -> str:
        return str(self.raw.get("cost_method", "FIFO")).upper()

    @property
    def db_path(self) -> Path:
        p = Path(os.environ.get("QRE_DB_PATH", "data/qre.db"))
        return p if p.is_absolute() else self.root / p

    @property
    def log_level(self) -> str:
        return os.environ.get("QRE_LOG_LEVEL", "INFO")

    def section(self, name: str) -> dict[str, Any]:
        return dict(self.raw.get(name, {}) or {})

    def universe(self) -> list[dict[str, Any]]:
        out = []
        for group, items in (self.raw.get("universe") or {}).items():
            for it in items or []:
                d = dict(it)
                d.setdefault("asset_class", "crypto" if group == "crypto" else "equity")
                d.setdefault("group", group)
                out.append(d)
        return out


_cached: Settings | None = None


def get_settings(reload: bool = False) -> Settings:
    global _cached
    if _cached is not None and not reload:
        return _cached
    root = project_root()
    if load_dotenv is not None:
        load_dotenv(root / ".env", override=False)
    cfg_file = root / "config" / "settings.yaml"
    raw = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) if cfg_file.exists() else {}
    _cached = Settings(root=root, raw=raw or {})
    return _cached
