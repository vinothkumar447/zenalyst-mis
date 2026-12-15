"""Small parsing helpers shared by every step.

All amounts are handled as integer paise (1 rupee = 100 paise) inside the
engine, so sums never drift because of floating point. They are converted
back to rupees with 2 decimals only when written out.
"""
import re
from datetime import date, datetime

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_date(text):
    """Parse every date format seen in the pack into a datetime.date.

    SAP:   21.05.2026          (dd.mm.yyyy)
    Tally: 4-Jul-26 or 2026-07-17
    Bank:  04/07/2026          (dd/mm/yyyy)
    """
    s = (text or "").strip()
    if not s:
        return None
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", s)
    if m:
        return date(int(m[3]), int(m[2]), int(m[1]))
    m = re.fullmatch(r"(\d{1,2})[- ]([A-Za-z]{3})[A-Za-z]*[- ](\d{2,4})", s)
    if m:
        year = int(m[3])
        year = year + 2000 if year < 100 else year
        return date(year, MONTHS[m[2].lower()], int(m[1]))
    for fmt in ("%d-%m-%Y", "%d-%m-%y", "%d/%m/%y", "%d.%m.%y", "%Y/%m/%d", "%d %b %Y", "%d-%b-%Y",
                "%d %B %Y", "%b %d, %Y", "%Y%m%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"Unrecognised date: {text!r}")


def to_paise(text):
    """'16,11,944.26' / '1611944.26' / '' -> integer paise (0 for blank)."""
    s = (text or "").strip().replace(",", "").replace("₹", "").replace("INR", "").replace("Rs.", "").replace("Rs", "")
    s = re.sub(r"\s*(Dr|Cr|DR|CR)\.?$", "", s).strip()
    if not s or s in ("-", "--"):
        return 0
    neg = (s.startswith("(") and s.endswith(")")) or s.startswith("-")
    s = s.strip("()").lstrip("-")
    value = round(float(s) * 100)
    return -value if neg else value


def rupees(paise):
    """Integer paise -> float rupees rounded to 2 decimals."""
    return round(paise / 100.0, 2)


def fmt_amount(paise):
    return f"{paise / 100:.2f}"


def month_of(d):
    return f"{d.year:04d}-{d.month:02d}"


def month_end(month):
    y, m = (int(x) for x in month.split("-"))
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)
