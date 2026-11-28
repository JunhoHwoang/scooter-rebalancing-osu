"""Load the files in this folder into plain dicts, keyed the way gurobipy's addVars and quicksum expect.

    from load_inputs import load
    data = load()                                  # typical class day, full-day demand
    data = load(day="2026-11-19")                  # that day's starting inventory
    data = load(day="2026-11-14", demand="actual") # the home game: its inventory and what it really needed

Standard library only. Node 0 is the depot; zones are numbered from 1.
"""
import csv
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
DEMAND_COLUMN = {
    "day": "d",            # most stock the zone needed over a service day (04:00 to 04:00), across class days
    "day_mean": "d_mean",  # the class-day mean of the same measure
    "am": "d_am",          # mean pickups 07:00-11:00 on class days (the proposal's original d)
}                          # "actual" uses what the chosen day really needed, so it needs day=


def _rows(folder, name):
    with open(os.path.join(folder, name), newline="") as f:
        return list(csv.DictReader(f))


def load(day=None, demand="day", folder=HERE):
    zones = _rows(folder, "zones.csv")
    params = json.load(open(os.path.join(folder, "params.json")))
    Z = [int(r["zone"]) for r in zones]
    s0 = {int(r["zone"]): int(r["s0"]) for r in zones}
    scen = [r for r in _rows(folder, "scenarios.csv") if r["day"] == day] if day is not None else []
    if day is not None:
        if not scen:
            raise ValueError(f"no scenario for {day}")
        s0 = {int(r["zone"]): int(r["s0"]) for r in scen}
    if demand == "actual":
        if not scen:
            raise ValueError('demand="actual" needs day=')
        d = {int(r["zone"]): float(r["day_required_stock"]) for r in scen}
    else:
        d = {int(r["zone"]): float(r[DEMAND_COLUMN[demand]]) for r in zones}
    arcs = _rows(folder, "travel_time.csv")
    a = params["assumed"]
    return {
        "zones": Z,
        "nodes": [0] + Z,
        "depot": 0,
        "s0": s0,
        "d": d,
        "cap": {int(r["zone"]): int(r["cap"]) for r in zones},
        "m": {int(r["zone"]): int(r["m"]) for r in zones},
        "residence": [int(r["zone"]) for r in zones if r["is_residence"] == "1"],
        "coords": {0: (params["depot"]["lat"], params["depot"]["lon"]),
                   **{int(r["zone"]): (float(r["lat"]), float(r["lon"])) for r in zones}},
        "t": {(int(r["i"]), int(r["j"])): float(r["time_min"]) for r in arcs},
        "dist": {(int(r["i"]), int(r["j"])): float(r["dist_km"]) for r in arcs},
        "f": params["f_fare_per_trip_usd"],
        "gamma": a["gamma_overflow_penalty"],
        "K": a["K_vans"],
        "Q": a["Q_van_capacity"],
        "L": a["L_shift_min"],
        "h": a["handling_min_per_vehicle"],
    }


if __name__ == "__main__":
    data = load()
    print(len(data["zones"]), "zones;", sum(data["s0"].values()), "vehicles;",
          round(sum(data["d"].values()), 1), "vehicles of full-day demand; fare", data["f"])
