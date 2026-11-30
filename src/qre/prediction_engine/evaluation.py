"""Validation chronologique walk-forward, métriques et enregistrement des ModelRun.

Jamais de split aléatoire : chaque prévision est faite par un modèle entraîné uniquement sur le passé.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from qre.prediction_engine.datasets import TargetSpec, make_dataset
from qre.prediction_engine.models import BASELINE, MODELS, Model


def walk_forward(model: Model, X: pd.DataFrame, y: pd.Series, initial_train: int = 500, step: int = 21,
                 window: str = "expanding", rolling_size: int = 750, gap: int | None = None) -> pd.Series:
    """Ré-entraîne tous les `step` points. `gap` (défaut = horizon implicite de 1) évite que la cible du
    dernier point d'entraînement chevauche la période de test (purge)."""
    gap = 0 if gap is None else gap
    preds = pd.Series(np.nan, index=y.index)
    n = len(X)
    t = initial_train
    while t < n:
        lo = 0 if window == "expanding" else max(0, t - rolling_size)
        tr_end = t - gap
        model.fit(X.iloc[lo:tr_end], y.iloc[lo:tr_end])
        te = slice(t, min(t + step, n))
        preds.iloc[te] = model.predict(X.iloc[te])
        t += step
    return preds.dropna()


def metrics(kind: str, y: pd.Series, p: pd.Series) -> dict:
    y, p = y.loc[p.index], p
    out: dict = {"n_test": int(len(p))}
    if kind == "return":
        e = y - p
        out.update(mae=float(e.abs().mean()), rmse=float(np.sqrt((e ** 2).mean())),
                   directional_accuracy=float((np.sign(y) == np.sign(p)).mean()) if (p != 0).any() else None,
                   correlation=float(np.corrcoef(y, p)[0, 1]) if p.std() > 0 else None)
    elif kind == "direction":
        pc = p.clip(1e-6, 1 - 1e-6)
        out.update(accuracy=float(((pc > 0.5) == (y > 0.5)).mean()),
                   log_loss=float(-(y * np.log(pc) + (1 - y) * np.log(1 - pc)).mean()),
                   brier=float(((pc - y) ** 2).mean()), base_rate_test=float(y.mean()))
        bins = pd.cut(pc, [0, .4, .45, .5, .55, .6, 1], include_lowest=True)
        cal = pd.DataFrame({"p": pc, "y": y}).groupby(bins, observed=True).agg(predicted=("p", "mean"),
                                                                               observed=("y", "mean"),
                                                                               n=("y", "size"))
        out["calibration"] = [{"bin": str(i), **{k: float(v) for k, v in r.items()}} for i, r in cal.iterrows()]
    elif kind == "variance":
        pc = p.clip(lower=1e-12)
        e = y - pc
        out.update(rmse=float(np.sqrt((e ** 2).mean())), mae=float(e.abs().mean()),
                   qlike=float((y / pc - np.log(y.clip(lower=1e-14) / pc) - 1).mean()),
                   mean_pred_vol_ann=float(np.sqrt(pc.mean() * 365)))
    return out


def data_hash(close: pd.Series) -> str:
    return hashlib.sha1(pd.util.hash_pandas_object(close).values.tobytes()).hexdigest()[:16]


def evaluate_all(close: pd.Series, spec: TargetSpec, initial_train: int = 500, step: int = 21,
                 window: str = "expanding") -> dict:
    X, y = make_dataset(close, spec)
    if len(X) < initial_train + 50:
        raise ValueError(f"données insuffisantes : {len(X)} lignes (min {initial_train + 50})")
    results, preds = {}, {}
    for cls in MODELS[spec.kind]:
        m = cls()
        p = walk_forward(m, X, y, initial_train, step, window, gap=spec.horizon - 1)
        preds[m.name] = p
        results[m.name] = {"version": m.version, "params": m.params(), "metrics": metrics(spec.kind, y, p)}
    base = BASELINE[spec.kind]
    key = {"return": "rmse", "variance": "qlike", "direction": "log_loss"}[spec.kind]
    b = results[base]["metrics"][key]
    for name, r in results.items():
        r["skill_vs_baseline"] = (1 - r["metrics"][key] / b) if b else None
    test_idx = next(iter(preds.values())).index
    return {"spec": spec, "X": X, "y": y, "predictions": pd.DataFrame(preds), "results": results,
            "key_metric": key, "baseline": base,
            "train_start": str(X.index[0].date()), "train_end_first": str(X.index[initial_train - 1].date()),
            "test_start": str(test_idx[0].date()), "test_end": str(test_idx[-1].date()),
            "data_hash": data_hash(close), "window": window, "step": step, "initial_train": initial_train}


def save_runs(conn, ev: dict, instrument_id: int | None, code_version: str = "qre-0.1.0") -> list[int]:
    ids = []
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for name, r in ev["results"].items():
        params = {**r["params"], "walk_forward": {"window": ev["window"], "step": ev["step"],
                                                  "initial_train": ev["initial_train"]},
                  "horizon": ev["spec"].horizon}
        cur = conn.execute(
            """INSERT INTO model_run(model,version,target,instrument_id,params_json,train_start,train_end,
               test_start,test_end,metrics_json,data_hash,code_version,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (name, r["version"], ev["spec"].describe(), instrument_id, json.dumps(params, default=str),
             ev["train_start"], ev["train_end_first"], ev["test_start"], ev["test_end"],
             json.dumps({**r["metrics"], "skill_vs_baseline": r["skill_vs_baseline"]}, default=str),
             ev["data_hash"], code_version, now))
        ids.append(int(cur.lastrowid))
    conn.commit()
    return ids
