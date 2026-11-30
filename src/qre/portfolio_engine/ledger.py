"""Reconstruction du portefeuille à partir du journal d'événements (doc. technique §5).

Méthodes de coût : FIFO (premières unités achetées = premières vendues) ou AVERAGE (coût moyen pondéré).
Les frais d'achat sont inclus dans le coût de revient ; les frais de vente réduisent le produit de cession.
Les montants sont suivis en devise locale ET en devise de reporting (taux du jour de l'opération),
de sorte que le P&L en EUR intègre l'effet de change. Ce moteur n'est PAS un calculateur fiscal officiel.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field

import pandas as pd

from qre.common.enums import INCOME_TYPES

# ordre de traitement au sein d'un même horodatage : les entrées de cash avant les sorties
_PRIORITY = {"DEPOSIT": 0, "TRANSFER_IN": 1, "DIVIDEND": 2, "INTEREST": 2, "DISTRIBUTION": 2, "CORRECTION": 3,
             "SPLIT": 4, "BUY": 5, "SELL": 6, "FEE": 7, "TRANSFER_OUT": 8, "WITHDRAWAL": 9}


class LedgerError(ValueError):
    pass


@dataclass
class Lot:
    qty: float
    unit_cost: float       # devise de l'instrument, frais inclus
    unit_cost_rep: float   # devise de reporting au taux du jour d'achat
    ts: pd.Timestamp


@dataclass
class LedgerResult:
    positions: pd.DataFrame                 # positions ouvertes : quantité, coût restant
    cash: pd.DataFrame                      # cash par compte et devise
    realized: pd.DataFrame                  # une ligne par cession
    income: pd.DataFrame                    # revenus encaissés
    external_flows: pd.DataFrame            # apports / retraits externes
    fees: pd.DataFrame                      # tous les frais
    warnings: list[str] = field(default_factory=list)


def _sorted(tx: pd.DataFrame) -> pd.DataFrame:
    t = tx.copy()
    t["_p"] = t["type"].map(_PRIORITY).fillna(5)
    return t.sort_values(["ts", "_p", "id"], kind="stable").drop(columns="_p")


def replay(tx: pd.DataFrame, method: str = "FIFO", fx=None, reporting: str = "EUR") -> LedgerResult:
    method = method.upper()
    if method not in {"FIFO", "AVERAGE"}:
        raise ValueError("method doit être FIFO ou AVERAGE")

    def to_rep(amount, ccy, ts):
        if fx is None:
            return amount if ccy == reporting else float("nan")
        return fx.to_reporting(amount, ccy, ts)

    lots: dict[tuple, deque] = defaultdict(deque)
    cash: dict[tuple, float] = defaultdict(float)
    inst_ccy: dict[tuple, str] = {}
    realized, income, flows, fees, warnings = [], [], [], [], []

    for r in _sorted(tx).itertuples(index=False):
        acc, sym, ccy, ts, typ = r.account, r.symbol, r.currency, r.ts, r.type
        key = (acc, sym)
        if typ == "BUY":
            gross = r.quantity * r.price
            total = gross + r.fees
            cash[(acc, ccy)] -= total
            inst_ccy[key] = ccy
            lot = Lot(r.quantity, total / r.quantity, to_rep(total, ccy, ts) / r.quantity, ts)
            if method == "AVERAGE" and lots[key]:
                old = lots[key].popleft()
                q = old.qty + lot.qty
                lot = Lot(q, (old.qty * old.unit_cost + lot.qty * lot.unit_cost) / q,
                          (old.qty * old.unit_cost_rep + lot.qty * lot.unit_cost_rep) / q, old.ts)
            lots[key].append(lot)
            if r.fees:
                fees.append({"ts": ts, "account": acc, "symbol": sym, "kind": "transaction", "amount": r.fees,
                             "currency": ccy, "amount_rep": to_rep(r.fees, ccy, ts)})
        elif typ in ("SELL", "TRANSFER_OUT"):
            held = sum(l.qty for l in lots[key])
            if r.quantity > held + 1e-9:
                raise LedgerError(f"{ts.date()} {acc} : vente de {r.quantity} {sym} > position {held}")
            remaining, cost, cost_rep = r.quantity, 0.0, 0.0
            while remaining > 1e-12:
                lot = lots[key][0]
                take = min(lot.qty, remaining)
                cost += take * lot.unit_cost
                cost_rep += take * lot.unit_cost_rep
                lot.qty -= take
                remaining -= take
                if lot.qty <= 1e-12:
                    lots[key].popleft()
            if typ == "SELL":
                proceeds = r.quantity * r.price - r.fees
                cash[(acc, ccy)] += proceeds
                proceeds_rep = to_rep(proceeds, ccy, ts)
                realized.append({"ts": ts, "account": acc, "symbol": sym, "quantity": r.quantity,
                                 "proceeds": proceeds, "cost": cost, "pnl": proceeds - cost, "currency": ccy,
                                 "proceeds_rep": proceeds_rep, "cost_rep": cost_rep,
                                 "pnl_rep": proceeds_rep - cost_rep, "method": method})
                if r.fees:
                    fees.append({"ts": ts, "account": acc, "symbol": sym, "kind": "transaction",
                                 "amount": r.fees, "currency": ccy, "amount_rep": to_rep(r.fees, ccy, ts)})
            else:  # sortie de titres = retrait externe valorisé au prix fourni
                val = r.quantity * (r.price or (cost / r.quantity))
                flows.append({"ts": ts, "account": acc, "type": typ, "amount": -val, "currency": ccy,
                              "amount_rep": -to_rep(val, ccy, ts)})
        elif typ == "TRANSFER_IN":
            unit = r.price
            inst_ccy[key] = ccy
            lots[key].append(Lot(r.quantity, unit, to_rep(unit, ccy, ts), ts))
            val = r.quantity * unit
            flows.append({"ts": ts, "account": acc, "type": typ, "amount": val, "currency": ccy,
                          "amount_rep": to_rep(val, ccy, ts)})
        elif typ == "SPLIT":
            ratio = float(r.split_ratio)
            for lot in lots[key]:
                lot.qty *= ratio
                lot.unit_cost /= ratio
                lot.unit_cost_rep /= ratio
        elif typ in ("DEPOSIT", "WITHDRAWAL"):
            sign = 1 if typ == "DEPOSIT" else -1
            cash[(acc, ccy)] += sign * r.amount
            flows.append({"ts": ts, "account": acc, "type": typ, "amount": sign * r.amount, "currency": ccy,
                          "amount_rep": sign * to_rep(r.amount, ccy, ts)})
        elif typ in INCOME_TYPES:
            net = r.amount - r.tax_withheld
            cash[(acc, ccy)] += net
            income.append({"ts": ts, "account": acc, "symbol": sym or "", "type": typ, "gross": r.amount,
                           "tax_withheld": r.tax_withheld, "net": net, "currency": ccy,
                           "gross_rep": to_rep(r.amount, ccy, ts), "net_rep": to_rep(net, ccy, ts)})
        elif typ == "FEE":
            cash[(acc, ccy)] -= r.amount
            fees.append({"ts": ts, "account": acc, "symbol": sym or "", "kind": "compte", "amount": r.amount,
                         "currency": ccy, "amount_rep": to_rep(r.amount, ccy, ts)})
        elif typ == "CORRECTION":
            cash[(acc, ccy)] += r.amount
            warnings.append(f"{ts.date()} {acc} : correction de cash {r.amount:+.2f} {ccy} ({r.description})")
        if cash[(acc, ccy)] < -0.01:
            warnings.append(f"{ts.date()} {acc} : cash {ccy} négatif ({cash[(acc, ccy)]:.2f}) — "
                            "vérifier dépôts manquants ou conversions de devises")

    pos_rows = []
    for (acc, sym), dq in lots.items():
        q = sum(l.qty for l in dq)
        if q > 1e-12:
            pos_rows.append({"account": acc, "symbol": sym, "quantity": q, "currency": inst_ccy.get((acc, sym)),
                             "cost": sum(l.qty * l.unit_cost for l in dq),
                             "cost_rep": sum(l.qty * l.unit_cost_rep for l in dq),
                             "first_buy": min(l.ts for l in dq)})
    positions = pd.DataFrame(pos_rows, columns=["account", "symbol", "quantity", "currency", "cost", "cost_rep",
                                                "first_buy"])
    if not positions.empty:
        positions["avg_cost"] = positions["cost"] / positions["quantity"]
    cash_df = pd.DataFrame([{"account": a, "currency": c, "amount": v} for (a, c), v in cash.items()
                            if abs(v) > 1e-9], columns=["account", "currency", "amount"])
    cols = lambda rows, c: pd.DataFrame(rows, columns=c)
    return LedgerResult(
        positions=positions,
        cash=cash_df,
        realized=cols(realized, ["ts", "account", "symbol", "quantity", "proceeds", "cost", "pnl", "currency",
                                 "proceeds_rep", "cost_rep", "pnl_rep", "method"]),
        income=cols(income, ["ts", "account", "symbol", "type", "gross", "tax_withheld", "net", "currency",
                             "gross_rep", "net_rep"]),
        external_flows=cols(flows, ["ts", "account", "type", "amount", "currency", "amount_rep"]),
        fees=cols(fees, ["ts", "account", "symbol", "kind", "amount", "currency", "amount_rep"]),
        warnings=warnings,
    )


def holdings_timeline(tx: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Quantités détenues et cash après chaque journée d'événements (pour la valorisation historique).
    Retourne (qty[date × (account,symbol)], cash[date × (account,currency)])."""
    if tx.empty:
        return pd.DataFrame(), pd.DataFrame()
    qty: dict = defaultdict(float)
    cash: dict = defaultdict(float)
    q_snap, c_snap = {}, {}
    t = _sorted(tx)
    for day, g in t.groupby(t["ts"].dt.normalize(), sort=True):
        for r in g.itertuples(index=False):
            k = (r.account, r.symbol)
            ck = (r.account, r.currency)
            if r.type == "BUY":
                qty[k] += r.quantity; cash[ck] -= r.quantity * r.price + r.fees
            elif r.type == "SELL":
                qty[k] -= r.quantity; cash[ck] += r.quantity * r.price - r.fees
            elif r.type == "TRANSFER_IN":
                qty[k] += r.quantity
            elif r.type == "TRANSFER_OUT":
                qty[k] -= r.quantity
            elif r.type == "SPLIT":
                qty[k] *= float(r.split_ratio)
            elif r.type == "DEPOSIT":
                cash[ck] += r.amount
            elif r.type == "WITHDRAWAL":
                cash[ck] -= r.amount
            elif r.type in INCOME_TYPES:
                cash[ck] += r.amount - r.tax_withheld
            elif r.type == "FEE":
                cash[ck] -= r.amount
            elif r.type == "CORRECTION":
                cash[ck] += r.amount
        q_snap[day] = dict(qty)
        c_snap[day] = dict(cash)
    qdf = pd.DataFrame.from_dict(q_snap, orient="index").sort_index().fillna(0.0)
    cdf = pd.DataFrame.from_dict(c_snap, orient="index").sort_index().fillna(0.0)
    return qdf, cdf
