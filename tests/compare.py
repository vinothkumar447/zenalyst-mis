"""Score our output for a month against an answer key, the way Zenalyst does.

    python3 tests/compare.py <our month folder> <answer key folder>
"""
import csv, json, sys


def pairs(path):
    out = {}
    for r in csv.DictReader(open(path)):
        key = frozenset([(r["left_source"], r["left_id"]), (r["right_source"], r["right_id"])])
        out[key] = r
    return out


def f1(ours, theirs):
    tp = len(ours & theirs)
    p = tp / len(ours) if ours else 0
    r = tp / len(theirs) if theirs else 0
    return (2 * p * r / (p + r) if p + r else 0), p, r


def main(ours_dir, key_dir, verbose=True):
    ours = pairs(f"{ours_dir}/matches.csv")
    key = pairs(f"{key_dir}/matches.csv")
    scored = {k for k, r in ours.items() if r["match_type"] != "review"}
    review = {k for k, r in ours.items() if r["match_type"] == "review"}
    key_set = set(key) - review
    lf, lp, lr = f1(scored, key_set)
    print(f"LINKS      F1={lf:.4f} P={lp:.4f} R={lr:.4f}  ours={len(scored)} (+{len(review)} review) key={len(key)}")
    if verbose:
        for k in sorted(key_set - scored, key=lambda k: sorted(k))[:60]:
            print("  missing ", sorted(k), key[k]["reason"])
        for k in sorted(scored - key_set, key=lambda k: sorted(k))[:60]:
            print("  extra   ", sorted(k), ours[k]["reason"])
    oe = {(r["source"], r["record_id"], r["exception_type"]) for r in csv.DictReader(open(f"{ours_dir}/exceptions.csv"))}
    ke = {(r["source"], r["record_id"], r["exception_type"]) for r in csv.DictReader(open(f"{key_dir}/exceptions.csv"))}
    ef, ep, er = f1(oe, ke)
    print(f"EXCEPTIONS F1={ef:.4f} P={ep:.4f} R={er:.4f}")
    if verbose:
        for e in sorted(ke - oe): print("  missing ", e)
        for e in sorted(oe - ke): print("  extra   ", e)
    om = json.load(open(f"{ours_dir}/mis_summary.json"))
    km = json.load(open(f"{key_dir}/mis_summary.json"))
    good = total = 0
    for month, figs in km.items():
        for k, v in figs.items():
            total += 1
            o = om.get(month, {}).get(k)
            if k == "top_5_vendors":
                ok = o is not None and [x["vendor"] for x in o] == [x["vendor"] for x in v] and \
                    all(abs(a["net_amount"] - b["net_amount"]) <= 1 for a, b in zip(o, v))
            else:
                ok = o is not None and abs(o - v) <= 1
            good += ok
            if not ok or verbose:
                print(f"  {'OK ' if ok else 'BAD'} {k}: ours={o} key={v}")
    print(f"MIS        {good}/{total}")
    score = 40 * lf + 20 * ef + 30 * good / total
    print(f"SCORE (excl. runs-first-time 10) = {score:.1f} / 90")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], verbose="-q" not in sys.argv)
