"""Load the raw day files into data/derived/scooter.duckdb (table `obs`)."""
import sys, glob, os, duckdb

raw = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/Downloads")
files = sorted(glob.glob(os.path.join(raw, "2026-11-??.csv.gz")))
con = duckdb.connect("data/derived/scooter.duckdb")
con.execute("DROP TABLE IF EXISTS obs")
con.execute("""
CREATE TABLE obs AS
SELECT last_updated::BIGINT AS ts, bike_id, lat::DOUBLE AS lat, lon::DOUBLE AS lon,
       vehicle_type_id::VARCHAR AS vtype, current_range_meters::DOUBLE AS range_m,
       (is_reserved = 'True') AS reserved, (is_disabled = 'True') AS disabled,
       pricing_plan_id::VARCHAR AS plan, number::VARCHAR AS number,
       filename AS src
FROM read_csv(?, header=true, all_varchar=true, filename=true, ignore_errors=false)
WHERE last_updated <> 'last_updated'
""", [files])
print(con.execute("SELECT count(*), count(DISTINCT ts), min(ts), max(ts) FROM obs").fetchall())
for r in con.execute("SELECT regexp_extract(src,'(2026-11-\\d\\d)',1) d, count(*) n, count(DISTINCT ts) polls FROM obs GROUP BY 1 ORDER BY 1").fetchall():
    print(*r)
