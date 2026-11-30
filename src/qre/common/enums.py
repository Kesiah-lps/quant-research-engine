"""Vocabulaire contrôlé du QRE."""
from __future__ import annotations

from enum import Enum


class Universe(str, Enum):
    """Les trois univers de résultats — ne jamais les mélanger (doc. technique §1)."""
    REAL = "real"          # transaction / valorisation d'un compte réel ou importé
    PAPER = "paper"        # opération fictive suivie prospectivement
    BACKTEST = "backtest"  # simulation historique


class DataStatus(str, Enum):
    """Statut affiché à côté de chaque chiffre du dashboard (dossier pro §5)."""
    REAL = "réel"
    IMPORTED = "importé"
    ESTIMATED = "estimé"
    SIMULATED = "simulé"
    PAPER = "paper trading"
    STALE = "périmé"
    DEGRADED = "dégradé"


class TxType(str, Enum):
    BUY = "BUY"
    SELL = "SELL"
    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"
    DIVIDEND = "DIVIDEND"
    INTEREST = "INTEREST"
    DISTRIBUTION = "DISTRIBUTION"
    FEE = "FEE"
    SPLIT = "SPLIT"
    TRANSFER_IN = "TRANSFER_IN"    # titres reçus (coût fourni)
    TRANSFER_OUT = "TRANSFER_OUT"
    CORRECTION = "CORRECTION"      # ajustement de cash documenté


INCOME_TYPES = {TxType.DIVIDEND.value, TxType.INTEREST.value, TxType.DISTRIBUTION.value}
EXTERNAL_FLOW_TYPES = {TxType.DEPOSIT.value, TxType.WITHDRAWAL.value}

INTERVAL_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800}
