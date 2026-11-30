"""Import CSV des transactions — idempotent (relancer un import ne crée aucun doublon).

Format attendu (voir data/samples/transactions_template.csv et docs/GUIDE_UTILISATEUR.md) :
date, account, type, symbol, quantity, price, amount, fees, currency, tax_withheld, split_ratio, reference, description
"""
from __future__ import annotations

import hashlib
from collections import Counter
from pathlib import Path

import pandas as pd

from qre.common.enums import TxType
from qre.database import db

REQUIRED = ["date", "account", "type", "currency"]
OPTIONAL = {"symbol": "", "quantity": 0.0, "price": 0.0, "amount": 0.0, "fees": 0.0, "tax_withheld": 0.0,
            "split_ratio": None, "reference": "", "description": "", "asset_class": ""}
VALID_TYPES = {t.value for t in TxType}
NEEDS_SYMBOL = {"BUY", "SELL", "SPLIT", "TRANSFER_IN", "TRANSFER_OUT"}


class ImportError_(ValueError):
    pass


def _guess_class(symbol: str) -> str:
    s = symbol.upper()
    if s.endswith(("USDT", "USDC", "BUSD")) or s in {"BTC", "ETH", "SOL"}:
        return "crypto"
    return "equity"


def validate_rows(df: pd.DataFrame) -> list[str]:
    errors = []
    for i, r in df.iterrows():
        line = i + 2
        if r["type"] not in VALID_TYPES:
            errors.append(f"ligne {line} : type inconnu '{r['type']}'")
            continue
        if r["type"] in NEEDS_SYMBOL and not r["symbol"]:
            errors.append(f"ligne {line} : symbole obligatoire pour {r['type']}")
        if r["type"] in {"BUY", "SELL", "TRANSFER_IN", "TRANSFER_OUT"}:
            if r["quantity"] <= 0:
                errors.append(f"ligne {line} : quantité > 0 attendue")
            if r["type"] in {"BUY", "SELL"} and r["price"] <= 0:
                errors.append(f"ligne {line} : prix > 0 attendu")
        if r["type"] in {"DEPOSIT", "WITHDRAWAL", "DIVIDEND", "INTEREST", "DISTRIBUTION", "FEE"} and r["amount"] <= 0:
            errors.append(f"ligne {line} : montant > 0 attendu pour {r['type']}")
        if r["type"] == "SPLIT" and (pd.isna(r["split_ratio"]) or float(r["split_ratio"]) <= 0):
            errors.append(f"ligne {line} : split_ratio > 0 attendu (ex. 4 pour 1→4)")
        if r["fees"] < 0 or r["tax_withheld"] < 0:
            errors.append(f"ligne {line} : frais/retenue négatifs")
        if pd.isna(r["ts"]):
            errors.append(f"ligne {line} : date illisible")
    return errors


def read_transactions_csv(path: Path | str) -> pd.DataFrame:
    df = pd.read_csv(path, sep=None, engine="python", dtype=str, keep_default_na=False)
    df.columns = [c.strip().lower() for c in df.columns]
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise ImportError_(f"colonnes manquantes : {missing}")
    for c in OPTIONAL:
        if c not in df.columns:
            df[c] = ""  # colonnes lues en texte : la conversion numérique est faite juste après
    for c in ["quantity", "price", "amount", "fees", "tax_withheld"]:
        df[c] = pd.to_numeric(df[c].astype(str).str.strip().replace("", "0").str.replace(",", ".", regex=False),
                              errors="coerce").fillna(0.0)
    df["split_ratio"] = pd.to_numeric(df["split_ratio"].replace("", None), errors="coerce")
    df["type"] = df["type"].str.strip().str.upper()
    df["symbol"] = df["symbol"].str.strip()
    df["currency"] = df["currency"].str.strip().str.upper()
    df["ts"] = pd.to_datetime(df["date"], utc=True, errors="coerce", dayfirst=False)
    return df


def make_reference(r, occurrence: int) -> str:
    key = "|".join(str(x) for x in [r["ts"].isoformat() if not pd.isna(r["ts"]) else r["date"], r["account"],
                                     r["type"], r["symbol"], round(r["quantity"], 10), round(r["price"], 8),
                                     round(r["amount"], 4), r["currency"], occurrence])
    return "h:" + hashlib.sha1(key.encode()).hexdigest()[:20]


def import_transactions_csv(conn, path: Path | str, source: str | None = None,
                            base_currency: str = "EUR") -> dict:
    path = Path(path)
    df = read_transactions_csv(path)
    errors = validate_rows(df)
    if errors:
        raise ImportError_("import refusé, aucune ligne écrite :\n" + "\n".join(errors[:30]))
    source = source or f"csv:{path.name}"
    run_id = db.start_run(conn, "import:transactions", path.name)
    seen: Counter = Counter()
    inserted = skipped = 0
    status = "importé" if not source.startswith("demo") else "simulé"
    for _, r in df.iterrows():
        acc_id = db.upsert_account(conn, r["account"], base_currency=base_currency,
                                   type_=None, universe="real")
        inst_id = None
        if r["symbol"]:
            inst_id = db.instrument_id(conn, r["symbol"])
            if inst_id is None:
                inst_id = db.upsert_instrument(conn, r["symbol"], r["asset_class"] or _guess_class(r["symbol"]),
                                               r["currency"], provider="manual")
        ref = r["reference"].strip() if r["reference"] else ""
        if not ref:
            base_key = make_reference(r, 0)
            seen[base_key] += 1
            ref = make_reference(r, seen[base_key] - 1)
        cur = conn.execute(
            """INSERT OR IGNORE INTO transactions(account_id,instrument_id,ts,type,quantity,price,amount,fees,
               tax_withheld,currency,split_ratio,reference,description,source,status,imported_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (acc_id, inst_id, r["ts"].strftime("%Y-%m-%dT%H:%M:%SZ"), r["type"], float(r["quantity"]),
             float(r["price"]), float(r["amount"]), float(r["fees"]), float(r["tax_withheld"]), r["currency"],
             None if pd.isna(r["split_ratio"]) else float(r["split_ratio"]), ref, r["description"], source,
             status, db.utcnow_iso()),
        )
        if cur.rowcount:
            inserted += 1
        else:
            skipped += 1
    db.finish_run(conn, run_id, "success", len(df), inserted, 0, df["ts"].max().isoformat(),
                  f"{inserted} insérées, {skipped} déjà présentes")
    conn.commit()
    return {"rows": len(df), "inserted": inserted, "skipped": skipped}


def load_transactions(conn, accounts: list[str] | None = None) -> pd.DataFrame:
    q = """SELECT t.id, t.ts, a.name account, a.id account_id, t.type, i.symbol, t.instrument_id,
                  i.asset_class, t.quantity, t.price, t.amount, t.fees, t.tax_withheld, t.currency,
                  t.split_ratio, t.reference, t.description, t.source, t.status
           FROM transactions t JOIN account a ON a.id = t.account_id
           LEFT JOIN instrument i ON i.id = t.instrument_id WHERE a.universe = 'real'"""
    args: list = []
    if accounts:
        q += f" AND a.name IN ({','.join('?' * len(accounts))})"
        args += accounts
    q += " ORDER BY t.ts, t.id"
    df = pd.read_sql_query(q, conn, params=args)
    if not df.empty:
        df["ts"] = pd.to_datetime(df["ts"], utc=True)
    return df
