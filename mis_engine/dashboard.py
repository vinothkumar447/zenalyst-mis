"""Step 5: a one-page dashboard.

The page is a single self-contained HTML file. Its numbers are the very same
mis_by_month / exceptions / links objects that are written to the output
files, embedded as JSON, so the dashboard cannot disagree with the files.
Open it in any browser; no server or internet connection is needed.
"""
import json
from collections import Counter

from .output import exceptions_for_month, links_for_month


def build(rec, ids, mis_by_month, path):
    months = sorted(mis_by_month)
    per_month = {}
    for m in months:
        links = links_for_month(rec, m)
        excs = sorted(exceptions_for_month(rec, m), key=lambda e: (e["exception_type"], e["source"], e["record_id"]))
        per_month[m] = {
            "links": dict(Counter(f"{l['left_source']}-{l['right_source']}|{l['match_type']}" for l in links)),
            "link_total": len(links),
            "exceptions": [{k: e[k] for k in ("source", "record_id", "exception_type", "note")} for e in excs],
        }
    # book balance (Tally bank ledger) vs bank balance, for context
    opening = _opening_balance(rec)
    book = {}
    if opening is not None:
        for m in months:
            flows = sum((v["amount"] if v["direction"] == "in" else -v["amount"])
                        for vn, v in rec.vou.items() if v["date"][:7] <= m and vn not in rec.wrong_side)
            flows += sum((-v["amount"] if v["direction"] == "in" else v["amount"])   # booked on the other side
                         for vn, v in rec.vou.items() if v["date"][:7] <= m and vn in rec.wrong_side)
            book[m] = round((opening + flows) / 100, 2)
    data = {"months": months, "mis": mis_by_month, "detail": per_month, "book": book}
    html = TEMPLATE.replace("__DATA__", json.dumps(data))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(html)


def _opening_balance(rec):
    path = getattr(rec, "opening_path", None)
    if not path:
        return None
    try:
        with open(path) as fh:
            ob = json.load(fh)
        return round(float(ob.get("tally_bank_ledger_opening_balance")) * 100)
    except (OSError, ValueError, TypeError):
        return None


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mini MIS Dashboard</title>
<style>
.viz-root {
  color-scheme: light;
  --surface-0: #f6f6f4; --surface-1: #ffffff; --border: #e4e4e0;
  --text-primary: #191919; --text-secondary: #666666; --grid: #ececec;
  --series-1: #257de0; --series-2: #f47230;
  --good: #008a17; --critical: #d03b3c; --warning: #b77d00;
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) .viz-root {
    color-scheme: dark;
    --surface-0: #111111; --surface-1: #191919; --border: #2c2c2c;
    --text-primary: #efefef; --text-secondary: #9c9c9c; --grid: #2a2a2a;
    --series-1: #338ced; --series-2: #e76624;
    --good: #0aac23; --critical: #eb6263; --warning: #d28e05;
  }
}
* { box-sizing: border-box; }
body { margin: 0; }
.viz-root { background: var(--surface-0); color: var(--text-primary); min-height: 100vh;
  font: 14px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; padding: 24px 28px 48px; }
header { display: flex; align-items: baseline; gap: 16px; flex-wrap: wrap; margin-bottom: 20px; }
h1 { font-size: 20px; margin: 0; font-weight: 650; }
h2 { font-size: 13px; text-transform: uppercase; letter-spacing: .06em; color: var(--text-secondary); margin: 0 0 12px; font-weight: 600; }
.sub { color: var(--text-secondary); }
select { font: inherit; padding: 6px 10px; border-radius: 8px; border: 1px solid var(--border); background: var(--surface-1); color: var(--text-primary); }
.grid { display: grid; gap: 14px; }
.tiles { grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); margin-bottom: 14px; }
.card { background: var(--surface-1); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; }
.tile .label { color: var(--text-secondary); font-size: 12.5px; }
.tile .value { white-space: nowrap; font-size: 21px; font-weight: 650; margin-top: 4px; font-variant-numeric: tabular-nums; }
.tile .delta { font-size: 12px; color: var(--text-secondary); margin-top: 2px; }
.two { grid-template-columns: 1.3fr 1fr; margin-bottom: 14px; }
@media (max-width: 900px) { .two { grid-template-columns: 1fr; } }
svg text { fill: var(--text-secondary); font-size: 11px; }
.legend { display: flex; gap: 16px; font-size: 12.5px; color: var(--text-secondary); margin-bottom: 6px; }
.sw { display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 6px; vertical-align: -1px; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th { text-align: left; color: var(--text-secondary); font-weight: 600; padding: 6px 8px; border-bottom: 1px solid var(--border); }
td { padding: 7px 8px; border-bottom: 1px solid var(--grid); vertical-align: top; }
td code { white-space: nowrap; }
td.num { text-align: right; font-variant-numeric: tabular-nums; }
.pill { display: inline-block; padding: 1px 8px; border-radius: 99px; font-size: 12px; border: 1px solid var(--border); white-space: nowrap; }
.pill.unmatched { color: var(--critical); } .pill.amount_mismatch { color: var(--warning); }
.pill.duplicate { color: var(--critical); } .pill.needs_review { color: var(--series-1); }
#tip { position: fixed; pointer-events: none; background: var(--surface-1); border: 1px solid var(--border);
  border-radius: 8px; padding: 6px 10px; font-size: 12.5px; box-shadow: 0 4px 14px rgba(0,0,0,.12); display: none; z-index: 5; }
.hit { fill: transparent; cursor: default; }
.filters { display: flex; gap: 8px; margin-bottom: 10px; flex-wrap: wrap; }
.filters button { font: inherit; font-size: 12.5px; border: 1px solid var(--border); background: var(--surface-1); color: var(--text-primary); border-radius: 99px; padding: 3px 11px; cursor: pointer; }
.filters button.on { background: var(--text-primary); color: var(--surface-1); }
.note { font-size: 12px; color: var(--text-secondary); margin-top: 10px; }
</style>
</head>
<body class="viz-root">
<header>
  <h1>Mini MIS Dashboard</h1>
  <label class="sub">Month <select id="month"></select></label>
  <span class="sub" id="asof"></span>
</header>

<section class="grid tiles" id="tiles"></section>

<section class="grid two">
  <div class="card">
    <h2>Revenue and expenses by month</h2>
    <div class="legend"><span><i class="sw" style="background:var(--series-1)"></i>Revenue</span><span><i class="sw" style="background:var(--series-2)"></i>Expenses</span></div>
    <svg id="trend" width="100%" height="230"></svg>
  </div>
  <div class="card">
    <h2>Closing bank balance</h2>
    <svg id="balance" width="100%" height="252"></svg>
  </div>
</section>

<section class="grid two">
  <div class="card">
    <h2>Exceptions <span id="exc-count"></span></h2>
    <div class="filters" id="exc-filters"></div>
    <div style="max-height:420px; overflow:auto"><table id="exc"></table></div>
  </div>
  <div class="grid" style="align-content:start">
    <div class="card">
      <h2>Top 5 vendors by net purchases</h2>
      <svg id="vendors" width="100%" height="190"></svg>
    </div>
    <div class="card">
      <h2>Reconciliation links</h2>
      <table id="links"></table>
      <p class="note">Same numbers as matches.csv, exceptions.csv and mis_summary.json in this folder.</p>
    </div>
  </div>
</section>
<div id="tip"></div>

<script>
const DATA = __DATA__;
const $ = s => document.querySelector(s);
const inr = v => v == null ? "–" : (v < 0 ? "−₹" : "₹") + Math.abs(Number(v)).toLocaleString("en-IN", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const crore = v => (v / 1e7).toLocaleString("en-IN", {maximumFractionDigits: 2}) + " Cr";
const lakh = v => (v / 1e5).toLocaleString("en-IN", {maximumFractionDigits: 1}) + " L";
const mname = m => new Date(m + "-01T00:00:00").toLocaleString("en-IN", {month: "short", year: "numeric"});
const NS = "http://www.w3.org/2000/svg";
const tip = $("#tip");
function showTip(e, html) { tip.innerHTML = html; tip.style.display = "block"; tip.style.left = (e.clientX + 14) + "px"; tip.style.top = (e.clientY + 10) + "px"; }
function hideTip() { tip.style.display = "none"; }
function el(tag, attrs, parent) { const n = document.createElementNS(NS, tag); for (const k in attrs) n.setAttribute(k, attrs[k]); parent && parent.appendChild(n); return n; }
function roundedTopBar(x, y, w, h, r) { r = Math.min(r, h, w / 2); return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`; }
function niceMax(v) { const p = Math.pow(10, Math.floor(Math.log10(v))); return Math.ceil(v / p * 2) / 2 * p; }

const sel = $("#month");
DATA.months.forEach(m => { const o = document.createElement("option"); o.value = m; o.textContent = mname(m); sel.appendChild(o); });
sel.value = DATA.months[DATA.months.length - 1];
let excFilter = "all";
sel.addEventListener("change", render);

function tiles(m) {
  const s = DATA.mis[m], i = DATA.months.indexOf(m), prev = i > 0 ? DATA.mis[DATA.months[i - 1]] : null;
  const delta = k => prev && prev[k] != null ? ((s[k] - prev[k]) >= 0 ? "▲ " : "▼ ") + inr(Math.abs(s[k] - prev[k])) + " vs " + mname(DATA.months[i - 1]) : "";
  const items = [
    ["Revenue (net of GST)", inr(s.revenue), delta("revenue")],
    ["Expenses (net of GST)", inr(s.expenses), delta("expenses")],
    ["Net cash flow", inr(s.net_cash_flow), "bank credits − debits"],
    ["Closing bank balance", inr(s.closing_bank_balance), "last bank line of the month"],
    ["Receivables outstanding", inr(s.receivables_outstanding), "gross, not fully received"],
    ["Payables outstanding", inr(s.payables_outstanding), "gross, not fully paid"],
    ["Unreconciled bank lines", s.unreconciled_count, inr(s.unreconciled_amount)],
    ...(DATA.book[m] != null ? [["Book balance (Tally)", inr(DATA.book[m]), "bank − book = " + inr(s.closing_bank_balance - DATA.book[m])]] : []),
    ["Exceptions", DATA.detail[m].exceptions.length, "records to look at"],
  ];
  $("#tiles").innerHTML = items.map(([l, v, d]) => `<div class="card tile"><div class="label">${l}</div><div class="value">${v}</div><div class="delta">${d}</div></div>`).join("");
}

function trend(m) {
  const svg = $("#trend"); svg.innerHTML = "";
  const W = svg.clientWidth || 600, H = 230, L = 56, R = 8, T = 10, B = 28;
  const max = niceMax(Math.max(...DATA.months.map(x => Math.max(DATA.mis[x].revenue, DATA.mis[x].expenses))));
  const y = v => T + (H - T - B) * (1 - v / max);
  for (let k = 0; k <= 4; k++) { const v = max * k / 4; el("line", {x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: "var(--grid)"}, svg); el("text", {x: L - 8, y: y(v) + 4, "text-anchor": "end"}, svg).textContent = crore(v); }
  const band = (W - L - R) / DATA.months.length, bw = Math.min(34, band / 4);
  DATA.months.forEach((mm, i) => {
    const cx = L + band * i + band / 2, s = DATA.mis[mm], active = mm === m;
    [["revenue", "var(--series-1)", -bw - 1], ["expenses", "var(--series-2)", 1]].forEach(([k, c, dx]) => {
      el("path", {d: roundedTopBar(cx + dx, y(s[k]), bw, y(0) - y(s[k]), 4), fill: c, opacity: active ? 1 : .45}, svg);
    });
    const t = el("text", {x: cx, y: H - 8, "text-anchor": "middle"}, svg); t.textContent = mname(mm);
    if (active) t.setAttribute("style", "fill:var(--text-primary);font-weight:600");
    const hit = el("rect", {x: cx - band / 2, y: T, width: band, height: H - T - B, class: "hit"}, svg);
    hit.addEventListener("mousemove", e => showTip(e, `<b>${mname(mm)}</b><br>Revenue ${inr(s.revenue)}<br>Expenses ${inr(s.expenses)}<br>Net cash flow ${inr(s.net_cash_flow)}`));
    hit.addEventListener("mouseleave", hideTip);
    hit.addEventListener("click", () => { sel.value = mm; render(); });
  });
}

function balance(m) {
  const svg = $("#balance"); svg.innerHTML = "";
  const W = svg.clientWidth || 400, H = 252, L = 56, R = 40, T = 14, B = 28;
  const vals = DATA.months.map(x => DATA.mis[x].closing_bank_balance || 0);
  const max = niceMax(Math.max(...vals));
  const y = v => T + (H - T - B) * (1 - v / max);
  const x = i => DATA.months.length === 1 ? (L + W - R) / 2 : L + (W - L - R) * i / (DATA.months.length - 1);
  for (let k = 0; k <= 4; k++) { const v = max * k / 4; el("line", {x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: "var(--grid)"}, svg); el("text", {x: L - 8, y: y(v) + 4, "text-anchor": "end"}, svg).textContent = crore(v); }
  el("polyline", {points: vals.map((v, i) => `${x(i)},${y(v)}`).join(" "), fill: "none", stroke: "var(--series-1)", "stroke-width": 2, "stroke-linejoin": "round"}, svg);
  DATA.months.forEach((mm, i) => {
    el("circle", {cx: x(i), cy: y(vals[i]), r: mm === m ? 5 : 4, fill: "var(--series-1)", stroke: "var(--surface-1)", "stroke-width": 2}, svg);
    const t = el("text", {x: x(i), y: H - 8, "text-anchor": "middle"}, svg); t.textContent = mname(mm);
    if (mm === m) t.setAttribute("style", "fill:var(--text-primary);font-weight:600");
    const hit = el("rect", {x: x(i) - 30, y: T, width: 60, height: H - T - B, class: "hit"}, svg);
    hit.addEventListener("mousemove", e => showTip(e, `<b>${mname(mm)}</b><br>Closing balance ${inr(vals[i])}`));
    hit.addEventListener("mouseleave", hideTip);
  });
}

function vendors(m) {
  const svg = $("#vendors"); svg.innerHTML = "";
  const v = DATA.mis[m].top_5_vendors, W = svg.clientWidth || 400, rowH = 36, labelW = Math.min(230, W * .48);
  const max = Math.max(...v.map(d => d.net_amount));
  v.forEach((d, i) => {
    const yy = i * rowH + 6, w = Math.max(2, (W - labelW - 70) * d.net_amount / max);
    el("text", {x: 0, y: yy + 15, style: "fill:var(--text-primary);font-size:12.5px"}, svg).textContent = d.vendor;
    const p = el("path", {d: `M${labelW},${yy + 4}H${labelW + w - 4}Q${labelW + w},${yy + 4} ${labelW + w},${yy + 8}V${yy + 18}Q${labelW + w},${yy + 22} ${labelW + w - 4},${yy + 22}H${labelW}Z`, fill: "var(--series-2)"}, svg);
    el("text", {x: labelW + w + 6, y: yy + 17}, svg).textContent = lakh(d.net_amount);
    const hit = el("rect", {x: 0, y: yy, width: W, height: rowH - 4, class: "hit"}, svg);
    hit.addEventListener("mousemove", e => showTip(e, `<b>${d.vendor}</b><br>Net purchases ${inr(d.net_amount)}`));
    hit.addEventListener("mouseleave", hideTip);
  });
}

function exceptions(m) {
  const all = DATA.detail[m].exceptions;
  const types = ["all", ...new Set(all.map(e => e.exception_type))];
  if (!types.includes(excFilter)) excFilter = "all";
  $("#exc-filters").innerHTML = types.map(t => `<button data-t="${t}" class="${t === excFilter ? "on" : ""}">${t === "all" ? "All" : t.replace("_", " ")} (${t === "all" ? all.length : all.filter(e => e.exception_type === t).length})</button>`).join("");
  document.querySelectorAll("#exc-filters button").forEach(b => b.onclick = () => { excFilter = b.dataset.t; exceptions(m); });
  const rows = all.filter(e => excFilter === "all" || e.exception_type === excFilter);
  $("#exc-count").textContent = "· " + all.length;
  $("#exc").innerHTML = "<tr><th>Type</th><th>Source</th><th>Record</th><th>Note</th></tr>" +
    (rows.length ? rows.map(e => `<tr><td><span class="pill ${e.exception_type}">${e.exception_type.replace("_", " ")}</span></td><td>${e.source}</td><td><code>${e.record_id}</code></td><td>${e.note}</td></tr>`).join("")
      : `<tr><td colspan="4" class="sub">No exceptions this month.</td></tr>`);
}

function links(m) {
  const d = DATA.detail[m].links, keys = Object.keys(d).sort();
  $("#links").innerHTML = "<tr><th>Link</th><th>Type</th><th class='num'>Count</th></tr>" +
    keys.map(k => { const [pair, t] = k.split("|"); return `<tr><td>${pair.replace("-", " → ")}</td><td>${t}</td><td class="num">${d[k]}</td></tr>`; }).join("") +
    `<tr><td><b>Total</b></td><td></td><td class="num"><b>${DATA.detail[m].link_total}</b></td></tr>`;
}

function render() {
  const m = sel.value;
  $("#asof").textContent = "Showing " + mname(m);
  tiles(m); trend(m); balance(m); vendors(m); exceptions(m); links(m);
}
window.addEventListener("resize", render);
render();
</script>
</body>
</html>
"""
