"""Checks the pipeline against the July answer key in the data pack.

    DATA_PACK=<path to the unzipped data pack> python3 -m unittest tests/test_july.py

The data pack folder holds the three CSVs, answer_key_july/ and bonus/.
"""
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACK = os.environ.get("DATA_PACK", os.path.join(ROOT, "data"))


def pairs(path, scored_only=True):
    out = set()
    for r in csv.DictReader(open(path)):
        if scored_only and r.get("match_type") == "review":
            continue
        out.add(frozenset([(r["left_source"], r["left_id"]), (r["right_source"], r["right_id"])]))
    return out


@unittest.skipUnless(os.path.exists(os.path.join(PACK, "sap_invoices.csv")), "set DATA_PACK to the data pack folder")
class JulyAnswerKey(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = tempfile.mkdtemp()
        cmd = [sys.executable, os.path.join(ROOT, "run.py"), "--input", PACK, "--output", cls.out]
        rules = os.path.join(PACK, "bonus", "rules_sample.md")
        if os.path.exists(rules):
            cmd += ["--rules", rules]
        subprocess.run(cmd, check=True)
        cls.ours = os.path.join(cls.out, "months", "2026-07")
        cls.key = os.path.join(PACK, "answer_key_july")

    def test_links_match_key(self):
        self.assertEqual(pairs(os.path.join(self.ours, "matches.csv")), pairs(os.path.join(self.key, "matches.csv")))

    def test_exceptions_match_key(self):
        read = lambda p: {(r["source"], r["record_id"], r["exception_type"]) for r in csv.DictReader(open(p))}
        self.assertEqual(read(os.path.join(self.ours, "exceptions.csv")), read(os.path.join(self.key, "exceptions.csv")))

    def test_mis_figures_within_one_rupee(self):
        ours = json.load(open(os.path.join(self.ours, "mis_summary.json")))["2026-07"]
        key = json.load(open(os.path.join(self.key, "mis_summary.json")))["2026-07"]
        for k, v in key.items():
            if k == "top_5_vendors":
                self.assertEqual([x["vendor"] for x in ours[k]], [x["vendor"] for x in v])
                for a, b in zip(ours[k], v):
                    self.assertAlmostEqual(a["net_amount"], b["net_amount"], delta=1)
            else:
                self.assertAlmostEqual(ours[k], v, delta=1, msg=k)

    def test_rerun_does_not_duplicate(self):
        import sqlite3
        db = os.path.join(self.out, "mis.db")
        before = sqlite3.connect(db).execute("SELECT COUNT(*) FROM vouchers").fetchone()[0]
        subprocess.run([sys.executable, os.path.join(ROOT, "run.py"), "--input", PACK, "--output", self.out],
                       check=True, capture_output=True)
        after = sqlite3.connect(db).execute("SELECT COUNT(*) FROM vouchers").fetchone()[0]
        self.assertEqual(before, after)

    def test_bonus_standard_records(self):
        exp_path = os.path.join(PACK, "bonus", "expected_july_standard_records.csv")
        ours_path = os.path.join(self.out, "standard_records.csv")
        if not (os.path.exists(exp_path) and os.path.exists(ours_path)):
            self.skipTest("no bonus files")
        ours = {(r["source"], r["source_id"]): r for r in csv.DictReader(open(ours_path))}
        for r in csv.DictReader(open(exp_path)):
            self.assertEqual(ours[(r["source"], r["source_id"])], r)


if __name__ == "__main__":
    unittest.main()
