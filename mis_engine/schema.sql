-- Raw layer: each file loaded exactly as it arrived (text), keyed by the
-- source's own ID so re-running an import updates rows instead of adding them.
CREATE TABLE IF NOT EXISTS raw_sap_invoices (
    document_no   TEXT PRIMARY KEY,
    row_json      TEXT NOT NULL,
    row_hash      TEXT NOT NULL,
    loaded_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS raw_tally_vouchers (
    voucher_no    TEXT PRIMARY KEY,
    row_json      TEXT NOT NULL,
    row_hash      TEXT NOT NULL,
    loaded_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS raw_bank_lines (
    txn_id        TEXT PRIMARY KEY,
    row_json      TEXT NOT NULL,
    row_hash      TEXT NOT NULL,
    file_seq      INTEGER NOT NULL,      -- position in the statement (for running balance)
    loaded_at     TEXT NOT NULL
);

-- Clean layer -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS parties (
    party_id      TEXT PRIMARY KEY,      -- SAP master ID, e.g. C10061 / V20104
    name          TEXT NOT NULL,         -- SAP master name
    kind          TEXT NOT NULL CHECK (kind IN ('customer', 'vendor'))
);

CREATE TABLE IF NOT EXISTS party_aliases (
    alias         TEXT NOT NULL,         -- name as written in Tally / bank
    source        TEXT NOT NULL CHECK (source IN ('tally', 'bank')),
    party_id      TEXT REFERENCES parties(party_id),   -- NULL = not a customer/vendor
    score         REAL,
    PRIMARY KEY (alias, source)
);

CREATE TABLE IF NOT EXISTS invoices (
    document_no   TEXT PRIMARY KEY,
    posting_date  TEXT NOT NULL,         -- ISO yyyy-mm-dd
    doc_type      TEXT NOT NULL,         -- Sales / Purchase
    party_id      TEXT NOT NULL REFERENCES parties(party_id),
    reference     TEXT NOT NULL,
    net_paise     INTEGER NOT NULL,
    gst_paise     INTEGER NOT NULL,
    gross_paise   INTEGER NOT NULL,
    due_date      TEXT
);
CREATE INDEX IF NOT EXISTS ix_invoices_party ON invoices(party_id, posting_date);
CREATE INDEX IF NOT EXISTS ix_invoices_ref   ON invoices(reference);

CREATE TABLE IF NOT EXISTS vouchers (
    voucher_no    TEXT PRIMARY KEY,
    voucher_date  TEXT NOT NULL,
    voucher_type  TEXT NOT NULL,         -- Receipt / Payment / Journal (others kept as-is)
    party_ledger  TEXT NOT NULL,
    narration     TEXT NOT NULL,
    direction     TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    amount_paise  INTEGER NOT NULL CHECK (amount_paise >= 0),
    party_id      TEXT REFERENCES parties(party_id)
);
CREATE INDEX IF NOT EXISTS ix_vouchers_date  ON vouchers(voucher_date);
CREATE INDEX IF NOT EXISTS ix_vouchers_party ON vouchers(party_id, voucher_date);

CREATE TABLE IF NOT EXISTS bank_lines (
    txn_id        TEXT PRIMARY KEY,
    txn_date      TEXT NOT NULL,
    value_date    TEXT,
    description   TEXT NOT NULL,
    ref_no        TEXT,
    direction     TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    amount_paise  INTEGER NOT NULL CHECK (amount_paise >= 0),
    balance_paise INTEGER NOT NULL,
    file_seq      INTEGER NOT NULL,
    party_id      TEXT REFERENCES parties(party_id)
);
CREATE INDEX IF NOT EXISTS ix_bank_date   ON bank_lines(txn_date);
CREATE INDEX IF NOT EXISTS ix_bank_amount ON bank_lines(amount_paise, txn_date);

-- Results layer (rebuilt on every run, so it always reflects the current data)
CREATE TABLE IF NOT EXISTS links (
    match_id      TEXT NOT NULL,
    left_source   TEXT NOT NULL,
    left_id       TEXT NOT NULL,
    right_source  TEXT NOT NULL,
    right_id      TEXT NOT NULL,
    match_type    TEXT NOT NULL CHECK (match_type IN ('exact', 'fuzzy', 'review')),
    confidence    REAL NOT NULL,
    reason        TEXT NOT NULL,
    rule          TEXT NOT NULL,         -- which matching pass created the link
    allocated_paise INTEGER,             -- SAP-Tally: cash of the voucher applied to this invoice
    PRIMARY KEY (left_source, left_id, right_source, right_id)
);
CREATE INDEX IF NOT EXISTS ix_links_right ON links(right_source, right_id);

CREATE TABLE IF NOT EXISTS exceptions (
    source        TEXT NOT NULL,
    record_id     TEXT NOT NULL,
    exception_type TEXT NOT NULL CHECK (exception_type IN ('unmatched', 'duplicate', 'amount_mismatch', 'needs_review')),
    note          TEXT NOT NULL,
    record_date   TEXT NOT NULL,
    PRIMARY KEY (source, record_id)      -- at most one exception per record
);

CREATE TABLE IF NOT EXISTS mis_monthly (
    month         TEXT PRIMARY KEY,      -- yyyy-mm
    summary_json  TEXT NOT NULL
);
