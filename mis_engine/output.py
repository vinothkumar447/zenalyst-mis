"""Write links, exceptions and MIS to the database and to the scored files."""
import csv
import json
import os

MATCH_COLS = ["match_id", "left_source", "left_id", "right_source", "right_id", "match_type", "confidence", "reason"]
EXC_COLS = ["source", "record_id", "exception_type", "note"]


def _match_ids(rec):
    """Give every group of links a stable id, in date order of its first voucher."""
    order = {}
    def group_key(link):
        vn = link["right_id"] if link["left_source"] == "sap" else link["left_id"]
        v = rec.vou[vn]
        return (v["date"], vn)
    for link in sorted(rec.links, key=group_key):
        order.setdefault(link["group"], f"M{len(order) + 1:05d}")
    return order


def save_to_db(rec, mis_by_month):
    con = rec.con
    ids = _match_ids(rec)
    con.execute("DELETE FROM links")
    con.execute("DELETE FROM exceptions")
    con.execute("DELETE FROM mis_monthly")
    con.executemany("INSERT OR REPLACE INTO links VALUES (?,?,?,?,?,?,?,?,?,?)", [
        (ids[l["group"]], l["left_source"], l["left_id"], l["right_source"], l["right_id"], l["match_type"],
         l["confidence"], l["reason"], l["rule"], l["allocated"]) for l in rec.links])
    con.executemany("INSERT INTO exceptions VALUES (?,?,?,?,?)", [
        (e["source"], e["record_id"], e["exception_type"], e["note"], e["record_date"])
        for e in rec.exceptions.values()])
    con.executemany("INSERT INTO mis_monthly VALUES (?,?)",
                    [(m, json.dumps(s)) for m, s in mis_by_month.items()])
    con.commit()
    return ids


def links_for_month(rec, month):
    out = []
    for l in rec.links:
        if l["left_source"] == "sap":
            in_month = rec.vou[l["right_id"]]["date"][:7] == month
        else:
            in_month = rec.vou[l["left_id"]]["date"][:7] == month or rec.bank[l["right_id"]]["date"][:7] == month
        if in_month:
            out.append(l)
    return out


def exceptions_for_month(rec, month):
    return [e for e in rec.exceptions.values() if e["record_date"][:7] == month]


def write_month(rec, ids, month, folder, mis_by_month):
    os.makedirs(folder, exist_ok=True)
    links = links_for_month(rec, month)
    links.sort(key=lambda l: (ids[l["group"]], l["left_source"] != "sap", l["left_id"], l["right_id"]))
    with open(os.path.join(folder, "matches.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(MATCH_COLS)
        for l in links:
            w.writerow([ids[l["group"]], l["left_source"], l["left_id"], l["right_source"], l["right_id"],
                        l["match_type"], l["confidence"], l["reason"]])
    excs = sorted(exceptions_for_month(rec, month), key=lambda e: (e["source"], e["record_id"]))
    with open(os.path.join(folder, "exceptions.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(EXC_COLS)
        for e in excs:
            w.writerow([e["source"], e["record_id"], e["exception_type"], e["note"]])
    with open(os.path.join(folder, "mis_summary.json"), "w") as fh:
        json.dump(mis_by_month, fh, indent=2)
