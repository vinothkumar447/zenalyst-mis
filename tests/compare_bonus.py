"""Field-by-field comparison of standard_records.csv with the expected file.

    python3 tests/compare_bonus.py <our standard_records.csv> <expected.csv> [yyyy-mm]
"""
import csv, sys
from collections import Counter

ours = {(r["source"], r["source_id"]): r for r in csv.DictReader(open(sys.argv[1]))}
exp = list(csv.DictReader(open(sys.argv[2])))
month = sys.argv[3] if len(sys.argv) > 3 else None
if month:
    exp = [r for r in exp if r["txn_date"].startswith(month)]
fields = ["txn_date", "party_id", "direction", "amount", "category", "reference", "flags"]
right, wrong, missing = Counter(), Counter(), 0
examples = {}
for r in exp:
    o = ours.get((r["source"], r["source_id"]))
    if not o:
        missing += 1
        continue
    for f in fields:
        if o[f] == r[f]:
            right[f] += 1
        else:
            wrong[f] += 1
            examples.setdefault(f, []).append((r["source"], r["source_id"], "ours=" + o[f], "exp=" + r[f]))
print(f"records expected={len(exp)} missing={missing}")
for f in fields:
    print(f"  {f:10} {right[f] / len(exp):.4f}")
    for e in examples.get(f, [])[:12]:
        print("      ", e)
print(f"overall {sum(right.values()) / (len(exp) * len(fields)):.4f}")
