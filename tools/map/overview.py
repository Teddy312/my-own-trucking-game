"""
Overview layer for the map screen (the zoomed-out, clean map): water, built-up areas, industry and
green areas as plain triangles, written next to the pack as <name>.overview by the export stage.
Read by scripts/ui/map_screen.gd (MapOverview); the game draws the roads itself from the road graph.

File (little endian):
  "NLOV" u32 version 1, f64 base_e, f64 base_n, u32 n_layers
  per layer: u8 cls, u32 n_triangles, f32[n_triangles * 6] (x0, y0, x1, y1, x2, y2), x = E - base_e, y = N - base_n
  cls: 0 water, 1 built-up (housing, shops, offices), 2 industry / port / rail yards, 3 green (forest, park,
  cemetery, allotments, orchards, scrub), 4 sand / beach
The base is the road graph's (south-west corner of the tile range), so both line up.
"""
import struct
import time

import numpy as np
import shapely

CLASSES = {
    1: ("residential", "retail", "commercial"),
    2: ("industrial", "port", "railway", "construction", "brownfield", "concrete"),
    3: ("forest", "park", "cemetery", "allotments", "orchard", "scrub", "wetland"),
    4: ("sand",),
}
SIMPLIFY = {0: 4.0, 1: 8.0, 2: 8.0, 3: 8.0, 4: 8.0}       # m
MIN_AREA = {0: 1500.0, 1: 4000.0, 2: 4000.0, 3: 4000.0, 4: 2000.0}   # m2: ditches and garden plots drop out
CLOSE = {0: 0.0, 1: 15.0, 2: 10.0, 3: 6.0, 4: 0.0}        # m: merge neighbouring blocks across streets


def _polys(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    if hasattr(g, "geoms"):
        out = []
        for q in g.geoms:
            out += _polys(q)
        return out
    return []


def _layer(geoms, cls, bounds):
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    if not geoms:
        return np.zeros((0, 6), np.float32), 0
    geoms = [g if g.is_valid else shapely.make_valid(g) for g in geoms]
    u = shapely.union_all(geoms, grid_size=0.5)
    if CLOSE[cls]:
        u = u.buffer(CLOSE[cls], quad_segs=2).buffer(-CLOSE[cls], quad_segs=2)
    u = shapely.intersection(u, bounds)
    u = u.simplify(SIMPLIFY[cls], preserve_topology=True)
    parts = [p for p in _polys(u) if p.area >= MIN_AREA[cls]]
    tris = []
    for p in parts:
        try:
            t = shapely.constrained_delaunay_triangles(p)
        except Exception:                    # noqa: BLE001 - a broken ring: skip that piece
            continue
        for q in _polys(t):
            c = np.asarray(q.exterior.coords)[:3]
            if len(c) == 3:
                tris.append(c.reshape(-1))
    return (np.asarray(tris, np.float64) if tris else np.zeros((0, 6))), len(parts)


def export(B, path, base_e, base_n):
    t0 = time.time()
    R = B.R
    x0, y0, x1, y1 = shapely.total_bounds(np.asarray([r["line"] for r in R.roads], dtype=object))
    bounds = shapely.box(x0 - 2000, y0 - 2000, x1 + 2000, y1 + 2000)
    layers = []
    water = [g for g in getattr(B, "water_geoms", R.water) if g.area >= 400]
    layers.append((0, water))
    for cls, keys in CLASSES.items():
        layers.append((cls, [g for k in keys for g in R.landuse.get(k, [])]))
    out = []
    counts = []
    for cls, geoms in layers:
        tris, n = _layer(geoms, cls, bounds)
        if len(tris):
            tris = tris.copy()
            tris[:, 0::2] -= base_e
            tris[:, 1::2] -= base_n
            out.append((cls, tris.astype(np.float32)))
        counts.append(f"{['water', 'built', 'industry', 'green', 'sand'][cls]} {n} ({len(tris)} tris)")
    with open(path + ".tmp", "wb") as f:
        f.write(b"NLOV" + struct.pack("<IddI", 1, base_e, base_n, len(out)))
        for cls, tris in out:
            f.write(struct.pack("<BI", cls, len(tris)))
            f.write(tris.tobytes())
    import os
    os.replace(path + ".tmp", path)
    print(f"  overview: {', '.join(counts)} ({time.time() - t0:.0f}s)", flush=True)
