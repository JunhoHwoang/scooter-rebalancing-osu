"""Experiment: the current model against a second objective that also penalises surplus.

Reads model_data/ and changes nothing in it. Results print to the terminal and are saved next to this file.

    python experiments/surplus_objective/run.py

Current model   min f*short + gamma_cap*over_capacity          vans return empty, campus stock is fixed
Second model    the same, plus gamma*surplus above d(i)         vans may carry vehicles back to the depot

Part 1 runs both for one night in different settings: every class day, the home game, a weekend day, a break day.
Part 2 asks the long-run question the second objective raises: how small could the campus fleet be?
"""
import csv
import os
import sys

import gurobipy as gp
from gurobipy import GRB

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..", "model_data")
sys.path.insert(0, ROOT)
from load_inputs import load

MOVE_COST = 0.01
GAMMAS = [0.1, 1.0, 3.44, 10.0]  # dollars per surplus vehicle; 3.44 is one lost fare


def solve(D, s0, d, gamma=None, time_limit=30):
    """gamma=None is the current model. A number switches on the surplus penalty and depot returns."""
    Z, N, K = D["zones"], D["nodes"], range(D["K"])
    A = [(i, j) for i in N for j in N if i != j]
    m = gp.Model()
    m.Params.OutputFlag = 0
    m.Params.TimeLimit = time_limit
    x = m.addVars(A, K, vtype=GRB.BINARY)
    p = m.addVars(Z, K, vtype=GRB.INTEGER)
    q = m.addVars(Z, K, vtype=GRB.INTEGER)
    l = m.addVars(A, K)
    y, u, o, e = m.addVars(Z), m.addVars(Z), m.addVars(Z), m.addVars(Z)
    w = m.addVars(Z, K, lb=1, ub=len(Z))
    obj = D["f"] * u.sum() + D["gamma"] * o.sum() + MOVE_COST * (p.sum() + q.sum())
    if gamma is not None:
        obj += gamma * e.sum()
    m.setObjective(obj, GRB.MINIMIZE)
    for i in Z:
        m.addConstr(y[i] == s0[i] - p.sum(i, "*") + q.sum(i, "*"))
        m.addConstr(u[i] >= d[i] - y[i])
        m.addConstr(o[i] >= y[i] - D["cap"][i])
        m.addConstr(e[i] >= y[i] - d[i])
        m.addConstr(y[i] >= min(D["m"][i], s0[i]))
    for k in K:
        m.addConstr(x.sum(0, "*", k) <= 1)
        m.addConstr(l.sum(0, "*", k) == 0)          # vans leave the depot empty
        if gamma is None:
            m.addConstr(l.sum("*", 0, k) == 0)      # and, in the current model, come back empty
        for i in N:
            m.addConstr(x.sum(i, "*", k) == x.sum("*", i, k))
        for i in Z:
            m.addConstr(x.sum(i, "*", k) <= 1)
            m.addConstr(p[i, k] + q[i, k] <= D["Q"] * x.sum(i, "*", k))
            m.addConstr(l.sum(i, "*", k) - l.sum("*", i, k) == p[i, k] - q[i, k])
            for j in Z:
                if i != j:
                    m.addConstr(w[i, k] - w[j, k] + len(Z) * x[i, j, k] <= len(Z) - 1)
        m.addConstrs(l[i, j, k] <= D["Q"] * x[i, j, k] for i, j in A)
        m.addConstr(gp.quicksum(D["t"][i, j] * x[i, j, k] for i, j in A)
                    + D["h"] * (p.sum("*", k) + q.sum("*", k)) <= D["L"])
    m.optimize()
    yv = {i: round(y[i].X) for i in Z}
    picked = round(sum(v.X for v in p.values()))
    dropped = round(sum(v.X for v in q.values()))
    return {"y": yv, "handled": picked, "removed": picked - dropped, "optimal": m.Status == GRB.OPTIMAL}


def allocate(fleet, train, Z, req):
    """Place `fleet` vehicles to leave the fewest short over the training days (greedy is exact here)."""
    y = dict.fromkeys(Z, 0)
    mean = {i: sum(req[t, i] for t in train) / len(train) for i in Z}
    for _ in range(fleet):
        gain = {i: sum(req[t, i] > y[i] for t in train) for i in Z}
        best = max(Z, key=lambda i: (gain[i], mean[i] - y[i]))
        y[best] += 1
    return y


def main():
    D = load()
    Z, f = D["zones"], D["f"]
    rows = list(csv.DictReader(open(os.path.join(ROOT, "scenarios.csv"))))
    kind = {r["day"]: r["day_type"] for r in rows}
    req = {(r["day"], int(r["zone"])): int(r["day_required_stock"]) for r in rows}
    inv = {(r["day"], int(r["zone"])): int(r["s0"]) for r in rows}
    class_days = sorted(d for d in kind if kind[d] == "class")

    def need(day):
        return {i: req[day, i] for i in Z}

    def stock(day):
        return {i: inv[day, i] for i in Z}

    def short(y, d):
        return sum(max(0, d[i] - y[i]) for i in Z)

    def surplus(y, d):
        return sum(max(0, y[i] - d[i]) for i in Z)

    # Part 1: one night, different settings
    # (name, starting stock, demand the planner uses, what the day really needed)
    settings = []
    for t in class_days:  # the planner sees only the other class days
        plan = {i: max(req[x, i] for x in class_days if x != t) for i in Z}
        settings.append((f"class {t[5:]}", "class", stock(t), plan, need(t)))
    game = "2026-11-14"
    settings += [
        ("game day, Veo's stock", "game", stock(game), need(game), need(game)),
        ("game day, typical stock", "game-typical", D["s0"], need(game), need(game)),
        ("weekend 11-21", "weekend", stock("2026-11-21"), need("2026-11-21"), need("2026-11-21")),
        ("break 11-26", "break", stock("2026-11-26"), need("2026-11-26"), need("2026-11-26")),
    ]
    variants = [("current", None)] + [(f"surplus {g:g}", g) for g in GAMMAS]
    out, not_optimal = [], 0
    for name, group, s0, plan, actual in settings:
        base = {"setting": name, "group": group, "model": "no rebalancing", "short": short(s0, actual),
                "surplus": surplus(s0, actual), "handled": 0, "removed": 0, "stock": sum(s0.values())}
        out.append(base)
        for label, g in variants:
            r = solve(D, s0, plan, g)
            not_optimal += not r["optimal"]
            out.append({"setting": name, "group": group, "model": label, "short": short(r["y"], actual),
                        "surplus": surplus(r["y"], actual), "handled": r["handled"], "removed": r["removed"],
                        "stock": sum(r["y"].values())})
    with open(os.path.join(HERE, "one_night.csv"), "w", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=list(out[0]))
        wr.writeheader()
        wr.writerows(out)

    print("PART 1: one night. short and surplus are measured against what the day really needed.\n")
    models = ["no rebalancing"] + [v[0] for v in variants]
    print(f"{'8 class days, totals':26}{'short':>7}{'surplus':>9}{'handled':>9}{'removed':>9}")
    for mdl in models:
        g = [r for r in out if r["group"] == "class" and r["model"] == mdl]
        print(f"  {mdl:24}{sum(r['short'] for r in g):7}{sum(r['surplus'] for r in g):9}"
              f"{sum(r['handled'] for r in g):9}{sum(r['removed'] for r in g):9}")
    for name in [s[0] for s in settings if s[1] != "class"]:
        print(f"\n{name:26}{'short':>7}{'surplus':>9}{'handled':>9}{'removed':>9}")
        for mdl in models:
            r = next(r for r in out if r["setting"] == name and r["model"] == mdl)
            print(f"  {mdl:24}{r['short']:7}{r['surplus']:9}{r['handled']:9}{r['removed']:9}")
    print(f"\nsolves that hit the time limit before proving optimality: {not_optimal} of {len(settings) * len(variants)}")

    # Part 2: how small could the campus fleet be?
    now = sum(D["s0"].values())
    grid = [100, 150, 200, 250, 300, 350, 400, 500, now]
    curve = []
    for fleet in grid:
        per_day = [short(allocate(fleet, [x for x in class_days if x != t], Z, req), need(t)) for t in class_days]
        y_all = allocate(fleet, class_days, Z, req)
        curve.append({"fleet": fleet, "short_per_class_day": sum(per_day) / len(per_day), "worst_class_day": max(per_day),
                      "game_day_short": short(y_all, need(game))})
    veo = [short(stock(t), need(t)) for t in class_days]
    with open(os.path.join(HERE, "fleet_size.csv"), "w", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=list(curve[0]))
        wr.writeheader()
        wr.writerows(curve)

    print("\nPART 2: campus fleet size, with vehicles placed to suit class days (each day tested on a layout built from the other seven).\n")
    print(f"{'fleet':>6}{'short/class day':>17}{'worst day':>11}{'lost fares/day':>16}{'game-day short':>16}{'break-even $/veh/day':>22}")
    full = curve[-1]["short_per_class_day"]
    for c in curve:
        even = f * (c["short_per_class_day"] - full) / (now - c["fleet"]) if c["fleet"] < now else float("nan")
        print(f"{c['fleet']:6}{c['short_per_class_day']:17.1f}{c['worst_class_day']:11}{f * c['short_per_class_day']:16.2f}"
              f"{c['game_day_short']:16}{even:22.3f}")
    print(f"\nVeo's actual layout: about {now} vehicles, {sum(veo) / len(veo):.1f} short per class day (worst {max(veo)}).")
    print(f"Game day needed {sum(need(game).values())} vehicles; Veo's stock that morning left {short(stock(game), need(game))} short.")


if __name__ == "__main__":
    main()
