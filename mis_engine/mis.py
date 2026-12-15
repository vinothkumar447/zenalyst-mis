"""Step 4: the monthly MIS figures, exactly as defined in the brief.

revenue                  net amount of SAP sales invoices posted in the month
expenses                 net amount of SAP purchase invoices posted in the month
net_cash_flow            bank credits minus bank debits in the month (bank txn date)
closing_bank_balance     balance on the last bank line of the month
receivables_outstanding  gross of sales invoices not fully received by month end
payables_outstanding     gross of purchase invoices not fully paid by month end
top_5_vendors            vendors by net purchase amount in the month
unreconciled_*           bank lines of the month with no link to a Tally voucher
                         dated on or before month end
"""
from collections import defaultdict

from .reconcile import TOLERANCE
from .util import month_end, rupees


def months_in_data(rec):
    return sorted({b["date"][:7] for b in rec.bank.values()})


def compute(rec, month):
    end = month_end(month).isoformat()
    inv = rec.inv
    names = dict(rec.con.execute("SELECT party_id, name FROM parties"))

    revenue = sum(i["net"] for i in inv.values() if i["doc_type"] == "Sales" and i["posting_date"][:7] == month)
    expenses = sum(i["net"] for i in inv.values() if i["doc_type"] == "Purchase" and i["posting_date"][:7] == month)

    lines = [b for b in rec.bank.values() if b["date"][:7] == month]
    inflow = sum(b["amount"] for b in lines if b["direction"] == "in")
    outflow = sum(b["amount"] for b in lines if b["direction"] == "out")
    closing = None
    if lines:
        last = max(lines, key=lambda b: (b["date"], b["seq"]))
        closing = rec.con.execute("SELECT balance_paise FROM bank_lines WHERE txn_id=?", (last["txn_id"],)).fetchone()[0]

    # cash applied to each invoice by vouchers dated on or before month end
    applied = defaultdict(int)
    full_settle = set()
    for l in rec.links:
        if l["left_source"] != "sap" or l["match_type"] == "review":
            continue
        v = rec.vou[l["right_id"]]
        if v["date"] > end:
            continue
        applied[l["left_id"]] += l["allocated"] or 0
        if "part payment" not in l["reason"]:
            full_settle.add(l["left_id"])

    def settled(doc):
        if doc in full_settle:
            return True
        if applied[doc] <= 0:
            return False
        rate = rec._rate_for(inv[doc]["party_id"])[0]
        return applied[doc] >= rec._expected_cash(doc, rate) - TOLERANCE

    receivables = sum(i["gross"] for d, i in inv.items()
                      if i["doc_type"] == "Sales" and i["posting_date"] <= end and not settled(d))
    payables = sum(i["gross"] for d, i in inv.items()
                   if i["doc_type"] == "Purchase" and i["posting_date"] <= end and not settled(d))

    by_vendor = defaultdict(int)
    for i in inv.values():
        if i["doc_type"] == "Purchase" and i["posting_date"][:7] == month:
            by_vendor[names.get(i["party_id"], i["party_id"])] += i["net"]
    top5 = sorted(by_vendor.items(), key=lambda kv: (-kv[1], kv[0]))[:5]

    unrec = []
    for b in lines:
        linked = [vn for vn in rec.bank_vou.get(b["txn_id"], []) if rec.vou[vn]["date"] <= end]
        if not linked:
            unrec.append(b)

    return {
        "revenue": rupees(revenue),
        "expenses": rupees(expenses),
        "net_cash_flow": rupees(inflow - outflow),
        "closing_bank_balance": rupees(closing) if closing is not None else None,
        "receivables_outstanding": rupees(receivables),
        "payables_outstanding": rupees(payables),
        "top_5_vendors": [{"vendor": n, "net_amount": rupees(a)} for n, a in top5],
        "unreconciled_count": len(unrec),
        "unreconciled_amount": rupees(sum(b["amount"] for b in unrec)),
    }
