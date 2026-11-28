"""Post-optimality analysis: re-solve the proposal's model while one assumed parameter changes at a time.

    python analysis/sensitivity.py

Reports lost fares only. The model has no cost for moving or driving, so the optimal fare loss is unique but the
plan that achieves it is not.
"""
import csv
import os
import sys

from gurobipy import GRB

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "model_data")
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
from backtest_outliers import solve
from load_inputs import load

BASE = {"K": 2, "Q": 20, "L": 240}
SWEEPS = {"K": [1, 2, 3, 4], "Q": [10, 20, 30, 40], "L": [120, 180, 240, 480]}


def main():
    D = load()
    Z = D["zones"]
    game = load(day="2026-11-14", demand="actual")
    instances = {
        "class day": (D["s0"], D["d"]),
        "game day, Veo stock": (game["s0"], game["d"]),
        "game day, typical stock": (D["s0"], game["d"]),
    }

    def short_after(s0, d, **change):
        y, _, status = solve({**D, **change}, s0, d, time_limit=60)
        if y is None:
            return None, status
        return round(sum(max(0, d[i] - y[i]) for i in Z)), status

    out = []
    print(f"{'instance':26}{'parameter':>10}{'value':>7}{'short before':>14}{'short after':>13}{'lost fares':>12}")
    for name, (s0, d) in instances.items():
        before = round(sum(max(0, d[i] - s0[i]) for i in Z))
        for param, values in SWEEPS.items():
            for v in values:
                after, status = short_after(s0, d, **{param: v})
                note = "" if status == GRB.OPTIMAL else f"  (status {status})"
                shown = "infeasible" if after is None else after
                fares = "" if after is None else f"{D['f'] * after:.2f}"
                print(f"{name:26}{param:>10}{v:>7}{before:>14}{shown:>13}{fares:>12}{note}")
                out.append({"instance": name, "parameter": param, "value": v, "base": BASE[param], "short_before": before,
                            "short_after": after, "lost_fares": fares, "proven_optimal": status == GRB.OPTIMAL})

    print("\nDemand measure, typical class-day stock:")
    for key, label in (("day", "full day, worst class day (default)"), ("day_mean", "full day, class-day mean"), ("am", "morning 07:00-11:00")):
        d = load(demand=key)["d"]
        before = sum(max(0, d[i] - D["s0"][i]) for i in Z)
        after, status = short_after(D["s0"], d)
        print(f"  {label:38} total demand {sum(d.values()):6.1f}   short before {before:5.1f}   after {after}")
        out.append({"instance": "class day", "parameter": "demand", "value": key, "base": "day", "short_before": round(before, 1),
                    "short_after": after, "lost_fares": f"{D['f'] * after:.2f}", "proven_optimal": status == GRB.OPTIMAL})

    with open(os.path.join(ROOT, "..", "analysis", "sensitivity_results.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)


if __name__ == "__main__":
    main()
