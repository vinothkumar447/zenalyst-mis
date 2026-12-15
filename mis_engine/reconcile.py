"""Step 2 and 3: link records and flag exceptions.

Matching runs in passes, surest first. Every pass only looks at records the
earlier passes left unmatched, and every link records the rule that made it.

SAP -> Tally (invoice to the voucher that settled it)
  S0  duplicate vouchers are set aside first (same ledger, amount, narration,
      a few days apart, but only one bank movement)
  S1  reference in the narration that belongs to the same party       exact 1.0
  S2  party + amount equal to what is still due on a part-paid invoice fuzzy 0.85
  S3  party + amount = gross - TDS for one or several open invoices    fuzzy 0.85
  S4  two "part payment" vouchers that together settle one invoice     fuzzy 0.85
  S5  anything left with a party but no unique answer                  review

Tally -> Bank (voucher to the line on the statement)
  B1  cheque number in both                                            exact 1.0
  B2  same amount and direction, party agrees, date window             exact 1.0
  B3  several vouchers of one party settled by one bank line           fuzzy 0.8
  B4  monthly bank-charges journal -> that month's charge lines        fuzzy 0.8
  B5  same party / reference, small amount difference                  fuzzy 0.8 + amount_mismatch
"""
from collections import defaultdict
from datetime import date
from itertools import combinations

from .refs import ReferenceIndex, cheque_number
from .util import fmt_amount

STD_TDS_RATES = [0.02, 0.01, 0.001, 0.1, 0.05, 0.0, 0.005, 0.0075, 0.015]
TOLERANCE = 100             # paise; TDS is rounded to the rupee, so allow Re 1
BANK_WINDOW = (-6, 8)       # bank date minus voucher date, in days
CHEQUE_WINDOW = (-3, 30)
MISMATCH_LIMIT = 50000      # paise; differences above Rs 500 are not "the same transaction"
MISMATCH_RATIO = 0.002


def _d(s):
    return date.fromisoformat(s)


def tds_paise(net_paise, rate):
    """TDS is rate x net, rounded to the rupee (half up)."""
    rupees_exact = net_paise * rate / 100.0
    return int(rupees_exact + 0.5 + 1e-9) * 100


class Reconciler:
    def __init__(self, con):
        self.con = con
        self.inv = {r[0]: dict(document_no=r[0], posting_date=r[1], doc_type=r[2], party_id=r[3],
                               reference=r[4], net=r[5], gross=r[6])
                    for r in con.execute("SELECT document_no, posting_date, doc_type, party_id, reference, "
                                         "net_paise, gross_paise FROM invoices")}
        self.vou = {r[0]: dict(voucher_no=r[0], date=r[1], vtype=r[2], ledger=r[3], narration=r[4],
                               direction=r[5], amount=r[6], party_id=r[7])
                    for r in con.execute("SELECT voucher_no, voucher_date, voucher_type, party_ledger, narration, "
                                         "direction, amount_paise, party_id FROM vouchers")}
        self.bank = {r[0]: dict(txn_id=r[0], date=r[1], description=r[2], ref_no=r[3], direction=r[4],
                                amount=r[5], seq=r[6], party_id=r[7])
                     for r in con.execute("SELECT txn_id, txn_date, description, ref_no, direction, amount_paise, "
                                          "file_seq, party_id FROM bank_lines")}
        self.sap_duplicates = self._find_sap_duplicates()
        self.refs = ReferenceIndex(i for d, i in sorted(self.inv.items(), reverse=True)
                                   if d not in self.sap_duplicates)
        self.wrong_side = {}
        self._fix_wrong_side()
        self.links = []                      # dicts
        self.exceptions = {}                 # (source, id) -> dict
        self.paid = defaultdict(int)         # document_no -> cash allocated so far
        self.vou_sap = defaultdict(list)     # voucher -> [document_no]
        self.vou_bank = defaultdict(list)    # voucher -> [txn_id]
        self.bank_vou = defaultdict(list)    # txn_id -> [voucher]
        self.duplicates = {}                 # later voucher -> earlier voucher
        self.tied = set()                    # vouchers with two equally good bank lines
        self.party_rates = defaultdict(list)
        self._group = 0

    def _find_sap_duplicates(self):
        """Same party, same reference and same gross posted twice: keep the first."""
        seen, dups = {}, {}
        for d in sorted(self.inv, key=lambda d: (self.inv[d]["posting_date"], d)):
            i = self.inv[d]
            key = (i["party_id"], i["reference"].strip().upper(), i["gross"])
            if key in seen:
                dups[d] = seen[key]
            else:
                seen[key] = d
        return dups

    def _fix_wrong_side(self):
        """A voucher whose narration says the opposite of its type
        ("Being payment to <vendor>" booked as a Receipt / Debit) is posted on
        the wrong side. Match it as what it really is, and flag it."""
        from .parties import PartyResolver
        resolver = PartyResolver(self.con.execute("SELECT party_id, name, kind FROM parties"))
        for v in self.vou.values():
            text = v["narration"].lower()
            says_out = text.startswith("being payment") or text.startswith("paid to")
            says_in = text.startswith("recd from") or text.startswith("received from")
            if v["vtype"] == "Receipt" and says_out or v["vtype"] == "Payment" and says_in:
                real = "out" if says_out else "in"
                kind = "vendor" if real == "out" else "customer"
                pid, _ = resolver.resolve(v["ledger"], kind)
                self.wrong_side[v["voucher_no"]] = v["direction"]
                v["direction"] = real
                v["party_id"] = pid or v["party_id"]

    # ------------------------------------------------------------------ helpers
    def _new_group(self):
        self._group += 1
        return self._group

    def _link(self, group, ls, lid, rs, rid, mtype, conf, reason, rule, allocated=None):
        self.links.append(dict(group=group, left_source=ls, left_id=lid, right_source=rs, right_id=rid,
                               match_type=mtype, confidence=conf, reason=reason, rule=rule,
                               allocated=allocated))
        if ls == "sap":
            self.vou_sap[rid].append(lid)
            if allocated:
                self.paid[lid] += allocated
        elif ls == "tally" and rs == "bank":
            self.vou_bank[lid].append(rid)
            self.bank_vou[rid].append(lid)

    def _exception(self, source, rid, etype, note, rdate):
        self.exceptions.setdefault((source, rid), dict(source=source, record_id=rid, exception_type=etype,
                                                       note=note, record_date=rdate))

    def _rate_for(self, party_id):
        """Most common TDS rate seen for this party in reference-matched payments."""
        seen = self.party_rates.get(party_id)
        if seen:
            counts = defaultdict(int)
            for r in seen:
                counts[r] += 1
            best = sorted(counts.items(), key=lambda kv: -kv[1])
            return [r for r, _ in best] + [r for r in STD_TDS_RATES if r not in counts]
        return list(STD_TDS_RATES)

    def _expected_cash(self, doc, rate):
        inv = self.inv[doc]
        return inv["gross"] - tds_paise(inv["net"], rate)

    def _open_invoices(self, party_id, kind, on_or_before):
        dtype = "Sales" if kind == "in" else "Purchase"
        out = []
        for inv in self.inv.values():
            if inv["party_id"] == party_id and inv["doc_type"] == dtype and inv["posting_date"] <= on_or_before \
                    and inv["document_no"] not in self.sap_duplicates:
                out.append(inv["document_no"])
        return sorted(out, key=lambda d: (self.inv[d]["posting_date"], d))

    def _is_settled(self, doc):
        inv = self.inv[doc]
        if self.paid[doc] <= 0:
            return False
        for rate in self._rate_for(inv["party_id"]):
            if self.paid[doc] >= self._expected_cash(doc, rate) - TOLERANCE:
                return True
        return False

    # ------------------------------------------------------------------ S0
    def find_duplicates(self):
        groups = defaultdict(list)
        for v in self.vou.values():
            if v["vtype"] in ("Receipt", "Payment"):
                refs = tuple(self.refs.find(v["narration"], v["party_id"])) if v["party_id"] else ()
                # same text, or the same bill reference(s) written differently
                fingerprint = refs if refs else v["narration"].strip().lower()
                groups[(v["party_id"] or v["ledger"].lower(), v["amount"], v["direction"], fingerprint)].append(v)
        for vs in groups.values():
            if len(vs) < 2:
                continue
            vs.sort(key=lambda v: (v["date"], v["voucher_no"]))
            first = vs[0]
            for later in vs[1:]:
                gap = (_d(later["date"]) - _d(first["date"])).days
                if gap > 10:
                    first = later
                    continue
                # how many bank movements of this amount are there around these dates?
                lo, hi = _d(first["date"]), _d(later["date"])
                bank_hits = [b for b in self.bank.values()
                             if b["amount"] == later["amount"] and b["direction"] == later["direction"]
                             and -3 <= (_d(b["date"]) - lo).days and (_d(b["date"]) - hi).days <= BANK_WINDOW[1]]
                if len(bank_hits) < 2:
                    self.duplicates[later["voucher_no"]] = first["voucher_no"]
                    self._exception("tally", later["voucher_no"], "duplicate",
                                    f"Same {later['vtype'].lower()} entered twice (see {first['voucher_no']})",
                                    later["date"])

    # ------------------------------------------------------------------ SAP -> Tally
    def _party_vouchers(self):
        return sorted((v for v in self.vou.values()
                       if v["vtype"] in ("Receipt", "Payment") and v["party_id"]
                       and v["voucher_no"] not in self.duplicates),
                      key=lambda v: (v["date"], v["voucher_no"]))

    def match_sap_tally(self):
        vouchers = self._party_vouchers()
        part_word = lambda v: "part" in v["narration"].lower()

        # S1: reference in narration, kept only if the amount is consistent with it
        # (a mistyped reference can point at a real but different bill)
        for v in vouchers:
            docs = self.refs.find(v["narration"], v["party_id"])
            dtype = "Sales" if v["direction"] == "in" else "Purchase"
            docs = [d for d in docs if self.inv[d]["doc_type"] == dtype]
            if not docs:
                continue
            part = part_word(v)
            docs, rate = self._refs_consistent(v, docs, part)
            if not docs:
                continue
            g = self._new_group()
            v["group"] = g
            suffix = "; part payment" if part else ""
            remaining = v["amount"]
            for i, d in enumerate(docs):
                share = remaining if i == len(docs) - 1 else min(remaining, self._expected_cash(d, rate))
                remaining -= share
                self._link(g, "sap", d, "tally", v["voucher_no"], "exact", 1.0,
                           f"Reference {self.refs.ref_of[d]} in narration{suffix}", "S1", share)
            if not part and rate is not None:
                self.party_rates[v["party_id"]].append(rate)

        pending = [v for v in vouchers if not self.vou_sap.get(v["voucher_no"])]

        # S2: the balance still due on a part-paid invoice
        for v in list(pending):
            hits = []
            for d in self._open_invoices(v["party_id"], v["direction"], v["date"]):
                if self.paid[d] <= 0 or self._is_settled(d):
                    continue
                for rate in self._rate_for(v["party_id"])[:3]:
                    if abs(self._expected_cash(d, rate) - self.paid[d] - v["amount"]) <= TOLERANCE:
                        hits.append(d)
                        break
            if len(hits) == 1:
                self._fuzzy_sap(v, hits, "S2", part=True)
                pending.remove(v)

        # S3: full settlement of one or several open invoices, net of TDS
        for v in list(pending):
            open_docs = [d for d in self._open_invoices(v["party_id"], v["direction"], v["date"])
                         if self.paid[d] == 0]
            solutions = self._subset_matches(v, open_docs)
            if len(solutions) == 1:
                self._fuzzy_sap(v, solutions[0], "S3", part=part_word(v))
                pending.remove(v)
            elif len(solutions) > 1:
                v["candidates"] = solutions

        # S4: two part payments that together settle one invoice
        parts = [v for v in pending if part_word(v)]
        by_party = defaultdict(list)
        for v in parts:
            by_party[v["party_id"]].append(v)
        for party, vs in by_party.items():
            for a, b in combinations(vs, 2):
                if a not in pending or b not in pending:
                    continue
                hits = []
                for d in self._open_invoices(party, a["direction"], min(a["date"], b["date"])):
                    if self.paid[d]:
                        continue
                    for rate in self._rate_for(party)[:3]:
                        if abs(self._expected_cash(d, rate) - a["amount"] - b["amount"]) <= TOLERANCE:
                            hits.append(d)
                            break
                if len(hits) == 1:
                    self._fuzzy_sap(a, hits, "S4", part=True)
                    self._fuzzy_sap(b, hits, "S4", part=True)
                    pending.remove(a)
                    pending.remove(b)

        # S5: still open -> review, never guessed
        for v in pending:
            cands = v.get("candidates")
            g = self._new_group()
            v["group"] = g
            if cands:
                docs = sorted({d for sol in cands for d in sol})
                for d in docs:
                    self._link(g, "sap", d, "tally", v["voucher_no"], "review", 0.5,
                               "Several invoices fit this amount equally well", "S5")
                note = ("Amount fits more than one set of open invoices ("
                        + ", ".join(self.refs.ref_of[d] for d in docs) + "); pick the right one")
            elif "part" in v["narration"].lower():
                note = "Part payment with no invoice reference; cannot tell which invoice it is for yet"
            else:
                note = "No SAP invoice of this party matches the amount net of TDS"
            self._exception("tally", v["voucher_no"], "needs_review", note, v["date"])

    def _refs_consistent(self, v, docs, part):
        """Keep the referenced bills only if the cash fits them.

        Full payment: amount = sum(gross - TDS) at one standard rate.
        Part payment: amount below what is still due on the bill(s).
        If only some of the bills fit, keep those; if none fit, return [] so the
        voucher falls through to the party/amount passes."""
        if part:
            due = sum(self.inv[d]["gross"] - self.paid[d] for d in docs)
            return (docs, None) if v["amount"] <= due + TOLERANCE else ([], None)
        for slack in (TOLERANCE, _mismatch_allowance(v["amount"])):
            for size in range(len(docs), 0, -1):
                for combo in combinations(docs, size):
                    for rate in self._rate_for(v["party_id"]):
                        if abs(sum(self._expected_cash(d, rate) for d in combo) - v["amount"]) <= slack:
                            return list(combo), (rate if slack == TOLERANCE else None)
        return [], None

    def _subset_matches(self, v, docs, max_size=4):
        """Sets of open invoices whose cash (gross - TDS) adds up to the voucher."""
        docs = docs[-40:]
        results = []
        for rate in self._rate_for(v["party_id"]):
            exp = {d: self._expected_cash(d, rate) for d in docs}
            cands = [d for d in docs if exp[d] <= v["amount"] + TOLERANCE]
            found = []
            for size in range(1, max_size + 1):
                if size > len(cands) or (size >= 3 and len(cands) > 25):
                    break
                for combo in combinations(cands, size):
                    if abs(sum(exp[d] for d in combo) - v["amount"]) <= TOLERANCE:
                        found.append(combo)
                if found:
                    break
            if found:
                results = found
                break           # use the most likely rate that explains the amount
        return [list(c) for c in results]

    def _fuzzy_sap(self, v, docs, rule, part=False):
        g = v.get("group") or self._new_group()
        v["group"] = g
        reason = "Party, amount (net of TDS) and date" + ("; part payment" if part else "")
        remaining = v["amount"]
        rate = self._rate_for(v["party_id"])[0]
        for i, d in enumerate(docs):
            share = remaining if i == len(docs) - 1 else min(remaining, self._expected_cash(d, rate))
            remaining -= share
            self._link(g, "sap", d, "tally", v["voucher_no"], "fuzzy", 0.85, reason, rule, share)

    # ------------------------------------------------------------------ Tally -> Bank
    def _window_ok(self, v, b, window):
        gap = (_d(b["date"]) - _d(v["date"])).days
        return window[0] <= gap <= window[1]

    def _party_ok(self, v, b):
        if v["party_id"] and b["party_id"]:
            return v["party_id"] == b["party_id"]
        if v["party_id"] and not b["party_id"]:
            # bank names are truncated; accept if a reference in the bank text is the party's
            return True
        if not v["party_id"] and b["party_id"]:
            return False
        return True

    def match_tally_bank(self):
        vouchers = sorted((v for v in self.vou.values() if v["voucher_no"] not in self.duplicates),
                          key=lambda v: (v["date"], v["voucher_no"]))
        free_bank = lambda: [b for b in self.bank.values() if not self.bank_vou.get(b["txn_id"])]

        # B1: cheque number on both sides
        cheque_lines = {}
        for b in self.bank.values():
            n = cheque_number(b["description"], "bank")
            if n is not None:
                cheque_lines.setdefault((n, b["direction"]), []).append(b)
        for v in vouchers:
            n = cheque_number(v["narration"], "tally")
            if n is None:
                continue
            for b in cheque_lines.get((n, v["direction"]), []):
                if b["amount"] == v["amount"] and not self.bank_vou.get(b["txn_id"]) \
                        and self._window_ok(v, b, CHEQUE_WINDOW):
                    self._link(v.get("group") or self._new_group(), "tally", v["voucher_no"], "bank", b["txn_id"],
                               "exact", 1.0, f"Same amount and cheque no {n}", "B1")
                    break

        # B2: same amount, party and date window — assigned closest-first, never on a tie
        by_amount = defaultdict(list)
        for b in self.bank.values():
            by_amount[(b["amount"], b["direction"])].append(b)
        pairs = []
        for v in vouchers:
            if self.vou_bank.get(v["voucher_no"]) or v["vtype"] == "Journal" and "charge" in v["ledger"].lower():
                continue
            for b in by_amount.get((v["amount"], v["direction"]), []):
                if self.bank_vou.get(b["txn_id"]) or not self._window_ok(v, b, BANK_WINDOW) or not self._party_ok(v, b):
                    continue
                gap = abs((_d(b["date"]) - _d(v["date"])).days)
                party_bonus = 0 if (v["party_id"] and v["party_id"] == b["party_id"]) else 1
                pairs.append((party_bonus, gap, v["voucher_no"], b["txn_id"]))
        pairs.sort()
        cand_v = defaultdict(set)
        cand_b = defaultdict(set)
        for pb, gap, vn, tid in pairs:
            cand_v[vn].add((pb, gap, tid))
            cand_b[tid].add((pb, gap, vn))
        for pb, gap, vn, tid in pairs:
            if self.vou_bank.get(vn) or self.bank_vou.get(tid):
                continue
            # refuse when another equally good partner exists on either side
            rivals_b = [x for x in cand_v[vn] if x[2] != tid and (x[0], x[1]) == (pb, gap)
                        and not self.bank_vou.get(x[2])]
            rivals_v = [x for x in cand_b[tid] if x[2] != vn and (x[0], x[1]) == (pb, gap)
                        and not self.vou_bank.get(x[2])]
            v = self.vou[vn]
            if rivals_b or rivals_v:
                # identical twins on both sides (same party, same amount, same gap):
                # either pairing is economically the same, so pair them in order;
                # anything else is left for review rather than guessed
                twins = all(self.vou[x[2]]["party_id"] == v["party_id"] for x in rivals_v) and \
                    all(self.bank[x[2]]["party_id"] == self.bank[tid]["party_id"] for x in rivals_b)
                if not (twins and v["party_id"]):
                    self.tied.add(vn)
                    continue
                self._link(v.get("group") or self._new_group(), "tally", vn, "bank", tid, "fuzzy", 0.7,
                           "Same amount, party and date; identical twin entries paired in order", "B2t")
                continue
            self._link(v.get("group") or self._new_group(), "tally", vn, "bank", tid, "exact", 1.0,
                       "Same amount, party and date window", "B2")

        # B3: several vouchers of one party paid/received in one bank line
        for b in sorted(free_bank(), key=lambda b: b["date"]):
            if not b["party_id"]:
                continue
            cands = [v for v in vouchers if not self.vou_bank.get(v["voucher_no"]) and v["party_id"] == b["party_id"]
                     and v["direction"] == b["direction"] and self._window_ok(v, b, BANK_WINDOW)
                     and v["amount"] < b["amount"]]
            hit = None
            for size in (2, 3, 4):
                sols = [c for c in combinations(cands, size) if sum(v["amount"] for v in c) == b["amount"]]
                if len(sols) == 1:
                    hit = sols[0]
                    break
                if len(sols) > 1:
                    break
            if hit:
                for v in hit:
                    self._link(v.get("group") or self._new_group(), "tally", v["voucher_no"], "bank", b["txn_id"],
                               "fuzzy", 0.8, "One bank line for several vouchers", "B3")

        # B3b: the same, but the bank deducted charges from the combined amount
        for b in sorted(free_bank(), key=lambda b: b["date"]):
            if not b["party_id"]:
                continue
            cands = [v for v in vouchers if not self.vou_bank.get(v["voucher_no"]) and v["party_id"] == b["party_id"]
                     and v["direction"] == b["direction"] and self._window_ok(v, b, BANK_WINDOW)
                     and v["amount"] < b["amount"]]
            sols = []
            for size in (2, 3):
                for c in combinations(cands, size):
                    diff = sum(v["amount"] for v in c) - b["amount"]
                    if 0 < diff <= _mismatch_allowance(b["amount"]):
                        sols.append((diff, c))
                if sols:
                    break
            if len(sols) != 1:
                continue
            diff, hit = sols[0]
            for v in hit:
                self._link(v.get("group") or self._new_group(), "tally", v["voucher_no"], "bank", b["txn_id"],
                           "fuzzy", 0.8, "One bank line for several vouchers; amounts differ (see exceptions)", "B3b")
                others = ", ".join(x["voucher_no"] for x in hit if x is not v)
                who = "customer's bank deducted charges" if b["direction"] == "in" else "bank charges or a typo"
                self._exception("tally", v["voucher_no"], "amount_mismatch",
                                f"Bank line {b['txn_id']} is Rs {fmt_amount(diff)} less than this voucher plus "
                                f"{others}: {who}", v["date"])

        # B4: a journal that books many bank lines (e.g. a month's bank charges)
        for v in vouchers:
            if v["vtype"] != "Journal" or self.vou_bank.get(v["voucher_no"]):
                continue
            is_charge = "charge" in (v["ledger"] + " " + v["narration"]).lower()
            if not is_charge:
                continue
            month = v["date"][:7]
            lines = sorted((b for b in free_bank() if b["date"][:7] == month and b["direction"] == v["direction"]
                            and _is_bank_charge(b["description"])), key=lambda b: b["seq"])
            chosen = _subset_by_exclusion(lines, v["amount"])
            if chosen is None:
                continue
            g = v.get("group") or self._new_group()
            for b in chosen:
                self._link(g, "tally", v["voucher_no"], "bank", b["txn_id"], "fuzzy", 0.8,
                           "Monthly journal books this bank charge", "B4")

        # B5: same transaction, small amount difference
        for v in vouchers:
            if self.vou_bank.get(v["voucher_no"]) or v["vtype"] == "Journal":
                continue
            v_refs = set(self.refs.find(v["narration"], v["party_id"])) if v["party_id"] else set()
            best = []
            for b in free_bank():
                if b["direction"] != v["direction"] or not self._window_ok(v, b, BANK_WINDOW):
                    continue
                diff = abs(b["amount"] - v["amount"])
                if diff == 0 or diff > _mismatch_allowance(v["amount"]):
                    continue
                same_party = v["party_id"] and v["party_id"] == b["party_id"]
                b_refs = set(self.refs.find(b["description"], v["party_id"])) if v["party_id"] else set()
                if not (same_party or (v_refs & b_refs)):
                    continue
                best.append((diff, abs((_d(b["date"]) - _d(v["date"])).days), b))
            best.sort(key=lambda x: (x[0], x[1]))
            if not best or (len(best) > 1 and best[1][:2] == best[0][:2]):
                continue
            b = best[0][2]
            self._link(v.get("group") or self._new_group(), "tally", v["voucher_no"], "bank", b["txn_id"], "fuzzy", 0.8,
                       "Same transaction, amounts differ (see exceptions)", "B5")
            diff = b["amount"] - v["amount"]
            if v["direction"] == "in" and diff < 0:
                note = (f"Bank credit is Rs {fmt_amount(-diff)} less than the voucher: "
                        f"customer's bank deducted charges" if -diff <= 10000 else
                        f"Voucher says {fmt_amount(v['amount'])}, bank received {fmt_amount(b['amount'])}")
            elif v["direction"] == "in":
                note = f"Voucher says {fmt_amount(v['amount'])}, bank received {fmt_amount(b['amount'])}"
            else:
                note = f"Voucher says {fmt_amount(v['amount'])}, bank paid {fmt_amount(b['amount'])}"
            self._exception("tally", v["voucher_no"], "amount_mismatch", note, v["date"])

    # ------------------------------------------------------------------ leftovers
    def flag_wrong_side(self):
        for vn, booked in self.wrong_side.items():
            v = self.vou[vn]
            side = "Debit (money in)" if booked == "in" else "Credit (money out)"
            real = "a payment to" if v["direction"] == "out" else "a receipt from"
            self._exception("tally", vn, "needs_review",
                            f"Booked as {v['vtype']} on the {side} side, but the narration and bank show "
                            f"{real} {v['ledger']}; correct the voucher", v["date"])

    def flag_unmatched(self, data_end):
        for d, first in self.sap_duplicates.items():
            self._exception("sap", d, "duplicate",
                            f"Same invoice posted twice in SAP (see {first}, reference {self.inv[d]['reference']})",
                            self.inv[d]["posting_date"])
        for b in sorted(self.bank.values(), key=lambda b: b["seq"]):
            if self.bank_vou.get(b["txn_id"]):
                continue
            desc = b["description"]
            twin = [x for x in self.bank.values() if x is not b and x["seq"] < b["seq"] and x["amount"] == b["amount"]
                    and x["direction"] == b["direction"] and x["description"] == desc
                    and abs((_d(x["date"]) - _d(b["date"])).days) <= 3 and not _is_bank_charge(desc)]
            if twin:
                self._exception("bank", b["txn_id"], "duplicate",
                                f"Same bank line appears twice (see {twin[0]['txn_id']}); check with the bank",
                                b["date"])
                continue
            if _is_bank_charge(desc):
                note = "Bank charge not booked in Tally"
            elif "INT" in desc.upper() and b["direction"] == "in":
                note = "Interest credit not booked in Tally"
            elif b["direction"] == "in":
                note = "Money received at the bank but no receipt voucher in Tally"
            else:
                note = "Money paid from the bank but no payment voucher in Tally"
            self._exception("bank", b["txn_id"], "unmatched", note, b["date"])
        for v in self.vou.values():
            if v["voucher_no"] in self.duplicates or self.vou_bank.get(v["voucher_no"]):
                continue
            if (self.exceptions.get(("tally", v["voucher_no"])) or {}).get("exception_type") == "needs_review":
                continue
            if v["voucher_no"] in self.tied:
                self._exception("tally", v["voucher_no"], "needs_review",
                                "More than one bank line fits this voucher equally well; confirm which one", v["date"])
                continue
            gap_to_end = (data_end - _d(v["date"])).days
            if gap_to_end <= BANK_WINDOW[1] and "chq" in v["narration"].lower():
                note = "Cheque issued but not yet presented at the bank"
            elif gap_to_end <= 3:
                note = "Not yet on the bank statement (recorded at the end of the period)"
            else:
                note = "Recorded in Tally but no matching bank line"
            self._exception("tally", v["voucher_no"], "unmatched", note, v["date"])

    def run(self):
        self.find_duplicates()
        self.match_sap_tally()
        self.match_tally_bank()
        self.flag_wrong_side()
        data_end = max(_d(b["date"]) for b in self.bank.values())
        self.flag_unmatched(data_end)
        return self


def _mismatch_allowance(amount):
    """Largest difference still treated as 'same transaction, typo or charges'."""
    return min(MISMATCH_LIMIT, int(amount * MISMATCH_RATIO) + 5000)


def _is_bank_charge(desc):
    d = desc.upper()
    return "CHGS" in d or "CHARGES" in d or "CHRG" in d or ("FEE" in d.split())


def _subset_by_exclusion(lines, target):
    """Pick the charge lines a monthly journal covers: all of them, or all but
    one or two lines whose amounts explain the difference."""
    total = sum(b["amount"] for b in lines)
    if total == target:
        return lines
    for k in (1, 2):
        sols = [c for c in combinations(lines, k) if total - sum(b["amount"] for b in c) == target]
        if sols:
            # prefer excluding unusual lines (amount seen only once) — ties resolved by keeping order
            sols.sort(key=lambda c: -sum(1 for b in c if sum(1 for x in lines if x["amount"] == b["amount"]) == 1))
            excluded = {b["txn_id"] for b in sols[0]}
            return [b for b in lines if b["txn_id"] not in excluded]
    return None
