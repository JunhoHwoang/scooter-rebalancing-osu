"""Daily check-in: is collect.py still collecting? Run on the VM: python3 check.py

Summarises the last 24 hours and exits 1 if anything looks wrong.
"""
import csv
import glob
import gzip
import os
import shutil
import statistics
import sys
import time
from collections import Counter

from collect import DATA

EVERY = 120  # seconds between polls, from the cron schedule
MAX_GAP = 300  # one missed poll is tolerated, two in a row is not
MIN_FREE_GB = 2
DAY = 86400


def utc(t):
    return time.strftime("%b %d %H:%M UTC", time.gmtime(t))


def read(path, polls, bad):
    """Add each poll's vehicle count to `polls`, and its rows missing an id, position or number to `bad`."""
    with gzip.open(path, "rt", newline="") as f:
        r = csv.reader(f)
        next(r, None)
        for row in r:
            t = int(row[0])
            polls[t] += 1
            bad[t] += not (row[1] and row[2] and row[3] and row[-1])


def first_poll(path):
    with gzip.open(path, "rt", newline="") as f:
        r = csv.reader(f)
        next(r)
        return int(next(r)[0])


def problems(polls, bad, start, now, free_gb):
    """`polls` is {poll time: vehicle count} since `start`, the beginning of the window being judged."""
    if not polls:
        return ["no polls in the last 24 hours"]
    ts = sorted(polls)
    out = []
    if now - ts[-1] > MAX_GAP:
        out.append(f"collection has stopped: the last poll was {(now - ts[-1]) // 60} minutes ago")
    gaps = [(b - a, a) for a, b in zip([start] + ts, ts) if b - a > MAX_GAP]
    if gaps:
        longest, at = max(gaps)
        out.append(f"{len(gaps)} gap(s) over {MAX_GAP // 60} minutes; the longest was {longest // 60} minutes from {utc(at)}")
    usual = statistics.median(polls.values())
    low = [t for t in ts if polls[t] < usual / 2]
    if low:
        out.append(f"{len(low)} poll(s) had under half the usual {usual:.0f} vehicles, first at {utc(low[0])}")
    if bad[ts[-1]]:
        out.append(f"{bad[ts[-1]]} rows in the latest poll are missing an id, position or number (has Veo changed the feed?)")
    if free_gb < MIN_FREE_GB:
        out.append(f"only {free_gb:.1f} GB of disk left")
    return out


def main(now=None):
    now = int(now or time.time())
    files = sorted(glob.glob(os.path.join(DATA, "*.csv.gz")))
    polls, bad, found, first = Counter(), Counter(), [], 0
    days = {time.strftime("%Y-%m-%d", time.gmtime(t)) for t in (now - DAY, now)}
    for path in files:
        try:
            if path == files[0]:
                first = first_poll(path)
            if os.path.basename(path)[:10] in days:
                read(path, polls, bad)
        except (OSError, EOFError, ValueError, IndexError, StopIteration) as e:
            found.append(f"cannot read {os.path.basename(path)}: {e!r}")
    # Judge from 24 hours ago, or from the first poll ever if collection started more recently.
    start = max(now - DAY, first)
    polls = {t: n for t, n in polls.items() if t >= start}
    free_gb = shutil.disk_usage(DATA if files else ".").free / 1e9
    found += problems(polls, bad, start, now, free_gb)

    if polls:
        counts = polls.values()
        print(f"Polls since {utc(start)}: {len(polls)} of about {(now - start) // EVERY + 1} expected")
        print(f"Latest poll: {utc(max(polls))}, {(now - max(polls)) // 60} minutes ago")
        print(f"Vehicles per poll: median {statistics.median(counts):.0f}, lowest {min(counts)}")
    size_gb = sum(os.path.getsize(p) for p in files) / 1e9
    print(f"Data: {size_gb:.2f} GB in {len(files)} day file(s); disk has {free_gb:.1f} GB free")
    print("\nHEALTHY" if not found else "\nPROBLEMS:\n" + "\n".join("  - " + p for p in found))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
