"""Bonus: apply a compiled rule spec to every record and write standard_records.csv.

    rules.md --(compile once: LLM or offline fallback)--> compiled_rules.json
    compiled_rules.json + data --(deterministic executor)--> standard_records.csv

The compiled spec is cached by the hash of the rules file, so the same rules
give the same output on every run and the model is only called when the
rules change. Every output value carries the id of the rule that produced it
(standard_records_explained.csv and the standard_records table).
"""
import csv
import hashlib
import json
import os
import re
from datetime import date

from mis_engine.parties import PartyResolver
from mis_engine.refs import cheque_number
from . import compiler
from .spec import validate

OUT_COLS = ["source", "source_id", "txn_date", "party_id", "direction", "amount", "category", "reference", "flags"]
SAP_REF_RE = re.compile(r"^([A-Za-z]+)[/\-]?(\d+)(?:[/\-](\d{2}-\d{2}))?")

TABLE_SQL = """
CREATE TABLE IF NOT EXISTS standard_records (
    source TEXT NOT NULL, source_id TEXT NOT NULL, txn_date TEXT, party_id TEXT, direction TEXT,
    amount TEXT, category TEXT, reference TEXT, flags TEXT,
    category_rule TEXT, flag_rules TEXT, rules_hash TEXT NOT NULL,
    PRIMARY KEY (source, source_id)
);
"""


# ----------------------------------------------------------------------------- records
def _views(con):
    """One dict per record with every field the spec language can use."""
    parties = {pid: (name, kind) for pid, name, kind in con.execute("SELECT party_id, name, kind FROM parties")}
    resolver = PartyResolver((pid, n, k) for pid, (n, k) in parties.items())
    views = []
    for row in con.execute("SELECT row_json FROM raw_sap_invoices"):
        r = json.loads(row[0])
        pid = r["Customer/Vendor ID"]
        views.append(dict(source="sap", source_id=r["Document No"], raw=r, doc_type=r["Document Type"].strip().title(),
                          posting_date=r["Posting Date"], due_date=r.get("Due Date", ""), party_id=pid,
                          gross=r["Gross Amount"], net=r["Net Amount"], gst=r["GST Amount"],
                          sap_reference=r["Reference"].strip(), text=" ".join([r["Customer/Vendor Name"], r["Reference"]])))
    for row in con.execute("SELECT row_json FROM raw_tally_vouchers"):
        r = json.loads(row[0])
        vtype = r["Voucher Type"].strip().title()
        kind = {"Receipt": "customer", "Payment": "vendor"}.get(vtype)
        pid = resolver.resolve(r["Party Ledger"], kind)[0] if kind else None
        if kind and not pid:                       # booked on the wrong side?
            pid = resolver.resolve(r["Party Ledger"], "vendor" if kind == "customer" else "customer")[0]
        side = "debit" if (r.get("Debit") or "").strip() else "credit"
        views.append(dict(source="tally", source_id=r["Voucher No"], raw=r, voucher_type=vtype, side=side,
                          voucher_date=r["Date"], amount=r["Debit"] or r["Credit"], party_id=pid or "",
                          ledger=r["Party Ledger"], narration=r["Narration"],
                          text=" ".join([r["Party Ledger"], r["Narration"]])))
    for row in con.execute("SELECT row_json FROM raw_bank_lines ORDER BY file_seq"):
        r = json.loads(row[0])
        side = "credit" if (r.get("Credit") or "").strip() else "debit"
        desc = r["Description"]
        pid = con.execute("SELECT party_id FROM bank_lines WHERE txn_id=?", (r["Txn ID"],)).fetchone()
        views.append(dict(source="bank", source_id=r["Txn ID"], raw=r, side=side, txn_date=r["Txn Date"],
                          value_date=r.get("Value Date", ""), amount=r["Credit"] or r["Debit"],
                          party_id=(pid[0] if pid else "") or "", description=desc,
                          bank_ref=r.get("Ref / Cheque No", ""), text=" ".join([desc, r.get("Ref / Cheque No", "")]),
                          is_cheque=bool(re.match(r"^(CHQ PAID|CLG CR|CHQ DEP|CHEQUE)", desc, re.I))))
    for v in views:
        name, kind = parties.get(v.get("party_id") or "", ("", ""))
        v["party_name"], v["party_kind"] = name, kind
        v["cheque_number"] = ""
        n = cheque_number(v.get("narration", ""), "tally") if v["source"] == "tally" else \
            (cheque_number(v.get("description", ""), "bank") if v["source"] == "bank" else None)
        if n is not None:
            v["cheque_number"] = str(n)
    return views, parties


# ----------------------------------------------------------------------------- helpers
def _parse_date(s):
    from mis_engine.util import parse_date
    try:
        return parse_date(s)
    except (ValueError, TypeError):
        return None


def _num(s):
    from mis_engine.util import to_paise
    return to_paise(str(s)) / 100.0 if s not in (None, "") else 0.0


def _get(v, field):
    if field == "text":
        return v.get("text", "")
    val = v.get(field, "")
    return "" if val is None else val


def evaluate(cond, v):
    if not cond or cond.get("always"):
        return True
    if "all" in cond:
        return all(evaluate(c, v) for c in cond["all"])
    if "any" in cond:
        return any(evaluate(c, v) for c in cond["any"])
    if "not" in cond:
        return not evaluate(cond["not"], v)
    field, op, value = cond["field"], cond["op"], cond.get("value")
    x = _get(v, field)
    if op == "blank":
        return x is None or x is False or (isinstance(x, (int, float)) and not isinstance(x, bool) and x == 0) \
            or (isinstance(x, str) and not x.strip())
    if op == "not_blank":
        return not evaluate({"field": field, "op": "blank"}, v)
    if op in ("gte", "gt", "lte", "lt"):
        try:
            a = float(x) if not isinstance(x, (int, float)) else x
            b = float(value)
        except (TypeError, ValueError):
            a, b = str(x), str(value)          # ISO dates compare as strings
        return {"gte": a >= b, "gt": a > b, "lte": a <= b, "lt": a < b}[op]
    if op == "eq":
        return _eq(x, value)
    if op == "ne":
        return not _eq(x, value)
    if op == "in":
        return any(_eq(x, val) for val in (value or []))
    if op == "not_in":
        return not any(_eq(x, val) for val in (value or []))
    s = str(x).lower()
    if op == "contains_any":
        vals = value if isinstance(value, list) else [value]
        return any(str(k).lower() in s for k in vals)
    if op == "not_contains_any":
        vals = value if isinstance(value, list) else [value]
        return not any(str(k).lower() in s for k in vals)
    if op == "regex":
        return re.search(str(value), str(x), re.I) is not None
    raise ValueError(f"unknown op {op}")


def _eq(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b) if not isinstance(b, str) else str(a).lower() == b.lower()
    if isinstance(a, (int, float)) and not isinstance(b, str):
        return abs(a - float(b)) < 1e-9
    return str(a).strip().lower() == str(b).strip().lower()


class RefFinder:
    """Finds the invoice/bill references a record mentions, per the spec."""

    def __init__(self, views, rspec):
        from mis_engine.refs import ReferenceIndex
        invs = [dict(document_no=v["source_id"], party_id=v["party_id"], reference=v["sap_reference"])
                for v in views if v["source"] == "sap"]
        self.index = ReferenceIndex(invs)
        self.by_party_ref = {}
        self.all_refs = {}
        for i in invs:
            self.all_refs.setdefault(i["reference"].upper(), []).append(i)
        self.spec = rspec

    def fmt(self, sap_ref, kind):
        m = SAP_REF_RE.match(sap_ref)
        prefix, number, fy = (m.group(1), m.group(2), m.group(3) or "") if m else ("", sap_ref, "")
        tmpl = self.spec.get("customer_format" if kind == "customer" else "vendor_format") or "{sap_reference}"
        return tmpl.format(prefix=prefix, number=number, fy=fy, sap_reference=sap_ref).strip()

    def find(self, v):
        if v["source"] == "sap":
            if not self.spec.get("sap_records_use_own_reference", True) or not v["sap_reference"]:
                return []
            return [self.fmt(v["sap_reference"], v["party_kind"])]
        text = " ".join(str(v.get(f, "") or "") for f in self.spec.get("fields", ["narration", "description"]))
        if v["source"] == "bank":
            text = text.split("-", 2)[-1] if re.match(r"^(NEFT|RTGS|IMPS|CHQ|CLG)", text) else text
        party = v.get("party_id")
        if not party:
            return []
        docs = self.index.find(text, party)
        refs = sorted({self.fmt(self.index.ref_of[d], v["party_kind"]) for d in docs})
        if not self.spec.get("sort", True):
            return refs
        return sorted(refs, key=_natural_key)


def _natural_key(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


# ----------------------------------------------------------------------------- apply
def apply_spec(views, spec):
    cats = spec.get("party_categories") or {}
    date_spec, dir_spec, amt_spec = spec["date"], spec["direction"], spec["amount"]
    refs = RefFinder(views, spec["reference"])
    out = []
    for v in views:
        src = v["source"]
        # date
        d = _parse_date(v.get(date_spec.get(src, ""), "")) or _parse_date(
            v.get({"sap": "posting_date", "tally": "voucher_date", "bank": "txn_date"}[src], ""))
        v["date"] = d.isoformat() if d else ""
        v["weekday"] = d.strftime("%A") if d else ""
        # direction
        rule = dir_spec.get(src, {})
        key = v.get("doc_type") if src == "sap" else v.get("side")
        v["direction"] = rule.get(key) or next((val for k, val in rule.items() if str(k).lower() == str(key).lower()), "")
        # amount
        for f in ("gross", "net", "gst"):
            if f in v:
                v[f] = _num(v[f])
        field = amt_spec.get(src, "amount")
        amount = v[field] if field in ("gross", "net", "gst") and src == "sap" else _num(v.get("amount", 0))
        if amt_spec.get("absolute", True):
            amount = abs(amount)
        v["amount"] = round(amount, int(amt_spec.get("decimals", 2)))
        # party
        if spec.get("party", {}).get("only_customers_and_vendors", True) and v["party_kind"] not in ("customer", "vendor"):
            v["party_id"] = ""
        v["party_category"] = cats.get(v["party_id"], "") if v["party_id"] else ""
        # reference
        found = refs.find(v)
        v["reference"] = spec["reference"].get("separator", ";").join(found)
        v["reference_count"] = len(found)
        # category: first rule that matches
        v["category"], v["category_rule"] = spec.get("default_category", ""), "default"
        for r in spec["category_rules"]:
            if evaluate(r.get("when"), v):
                cat = r["category"]
                if "{party_category}" in cat:
                    cat = cat.replace("{party_category}", v["party_category"])
                    if not v["party_category"]:
                        continue
                v["category"], v["category_rule"] = cat, r.get("id", r["category"])
                break
        # flags
        flags, fired = [], []
        for f in spec.get("flags", []):
            if evaluate(f.get("when"), v):
                if f["flag"] not in flags:
                    flags.append(f["flag"])
                fired.append(f.get("id", f["flag"]))
        if spec.get("flags_sort", True):
            flags.sort()
        v["flags"] = spec.get("flags_separator", ";").join(flags)
        v["flag_rules"] = ";".join(fired)
        dec = int(amt_spec.get("decimals", 2))
        out.append({"source": src, "source_id": v["source_id"], "txn_date": v["date"], "party_id": v["party_id"],
                    "direction": v["direction"], "amount": f"{v['amount']:.{dec}f}", "category": v["category"],
                    "reference": v["reference"], "flags": v["flags"],
                    "category_rule": v["category_rule"], "flag_rules": v["flag_rules"]})
    out.sort(key=lambda r: ({"sap": 0, "tally": 1, "bank": 2}[r["source"]], r["txn_date"], r["source_id"]))
    return out


def run(con, input_dir, rules_path, output_dir):
    with open(rules_path, encoding="utf-8") as fh:
        rules_text = fh.read()
    rules_hash = hashlib.sha256(rules_text.encode()).hexdigest()[:16]
    views, parties = _views(con)
    spec = compiler.compile_rules(rules_text, rules_hash, views, parties, output_dir)
    problems = validate(spec)
    if problems:
        raise SystemExit("compiled rules are not runnable:\n  " + "\n  ".join(problems))
    rows = apply_spec(views, spec)

    con.executescript(TABLE_SQL)
    con.execute("DELETE FROM standard_records WHERE rules_hash != ?", (rules_hash,))   # rules changed -> reprocess
    con.executemany(
        "INSERT INTO standard_records VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source, source_id) DO UPDATE SET "
        "txn_date=excluded.txn_date, party_id=excluded.party_id, direction=excluded.direction, amount=excluded.amount, "
        "category=excluded.category, reference=excluded.reference, flags=excluded.flags, "
        "category_rule=excluded.category_rule, flag_rules=excluded.flag_rules, rules_hash=excluded.rules_hash",
        [tuple(r[c] for c in OUT_COLS) + (r["category_rule"], r["flag_rules"], rules_hash) for r in rows])
    con.commit()

    with open(os.path.join(output_dir, "standard_records.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=OUT_COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    with open(os.path.join(output_dir, "standard_records_explained.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=OUT_COLS + ["category_rule", "flag_rules"])
        w.writeheader()
        w.writerows(rows)
    return len(rows)
