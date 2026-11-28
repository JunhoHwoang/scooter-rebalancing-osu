"""Turn the raw polls in data/derived/scooter.duckdb into MILP inputs under model_data/.

Run analysis/load.py first. Usage: python analysis/build_model_data.py [--zones 40] [--rebuild]
"""
import argparse
import csv
import json
import math
import os

import duckdb
import numpy as np

TZ = "America/New_York"
CAMPUS = {"lat_min": 39.990, "lat_max": 40.010, "lon_min": -83.035, "lon_max": -83.000}
READ_TIME = "04:00"            # starting inventory s0 is read at the quietest hour
READ_HOUR = 4                  # a service day runs from this hour to the same hour next day
AM_WINDOW = (7, 11)            # morning window for d_am and the residence floor m, local hours [start, end)
MAX_TRIP_MIN = 120             # longer reservations are stuck, not rides
DEPOT = (39.95594, -82.94533)  # cluster of ~44 zero-range vehicles present around the clock
CIRCUITY = 1.4                 # road distance / straight-line distance (assumed)
VAN_SPEED_KMH = 25.0           # assumed
DAY_TYPE = {
    **{d: "class" for d in ("2026-11-13", "2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20",
                            "2026-11-23", "2026-11-24")},
    "2026-11-14": "gameday",
    **{d: "weekend" for d in ("2026-11-15", "2026-11-21", "2026-11-22")},
    **{d: "break" for d in ("2026-11-25", "2026-11-26", "2026-11-27")},
}
ASSUMED = {  # not in the data; change freely and test in sensitivity analysis
    "K_vans": 2, "Q_van_capacity": 20, "L_shift_min": 240, "handling_min_per_vehicle": 1.5,
    "gamma_overflow_penalty": 1.0, "service_level_fraction": 1.0,
}
COSLAT = math.cos(math.radians(40.0))
BOX = "({lat} BETWEEN %(lat_min)s AND %(lat_max)s AND {lon} BETWEEN %(lon_min)s AND %(lon_max)s)" % CAMPUS


def box(lat, lon):
    return BOX.format(lat=lat, lon=lon)


def haversine_km(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def derive_trips(con, rebuild):
    """Per-vehicle sequences -> reserved runs -> trips. A trip is a reserved run that ends in a new bike_id."""
    con.execute("""CREATE OR REPLACE MACRO hav(lat1, lon1, lat2, lon2) AS 2*6371000*asin(sqrt(
        pow(sin(radians(lat2-lat1)/2),2)+cos(radians(lat1))*cos(radians(lat2))*pow(sin(radians(lon2-lon1)/2),2)))""")
    con.execute(f"CREATE OR REPLACE MACRO loc(t) AS to_timestamp(t) AT TIME ZONE '{TZ}'")
    have = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
    if rebuild or "seq" not in have:
        con.execute("""
        CREATE OR REPLACE TABLE seq AS
        WITH polls AS (SELECT ts, row_number() OVER (ORDER BY ts) AS pi FROM (SELECT DISTINCT ts FROM obs))
        SELECT o.number, o.ts, p.pi, o.bike_id, o.lat, o.lon, o.vtype, o.range_m, o.reserved, o.disabled,
          lag(p.pi) OVER w AS ppi, lag(o.ts) OVER w AS pts, lag(o.bike_id) OVER w AS pbike,
          lag(o.lat) OVER w AS plat, lag(o.lon) OVER w AS plon, lag(o.reserved) OVER w AS pres,
          lag(o.range_m) OVER w AS prange
        FROM obs o JOIN polls p USING (ts) WINDOW w AS (PARTITION BY o.number ORDER BY o.ts)""")
    if rebuild or "runs" not in have:
        # A run is a stretch of polls with the same bike_id and the same reserved flag.
        con.execute("""
        CREATE OR REPLACE TABLE runs AS
        WITH s AS (
          SELECT *, lead(ts) OVER w nts, lead(bike_id) OVER w nbike, lead(lat) OVER w nlat, lead(lon) OVER w nlon,
            sum(CASE WHEN pts IS NULL OR reserved<>pres OR bike_id<>pbike THEN 1 ELSE 0 END)
              OVER (PARTITION BY number ORDER BY ts) AS rid
          FROM seq WINDOW w AS (PARTITION BY number ORDER BY ts))
        SELECT number, rid, any_value(vtype) vtype, bool_and(reserved) reserved, any_value(bike_id) bike_id,
          count(*) n_obs, min(ts) t0, max(ts) t1,
          arg_min(pts, ts) prev_ts, arg_min(pbike, ts) prev_bike, arg_min(plat, ts) prev_lat, arg_min(plon, ts) prev_lon,
          arg_min(lat, ts) first_lat, arg_min(lon, ts) first_lon, arg_min(prange, ts) range_before,
          arg_max(nts, ts) next_ts, arg_max(nbike, ts) next_bike, arg_max(nlat, ts) next_lat, arg_max(nlon, ts) next_lon
        FROM s GROUP BY number, rid""")
    con.execute(f"""
    CREATE OR REPLACE TABLE trips AS
    WITH t AS (
      SELECT number, vtype, t0 AS pick_ts, next_ts AS drop_ts, (next_ts - t0)/60.0 AS dur_min,
        CASE WHEN prev_bike = bike_id THEN prev_lat ELSE first_lat END AS o_lat,
        CASE WHEN prev_bike = bike_id THEN prev_lon ELSE first_lon END AS o_lon,
        next_lat AS d_lat, next_lon AS d_lon
      FROM runs WHERE reserved AND prev_ts IS NOT NULL AND next_ts IS NOT NULL AND next_bike <> bike_id)
    SELECT *, hav(o_lat, o_lon, d_lat, d_lon) AS disp_m,
      strftime(loc(pick_ts), '%Y-%m-%d') AS pick_day, hour(loc(pick_ts)) AS pick_hour,
      strftime(loc(drop_ts), '%Y-%m-%d') AS drop_day, hour(loc(drop_ts)) AS drop_hour
    FROM t
    WHERE dur_min <= {MAX_TRIP_MIN}
      AND NOT (dur_min <= 2 AND hav(o_lat, o_lon, d_lat, d_lon) < 30)   -- unlocked and relocked on the spot
      AND o_lat BETWEEN 39.8 AND 40.2 AND o_lon BETWEEN -83.25 AND -82.75   -- GPS glitches
      AND d_lat BETWEEN 39.8 AND 40.2 AND d_lon BETWEEN -83.25 AND -82.75""")


def kmeans(points, k, seed=0, restarts=8, iters=200):
    """Plain Lloyd's algorithm with k-means++ starts. points: (n, 2) array in metres."""
    rng = np.random.default_rng(seed)
    best = None
    for _ in range(restarts):
        centers = [points[rng.integers(len(points))]]
        for _ in range(k - 1):
            d2 = np.min(((points[:, None, :] - np.array(centers)[None, :, :]) ** 2).sum(-1), axis=1)
            centers.append(points[rng.choice(len(points), p=d2 / d2.sum())])
        centers = np.array(centers)
        for _ in range(iters):
            label = ((points[:, None, :] - centers[None, :, :]) ** 2).sum(-1).argmin(1)
            new = np.array([points[label == j].mean(0) if (label == j).any() else centers[j] for j in range(k)])
            if np.allclose(new, centers, atol=0.01):
                break
            centers = new
        inertia = ((points - centers[label]) ** 2).sum()
        if best is None or inertia < best[0]:
            best = (inertia, centers)
    return best[1]


def build_zones(con, k):
    """Zones are the k-means clusters of campus trip endpoints; any campus point belongs to its nearest centre."""
    # Sorted, so the seeded k-means sees the same input whatever order the table was built in.
    pts = con.execute(f"""SELECT * FROM (SELECT o_lat, o_lon FROM trips WHERE {box('o_lat', 'o_lon')}
                          UNION ALL SELECT d_lat, d_lon FROM trips WHERE {box('d_lat', 'd_lon')})
                          ORDER BY 1, 2""").fetchnumpy()
    lat, lon = pts["o_lat"], pts["o_lon"]
    xy = np.column_stack([(lon - CAMPUS["lon_min"]) * COSLAT * 111320.0, (lat - CAMPUS["lat_min"]) * 110574.0])
    c = kmeans(xy, k)
    c = c[np.lexsort((c[:, 0], -c[:, 1]))]  # number zones north to south
    zlat = CAMPUS["lat_min"] + c[:, 1] / 110574.0
    zlon = CAMPUS["lon_min"] + c[:, 0] / (COSLAT * 111320.0)
    con.execute("CREATE OR REPLACE TABLE zones (zone INTEGER, lat DOUBLE, lon DOUBLE)")
    con.executemany("INSERT INTO zones VALUES (?, ?, ?)", [(i + 1, float(a), float(b)) for i, (a, b) in enumerate(zip(zlat, zlon))])
    con.execute(f"""CREATE OR REPLACE MACRO zone_of(la, lo) AS
        (SELECT arg_min(zone, pow(la - lat, 2) + pow((lo - lon) * {COSLAT}, 2)) FROM zones)""")
    con.execute(f"""CREATE OR REPLACE TABLE pos_zone AS
        SELECT p.lat, p.lon, arg_min(z.zone, pow(p.lat - z.lat, 2) + pow((p.lon - z.lon) * {COSLAT}, 2)) AS zone
        FROM (SELECT DISTINCT lat, lon FROM obs WHERE {box('lat', 'lon')}) p, zones z GROUP BY p.lat, p.lon""")
    con.execute(f"""CREATE OR REPLACE TABLE campus_obs AS
        SELECT o.ts, o.number, o.vtype, z.zone, strftime(loc(o.ts), '%Y-%m-%d') AS day, hour(loc(o.ts)) AS hr,
               (NOT o.reserved AND NOT o.disabled AND o.range_m > 0) AS avail, (NOT o.reserved) AS parked
        FROM obs o JOIN pos_zone z ON o.lat = z.lat AND o.lon = z.lon WHERE {box('o.lat', 'o.lon')}""")
    con.execute("""CREATE OR REPLACE TABLE trip_zone AS
        SELECT t.*, zo.zone AS o_zone, zd.zone AS d_zone FROM trips t
        LEFT JOIN pos_zone zo ON t.o_lat = zo.lat AND t.o_lon = zo.lon
        LEFT JOIN pos_zone zd ON t.d_lat = zd.lat AND t.d_lon = zd.lon""")


def osm_tags(zones):
    """Residence halls and a nearby building name per zone, from the cached OpenStreetMap extract (optional)."""
    path = "data/derived/osm/campus_buildings.json"
    halls = {z: [] for z, _, _ in zones}
    label = {z: "" for z, _, _ in zones}
    if not os.path.exists(path):
        return halls, label
    named = []
    for e in json.load(open(path))["elements"]:
        tags, c = e.get("tags", {}), e.get("center") or e
        if "name" not in tags or "lat" not in c:
            continue
        named.append((tags["name"], c["lat"], c["lon"]))
        dorm = tags.get("building") == "dormitory" and "Sorority" not in tags["name"] and "Fraternity" not in tags["name"]
        if dorm and CAMPUS["lat_min"] <= c["lat"] <= CAMPUS["lat_max"] and CAMPUS["lon_min"] <= c["lon"] <= CAMPUS["lon_max"]:
            nearest = min(zones, key=lambda z: haversine_km((z[1], z[2]), (c["lat"], c["lon"])))
            halls[nearest[0]].append(tags["name"])
    for z, la, lo in zones:
        name, d = min(((n, haversine_km((la, lo), (a, b))) for n, a, b in named), key=lambda x: x[1])
        label[z] = name if d <= 0.25 else ""
    return halls, label


def write_csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zones", type=int, default=40)
    ap.add_argument("--out", default="model_data")
    ap.add_argument("--rebuild", action="store_true", help="recompute the per-vehicle tables from obs")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    con = duckdb.connect("data/derived/scooter.duckdb")
    derive_trips(con, a.rebuild)
    build_zones(con, a.zones)
    lo, hi = AM_WINDOW
    days = sorted(DAY_TYPE)
    class_days = [d for d in days if DAY_TYPE[d] == "class"]
    day_list = ",".join(f"'{d}'" for d in days)
    class_list = ",".join(f"'{d}'" for d in class_days)
    zones = con.execute("SELECT zone, lat, lon FROM zones ORDER BY zone").fetchall()
    zone_ids = [z for z, _, _ in zones]

    # Per day and zone: starting inventory, morning flows, stock-out share
    con.execute(f"""CREATE OR REPLACE TABLE read_poll AS
        SELECT strftime(loc(ts), '%Y-%m-%d') AS day, min(ts) AS ts FROM (SELECT DISTINCT ts FROM obs)
        WHERE strftime(loc(ts), '%H:%M') >= '{READ_TIME}' AND strftime(loc(ts), '%H:%M') < '04:10' GROUP BY 1""")
    con.execute(f"""CREATE OR REPLACE TABLE scen AS
    WITH grid AS (SELECT d.day, z.zone FROM (SELECT unnest([{day_list}]) AS day) d, zones z),
    inv AS (SELECT c.day, zone, sum(avail::INT) s0, sum((avail AND vtype='3')::INT) s0_ebike,
                   sum((parked AND NOT avail)::INT) unrentable
            FROM campus_obs c JOIN read_poll r ON c.ts = r.ts GROUP BY 1, 2),
    pk AS (SELECT pick_day AS day, o_zone AS zone, count(*) pickups FROM trip_zone
           WHERE o_zone IS NOT NULL AND pick_hour >= {lo} AND pick_hour < {hi} GROUP BY 1, 2),
    dp AS (SELECT drop_day AS day, d_zone AS zone, count(*) dropoffs FROM trip_zone
           WHERE d_zone IS NOT NULL AND drop_hour >= {lo} AND drop_hour < {hi} GROUP BY 1, 2),
    ev AS (SELECT pick_day AS day, o_zone AS zone, pick_ts AS ts, -1 AS delta, 0 AS ord FROM trip_zone
           WHERE o_zone IS NOT NULL AND pick_hour >= {lo} AND pick_hour < {hi}
           UNION ALL
           SELECT drop_day, d_zone, drop_ts, 1, 1 FROM trip_zone
           WHERE d_zone IS NOT NULL AND drop_hour >= {lo} AND drop_hour < {hi}),
    rq AS (SELECT day, zone, greatest(0, -min(cum)) AS required FROM
             (SELECT day, zone, sum(delta) OVER (PARTITION BY day, zone ORDER BY ts, ord) cum FROM ev) GROUP BY 1, 2),
    dev AS (SELECT strftime(loc(pick_ts - {READ_HOUR} * 3600), '%Y-%m-%d') AS day, o_zone AS zone, pick_ts AS ts,
                   -1 AS delta, 0 AS ord FROM trip_zone WHERE o_zone IS NOT NULL
            UNION ALL
            SELECT strftime(loc(drop_ts - {READ_HOUR} * 3600), '%Y-%m-%d'), d_zone, drop_ts, 1, 1 FROM trip_zone
            WHERE d_zone IS NOT NULL),
    dq AS (SELECT day, zone, greatest(0, -min(cum)) AS day_required, sum((delta < 0)::INT) AS day_pickups,
                  sum((delta > 0)::INT) AS day_dropoffs FROM
             (SELECT day, zone, delta, sum(delta) OVER (PARTITION BY day, zone ORDER BY ts, ord) cum FROM dev) GROUP BY 1, 2),
    np AS (SELECT day, count(DISTINCT ts) polls FROM campus_obs WHERE hr >= {lo} AND hr < {hi} GROUP BY 1),
    st AS (SELECT day, zone, count(DISTINCT ts) polls_avail FROM campus_obs
           WHERE hr >= {lo} AND hr < {hi} AND avail GROUP BY 1, 2)
    SELECT g.day, g.zone, coalesce(s0, 0) s0, coalesce(s0_ebike, 0) s0_ebike, coalesce(unrentable, 0) unrentable,
      coalesce(pickups, 0) pickups, coalesce(dropoffs, 0) dropoffs, coalesce(required, 0) required,
      round(1 - coalesce(polls_avail, 0) * 1.0 / np.polls, 4) AS stockout_share,
      coalesce(day_pickups, 0) day_pickups, coalesce(day_dropoffs, 0) day_dropoffs, coalesce(day_required, 0) day_required
    FROM grid g LEFT JOIN inv USING (day, zone) LEFT JOIN pk USING (day, zone) LEFT JOIN dp USING (day, zone)
      LEFT JOIN rq USING (day, zone) LEFT JOIN st USING (day, zone) LEFT JOIN np USING (day)
      LEFT JOIN dq USING (day, zone)""")
    scen = con.execute("SELECT * FROM scen ORDER BY day, zone").fetchall()
    write_csv(f"{a.out}/scenarios.csv",
              ["day", "day_type", "zone", "s0", "s0_ebike", "unrentable", "am_pickups", "am_dropoffs", "am_required_stock",
               "am_stockout_share", "day_pickups", "day_dropoffs", "day_required_stock"],
              [[r[0], DAY_TYPE[r[0]]] + list(r[1:]) for r in scen])

    # Per zone: typical class-day values
    cap = dict(con.execute(f"""SELECT zone, max(n) FROM (SELECT zone, ts, count(*) n FROM campus_obs
        WHERE parked AND day IN ({class_list}) GROUP BY 1, 2) GROUP BY 1""").fetchall())
    cols = ["s0_med", "s0_mean", "s0_min", "s0_max", "s0_ebike", "am_pickups", "am_dropoffs", "am_req", "am_req_max",
            "am_stockout", "am_adj", "day_pickups", "day_req", "day_req_max"]
    agg = {r[0]: dict(zip(cols, r[1:])) for r in con.execute(f"""SELECT zone, median(s0), avg(s0), min(s0), max(s0),
        avg(s0_ebike), avg(pickups), avg(dropoffs), avg(required), max(required), avg(stockout_share),
        sum(pickups) / nullif(sum(1 - stockout_share), 0), avg(day_pickups), avg(day_required), max(day_required)
        FROM scen WHERE day IN ({class_list}) GROUP BY 1""").fetchall()}
    halls, label = osm_tags(zones)
    rows = []
    for z, la, lo_ in zones:
        g = agg[z]
        d_am = round(g["am_adj"] if g["am_adj"] is not None else g["am_pickups"], 2)
        res = int(bool(halls[z]))
        rows.append({
            "zone": z, "lat": round(la, 6), "lon": round(lo_, 6), "near": label[z],
            "s0": int(round(g["s0_med"])),
            "d": int(g["day_req_max"]),                 # stock the zone needed on its worst class day
            "cap": cap.get(z, 0), "is_residence": res,
            "m": math.ceil(ASSUMED["service_level_fraction"] * d_am) if res else 0,
            "d_mean": round(g["day_req"], 2), "d_am": d_am, "day_pickups": round(g["day_pickups"], 2),
            "s0_mean": round(g["s0_mean"], 1), "s0_min": int(g["s0_min"]), "s0_max": int(g["s0_max"]),
            "ebike_share": round(g["s0_ebike"] / g["s0_mean"], 2) if g["s0_mean"] else 0,
            "am_pickups": round(g["am_pickups"], 2), "am_dropoffs": round(g["am_dropoffs"], 2),
            "am_required_stock": round(g["am_req"], 2), "am_required_stock_max": int(g["am_req_max"]),
            "am_stockout_share": round(g["am_stockout"], 4), "residence_halls": "; ".join(sorted(halls[z])),
        })
    write_csv(f"{a.out}/zones.csv", list(rows[0]), [list(r.values()) for r in rows])

    # Hourly flows on class days, for other time windows
    hourly = con.execute(f"""
    WITH g AS (SELECT zone, h FROM zones, range(24) t(h)),
    p AS (SELECT o_zone zone, pick_hour h, count(*) / {len(class_days)}.0 n FROM trip_zone
          WHERE o_zone IS NOT NULL AND pick_day IN ({class_list}) GROUP BY 1, 2),
    d AS (SELECT d_zone zone, drop_hour h, count(*) / {len(class_days)}.0 n FROM trip_zone
          WHERE d_zone IS NOT NULL AND drop_day IN ({class_list}) GROUP BY 1, 2),
    np AS (SELECT hr h, count(DISTINCT ts) polls FROM campus_obs WHERE day IN ({class_list}) GROUP BY 1),
    va AS (SELECT zone, hr h, count(*) cnt FROM campus_obs WHERE avail AND day IN ({class_list}) GROUP BY 1, 2)
    SELECT g.zone, g.h, round(coalesce(p.n, 0), 3), round(coalesce(d.n, 0), 3), round(coalesce(va.cnt, 0) * 1.0 / np.polls, 2)
    FROM g LEFT JOIN p USING (zone, h) LEFT JOIN d USING (zone, h) LEFT JOIN va USING (zone, h) LEFT JOIN np USING (h)
    ORDER BY 1, 2""").fetchall()
    write_csv(f"{a.out}/zone_hour_flows.csv", ["zone", "hour", "pickups_per_day", "dropoffs_per_day", "avg_available"], hourly)

    # Travel times between every pair of nodes (0 = depot)
    nodes = [(0, DEPOT[0], DEPOT[1])] + zones
    tt = []
    for i, la1, lo1 in nodes:
        for j, la2, lo2 in nodes:
            km = haversine_km((la1, lo1), (la2, lo2)) * CIRCUITY if i != j else 0.0
            tt.append([i, j, round(km, 3), round(km / VAN_SPEED_KMH * 60, 2)])
    write_csv(f"{a.out}/travel_time.csv", ["i", "j", "dist_km", "time_min"], tt)

    # Scalars
    fare = con.execute(f"""SELECT avg(1 + 0.39 * greatest(dur_min, 1)), avg(dur_min), count(*) FROM trip_zone
        WHERE o_zone IS NOT NULL AND pick_day IN ({class_list})""").fetchone()
    params = {
        "f_fare_per_trip_usd": round(fare[0], 2),
        "assumed": {**ASSUMED, "van_speed_kmh": VAN_SPEED_KMH, "circuity": CIRCUITY},
        "depot": {"node": 0, "lat": DEPOT[0], "lon": DEPOT[1], "source": "inferred from a cluster of zero-range vehicles"},
        "definitions": {
            "timezone": TZ, "campus_box": CAMPUS, "n_zones": a.zones, "inventory_read_time": READ_TIME,
            "demand": "d = most stock a zone needed over a service day (04:00 to 04:00), across class days",
            "am_window_hours": list(AM_WINDOW), "class_days": class_days, "max_trip_min": MAX_TRIP_MIN,
            "mean_trip_min": round(fare[1], 2), "campus_class_day_trips": fare[2],
        },
    }
    with open(f"{a.out}/params.json", "w") as f:
        json.dump(params, f, indent=2)

    # Checks
    snap = dict(con.execute(f"""SELECT r.day, count(*) FROM obs o JOIN read_poll r ON o.ts = r.ts
        WHERE {box('o.lat', 'o.lon')} AND NOT o.reserved AND NOT o.disabled AND o.range_m > 0 GROUP BY 1""").fetchall())
    am = dict(con.execute(f"""SELECT pick_day, count(*) FROM trips WHERE {box('o_lat', 'o_lon')}
        AND pick_hour >= {lo} AND pick_hour < {hi} GROUP BY 1""").fetchall())
    for d in days:
        assert sum(r[2] for r in scen if r[0] == d) == snap.get(d, 0), ("inventory mismatch", d)
        assert sum(r[5] for r in scen if r[0] == d) == am.get(d, 0), ("pickup mismatch", d)
    assert len(scen) == len(days) * len(zone_ids) and all(v is not None for r in scen for v in r)
    assert all(r["cap"] >= r["s0_max"] and r["d"] >= r["d_mean"] >= 0 for r in rows), "cap or demand out of range"
    t = {(i, j): m for i, j, _, m in tt}
    assert all(t[i, i] == 0 and abs(t[i, j] - t[j, i]) < 1e-9 for i, *_ in nodes for j, *_ in nodes)

    print(f"zones {len(zone_ids)}  class days {len(class_days)}  fare ${params['f_fare_per_trip_usd']}")
    print(f"typical class day: s0 total {sum(r['s0'] for r in rows)}, d total {sum(r['d'] for r in rows)}, "
          f"d_mean total {sum(r['d_mean'] for r in rows):.1f}, d_am total {sum(r['d_am'] for r in rows):.1f}, "
          f"cap total {sum(r['cap'] for r in rows)}")
    short = [(r["zone"], r["s0"], r["d"]) for r in rows if r["s0"] < r["d"]]
    print(f"zones with s0 < d: {len(short)} {short}")
    print(f"residence zones: {[r['zone'] for r in rows if r['is_residence']]}")
    print("checks passed; wrote", sorted(os.listdir(a.out)))


if __name__ == "__main__":
    main()
