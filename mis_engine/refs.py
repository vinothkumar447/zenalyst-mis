"""Find invoice / bill references in free text and tie them to SAP documents.

Customer invoices look like INV-2113 in SAP, but appear as "Inv 2113",
"INV2118", "INV 2103 INV 2140" or a bare "2114" elsewhere.
Vendor bills look like SBC/897/26-27 in SAP, but appear as "SBC/897/26-27",
"SBC-897", "GPS673", or just "636" (bank text is often truncated).

A reference is kept only if it belongs to an SAP invoice of the same party:
"Inv 2133" on a Mahanadi receipt is ignored when INV-2133 is Godavari's.
"""
import re
from collections import defaultdict

CHEQUE_RE = re.compile(r"(?:chq|cheque)\s*(?:no\.?|number|#)?\s*:?\s*(\d+)", re.I)
BANK_CHQ_RE = re.compile(r"^(?:CHQ PAID|CLG CR|CHQ DEP)[- ](\d+)", re.I)
FY_RE = re.compile(r"/\s*\d{2}\s*-\s*\d{2}\b")          # the "/26-27" financial-year suffix
CODE_NUM_RE = re.compile(r"\b([A-Z]{2,6})\s*[/\-]?\s*(\d{2,6})(?:\s*/\s*(\d{2})\s*-\s*(\d{2}))?(?!\d)", re.I)
NUM_RE = re.compile(r"(?<![\d/])(\d{3,6})(?![\d])")


def cheque_number(text, source):
    if source == "bank":
        m = BANK_CHQ_RE.match(text or "")
    else:
        m = CHEQUE_RE.search(text or "")
    return int(m.group(1)) if m else None


class ReferenceIndex:
    def __init__(self, invoices):
        """invoices: iterable of dicts with document_no, party_id, reference."""
        self.by_party = defaultdict(dict)        # party -> {(prefix, number): document_no}
        self.by_party_num = defaultdict(lambda: defaultdict(set))   # party -> number -> {document_no}
        self.prefixes = defaultdict(set)
        self.fy = {}                              # document_no -> "26-27"
        self.ref_of = {}
        for inv in invoices:
            ref = inv["reference"].strip().upper()
            self.ref_of[inv["document_no"]] = inv["reference"].strip()
            m = re.match(r"^([A-Z]+)[/\-]?(\d+)(?:/(\d{2}-\d{2}))?", ref)
            if not m:
                continue
            prefix, num = m.group(1), int(m.group(2))
            if m.group(3):
                self.fy[inv["document_no"]] = m.group(3)
            self.by_party[inv["party_id"]][(prefix, num)] = inv["document_no"]
            self.by_party_num[inv["party_id"]][num].add(inv["document_no"])
            self.prefixes[inv["party_id"]].add(prefix)

    def find(self, text, party_id, strip_cheque=True):
        """Return the sorted list of SAP document numbers of `party_id`
        that `text` refers to."""
        if not text or not party_id or party_id not in self.by_party:
            return []
        s = text.upper()
        if strip_cheque:
            s = CHEQUE_RE.sub(" ", s)
            s = BANK_CHQ_RE.sub(" ", s)
        found = set()
        table = self.by_party[party_id]
        consumed = []
        for m in CODE_NUM_RE.finditer(s):
            prefix, num = m.group(1).upper(), int(m.group(2))
            fy = f"{m.group(3)}-{m.group(4)}" if m.group(3) else None
            if (prefix, num) in table:
                doc = table[(prefix, num)]
                # a mistyped year ("MSW/719/62-27") makes it a different, non-existent bill
                if fy is None or self.fy.get(doc) in (None, fy):
                    found.add(doc)
                consumed.append(m.span())
            elif prefix in self.prefixes[party_id] or prefix == "INV":
                consumed.append(m.span())           # a reference, but not one of this party's
        for m in NUM_RE.finditer(s):
            if any(a <= m.start() < b for a, b in consumed):
                continue
            docs = self.by_party_num[party_id].get(int(m.group(1)))
            if docs and len(docs) == 1:
                found |= docs
        return sorted(found)
