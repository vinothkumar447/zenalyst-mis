#!/usr/bin/env python3
"""One command for the whole pipeline.

    python3 run.py --input <folder with the CSVs> --output <folder> [--rules <rules.md>] [--db <path>]

Writes to <output>:
    matches.csv, exceptions.csv     the latest month in the data (the month being closed)
    mis_summary.json                every month in the data, keyed "yyyy-mm"
    months/<yyyy-mm>/...            the same three files for every month
    dashboard.html                  the dashboard, built from the same numbers
    mis.db                          the SQLite database (re-runs upsert, never duplicate)
    standard_records.csv            only when --rules is given (bonus rule engine)
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mis_engine import dashboard, ingest, mis, output  # noqa: E402
from mis_engine.reconcile import Reconciler  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="Zenalyst mini MIS: ingest, reconcile, report")
    ap.add_argument("--input", required=True, help="folder with sap_invoices.csv, tally_vouchers.csv, bank_statement.csv")
    ap.add_argument("--output", required=True, help="folder for the output files")
    ap.add_argument("--rules", help="plain-English rules file for the bonus rule engine")
    ap.add_argument("--db", help="SQLite path (default: <output>/mis.db)")
    ap.add_argument("--month", help="month written to the top-level files (default: latest month in the data)")
    args = ap.parse_args(argv)

    t0 = time.time()
    os.makedirs(args.output, exist_ok=True)
    db_path = args.db or os.path.join(args.output, "mis.db")
    con = ingest.connect(db_path)
    counts = ingest.load_raw(con, args.input)
    ingest.build_clean(con)
    print(f"[ingest]    sap={counts['sap']} tally={counts['tally']} bank={counts['bank']} rows -> {db_path}")

    rec = Reconciler(con).run()
    rec.opening_path = os.path.join(args.input, "opening_balances.json")
    months = mis.months_in_data(rec)
    mis_by_month = {m: mis.compute(rec, m) for m in months}
    ids = output.save_to_db(rec, mis_by_month)
    print(f"[reconcile] {len(rec.links)} links, {len(rec.exceptions)} exceptions over {', '.join(months)}")

    for m in months:
        output.write_month(rec, ids, m, os.path.join(args.output, "months", m), mis_by_month)
    latest = args.month or months[-1]
    output.write_month(rec, ids, latest, args.output, mis_by_month)
    dashboard.build(rec, ids, mis_by_month, os.path.join(args.output, "dashboard.html"))
    print(f"[output]    top-level files are for {latest}; per-month files in {args.output}/months/")

    if args.rules:
        from rules_engine import engine
        n = engine.run(con, args.input, args.rules, args.output)
        print(f"[rules]     standard_records.csv written ({n} records)")

    print(f"[done]      {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
