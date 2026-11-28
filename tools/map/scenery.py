"""
"Lived-in" scenery (2026-11-28): parked cars in car parks, herds of cows / sheep in meadows, and the
street furniture OSM maps as points (bench, waste basket, underground waste container, post box,
flagpole, picnic table). Kit parts from data/scenery_kit.json (tools/models/build_scenery.py; parked
cars are the AI traffic models). Everything stays off road surfaces and out of buildings and water.
Deterministic: random choices come from hashes of the position.
"""
import math
from collections import Counter

import numpy as np
import shapely
from shapely import Point
from shapely.geometry import box as sbox
import shapely.affinity as sa

import infra
from furniture import tile_of

CARS = [("car_hatch", 0.30, 4.2), ("car_estate", 0.22, 4.7), ("car_suv", 0.20, 4.6), ("car_city", 0.18, 3.6),
        ("van", 0.10, 5.6)]
# Dutch car colours, roughly by share
COLOURS = [((0.42, 0.44, 0.46), 0.22), ((0.07, 0.07, 0.08), 0.20), ((0.90, 0.90, 0.88), 0.17),
           ((0.70, 0.71, 0.72), 0.12), ((0.12, 0.20, 0.42), 0.10), ((0.60, 0.08, 0.07), 0.06),
           ((0.14, 0.26, 0.17), 0.03), ((0.48, 0.38, 0.27), 0.03), ((0.85, 0.55, 0.10), 0.02),
           ((0.30, 0.45, 0.62), 0.05)]
OCCUPANCY = 0.55
STALL_W, STALL_L, AISLE = 2.5, 5.0, 6.5
MAX_CARS_TILE = 700
FURNITURE = {"bench": "bench", "waste_basket": "waste_bin", "recycling": "underground_container",
             "post_box": "post_box", "flagpole": "flagpole", "picnic_table": "picnic_table"}


def _h(*v):
    """Deterministic 0..1 from numbers."""
    x = 0
    for a in v:
        x = (x * 1000003 + int(round(a * 10.0))) & 0xFFFFFFFF
    x ^= x >> 13
    x = (x * 0x5bd1e995) & 0xFFFFFFFF
    x ^= x >> 15
    return (x & 0xFFFFFF) / float(0x1000000)


def _pick(table, u):
    acc = 0.0
    for item in table:
        acc += item[1]
        if u <= acc:
            return item
    return table[-1]


class _Ctx:
    def __init__(self, B):
        self.B = B
        self.T = B.T
        allb = [b[0] for lst in B.bld_by_tile.values() for b in lst]
        self.bld = shapely.STRtree(allb) if allb else None
        self.water = B.water_tree

    def blocked(self, geom, roads=True):
        B = self.B
        if roads and len(B.road_tree.query(geom, predicate="intersects")):
            return True
        if self.bld is not None and len(self.bld.query(geom, predicate="intersects")):
            return True
        if self.water is not None and len(self.water.query(geom, predicate="intersects")):
            return True
        return False

    def z(self, x, y):
        return float(self.T.raster(np.array([x]), np.array([y]))[0])


def parked_cars(B, P, C):
    if "parking" not in B.lu_trees:
        return
    geoms, _ = B.lu_trees["parking"]
    per_tile = Counter()
    for g in geoms:
        if g.is_empty or not (120.0 < g.area < 40000.0):
            continue
        rect = g.minimum_rotated_rectangle
        co = np.asarray(rect.exterior.coords)[:4]
        e1, e2 = co[1] - co[0], co[2] - co[1]
        u = e1 if np.hypot(*e1) >= np.hypot(*e2) else e2
        u = u / max(np.hypot(*u), 1e-6)
        v = np.array([-u[1], u[0]])
        rel = co - co[0]
        us, vs = rel @ u, rel @ v
        u0, u1, v0, v1 = us.min(), us.max(), vs.min(), vs.max()
        inner = g.buffer(-0.6)
        if inner.is_empty:
            continue
        ang = math.atan2(v[1], v[0])
        # rows back to back with an aisle between the pairs: |stall|stall|aisle|
        module = 2 * STALL_L + AISLE
        offs = []
        vv = v0 + STALL_L / 2 + 0.3
        k = 0
        while vv < v1 - STALL_L / 2:
            offs.append((vv, 1 if k % 2 == 0 else -1))
            vv += STALL_L if k % 2 == 0 else STALL_L + AISLE
            k += 1
        for vv, facing in offs:
            uu = u0 + STALL_W / 2 + 0.3
            while uu < u1 - STALL_W / 2:
                c = co[0] + u * uu + v * vv
                hval = _h(c[0], c[1])
                uu += STALL_W
                if hval > OCCUPANCY:
                    continue
                tl = tile_of(c[0], c[1])
                if per_tile[tl] >= MAX_CARS_TILE:
                    continue
                model, _, L = _pick(CARS, _h(c[1], c[0], 7.0))
                fp = sa.rotate(sbox(-L / 2, -0.95, L / 2, 0.95), ang, origin=(0, 0), use_radians=True)
                fp = sa.translate(fp, c[0], c[1])
                if not inner.contains(fp) or C.blocked(fp):
                    continue
                col = _pick(COLOURS, _h(c[0] * 3.1, c[1] * 1.7))[0]
                az = v * facing               # car front (+Z) towards the aisle side
                base = np.array([c[0], c[1], C.z(c[0], c[1])])
                yaw = infra.yaw_of(az) + (hval - 0.27) * 0.12
                P.put(f"{model}/Paint", base, az, 0, 0, 0, yaw=yaw, colour=col)
                P.put(f"{model}/Fixed", base, az, 0, 0, 0, yaw=yaw)
                per_tile[tl] += 1
                P.stats["parked cars"] += 1


def livestock(B, P, C):
    for cls, kinds in (("meadow", "cows"), ("grass", "sheep")):
        if cls not in B.lu_trees:
            continue
        geoms, _ = B.lu_trees[cls]
        for g in geoms:
            if g.is_empty or g.area < 6000.0:
                continue
            c = g.representative_point()
            u = _h(c.x, c.y, 3.0)
            if kinds == "cows":
                if u > 0.32:
                    continue
                sheep = u < 0.06
            else:
                if u > 0.05 or g.area < 12000.0:
                    continue
                sheep = True
            inner = g.buffer(-6.0)
            if inner.is_empty:
                continue
            n = int(6 + _h(c.y, c.x) * (30 if sheep else 18))
            spread = 18.0 + math.sqrt(min(g.area, 200000.0)) * 0.08
            centre = np.array([c.x, c.y])
            rng = np.random.default_rng(int(abs(c.x) * 13 + abs(c.y) * 7) & 0x7FFFFFFF)
            placed = []
            for k in range(n * 3):
                if len(placed) >= n:
                    break
                p = centre + rng.normal(0.0, spread, 2)
                if not inner.contains(Point(*p)):
                    continue
                if any(np.hypot(*(p - q)) < (1.2 if sheep else 2.4) for q in placed):
                    continue
                if C.blocked(Point(*p).buffer(1.5)):
                    continue
                yaw = float(rng.uniform(0, 2 * math.pi))
                s = float(rng.uniform(0.9, 1.08))
                name = "sheep" if sheep else ("cow_brown" if rng.random() < 0.18 else "cow_holstein")
                base = np.array([p[0], p[1], C.z(p[0], p[1])])
                P.put(f"{name}/Body", base, np.array([0.0, 1.0]), 0, 0, 0, (s, s, s), yaw=yaw)
                placed.append(p)
                P.stats["sheep" if sheep else "cows"] += 1


def street_furniture(B, P, C, feats):
    roads = B.R.roads
    for f in feats:
        part = FURNITURE.get(f["kind"])
        if part is None or f["geom"].geom_type != "Point":
            continue
        p = np.array([f["geom"].x, f["geom"].y])
        pt = Point(*p)
        if C.blocked(pt.buffer(0.35)):
            # mapped on the kerb line: step 1 m away from the road it touches
            k = B.road_tree.query_nearest(pt, max_distance=3.0)
            if not len(k):
                continue
            q = np.asarray(B.road_lines[int(k[0])].interpolate(B.road_lines[int(k[0])].project(pt)).coords[0])
            d = p - q
            dn = max(float(np.hypot(*d)), 1e-3)
            p = q + d / dn * (roads[int(k[0])]["width"] / 2 + 1.0)
            pt = Point(*p)
            if C.blocked(pt.buffer(0.35)):
                P.stats[f"{part} dropped"] += 1
                continue
        # face the nearest road (benches, post boxes); otherwise a hashed direction
        k = B.road_tree.query_nearest(pt, max_distance=20.0)
        if len(k):
            q = np.asarray(B.road_lines[int(k[0])].interpolate(B.road_lines[int(k[0])].project(pt)).coords[0])
            az = q - p
            n_ = float(np.hypot(*az))
            az = az / n_ if n_ > 1e-3 else np.array([0.0, 1.0])
        else:
            a = _h(p[0], p[1]) * 2 * math.pi
            az = np.array([math.cos(a), math.sin(a)])
        base = np.array([p[0], p[1], C.z(p[0], p[1])])
        P.put(f"{part}/Body", base, az, 0, 0, 0)
        P.stats[part] += 1


def build(B, P, feats):
    C = _Ctx(B)
    street_furniture(B, P, C, feats)
    parked_cars(B, P, C)
    livestock(B, P, C)
