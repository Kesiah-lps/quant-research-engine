"""Socle commun des adaptateurs : HTTP avec retries/backoff, schéma de sortie stable."""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from datetime import datetime

import pandas as pd
import requests

from qre.common.logging_setup import get_logger

log = get_logger("data_engine.http")

OHLCV_SCHEMA = ["ts", "open", "high", "low", "close", "volume", "adj_close", "source", "is_final"]


class SourceError(RuntimeError):
    """Source indisponible, limite d'appel atteinte ou réponse invalide."""


def http_get_json(url: str, params: dict | None = None, timeout: float = 20, retries: int = 3,
                  headers: dict | None = None, session: requests.Session | None = None):
    sess = session or requests
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            resp = sess.get(url, params=params, timeout=timeout,
                            headers=headers or {"User-Agent": "QRE/0.1 (personal research)"})
            if resp.status_code == 429 or resp.status_code == 418:
                wait = float(resp.headers.get("Retry-After", 2 ** attempt))
                log.warning(f"limite d'appel atteinte ({resp.status_code}) sur {url}, attente {wait}s")
                time.sleep(min(wait, 60))
                last_err = SourceError(f"HTTP {resp.status_code} rate limit")
                continue
            if resp.status_code >= 500:
                last_err = SourceError(f"HTTP {resp.status_code}")
                time.sleep(2 ** attempt)
                continue
            if resp.status_code != 200:
                raise SourceError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            return resp.json()
        except requests.exceptions.ProxyError as e:  # proxy/pare-feu qui refuse l'hôte : inutile de réessayer
            raise SourceError(f"connexion refusée par le proxy : {e}") from e
        except (requests.Timeout, requests.ConnectionError) as e:
            last_err = e
            log.warning(f"tentative {attempt}/{retries} échouée pour {url}: {e}")
            time.sleep(2 ** attempt)
    raise SourceError(f"échec après {retries} tentatives : {last_err}")


class PriceAdapter(ABC):
    name: str = "base"
    calendar: str = "24/7"

    @abstractmethod
    def fetch_ohlcv(self, symbol: str, interval: str, start: datetime, end: datetime) -> pd.DataFrame:
        """Retourne un DataFrame au schéma OHLCV_SCHEMA (ts en ISO UTC)."""

    @staticmethod
    def empty() -> pd.DataFrame:
        return pd.DataFrame(columns=OHLCV_SCHEMA)
