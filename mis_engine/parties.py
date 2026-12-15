"""Resolve the many spellings of a customer/vendor to its SAP master ID.

The same party appears as
    SAP:   "Sri Balaji Cements Pvt Ltd"
    Tally: "Balaji Cements (Sri)"
    Bank:  "BALAJI CEMENTS SBC/897/26-27"   (truncated, followed by references)

We compare word tokens after normalising (upper case, '&' -> AND, drop legal
suffixes and honorifics). A query token matches a master token when one is a
prefix of the other (bank names are truncated: "ESTAT" ~ "ESTATES",
"EDU" ~ "EDUCATIONAL"), or when it is the initials of consecutive master
tokens ("RMC" ~ "Ready Mix Concrete", "OA" ~ "Owners Association").
"""
import re

STOP = {"PVT", "PRIVATE", "LTD", "LIMITED", "LLP", "P", "THE", "AND", "OF", "M/S", "MS",
        "SRI", "SHREE", "SHRI", "CO", "COMPANY", "INC"}


def tokens(name):
    s = name.upper().replace("&", " AND ")
    s = re.sub(r"[().,']", " ", s)
    return [t for t in re.split(r"[\s/\-]+", s) if t and t not in STOP]


def _is_subsequence(short, long):
    it = iter(long)
    return all(c in it for c in short)


def _token_score(q, master_tokens):
    best = 0.0
    for i, m in enumerate(master_tokens):
        if q == m:
            return 1.0
        if len(q) >= 3 and len(m) >= 3 and (m.startswith(q) or q.startswith(m)):
            best = max(best, 0.95)
        # common prefix of at least 5 letters: PAINTERS ~ PAINTING
        cp = 0
        while cp < min(len(q), len(m)) and q[cp] == m[cp]:
            cp += 1
        if cp >= 5:
            best = max(best, 0.8)
        # abbreviation: LABS ~ LABORATORIES, EDU ~ EDUCATIONAL
        if len(q) >= 3 and q[0] == m[0] and len(m) > len(q) and _is_subsequence(q, m):
            best = max(best, 0.85)
        # initials of consecutive master tokens
        if 2 <= len(q) <= 5:
            initials = "".join(t[0] for t in master_tokens[i:i + len(q)])
            if initials == q:
                best = max(best, 0.9)
    return best


class PartyResolver:
    def __init__(self, parties):
        """parties: iterable of (party_id, name, kind)."""
        self.parties = []
        for pid, name, kind in parties:
            toks = tokens(name)
            self.parties.append((pid, name, kind, toks, "".join(toks)))

    def score(self, query_tokens, master):
        _, _, _, mtoks, mjoined = master
        if not query_tokens or not mtoks:
            return 0.0
        qjoined = "".join(query_tokens)
        # spacing differences: "Saikrupa Earth Works" ~ "Sai Krupa Earthworks"
        if qjoined == mjoined or (len(qjoined) >= 8 and (mjoined.startswith(qjoined) or qjoined.startswith(mjoined))):
            return 1.0
        scores = [_token_score(q, mtoks) for q in query_tokens]
        return sum(scores) / len(scores)

    def resolve(self, name, kind=None, leading=False, min_score=0.6):
        """Return (party_id, score) or (None, best_score).

        leading=True is used for bank text, where the name is followed by
        reference numbers: only the leading run of name-like tokens is used.
        """
        qt = tokens(name)
        if leading:
            qt = self._leading_name_tokens(qt)
        if not qt:
            return None, 0.0
        ranked = []
        for master in self.parties:
            if kind and master[2] != kind:
                continue
            if leading:
                s = self._leading_score(qt, master)
            else:
                s = self.score(qt, master)
            ranked.append((s, master[0]))
        ranked.sort(reverse=True)
        if not ranked or ranked[0][0] < min_score:
            return None, ranked[0][0] if ranked else 0.0
        if len(ranked) > 1 and ranked[1][0] >= ranked[0][0] - 1e-9:
            return None, ranked[0][0]          # tie: refuse to guess
        return ranked[0][1], ranked[0][0]

    @staticmethod
    def _leading_name_tokens(qt):
        out = []
        for t in qt:
            if any(c.isdigit() for c in t):
                break
            out.append(t)
        return out

    def _leading_score(self, qt, master):
        """Bank names: count the leading query tokens that match the master
        name in order; stop at the first that does not (it is usually a
        reference prefix such as 'SBC' or 'INV')."""
        _, _, _, mtoks, mjoined = master
        if "".join(qt).startswith(mjoined) and len(mjoined) >= 6:
            return 1.0
        matched = 0
        stopped_on = None
        for q in qt:
            if _token_score(q, mtoks) >= 0.8:
                matched += 1
            else:
                stopped_on = q
                break
        if matched == 0:
            return 0.0
        # a long non-matching word right after the match ("LAKSHMI PROPERTIES")
        # means a different name, not a reference code like "SBC" or "INV"
        if stopped_on is not None and len(stopped_on) >= 6 and matched < len(mtoks):
            return 0.3
        # how much of the master name did we cover (bank text is truncated)
        return min(1.0, 0.5 + 0.5 * matched / len(mtoks)) if matched < len(mtoks) else 1.0
