"""Contrôles qualité OHLCV (doc. technique §4.3).

Entrée : DataFrame avec colonnes ts (UTC), open, high, low, close, volume [, adj_close, source, is_final].
Sortie : (données valides, liste d'anomalies). Les lignes rejetées ne sont jamais "réparées" en silence.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from qre.common.enums import INTERVAL_SECONDS

NUMERIC = ["open", "high", "low", "close", "volume", "adj_close"]


@dataclass
class Issue:
    check: str
    severity: str  # "error" = ligne rejetée ; "warning" = signalée mais conservée
    detail: str
    ts: str | None = None


@dataclass
class ValidationReport:
    rows_in: int = 0
    rows_valid: int = 0
    rows_rejected: int = 0
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "warning"]


def _reject(df: pd.DataFrame, mask: pd.Series, check: str, detail: str, rep: ValidationReport) -> pd.DataFrame:
    if mask.any():
        for ts in df.loc[mask, "ts"].astype(str).head(50):
            rep.issues.append(Issue(check, "error", detail, ts))
        if mask.sum() > 50:
            rep.issues.append(Issue(check, "error", f"{int(mask.sum()) - 50} lignes supplémentaires"))
    return df.loc[~mask]


def validate_ohlcv(df: pd.DataFrame, interval: str = "1d", calendar: str = "24/7",
                   now: datetime | None = None) -> tuple[pd.DataFrame, ValidationReport]:
    rep = ValidationReport(rows_in=len(df))
    if df.empty:
        return df.copy(), rep
    now = now or datetime.now(timezone.utc)
    d = df.copy()

    # 1. horodatages → UTC
    d["ts"] = pd.to_datetime(d["ts"], utc=True, errors="coerce")
    d = _reject(d, d["ts"].isna(), "timestamp_invalide", "horodatage illisible", rep)

    # 2. conversion numérique explicite
    for c in NUMERIC:
        if c in d.columns:
            d[c] = pd.to_numeric(d[c], errors="coerce")
        elif c == "adj_close":
            d[c] = np.nan
    d = _reject(d, d[["open", "high", "low", "close"]].isna().any(axis=1), "valeur_manquante",
                "OHLC manquant ou non numérique", rep)

    # 3. prix valides, volume non négatif
    d = _reject(d, (d[["open", "high", "low", "close"]] <= 0).any(axis=1), "prix_non_positif", "prix ≤ 0", rep)
    if "volume" in d.columns:
        d = _reject(d, d["volume"] < 0, "volume_negatif", "volume < 0", rep)

    # 4. cohérence OHLC : High ≥ max(O,C,L) et Low ≤ min(O,C,H)
    bad_high = d["high"] < d[["open", "close", "low"]].max(axis=1)
    bad_low = d["low"] > d[["open", "close", "high"]].min(axis=1)
    d = _reject(d, bad_high | bad_low, "ohlc_incoherent", "high < max(O,C,L) ou low > min(O,C,H)", rep)

    # 5. timestamps futurs inattendus
    d = _reject(d, d["ts"] > pd.Timestamp(now) + pd.Timedelta(minutes=5), "timestamp_futur",
                "bougie datée dans le futur", rep)

    # 6. doublons (on garde la dernière version reçue, signalée)
    dup = d.duplicated(subset="ts", keep="last")
    if dup.any():
        for ts in d.loc[dup, "ts"].astype(str).head(20):
            rep.issues.append(Issue("doublon", "warning", "doublon timestamp, dernière version conservée", ts))
        d = d.loc[~dup]

    # 7. ordre chronologique
    if not d["ts"].is_monotonic_increasing:
        rep.issues.append(Issue("ordre", "warning", "données non triées — tri appliqué"))
        d = d.sort_values("ts")

    # 8. bougie en formation → is_final = 0
    step = pd.Timedelta(seconds=INTERVAL_SECONDS.get(interval, 86400))
    if "is_final" not in d.columns:
        d["is_final"] = 1
    in_progress = d["ts"] + step > pd.Timestamp(now)
    d.loc[in_progress, "is_final"] = 0

    # 9. trous évalués selon le calendrier (marché fermé ≠ panne)
    if len(d) > 1:
        gaps = d["ts"].diff().iloc[1:]
        if calendar == "24/7":
            big = gaps > step * 1.5
        else:  # bourse : on tolère week-ends et jours fériés courts
            bdays = pd.Series(
                [np.busday_count(a.date(), b.date()) for a, b in zip(d["ts"].iloc[:-1], d["ts"].iloc[1:])],
                index=gaps.index,
            )
            big = bdays > 3 if interval == "1d" else gaps > step * 3
        for ts, g in gaps[big].head(20).items():
            rep.issues.append(Issue("trou", "warning", f"écart de {g} avant cette bougie", str(d.loc[ts, "ts"])))

    # 10. sauts de prix extrêmes (signalés, pas rejetés : peut être un split non ajusté)
    r = d["close"].pct_change().abs()
    for idx in r[r > 0.5].index[:20]:
        rep.issues.append(Issue("saut_prix", "warning", f"variation de {r[idx]:.0%} — vérifier split/erreur",
                                str(d.loc[idx, "ts"])))

    d = d.copy()
    d["ts"] = d["ts"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    rep.rows_valid = len(d)
    rep.rows_rejected = rep.rows_in - rep.rows_valid - int(dup.sum())
    return d.reset_index(drop=True), rep


def compare_overlap(stored: pd.DataFrame, incoming: pd.DataFrame, tol: float = 1e-6) -> list[Issue]:
    """Compare les bougies déjà stockées avec la nouvelle collecte pour détecter les corrections fournisseur."""
    if stored.empty or incoming.empty:
        return []
    a = stored.copy()
    a.index = pd.to_datetime(a.index, utc=True)
    b = incoming.set_index(pd.to_datetime(incoming["ts"], utc=True))
    common = a.index.intersection(b.index)
    out = []
    for ts in common:
        sa, sb = a.loc[ts], b.loc[ts]
        if int(sa.get("is_final", 1)) == 0:
            continue
        diff = abs(float(sa["close"]) - float(sb["close"])) / float(sa["close"])
        if diff > tol:
            out.append(Issue("correction_fournisseur", "warning",
                             f"close stocké {sa['close']} ≠ reçu {sb['close']} ({diff:.4%})", str(ts)))
    return out
