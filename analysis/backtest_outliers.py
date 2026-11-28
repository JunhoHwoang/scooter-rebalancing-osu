"""Should the home game and Thanksgiving break days feed the class-day demand estimate?

For each class day in turn: estimate d(i) from the other days, solve the proposal's MILP from that day's real
04:00 inventory, then count the vehicles short against what that day actually needed.

solve() is the model as proposed, with nothing added. Its objective has no cost for moving or driving, so among
plans with the same lost fares the solver's choice is arbitrary, and the "moved" counts below reflect that.

    python analysis/backtest_outliers.py
"""
import csv
import os
import statistics
import sys

import gurobipy as gp
from gurobipy import GRB

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "model_data")
sys.path.insert(0, ROOT)
from load_inputs import load

def solve(D, s0, d, time_limit=30):
    """The MILP exactly as the proposal states it. Returns (y by zone, vehicles moved, solver status).

    The proposal leaves two details open, filled here in the standard way: vans leave and return to the depot
    empty, and subtours are eliminated with visit-order (Miller-Tucker-Zemlin) constraints.
    """
    Z, N, K = D["zones"], D["nodes"], range(D["K"])
    A = [(i, j) for i in N for j in N if i != j]
    m = gp.Model()
    m.Params.OutputFlag = 0
    m.Params.TimeLimit = time_limit
    x = m.addVars(A, K, vtype=GRB.BINARY)      # x(i,j,k): van k drives from i to j
    p = m.addVars(Z, K, vtype=GRB.INTEGER)     # p(i,k): vehicles van k picks up at zone i
    q = m.addVars(Z, K, vtype=GRB.INTEGER)     # q(i,k): vehicles van k drops off at zone i
    l = m.addVars(A, K)                        # l(i,j,k): load carried on arc (i, j)
    y, u, o = m.addVars(Z), m.addVars(Z), m.addVars(Z)   # stock after rebalancing, unmet demand, over capacity
    w = m.addVars(Z, K, lb=1, ub=len(Z))       # visit order, used only to eliminate subtours

    m.setObjective(D["f"] * u.sum() + D["gamma"] * o.sum(), GRB.MINIMIZE)

    for i in Z:
        m.addConstr(y[i] == s0[i] - p.sum(i, "*") + q.sum(i, "*"))   # 1. inventory balance
        m.addConstr(u[i] >= d[i] - y[i])                             # 2. unmet demand
        m.addConstr(o[i] >= y[i] - D["cap"][i])                      # 2. overflow
    for i in D["residence"]:
        m.addConstr(y[i] >= D["m"][i])                               # 5. service level
    for k in K:
        m.addConstr(x.sum(0, "*", k) <= 1)                           # each van leaves the depot at most once
        for i in N:
            m.addConstr(x.sum(i, "*", k) == x.sum("*", i, k))        # flow conservation at every node
        for i in Z:
            m.addConstr(x.sum(i, "*", k) <= 1)                       # a van visits a zone at most once
            for j in Z:
                if i != j:
                    m.addConstr(w[i, k] - w[j, k] + len(Z) * x[i, j, k] <= len(Z) - 1)  # no subtours
        m.addConstr(l.sum(0, "*", k) == 0)                           # leaves the depot empty
        m.addConstr(l.sum("*", 0, k) == 0)                           # returns to it empty
        for i in Z:
            m.addConstr(p[i, k] + q[i, k] <= D["Q"] * x.sum(i, "*", k))            # p, q zero unless visited
            m.addConstr(l.sum(i, "*", k) - l.sum("*", i, k) == p[i, k] - q[i, k])  # load changes by p - q
        m.addConstrs(l[i, j, k] <= D["Q"] * x[i, j, k] for i, j in A)              # van capacity
        m.addConstr(gp.quicksum(D["t"][i, j] * x[i, j, k] for i, j in A)
                    + D["h"] * (p.sum("*", k) + q.sum("*", k)) <= D["L"])          # shift length
    m.optimize()
    if m.SolCount == 0:
        return None, 0, m.Status
    return {i: y[i].X for i in Z}, round(sum(v.X for v in p.values())), m.Status


def main():
    D = load()
    Z = D["zones"]
    rows = list(csv.DictReader(open(os.path.join(ROOT, "scenarios.csv"))))
    kind = {r["day"]: r["day_type"] for r in rows}
    req = {(r["day"], int(r["zone"])): int(r["day_required_stock"]) for r in rows}
    s0 = {(r["day"], int(r["zone"])): int(r["s0"]) for r in rows}
    class_days = sorted(d for d in kind if kind[d] == "class")
    game = [d for d in kind if kind[d] == "gameday"]
    brk = [d for d in kind if kind[d] == "break"]

    def short(day, y):
        return sum(max(0, req[day, i] - y[i]) for i in Z)

    variants = {
        "class days, mean": (lambda t: [d for d in class_days if d != t], statistics.mean),
        "class days, max": (lambda t: [d for d in class_days if d != t], max),
        "+ game day, mean": (lambda t: [d for d in class_days if d != t] + game, statistics.mean),
        "+ game day, max": (lambda t: [d for d in class_days if d != t] + game, max),
        "+ break, mean": (lambda t: [d for d in class_days if d != t] + brk, statistics.mean),
        "+ break, max": (lambda t: [d for d in class_days if d != t] + brk, max),
        "+ both, mean": (lambda t: [d for d in class_days if d != t] + game + brk, statistics.mean),
        "+ both, max": (lambda t: [d for d in class_days if d != t] + game + brk, max),
        "perfect foresight": (lambda t: [t], max),
    }
    print(f"{'demand estimate':22}{'short':>7}{'moved':>7}{'worst day':>11}   (totals over {len(class_days)} class days)")
    base = [short(t, {i: s0[t, i] for i in Z}) for t in class_days]
    print(f"{'no rebalancing':22}{sum(base):7}{0:7}{max(base):11}")
    for name, (train, stat) in variants.items():
        shorts, moved, flags = [], 0, set()
        for t in class_days:
            d = {i: stat([req[x, i] for x in train(t)]) for i in Z}
            start = {i: s0[t, i] for i in Z}
            y, n, status = solve(D, start, d)
            shorts.append(short(t, y if y is not None else start))  # no feasible plan: nothing is moved
            moved += n
            flags.add(status)
        note = "" if flags == {GRB.OPTIMAL} else f"   solver statuses {sorted(flags)}"
        print(f"{name:22}{sum(shorts):7.0f}{moved:7}{max(shorts):11.0f}{note}")

    g = game[0]
    typical = D["s0"]
    class_max = {i: max(req[x, i] for x in class_days) for i in Z}
    actual = {i: req[g, i] for i in Z}
    print(f"\ngame day {g}: needs {sum(actual.values())} vehicles in total; the stadium-side zone alone needs {max(actual.values())}")
    for label, start in (("Veo's real 04:00 inventory", {i: s0[g, i] for i in Z}), ("a typical class-day inventory", typical)):
        print(f"  starting from {label}:")
        print(f"    no rebalancing            short {short(g, start):4.0f}")
        for name, d in (("class-day max as demand", class_max), ("game-day demand known", actual)):
            y, n, status = solve(D, start, d, time_limit=60)
            flag = "" if status == GRB.OPTIMAL else f" (status {status})"
            print(f"    {name:25} short {short(g, y if y is not None else start):4.0f}   moved {n}{flag}")


if __name__ == "__main__":
    main()
