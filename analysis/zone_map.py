"""Map of the OSU campus with the zone boundaries drawn over a street basemap.

    python analysis/zone_map.py                 # writes report/figures/zone_map.png

A zone is the set of points nearest to its centre (see build_zones in build_model_data.py), so the
boundaries are the Voronoi cells of the centres in zones.csv, cut off at the campus box.
Basemap tiles come from tile.openstreetmap.org and are cached in data/derived/osm/tiles.
Needs matplotlib and pillow.
"""
import argparse
import csv
import json
import math
import os
import urllib.request

import matplotlib
matplotlib.use("Agg")
import matplotlib.patheffects as pe
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Patch, Polygon, Rectangle
from PIL import Image

COSLAT = math.cos(math.radians(40.0))      # same scaling as the zone assignment in build_model_data.py
TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
TILE_PX = 256
ZOOM = 16
MARGIN = (0.0015, 0.0025)                  # degrees of map shown outside the campus box (lat, lon)
EDGE, RES = "#1f3a5f", "#c8102e"


def clip(poly, n, c):
    """Keep the part of a convex polygon where n . p <= c."""
    out = []
    for a, b in zip(poly, poly[1:] + poly[:1]):
        da, db = n @ a - c, n @ b - c
        if da <= 0:
            out.append(a)
        if (da < 0 < db) or (db < 0 < da):
            out.append(a + (b - a) * (da / (da - db)))
    return out


def cells(zones, box):
    """Zone -> polygon as (lat, lon) corners. Distances use lat and lon * COSLAT, as the assignment does."""
    o = np.array([box["lon_min"] * COSLAT, box["lat_min"]])
    pts = {z: np.array([lon * COSLAT, lat]) - o for z, lat, lon in zones}
    w, h = (box["lon_max"] - box["lon_min"]) * COSLAT, box["lat_max"] - box["lat_min"]
    out = {}
    for z, a in pts.items():
        poly = [np.array(p) for p in ((0, 0), (w, 0), (w, h), (0, h))]
        for y, b in pts.items():
            if y != z:
                poly = clip(poly, b - a, (b @ b - a @ a) / 2)
        out[z] = [(p[1] + o[1], (p[0] + o[0]) / COSLAT) for p in poly]
    area = sum(abs(sum(a[1] * b[0] - b[1] * a[0] for a, b in zip(p, p[1:] + p[:1]))) / 2 for p in out.values())
    assert abs(area - h * w / COSLAT) < 1e-9, "cells do not tile the campus box"
    return out


def to_px(lat, lon):
    """Web Mercator pixel position at ZOOM."""
    n = 2 ** ZOOM * TILE_PX
    return (lon + 180) / 360 * n, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n


def basemap(lat0, lat1, lon0, lon1, cache):
    """Stitched tiles covering the area, with the pixel extent matplotlib needs."""
    (x0, y1), (x1, y0) = to_px(lat0, lon0), to_px(lat1, lon1)
    tx0, tx1, ty0, ty1 = (int(v // TILE_PX) for v in (x0, x1, y0, y1))
    img = Image.new("RGB", ((tx1 - tx0 + 1) * TILE_PX, (ty1 - ty0 + 1) * TILE_PX))
    os.makedirs(cache, exist_ok=True)
    for tx in range(tx0, tx1 + 1):
        for ty in range(ty0, ty1 + 1):
            path = f"{cache}/{ZOOM}_{tx}_{ty}.png"
            if not os.path.exists(path):
                req = urllib.request.Request(TILE_URL.format(z=ZOOM, x=tx, y=ty),
                                             headers={"User-Agent": "zone-map-script/1.0"})
                with urllib.request.urlopen(req, timeout=30) as r, open(path, "wb") as f:
                    f.write(r.read())
            img.paste(Image.open(path).convert("RGB"), ((tx - tx0) * TILE_PX, (ty - ty0) * TILE_PX))
    extent = (tx0 * TILE_PX, (tx1 + 1) * TILE_PX, (ty1 + 1) * TILE_PX, ty0 * TILE_PX)
    return img, extent, (x0, x1, y1, y0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="model_data")
    ap.add_argument("--out", default="report/figures/zone_map.png")
    ap.add_argument("--cache", default="data/derived/osm/tiles")
    a = ap.parse_args()

    box = json.load(open(f"{a.data}/params.json"))["definitions"]["campus_box"]
    rows = list(csv.DictReader(open(f"{a.data}/zones.csv")))
    zones = [(int(r["zone"]), float(r["lat"]), float(r["lon"])) for r in rows]
    residence = {int(r["zone"]) for r in rows if r["is_residence"] == "1"}
    poly = cells(zones, box)

    img, extent, (x0, x1, ybot, ytop) = basemap(
        box["lat_min"] - MARGIN[0], box["lat_max"] + MARGIN[0],
        box["lon_min"] - MARGIN[1], box["lon_max"] + MARGIN[1], a.cache)

    width, strip = 6.5, 0.28                # inches; the strip under the map holds the legend
    height = width * (ybot - ytop) / (x1 - x0) + strip
    fig = plt.figure(figsize=(width, height))
    ax = fig.add_axes((0, strip / height, 1, 1 - strip / height))
    ax.imshow(img, extent=extent, interpolation="lanczos")
    ax.add_patch(Rectangle((x0, ytop), x1 - x0, ybot - ytop, color="white", alpha=0.25, lw=0))   # mute the basemap

    for z, lat, lon in zones:
        ax.add_patch(Polygon([to_px(*p) for p in poly[z]], closed=True, lw=0.9, ec=EDGE,
                             fc=RES if z in residence else "none", alpha=None))
    for p in ax.patches[1:]:
        fc = p.get_facecolor()
        p.set_facecolor((fc[0], fc[1], fc[2], 0.16 if fc[3] else 0))
    bx0, by0 = to_px(box["lat_max"], box["lon_min"])
    bx1, by1 = to_px(box["lat_min"], box["lon_max"])
    ax.add_patch(Rectangle((bx0, by0), bx1 - bx0, by1 - by0, fill=False, ec=EDGE, lw=1.8))

    halo = [pe.withStroke(linewidth=2.2, foreground="white")]
    for z, lat, lon in zones:
        x, y = to_px(lat, lon)
        ax.plot(x, y, "o", ms=2.2, color=EDGE)
        ax.annotate(str(z), (x, y), xytext=(0, 3), textcoords="offset points", ha="center", va="bottom",
                    fontsize=7.5, fontweight="bold", color=EDGE, path_effects=halo)

    fig.legend(handles=[Patch(fc="none", ec=EDGE, lw=0.9, label="Zone boundary and zone number"),
                        Patch(fc=RES, alpha=0.3, ec=EDGE, lw=0.9, label="Residence-hall zone"),
                        Patch(fc="none", ec=EDGE, lw=1.8, label="Campus box")],
               loc="lower left", bbox_to_anchor=(0, 0), ncol=3, fontsize=6.5, frameon=False)
    fig.text(0.995, 0.5 * strip / height, "Basemap © OpenStreetMap contributors",
             ha="right", va="center", fontsize=5.5, color="#444444")
    ax.set_xlim(x0, x1)
    ax.set_ylim(ybot, ytop)
    ax.axis("off")
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    fig.savefig(a.out, dpi=300)
    print(f"wrote {a.out}: {len(zones)} zones, {len(residence)} residence-hall zones")


if __name__ == "__main__":
    main()
