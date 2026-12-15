"""Step 1: load the three files into SQLite.

Raw rows are upserted on the source's own ID (Document No, Voucher No,
Txn ID), so running the import twice — or importing a later file that repeats
earlier rows — never creates duplicates. The clean tables are then rebuilt
from the raw tables, with dates and amounts parsed into proper types.
"""
import csv
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

from .parties import PartyResolver
from .util import parse_date, to_paise

FILES = {
    "sap": ("sap_invoices.csv", "Document No", "raw_sap_invoices", "document_no"),
    "tally": ("tally_vouchers.csv", "Voucher No", "raw_tally_vouchers", "voucher_no"),
    "bank": ("bank_statement.csv", "Txn ID", "raw_bank_lines", "txn_id"),
}


def _warn(source, rid, err):
    print(f"[warn] skipped {source} record {rid}: {err}", file=sys.stderr)


def connect(db_path):
    con = sqlite3.connect(db_path)
    con.execute("PRAGMA foreign_keys = ON")
    with open(os.path.join(os.path.dirname(__file__), "schema.sql")) as fh:
        con.executescript(fh.read())
    return con


def _read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = []
        for row in csv.DictReader(fh):
            rows.append({(k or "").strip(): (v or "").strip() for k, v in row.items()})
        return rows


def load_raw(con, input_dir):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    counts = {}
    for source, (fname, id_col, table, key) in FILES.items():
        path = os.path.join(input_dir, fname)
        if not os.path.exists(path):
            raise FileNotFoundError(f"Missing input file: {path}")
        rows = _read_csv(path)
        seq_offset = 0
        if source == "bank":
            seq_offset = con.execute("SELECT COALESCE(MAX(file_seq), 0) FROM raw_bank_lines").fetchone()[0]
        for i, row in enumerate(rows, 1):
            rid = row[id_col]
            payload = json.dumps(row, sort_keys=True)
            digest = hashlib.sha1(payload.encode()).hexdigest()
            if source == "bank":
                # keep the original position of a line we have already seen
                existing = con.execute("SELECT file_seq FROM raw_bank_lines WHERE txn_id=?", (rid,)).fetchone()
                seq = existing[0] if existing else seq_offset + i
                con.execute(
                    f"INSERT INTO {table} ({key}, row_json, row_hash, file_seq, loaded_at) VALUES (?,?,?,?,?) "
                    f"ON CONFLICT({key}) DO UPDATE SET row_json=excluded.row_json, row_hash=excluded.row_hash, "
                    f"loaded_at=excluded.loaded_at WHERE row_hash != excluded.row_hash",
                    (rid, payload, digest, seq, now))
            else:
                con.execute(
                    f"INSERT INTO {table} ({key}, row_json, row_hash, loaded_at) VALUES (?,?,?,?) "
                    f"ON CONFLICT({key}) DO UPDATE SET row_json=excluded.row_json, row_hash=excluded.row_hash, "
                    f"loaded_at=excluded.loaded_at WHERE row_hash != excluded.row_hash",
                    (rid, payload, digest, now))
        counts[source] = len(rows)
    con.commit()
    return counts


def _bank_party_text(description):
    """'RTGS DR-HDFC0966203-BALAJI CEMENTS SBC/897' -> 'BALAJI CEMENTS SBC/897'."""
    if description.startswith(("NEFT", "RTGS DR", "RTGS CR", "IMPS", "CHQ PAID", "CLG CR", "CHQ DEP")):
        parts = description.split("-", 2)
        if len(parts) == 3:
            return parts[2]
    return ""


def build_clean(con):
    """Rebuild parties, invoices, vouchers and bank_lines from the raw layer."""
    cur = con.cursor()
    for t in ("links", "exceptions", "mis_monthly", "party_aliases", "invoices", "vouchers", "bank_lines", "parties"):
        cur.execute(f"DELETE FROM {t}")

    sap = []
    for (row_json,) in cur.execute("SELECT row_json FROM raw_sap_invoices").fetchall():
        r = json.loads(row_json)
        try:
            parse_date(r["Posting Date"])
            sap.append(r)
        except (ValueError, KeyError) as e:
            _warn("sap", r.get("Document No"), e)
    master = {}
    for r in sap:
        kind = "customer" if r["Document Type"].lower().startswith("sales") else "vendor"
        master[r["Customer/Vendor ID"]] = (r["Customer/Vendor ID"], r["Customer/Vendor Name"], kind)
    cur.executemany("INSERT INTO parties VALUES (?,?,?)", master.values())
    resolver = PartyResolver(master.values())

    for r in sap:
        due = None
        try:
            due = parse_date(r["Due Date"]).isoformat() if r.get("Due Date") else None
        except ValueError:
            pass
        cur.execute("INSERT INTO invoices VALUES (?,?,?,?,?,?,?,?,?)", (
            r["Document No"], parse_date(r["Posting Date"]).isoformat(),
            "Sales" if r["Document Type"].lower().startswith("sales") else "Purchase",
            r["Customer/Vendor ID"], r["Reference"].strip(),
            to_paise(r["Net Amount"]), to_paise(r["GST Amount"]), to_paise(r["Gross Amount"]), due))

    alias_cache = {}
    for (row_json,) in cur.execute("SELECT row_json FROM raw_tally_vouchers").fetchall():
        r = json.loads(row_json)
        try:
            vdate = parse_date(r["Date"])
        except ValueError as e:
            _warn("tally", r.get("Voucher No"), e)
            continue
        debit, credit = to_paise(r["Debit"]), to_paise(r["Credit"])
        direction = "in" if debit > credit else "out"
        vtype = r["Voucher Type"].strip().title()
        kind = {"Receipt": "customer", "Payment": "vendor"}.get(vtype)
        party_id = None
        if kind:
            key = (r["Party Ledger"], kind)
            if key not in alias_cache:
                alias_cache[key] = resolver.resolve(r["Party Ledger"], kind)
            party_id, score = alias_cache[key]
            cur.execute("INSERT OR REPLACE INTO party_aliases VALUES (?,?,?,?)",
                        (r["Party Ledger"], "tally", party_id, round(score, 3)))
        cur.execute("INSERT INTO vouchers VALUES (?,?,?,?,?,?,?,?)", (
            r["Voucher No"], vdate.isoformat(), vtype, r["Party Ledger"],
            r["Narration"], direction, abs(debit - credit), party_id))

    for row_json, seq in cur.execute("SELECT row_json, file_seq FROM raw_bank_lines").fetchall():
        r = json.loads(row_json)
        try:
            tdate = parse_date(r["Txn Date"])
        except ValueError as e:
            _warn("bank", r.get("Txn ID"), e)
            continue
        try:
            vdate = parse_date(r["Value Date"]).isoformat() if r.get("Value Date") else None
        except ValueError:
            vdate = None
        debit, credit = to_paise(r["Debit"]), to_paise(r["Credit"])
        direction = "in" if credit > debit else "out"
        text = _bank_party_text(r["Description"])
        party_id = None
        if text:
            kind = "customer" if direction == "in" else "vendor"
            party_id, score = resolver.resolve(text, kind, leading=True)
            cur.execute("INSERT OR REPLACE INTO party_aliases VALUES (?,?,?,?)",
                        (text[:22].strip(), "bank", party_id, round(score, 3)))
        cur.execute("INSERT INTO bank_lines VALUES (?,?,?,?,?,?,?,?,?,?)", (
            r["Txn ID"], tdate.isoformat(), vdate,
            r["Description"], r.get("Ref / Cheque No", ""), direction, abs(credit - debit),
            to_paise(r["Balance"]), seq, party_id))
    con.commit()
