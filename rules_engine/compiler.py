"""Compile plain-English rules into the JSON spec, once per rules file.

Order of preference
  1. RULES_SPEC=<path>          a spec a person has reviewed/edited: used as is
  2. <output>/compiled_rules.json with the same rules hash: reused (no model call)
  3. an LLM (ANTHROPIC_API_KEY or OPENAI_API_KEY), temperature 0, with the
     sample rules and their spec as a worked example; its JSON is validated and
     sent back once for repair if it does not validate
  4. the offline fallback: a pattern-based reader of the rules text

The result is written to compiled_rules.json together with rules_review.md,
which lists what a person should check (ambiguous or conflicting rules, and
how each vendor was categorised) before trusting the output.
"""
import copy
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections import Counter

from .spec import SAMPLE_SPEC, SPEC_VERSION, validate, __doc__ as SPEC_DOC

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE_RULES_PATH = os.path.join(HERE, "rules_sample.md")


def _log(msg):
    print(f"[rules]     {msg}", file=sys.stderr)


# ----------------------------------------------------------------------------- entry
def compile_rules(rules_text, rules_hash, views, parties, output_dir):
    cache_path = os.path.join(output_dir, "compiled_rules.json")
    reviewed = os.environ.get("RULES_SPEC")
    if reviewed:
        with open(reviewed) as fh:
            spec = json.load(fh)
        _log(f"using reviewed spec {reviewed}")
        return _finish(spec, rules_hash, parties, cache_path, output_dir, "reviewed file")

    if os.path.exists(cache_path) and not os.environ.get("RULES_RECOMPILE"):
        with open(cache_path) as fh:
            cached = json.load(fh)
        if cached.get("rules_hash") == rules_hash and not validate(cached):
            _log("rules unchanged: reusing compiled_rules.json (no model call)")
            return cached

    spec, how = None, None
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("OPENAI_API_KEY"):
        try:
            spec = llm_compile(rules_text, views, parties)
            how = "LLM"
        except Exception as e:                       # network, quota, bad JSON...
            _log(f"LLM compile failed ({e}); falling back to the offline reader")
    if spec is None:
        spec = offline_compile(rules_text)
        how = how or "offline reader"
    return _finish(spec, rules_hash, parties, cache_path, output_dir, how)


def _finish(spec, rules_hash, parties, cache_path, output_dir, how):
    spec = copy.deepcopy(spec)
    spec["rules_hash"] = rules_hash
    spec["compiled_by"] = how
    _fill_party_categories(spec, parties)
    with open(cache_path, "w") as fh:
        json.dump(spec, fh, indent=2)
    _write_review(spec, parties, os.path.join(output_dir, "rules_review.md"))
    _log(f"rules compiled by {how}; spec in {cache_path}, review notes in rules_review.md")
    return spec


# ----------------------------------------------------------------------------- party categories
def _norm(s):
    return " " + re.sub(r"[^a-z0-9]+", " ", s.lower().replace("&", " and ")).strip() + " "


def classify_party(name, definitions):
    """Keyword classification of a vendor name. Longer (more specific)
    keyword matches win: 'painting contractor' beats 'paint'."""
    hits = classify_hits(name, definitions)
    return (hits[0][1], hits[0][2]) if hits else ("", "")


def classify_hits(name, definitions):
    """All (score, category, keyword) matches, best first."""
    n = _norm(name)
    hits = []
    for d in definitions:
        for kw in d.get("keywords", []):
            k = _norm(kw).strip()
            # allow plural / truncated stems: 'brick' ~ 'bricks', 'laborator' ~ 'laboratories'
            if k and re.search(r"\b" + re.escape(k), n):
                hits.append((len(k), d["category"], kw))
    hits.sort(key=lambda h: -h[0])
    return hits


def _fill_party_categories(spec, parties):
    cats = {k: v for k, v in (spec.get("party_categories") or {}).items() if not k.startswith("_")}
    defs = spec.get("category_definitions") or []
    why = spec.setdefault("party_category_source", {})
    for pid, (name, kind) in parties.items():
        if pid in cats and cats[pid]:
            why.setdefault(pid, "compiler")
            continue
        applies_to = {d.get("applies_to", "vendor") for d in defs}
        if kind not in applies_to and "any" not in applies_to:
            continue
        usable = [d for d in defs if d.get("applies_to", "vendor") in (kind, "any")]
        hits = classify_hits(name, usable)
        cat, kw = (hits[0][1], hits[0][2]) if hits else ("", "")
        rivals = sorted({h[1] for h in hits if h[0] == hits[0][0] and h[1] != cat}) if hits else []
        if rivals:
            spec.setdefault("ambiguities", []).append(
                f"{pid} {name}: fits '{cat}' and {', '.join(repr(r) for r in rivals)} equally "
                f"(keyword '{kw}'); used '{cat}' (the rule listed first) — please confirm")
        if cat:
            cats[pid] = cat
            why[pid] = f"keyword '{kw}'"
        else:
            why[pid] = "no keyword matched"
    spec["party_categories"] = cats


def _write_review(spec, parties, path):
    lines = ["# Compiled rules: what to check", "",
             f"Compiled by: **{spec.get('compiled_by')}** · rules hash `{spec.get('rules_hash')}`", "",
             "## Ambiguous or conflicting rules (flagged, not guessed)", ""]
    amb = spec.get("ambiguities") or []
    lines += [f"- {a}" for a in amb] or ["- none found"]
    lines += ["", "## Rules the spec language could not express", ""]
    uns = spec.get("unsupported") or []
    lines += [f"- {u}" for u in uns] or ["- none"]
    lines += ["", "## Category rules, in the order they are tried", ""]
    for r in spec.get("category_rules", []):
        lines.append(f"- `{r.get('id', '')}` → **{r['category']}**: `{json.dumps(r.get('when'))}`")
    lines += ["", "## Flags", ""]
    for f in spec.get("flags", []):
        lines.append(f"- `{f.get('id', '')}` → **{f['flag']}**: `{json.dumps(f.get('when'))}`")
    lines += ["", "## How each party was categorised", "", "| ID | Name | Category | Decided by |", "|---|---|---|---|"]
    why = spec.get("party_category_source", {})
    for pid, (name, kind) in sorted(parties.items()):
        cat = spec["party_categories"].get(pid, "")
        if kind == "vendor" or cat:
            flag = " ⚠️" if not cat else ""
            lines.append(f"| {pid} | {name} | {cat or '—'}{flag} | {why.get(pid, '')} |")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


# ----------------------------------------------------------------------------- LLM
def _data_profile(views, parties):
    """What the model needs to see of the data: the party master, and the
    shapes of the free text it has to write keyword rules for."""
    tmpl = Counter()
    for v in views:
        if v["source"] == "sap" or v.get("party_kind"):
            continue
        t = v.get("narration") or v.get("description") or ""
        tmpl[(v["source"], re.sub(r"\d", "9", t)[:70])] += 1
    shapes = [f"{s}: {t}  (x{n})" for (s, t), n in sorted(tmpl.items(), key=lambda kv: -kv[1])[:60]]
    examples = []
    seen = set()
    for v in views:
        key = (v["source"], v.get("voucher_type"), v.get("is_cheque"))
        if v["source"] != "sap" and key not in seen and v.get("party_kind"):
            seen.add(key)
            examples.append(f"{v['source']}: {v.get('narration') or v.get('description')}")
    master = [f"{pid} | {name} | {kind}" for pid, (name, kind) in sorted(parties.items())]
    return "\n".join(master), "\n".join(shapes), "\n".join(examples[:12])


PROMPT = """You turn a finance manager's plain-English data rules into a JSON rule spec that a deterministic engine executes.

THE SPEC LANGUAGE
{spec_doc}

Top-level keys (all required): spec_version, date, direction, amount, party, party_categories,
category_definitions, category_rules, default_category, reference, flags, flags_sort, flags_separator,
ambiguities, unsupported.
- date: field name per source + "format" (strftime of the output date).
- direction: per source, how to decide "in"/"out" (tally/bank by side debit|credit, sap by doc_type).
- amount: which amount field per source (sap: gross|net|gst; tally/bank: amount), absolute, decimals.
- party_categories: map EVERY party ID in the master below that the rules give a category to (normally
  every vendor) -> its category, judging from the party's name against the rules. Be careful with
  near-misses, e.g. a paint supplier vs a painting contractor, an electrical goods dealer vs an electrical
  contractor, an earthmover HIRE firm vs an earthwork CONTRACTOR, transport/roadlines/diesel = logistics/fuel.
- category_definitions: the keyword lists behind those categories (used for parties added later).
- category_rules: ordered, first match wins. Use "{{party_category}}" as the category to take the party's.
  Keyword rules must match the REAL text shapes listed below (bank text is abbreviated: SAL, CHGS, INT CR...).
- reference: how to find and format references. Placeholders: {{prefix}} {{number}} {{fy}} {{sap_reference}}.
  The engine only keeps references that are invoices of the same party in SAP when require_sap_match is true.
- flags: each {{"id", "flag", "when"}}; amounts are rupees (₹10,00,000 = 1000000).
- ambiguities: list every rule that is unclear or contradicts another, and say which reading you chose.
- unsupported: anything the spec language cannot express.
Give every rule an "id" that points back to the rule number in the text (e.g. "5b-materials").

WORKED EXAMPLE — these sample rules:
<sample_rules>
{sample_rules}
</sample_rules>
compile to this spec (party_categories omitted here for brevity; you must fill it):
<sample_spec>
{sample_spec}
</sample_spec>

PARTY MASTER (ID | SAP name | kind):
{master}

TEXT SHAPES OF RECORDS WITH NO CUSTOMER/VENDOR (digits shown as 9):
{shapes}

EXAMPLES OF CUSTOMER/VENDOR TEXT:
{examples}

NOW COMPILE THESE RULES:
<rules>
{rules}
</rules>

Reply with the JSON spec only, no prose, no code fences."""


def _call_llm(prompt):
    if os.environ.get("ANTHROPIC_API_KEY"):
        base = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/")
        models = [m for m in [os.environ.get("RULES_MODEL"), "claude-sonnet-5-5", "claude-opus-5-5", "claude-sonnet-4-5",
                              "claude-sonnet-4-0"] if m]
        last = None
        for model in models:
            body = json.dumps({"model": model, "max_tokens": 16000, "temperature": 0,
                               "messages": [{"role": "user", "content": prompt}]}).encode()
            req = urllib.request.Request(base + "/v1/messages", data=body, headers={
                "x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
                "content-type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=300) as r:
                    data = json.loads(r.read())
                _log(f"compiled with {model}")
                return "".join(b.get("text", "") for b in data.get("content", []))
            except urllib.error.HTTPError as e:
                last = f"{model}: HTTP {e.code} {e.read()[:200]!r}"
                if e.code in (400, 404):
                    continue                 # model name not available: try the next one
                raise RuntimeError(last)
        raise RuntimeError(last)
    base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    models = [m for m in [os.environ.get("RULES_MODEL"), "gpt-5", "gpt-4.1", "gpt-4o"] if m]
    last = None
    for model in models:
        body = json.dumps({"model": model, "temperature": 0, "response_format": {"type": "json_object"},
                           "messages": [{"role": "user", "content": prompt}]}).encode()
        req = urllib.request.Request(base + "/chat/completions", data=body, headers={
            "authorization": "Bearer " + os.environ["OPENAI_API_KEY"], "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                data = json.loads(r.read())
            _log(f"compiled with {model}")
            return data["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            last = f"{model}: HTTP {e.code}"
            if e.code in (400, 404):
                continue
            raise RuntimeError(last)
    raise RuntimeError(last)


def _extract_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])


def llm_compile(rules_text, views, parties):
    master, shapes, examples = _data_profile(views, parties)
    with open(SAMPLE_RULES_PATH, encoding="utf-8") as fh:
        sample_rules = fh.read()
    example = {k: v for k, v in SAMPLE_SPEC.items() if k != "party_categories"}
    prompt = PROMPT.format(spec_doc=SPEC_DOC, sample_rules=sample_rules, sample_spec=json.dumps(example, indent=1),
                           master=master, shapes=shapes, examples=examples, rules=rules_text)
    reply = _call_llm(prompt)
    spec = _extract_json(reply)
    problems = validate(spec)
    if problems:
        fix = (prompt + "\n\nYour previous answer:\n" + json.dumps(spec) + "\n\nIt has these problems:\n- "
               + "\n- ".join(problems) + "\nReturn the corrected JSON spec only.")
        spec = _extract_json(_call_llm(fix))
        problems = validate(spec)
        if problems:
            raise RuntimeError("LLM spec still invalid: " + "; ".join(problems))
    spec.setdefault("spec_version", SPEC_VERSION)
    return spec


# ----------------------------------------------------------------------------- offline reader
def _rupees(s):
    """'₹10,00,000' / 'Rs 5 lakh' / '2 crore' -> float rupees."""
    s = s.lower().replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(lakh|lac|crore|cr|k)?", s)
    if not m:
        return None
    v = float(m.group(1))
    return v * {"lakh": 1e5, "lac": 1e5, "crore": 1e7, "cr": 1e7, "k": 1e3}.get(m.group(2) or "", 1)


def offline_compile(rules_text):
    """No model available: start from the sample rules' spec and adjust what can be
    read reliably from the text — amounts, dates, thresholds, category keyword
    lists, reference formats. Anything it cannot read is listed as an ambiguity."""
    spec = copy.deepcopy(SAMPLE_SPEC)
    spec["party_categories"] = {}
    t = rules_text
    low = t.lower()
    notes = []

    # SAP amount
    m = re.search(r"for sap invoices,?\s*use the (gross|net|gst)", low)
    if m:
        spec["amount"]["sap"] = m.group(1)
    # dates
    if re.search(r"sap[^.\n]*due date", low):
        spec["date"]["sap"] = "due_date"
    if re.search(r"bank[^.\n]*value date|value date[^.\n]*bank", low):
        spec["date"]["bank"] = "value_date"

    # vendor categories: lines like   - "Materials": suppliers of cement, steel, ...
    defs = []
    for m in re.finditer(r'^\s*[-*]\s*"([^"]+)"\s*:\s*(.+)$', t, re.M):
        cat, body = m.group(1), m.group(2)
        body = re.sub(r"\b(suppliers? of|hire of|such as|labour and work contractors|dealers? in)\b", ",", body, flags=re.I)
        words = [w.strip(" .") for w in re.split(r",|\band\b|\bor\b", body) if w.strip(" .")]
        kws = []
        for w in words:
            w = re.sub(r"\b(contractors?|suppliers?|services|labs?)\b", lambda x: x.group(0), w, flags=re.I).strip()
            if len(w) >= 3:
                kws.append(w.lower().rstrip("s") if len(w) > 4 else w.lower())
        # contractors are named "<trade> contractor(s)"; keep the trade plus "contractor"
        if re.search(r"contractor", body, re.I):
            kws += ["contractor", "labour"]
        defs.append({"category": cat, "keywords": sorted(set(kws))})
    if defs:
        known = {d["category"]: d for d in SAMPLE_SPEC["category_definitions"]}
        for d in defs:
            if d["category"] in known:       # keep the curated synonyms (diesel=fuel, roadlines=transport)
                d["keywords"] = sorted(set(d["keywords"]) | set(known[d["category"]]["keywords"]))
        spec["category_definitions"] = defs

    # thresholds: "high_value" when the amount is ₹10,00,000 or more
    for f in spec["flags"]:
        m = re.search(r'"%s"[^\n]*?(?:₹|rs\.?|inr)\s*([\d,\.]+\s*(?:lakh|crore|cr)?)\s*(or more|and above|or above)?'
                      % re.escape(f["flag"]), low)
        if m and f["flag"] == "high_value":
            v = _rupees(m.group(1))
            if v:
                f["when"] = {"field": "amount", "op": "gte" if m.group(2) else "gt", "value": v}
    # flags present in the text that the sample does not know
    named = set(re.findall(r'^\s*[-*]\s*"([a-z_]+)"', t, re.M))
    for name in sorted(named - {f["flag"] for f in spec["flags"]} - {d["category"] for d in defs}):
        notes.append(f'flag "{name}" is not understood by the offline reader; compile with an LLM or add it to the spec')
    # drop flags the new rules no longer mention
    if named:
        spec["flags"] = [f for f in spec["flags"] if f["flag"] in named or f["flag"] in low]
    # reference format for vendor bills: "prefix-number" etc.
    m = re.search(r"vendor bills?:\s*([^\n,]+?)(?:,|\.|\n)", low)
    if m and "prefix/number/26-27" not in m.group(1) and "prefix/number" not in m.group(1):
        notes.append(f"vendor reference format '{m.group(1).strip()}' kept as SAP format; check it")
    spec["ambiguities"] = notes
    spec["unsupported"] = []
    return spec
