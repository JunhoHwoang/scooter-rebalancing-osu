"""Poll Veo Columbus GBFS and append every vehicle to data/YYYY-MM-DD.csv.gz (UTC date).

cron: */2 * * * * cd ~/scooter-tracker && python3 collect.py >> collect.log 2>&1
"""
import csv
import gzip
import io
import json
import os
import re
import time
import urllib.request

BASE = "https://cluster-prod.veoride.com/api/shares/name/cbs/gbfs/"
COLS = ["bike_id", "lat", "lon", "vehicle_type_id", "current_range_meters", "is_reserved", "is_disabled",
        "pricing_plan_id"]
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def fetch(name):
    req = urllib.request.Request(BASE + name, headers={"User-Agent": "scooter-tracker"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def number(bike):
    # bike_id changes after every trip; the number in Veo's rental link does not, so it links trips.
    m = re.search(r"number=(\w+)", (bike.get("rental_uris") or {}).get("ios") or "")
    return m.group(1) if m else None


def rows(feed):
    # Unfiltered on purpose: campus and zone cuts happen in analysis, from the raw points.
    return [[feed["last_updated"]] + [b.get(c) for c in COLS] + [number(b)] for b in feed["data"]["bikes"]]


def main():
    os.makedirs(DATA, exist_ok=True)
    out = rows(fetch("free_bike_status"))
    path = os.path.join(DATA, time.strftime("%Y-%m-%d", time.gmtime()) + ".csv.gz")
    buf = io.StringIO()
    w = csv.writer(buf)
    if not os.path.exists(path):
        w.writerow(["last_updated"] + COLS + ["number"])
    w.writerows(out)
    # One gzip member per poll, in a single write, so a killed run can't leave half a member.
    with open(path, "ab") as f:
        f.write(gzip.compress(buf.getvalue().encode()))
    print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), len(out), "rows")

    for name in ("vehicle_types", "system_pricing_plans"):  # what the type and plan ids mean
        ref = os.path.join(DATA, name + ".json")
        if not os.path.exists(ref):
            with open(ref, "w") as f:
                json.dump(fetch(name), f)


if __name__ == "__main__":
    main()
