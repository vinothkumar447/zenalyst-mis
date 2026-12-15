# Mini MIS Dashboard — Zenalyst take-home

Takes a company's SAP invoices, Tally bank book and bank statement, loads them into SQLite, links
invoice → voucher → bank line, flags what doesn't match, calculates the monthly MIS figures, and
shows them on a dashboard. The bonus rule engine turns plain-English data rules into a reviewable
JSON spec and applies it to every record.

**Result on the July answer key:** links F1 = 1.000 · exceptions F1 = 1.000 · MIS 9/9 figures exact ·
bonus standard records 874/874 rows, every field identical.

## Run it

Needs Python 3.8 or later. No packages to install: it only uses the standard library (SQLite comes with Python).

```bash
./run --input <folder with the CSVs> --output <folder>
./run --input <folder> --output <folder> --rules <rules.md>      # also runs the bonus rule engine
# or: python3 run.py --input ... --output ...
```

For the bonus, the engine reads the model API key from **`ANTHROPIC_API_KEY`** (or `OPENAI_API_KEY`); optional `RULES_MODEL` picks the model. Without a key it still runs, using the offline rule reader.

Optional: `--db <path>` (default `<output>/mis.db`) and `--month yyyy-mm` (default: the latest month in the data).

Open `<output>/dashboard.html` in a browser to see the dashboard (no server needed).

Check the result against the July key (DATA_PACK is the unzipped data pack, holding the CSVs, `answer_key_july/` and `bonus/`):

```bash
DATA_PACK=<data pack folder> python3 -m unittest tests/test_july.py
python3 tests/compare.py <output>/months/2026-07 <data pack>/answer_key_july      # prints F1, P, R and any differences
python3 tests/compare_bonus.py <output>/standard_records.csv <data pack>/bonus/expected_july_standard_records.csv 2026-07
```

## What it writes

| File | What it holds |
|---|---|
| `matches.csv`, `exceptions.csv` | **The latest month in the data** (the month being closed). For the hidden test this is October, following the July key's convention: SAP–Tally links whose voucher is in the month; Tally–bank links where the voucher or the bank line is in the month; exceptions on records dated in the month |
| `mis_summary.json` | Every month in the data, keyed `"yyyy-mm"` |
| `months/<yyyy-mm>/` | The same three files for each month |
| `dashboard.html` | The dashboard. It is built from the same objects as the files, so the numbers cannot differ |
| `mis.db` | The SQLite database |
| `standard_records.csv` | Bonus: one row per record (all months), with `--rules` |
| `standard_records_explained.csv` | Bonus: the same rows, plus the id of the rule that set the category and each flag |
| `compiled_rules.json`, `rules_review.md` | Bonus: the compiled spec, and what a person should check in it |

`output/` in this repo has my run on the July–September pack.

## How it works

```
CSV files ─► raw_* tables (as they arrived, upsert on the source ID)
          ─► clean tables: parties, party_aliases, invoices, vouchers, bank_lines
          ─► matching passes ─► links + exceptions ─► MIS per month ─► files + dashboard
```

Code map: `mis_engine/ingest.py` (load + clean) · `parties.py` (name matching) · `refs.py` (finding references) ·
`reconcile.py` (matching + exceptions) · `mis.py` (figures) · `output.py` · `dashboard.py` · `rules_engine/` (bonus).

### 1. Ingest
- Every file is first stored as it arrived in `raw_sap_invoices`, `raw_tally_vouchers` and `raw_bank_lines`. The primary key is the source's own ID, and the import is an upsert, so running it twice, or loading a later file that repeats earlier rows, never duplicates anything.
- The clean tables are rebuilt from the raw tables. Dates in every format (`21.05.2026`, `4-Jul-26`, `2026-07-17`, `04/07/2026`) become ISO dates. Amounts (`16,11,944.26`) become **integer paise**, so sums never drift with floating point.
- **Parties.** Every Tally ledger and bank name is resolved to its SAP master ID (for example "Balaji Cements (Sri)" and "BALAJI CEMENTS" both become V20104). Names are compared word by word after normalising:
  - legal suffixes and honorifics are dropped (Pvt, Ltd, Sri, Shree, &);
  - truncated words count as a match ("ESTAT" ~ "ESTATES");
  - abbreviations count ("Edu", "Labs") and so do initials ("RMC" = Ready Mix Concrete, "OA" = Owners Association);
  - spacing differences count ("Saikrupa Earth Works" ~ "Sai Krupa Earthworks").

  Receipts are matched only against customers, and payments only against vendors. A tie is never guessed. The decisions are stored in `party_aliases`, so they can be audited.

### 2. Reconcile (passes, surest first)
Each pass only looks at what earlier passes left unmatched, and every link stores the pass that made it (`links.rule`).

**SAP → Tally**

| Pass | Rule | Type |
|---|---|---|
| S0 | **Duplicates set aside first.** Same party, amount and bill reference (or the same narration), up to 10 days apart, with only one matching bank movement. The later copy gets a `duplicate` exception and no links. | – |
| S1 | **Reference in the narration that belongs to the same party.** Kept only if the cash fits: gross − TDS at a standard rate, within ₹1 (or a small typo margin), or less than the amount due when the voucher says "part payment". A wrong year ("MSW/719/62-27") or a reference to a different party's invoice doesn't count. | exact 1.0 |
| S2 | Party + amount = what is still due on a part-paid invoice | fuzzy 0.85 |
| S3 | Party + amount = gross − TDS of one or several (up to 4) open invoices. The answer must be unique. | fuzzy 0.85 |
| S4 | Two "part payment" vouchers that together settle one invoice | fuzzy 0.85 |
| S5 | Anything else with a party: `review` links to the candidates, plus a `needs_review` exception | review |

**TDS** is rate × net amount, rounded to the rupee. Each party's rate is *learned* from its reference-matched payments (customers 2%, materials 0.1%, contractors 1–2%, professionals 10%…). Standard rates are tried for parties not seen yet. Nothing is hard-coded per party.

**Tally → Bank**

| Pass | Rule | Type |
|---|---|---|
| B1 | The same cheque number on both sides (window −3 to +30 days, because cheques clear late) | exact 1.0 |
| B2 | Same amount and direction, party agrees, bank date within −6/+8 days of the voucher. Assigned closest first. If two candidates are equally good, no match is made, unless they are identical twins (same party and amount on both sides), which are paired in order. | exact 1.0 |
| B3 | Several vouchers of one party that add up to one bank line | fuzzy 0.8 |
| B3b | The same, but the bank line is a little less (the customer's bank deducted charges) → `amount_mismatch` on each voucher | fuzzy 0.8 |
| B4 | A month's bank-charges journal → that month's charge lines. All of them, or all but the one or two lines that explain the difference. Those lines become "not booked in Tally". | fuzzy 0.8 |
| B5 | Same party or reference, small amount difference (≤ ₹500 and ≤ 0.2% + ₹50) → `amount_mismatch` on the voucher | fuzzy 0.8 |

### 3. Exceptions (at most one per record, the most specific type)
- `duplicate`: a repeated Tally voucher (on the later copy), a repeated SAP invoice, or a repeated bank line.
- `amount_mismatch`: on the Tally voucher, with the difference and its likely cause in the note.
- `needs_review`: anything ambiguous, for example:
  - a part payment with no reference that cannot yet be tied to an invoice;
  - an amount that fits two sets of invoices equally well;
  - a voucher posted on the wrong side (a "Being payment to …" booked as a Receipt).
- `unmatched`: a bank line with no voucher (e.g. "Bank charge not booked in Tally"), or a voucher with no bank line (e.g. "Cheque issued but not yet presented").
- An unpaid SAP invoice is **not** an exception.

### 4. MIS (exactly the brief's definitions)
`receivables/payables_outstanding` count an invoice at full gross until the cash applied to it by vouchers dated on or before month end covers gross − TDS. Part payments therefore keep the invoice open at full gross. `unreconciled_*` are the month's bank lines with no link to a voucher dated on or before month end.

### 5. Dashboard
One self-contained HTML page:
- a month filter;
- the MIS tiles (plus the Tally book balance next to the bank balance);
- revenue against expenses and the closing balance over the months;
- the top 5 vendors;
- the exceptions list, with a type filter;
- link counts.

## Assumptions and decisions
- **Top-level files are for the latest month in the data.** The July key holds one month; the hidden test scores October. `--month` picks another month.
- **Year-end/month-end timing.** A voucher with no bank line *in the data* is reported as `unmatched`, with a note saying whether it is a cheque not yet presented or a late-month entry. The brief says every record should have a link or an exception. A finance user would see these as bank reconciliation items.
- **A reference that points at the wrong invoice.** If the narration names a real invoice of the party but the amount doesn't fit it (PMT-1878 says RSR/511 but pays RSR/513), the reference is treated as a typo and the voucher is matched on party + amount. This is not an exception, which follows the July key.
- **Voucher typos.** A voucher that differs from the bank by a small amount but fits its invoice's reference (PMT-1888: 105686.66 against 105668.66 at the bank) keeps its invoice link and gets `amount_mismatch` against the bank.
- **Combined bank line with charges deducted** (RCT-0484 + RCT-0485 → one credit ₹11.80 short): both vouchers link to the line, and both get `amount_mismatch`, because the brief puts this exception on the voucher.
- **Wrong-side voucher** (RCT-0497 is a payment booked as a Debit): it is matched as what it really is (vendor bill and bank debit) and flagged `needs_review`.
- **Bank charges journal:** it links to the charge lines whose total equals the journal. A line left out (e.g. ECS return charges ₹590) is reported as not booked.
- **Closing balance** is the balance on the last line of the month in statement order.
- **Duplicated invoices** in SAP still count in revenue/expenses, because the definition is "invoices posted". They are flagged so finance can reverse them.

## Bonus: AI rule engine
```
rules.md ──(compile ONCE: LLM, temperature 0)──► compiled_rules.json  ──(deterministic executor)──► standard_records.csv
                     └── rules_review.md: ambiguities, unsupported rules, how each vendor was categorised
```
- **Rules become a JSON spec, not an LLM call per row.** The spec language (`rules_engine/spec.py`) has:
  - date, direction and amount choices per source;
  - ordered category rules (first match wins) built from `all/any/not` conditions over named fields;
  - a reference finder with output templates (`{prefix}/{number}/{fy}`, `INV-{number}`, …);
  - flags;
  - an explicit party → category table. The LLM categorises every vendor once, from its name.
- **The prompt gives the model what it needs:**
  - the spec language;
  - the sample rules and their correct spec, as a worked example;
  - the party master;
  - the real text shapes of the data, so keyword rules hit "BULK SAL UPLOAD" and "RTGS CHGS". The spec is validated; if it fails, it goes back to the model once with the problems.
- **Ambiguity is flagged, not guessed.** The model must list unclear or conflicting rules in `ambiguities`. The engine adds its own checks too, such as a vendor that fits two categories equally well. Everything goes to `rules_review.md`.
- **Repeatable.** The spec is cached by the hash of the rules file. The same rules mean no model call and an identical output. To use a spec a person has reviewed or edited, set `RULES_SPEC=<path>`; to force a recompile, set `RULES_RECOMPILE=1`.
- **New data / rule changes.** Records are upserted on `(source, source_id)` in `standard_records` with the rules hash. When the rules change, every record is reprocessed. `category_rule` and `flag_rules` show which rule produced each value.
- **Model access.** It reads `ANTHROPIC_API_KEY` (Claude), or `OPENAI_API_KEY`; set `RULES_MODEL` to choose a model. With no key, or if the model call fails, an offline reader takes over. It starts from the sample spec and reads what it reliably can from the new text (amount field, date fields, thresholds, category keyword lists), and it lists what it couldn't read as ambiguities.
- **Shared logic.** References use the same finder as reconciliation, so "only if it matches an invoice of the same party in SAP" and the year check behave identically in both.

## Not done / would do next
- A proper BRS (book balance → bank balance) page. The dashboard shows the two balances side by side.
- Confidence scores are fixed per pass. With more labelled months they could be calibrated.
- The LLM path is written and validated against the spec schema, but I tested the end-to-end bonus run with the offline reader, because no API key was available while I built it.
