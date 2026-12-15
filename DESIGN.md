# Design note

## Database structure (SQLite here; the same schema works on Postgres)

There are three layers. Each can be rebuilt from the one before it.

- **Raw:** `raw_sap_invoices`, `raw_tally_vouchers`, `raw_bank_lines`. Each row is stored exactly as it arrived (JSON + hash), with the source's own ID as primary key. Imports are upserts, so re-running or loading an overlapping file never duplicates.
- **Clean:** `parties`, `party_aliases`, `invoices`, `vouchers`, `bank_lines`. Typed rows: ISO dates, amounts in integer paise (exact sums), direction in/out, and the SAP `party_id` resolved from each name. `party_aliases` keeps every name→party decision with its score, so it can be audited.
- **Results:** `links`, `exceptions`, `mis_monthly`, `standard_records`. These are rebuilt on every run.
  - `links` is one generic edge table (left source/id → right source/id). That handles one-to-many and many-to-many links; `match_id` groups the edges of one payment. Each link stores `match_type`, `confidence`, `reason`, the matching `rule`, and the cash it allocated to the invoice.
  - `exceptions` has the primary key (source, record_id), so a record can have at most one exception.

## Indexes and why
- `invoices(party_id, posting_date)`: the fuzzy passes ask for "this party's open invoices up to date D".
- `invoices(reference)`: reference lookups.
- `vouchers(party_id, voucher_date)` and `vouchers(voucher_date)`: candidate vouchers in a date window, and month filters.
- `bank_lines(amount_paise, txn_date)`: the main Tally→bank pass looks up an exact amount inside a date window.
- `bank_lines(txn_date)`: month figures.
- `links(right_source, right_id)`: "what is linked to this voucher or bank line". The primary key covers the left side.

## For 50 clients × 10 lakh transactions a month (≈ 5 crore rows a month)
- **Postgres, with `client_id` first in every key and index.** The large tables are partitioned by client and month, so a month-end close touches one partition and old months can be archived. Row-level security on `client_id`.
- **Bulk loading.** `COPY` into staging tables, then one set-based `INSERT … ON CONFLICT DO UPDATE` per batch. An `ingest_batches` table (file checksum, row count, status) skips files that were already loaded.
- **Matching only on the open window.** Exact passes become SQL joins on `(client_id, amount_paise)` with a date range. Fuzzy passes run per party, against only that party's unmatched records and open invoices, so the cost follows the month's new activity, not the history. Subset searches are bounded (at most 4 invoices, the latest 40 open items).
- **Parallel jobs** per client and month on a queue. A new file triggers an incremental run. MIS figures are stored in `mis_monthly`, so the dashboard reads them without recalculating.
- **Per-client configuration, not code:** learned TDS rates, party aliases (with a review screen for low scores) and the compiled rule spec.
- **Monitoring:** each run records its counts, timings and unmatched share per client. A sudden jump usually means a source changed its format.
