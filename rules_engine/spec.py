"""The rule spec: a small, reviewable JSON language the engine executes.

The plain-English rules are compiled ONCE into this spec (by an LLM, or by the
offline fallback). A person can read and edit the spec; the engine then
applies it the same way on every run, with no model call per record.

Record fields available to conditions
-------------------------------------
source          sap | tally | bank
doc_type        SAP: Sales | Purchase
voucher_type    Tally: Receipt | Payment | Journal
side            tally/bank: debit | credit (the column the amount is in)
posting_date, due_date (sap) · voucher_date (tally) · txn_date, value_date (bank)   ISO dates
weekday         Monday..Sunday of the chosen record date
direction       in | out (after the "direction" section)
amount          the amount chosen by "amount" below, in rupees (positive)
gross, net, gst SAP amounts in rupees
party_id        SAP master ID of the customer/vendor ('' if none)
party_name      SAP master name ('' if none)
party_kind      customer | vendor | ''
party_category  category of the party, from "party_categories" ('' if none)
ledger          Tally party ledger
narration       Tally narration
description     bank description
bank_ref        bank "Ref / Cheque No"
sap_reference   SAP Reference
text            every text field of the record joined (use for keyword rules)
is_cheque       bank line is a cheque payment / cheque deposit (CHQ PAID, CLG CR, CHQ DEP)
cheque_number   cheque number mentioned in the narration/description ('' if none)
reference       the computed reference string (after the "reference" section)
reference_count number of references found

Conditions
----------
{"all": [c, ...]} · {"any": [c, ...]} · {"not": c} · {"always": true}
{"field": <name>, "op": <op>, "value": <v>}
ops: eq, ne, in, not_in, contains_any (case-insensitive substring, value = list),
     not_contains_any, regex (case-insensitive), gte, gt, lte, lt, blank, not_blank
"""

SPEC_VERSION = 1

FIELDS = {"source", "doc_type", "voucher_type", "side", "posting_date", "due_date", "voucher_date", "txn_date",
          "value_date", "weekday", "amount", "gross", "net", "gst", "party_id", "party_name", "party_kind",
          "party_category", "ledger", "narration", "description", "bank_ref", "sap_reference", "text",
          "is_cheque", "cheque_number", "reference", "reference_count", "date", "direction"}
OPS = {"eq", "ne", "in", "not_in", "contains_any", "not_contains_any", "regex", "gte", "gt", "lte", "lt",
       "blank", "not_blank"}

# What a correct compilation of bonus/rules_sample.md looks like. It is used as
# the worked example in the LLM prompt, and as the offline fallback's base.
SAMPLE_SPEC = {
    "spec_version": SPEC_VERSION,
    "date": {"sap": "posting_date", "tally": "voucher_date", "bank": "txn_date", "format": "%Y-%m-%d"},
    "direction": {
        "tally": {"debit": "in", "credit": "out"},
        "bank": {"credit": "in", "debit": "out"},
        "sap": {"Sales": "in", "Purchase": "out"},
    },
    "amount": {"sap": "gross", "tally": "amount", "bank": "amount", "absolute": True, "decimals": 2},
    "party": {"output": "party_id", "only_customers_and_vendors": True},
    "party_categories": {
        "_comment": "vendor/customer ID -> category, decided once from the rules and the SAP master names",
    },
    "category_definitions": [
        {"category": "Materials", "keywords": ["cement", "steel", "sand", "aggregate", "ready mix", "ready-mix",
                                               "concrete", "brick", "block", "hardware", "electricals", "cable",
                                               "plumbing", "paint", "tile", "sanitary", "glass", "timber",
                                               "granite", "waterproofing"]},
        {"category": "Subcontract", "keywords": ["labour", "contractor", "shuttering", "bar bending",
                                                 "fabrication", "painting contractor", "electrical contractor",
                                                 "earthworks", "earthwork"]},
        {"category": "Equipment hire", "keywords": ["earthmover", "equipment hire", "crane", "transit mixer",
                                                    "scaffolding"]},
        {"category": "Professional fees", "keywords": ["consultant", "architect", "surveyor", "security",
                                                       "testing", "laborator"]},
        {"category": "Logistics", "keywords": ["transport", "roadlines", "logistics", "diesel", "fuel",
                                               "petroleum", "carrier"]},
    ],
    "category_rules": [
        {"id": "5a-revenue", "category": "Revenue",
         "when": {"all": [{"field": "source", "op": "eq", "value": "sap"},
                          {"field": "doc_type", "op": "eq", "value": "Sales"}]}},
        {"id": "5a-collections", "category": "Collections",
         "when": {"all": [{"field": "source", "op": "in", "value": ["tally", "bank"]},
                          {"field": "party_kind", "op": "eq", "value": "customer"}]}},
        {"id": "5b-vendor-category", "category": "{party_category}",
         "when": {"field": "party_kind", "op": "eq", "value": "vendor"}},
        {"id": "5d-bank-charges", "category": "Bank charges",
         "when": {"field": "text", "op": "regex", "value": r"chgs|charges|chrg"}},
        {"id": "5c-payroll", "category": "Payroll",
         "when": {"field": "text", "op": "contains_any", "value": ["salary", "salaries", "sal upload", "payroll"]}},
        {"id": "5c-statutory", "category": "Statutory",
         "when": {"field": "text", "op": "regex",
                  "value": r"\bgst\b|\btds\b|\bpf\b|\besi\b|epfo|cbdt|tax pmt|gstr"}},
        {"id": "5c-rent", "category": "Rent", "when": {"field": "text", "op": "contains_any", "value": ["rent"]}},
        {"id": "5c-finance-cost", "category": "Finance cost",
         "when": {"field": "text", "op": "contains_any", "value": ["loan", "emi"]}},
        {"id": "5d-interest-income", "category": "Interest income",
         "when": {"all": [{"field": "direction", "op": "eq", "value": "in"},
                          {"field": "text", "op": "regex", "value": r"interest|\bint\b"}]}},
    ],
    "default_category": "",
    "reference": {
        "fields": ["narration", "description", "ledger", "bank_ref"],
        "sap_records_use_own_reference": True,
        "customer_format": "INV-{number}",
        "vendor_format": "{prefix}/{number}/{fy}",
        "require_sap_match": True,
        "same_party_only": True,
        "sort": True,
        "separator": ";",
    },
    "flags": [
        {"id": "7-high-value", "flag": "high_value", "when": {"field": "amount", "op": "gte", "value": 1000000}},
        {"id": "7-no-reference", "flag": "no_reference",
         "when": {"all": [{"any": [{"field": "voucher_type", "op": "in", "value": ["Receipt", "Payment"]},
                                   {"field": "source", "op": "eq", "value": "bank"}]},
                          {"field": "party_id", "op": "not_blank"},
                          {"field": "reference", "op": "blank"}]}},
        {"id": "7-cheque", "flag": "cheque",
         "when": {"any": [{"all": [{"field": "source", "op": "eq", "value": "bank"},
                                   {"field": "is_cheque", "op": "eq", "value": True}]},
                          {"all": [{"field": "source", "op": "eq", "value": "tally"},
                                   {"field": "cheque_number", "op": "not_blank"}]}]}},
    ],
    "flags_sort": True,
    "flags_separator": ";",
    "ambiguities": [],
    "unsupported": [],
}


def validate(spec):
    """Return a list of problems; an empty list means the spec can run."""
    problems = []
    for key in ("date", "direction", "amount", "category_rules", "reference", "flags"):
        if key not in spec:
            problems.append(f"missing section: {key}")

    def check(cond, where):
        if not isinstance(cond, dict):
            problems.append(f"{where}: condition must be an object")
            return
        if "all" in cond or "any" in cond:
            for i, c in enumerate(cond.get("all", cond.get("any", []))):
                check(c, f"{where}.{i}")
        elif "not" in cond:
            check(cond["not"], where + ".not")
        elif cond.get("always"):
            pass
        else:
            if cond.get("field") not in FIELDS:
                problems.append(f"{where}: unknown field {cond.get('field')!r}")
            if cond.get("op") not in OPS:
                problems.append(f"{where}: unknown op {cond.get('op')!r}")

    for i, r in enumerate(spec.get("category_rules", [])):
        if "category" not in r:
            problems.append(f"category_rules.{i}: no category")
        check(r.get("when", {"always": True}), f"category_rules.{i}")
    for i, f in enumerate(spec.get("flags", [])):
        if "flag" not in f:
            problems.append(f"flags.{i}: no flag name")
        check(f.get("when", {"always": True}), f"flags.{i}")
    return problems
