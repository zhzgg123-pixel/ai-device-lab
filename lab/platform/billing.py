"""Operator-entered reconciliation. Keep cash, subscription allocation and unknown separate."""

from decimal import Decimal
import re
from .access import bad, access, role
from ..settings import now, dump
from ..storage import rows, one

TITLES = {"unknown": "金额未知", "invoice": "账单实付", "allocated": "订阅分摊"}


def display(basis, currency=None, millionths=None):
    if basis == "unknown":
        return TITLES[basis]
    amount = format(Decimal(millionths) / 1000000, "f")
    return f"{TITLES[basis]} {amount} {currency}"


def record(c, user, tid, cid, data):
    role(user, admin=True)
    access(c, user, tid)
    call = one(c, "SELECT * FROM calls WHERE id=? AND task=?", (cid, tid))
    if not call:
        bad("找不到这次调用", 404)
    if call["finished"] is None:
        bad("调用还没有结束", 409)
    latest = one(c, "SELECT COALESCE(MAX(id),0) AS id FROM charge_notes WHERE call_id=?", (cid,))
    if type(data.get("last")) != int or latest["id"] != data["last"]:
        bad("对账记录已更新，请刷新后核对", 409)
    basis = data.get("basis")
    if not isinstance(basis, str) or basis not in TITLES:
        bad("请选择费用来源")
    unit = None
    count = None
    if basis != "unknown":
        unit = data.get("currency")
        amt = data.get("amount")
        if unit not in ("CNY", "USD", "EUR"):
            bad("请选择账单币种")
        if not isinstance(amt, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,7})(?:\.\d{1,6})?", amt):
            bad("请填写非负金额，最多保留六位小数")
        count = int(Decimal(amt) * 1000000)
    at = now()
    result = c.execute(
        "INSERT INTO charge_notes(call_id,author,created,basis,currency,millionths) VALUES (?,?,?,?,?,?)",
        (cid, user["id"], at, basis, unit, count),
    )
    c.execute(
        "INSERT INTO audit(at,user,action,resource,detail) VALUES(?,?,?,?,?)",
        (at, user["id"], "cost", cid, dump({"basis": basis, "note": result.lastrowid})),
    )
    return {"ok": True, "last": result.lastrowid}


def annotate(c, tid, result):
    calls = {x["id"]: x for x in result["calls"]}
    for item in calls.values():
        item.update(accounting=[], charge=display("unknown"))
    for row in rows(
        c,
        """SELECT a.id,a.created,a.call_id,a.basis,a.currency,a.millionths,u.name AS author
           FROM charge_notes a JOIN users u ON u.id=a.author JOIN calls b ON b.id=a.call_id
           WHERE b.task=? ORDER BY a.id""",
        (tid,),
    ):
        call = calls.get(row.pop("call_id"))
        if call is None:
            continue
        label = display(row["basis"], row["currency"], row["millionths"])
        call["accounting"].append({**row, "label": label})
        call["charge"] = label
    group = {}
    unknown = 0
    for call in calls.values():
        line = call["accounting"][-1] if call["accounting"] else None
        if not line or line["basis"] == "unknown":
            unknown += 1
            continue
        key = (line["basis"], line["currency"])
        group[key] = group.get(key, 0) + line["millionths"]
    result["charges"] = {
        "unknown": unknown,
        "total": len(calls),
        "groups": [display(k[0], k[1], v) for k, v in sorted(group.items())],
    }
