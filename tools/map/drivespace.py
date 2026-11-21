"""
Drive space: the one shared rule of the placers - nothing may stand inside a road's drive space.

Drive space of a road = its surface outline (Builder.road_polys, built from Builder._edges) from its
surface height (r["h"] along r["s"]) up to the free height a vehicle on it needs (rulebook
"free_height" of its class, normal value; 4.7 m on motorways, 2.6 m on cycle paths).

  ds = DriveSpace(B)                      # once, after heights + road polygons (Builder.__init__)
  ds.clash(geom, zmin, zmax, ignore={i})  # -> [(road index, overlap)] whose drive space meets geom
                                          #    (2D, grid E/N) in the height band zmin..zmax
  ds.clash_many(geoms, zmin, zmax, owner) # vectorised: arrays of pairs, see there

An object of height band zmin..zmax clashes with road j where its 2D geometry overlaps j's surface and
    zmax > (road surface there) + top_margin   (it sticks up out of the road; 0.1 m)
    zmin < (road surface there) + free height  (and reaches down into the space above it)
The road height is sampled at the overlap's vertices (min/max), so long objects over sloping roads
are judged where they actually meet the road.

Road kinds: MOTOR (cars/trucks), SLOW (cycleways, tracks, pedestrian streets, bridleways), FOOT
(footways, paths, steps). Placers choose which kinds count (furniture beside the road may stand on
a footway; a bridge pier may not stand on anything).

Counts per placer are kept in `stats` (Counter, ("placer", "moved" | "cut" | "dropped")) and printed by
report().
"""
import json
import os
from collections import Counter

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon

import rules

MOTOR, SLOW, FOOT = 0, 1, 2
ALL = (MOTOR, SLOW, FOOT)
SLOW_CLS = ("cycleway", "track", "pedestrian", "bridleway")
FOOT_CLS = ("footway", "path", "steps")

stats = Counter()
where = []          # (placer, what, e, n) of moved / cut / dropped objects (debugging, problem lists)


def count(placer, what, n=1, at=None):
    stats[(placer, what)] += n
    if at is not None:
        where.append((placer, what, round(float(at[0]), 1), round(float(at[1]), 1)))


def report():
    by = {}
    for (placer, what), n in sorted(stats.items()):
        by.setdefault(placer, []).append(f"{what} {n:,}" if isinstance(n, int) else f"{what} {n:,.0f}")
    print("  drive space: " + "; ".join(f"{p}: " + ", ".join(v) for p, v in by.items()), flush=True)
    path = os.environ.get("NLMAP_DRIVESPACE_WHERE")
    if path:                    # debug: where things were moved / cut / dropped
        with open(path, "w") as f:
            json.dump(where, f)


class DriveSpace:
    def __init__(self, B):
        roads = B.R.roads
        idx = [i for i, r in enumerate(roads) if len(r.get("c", ())) >= 2 and len(r.get("h", ())) == len(r["c"])
               and r["tags"].get("highway") not in ("elevator", "proposed", "construction")]
        self.roads = roads
        self.idx = np.array(idx, dtype=np.int64)
        self.polys = np.array([B.road_polys[i] for i in idx], dtype=object)
        self.tree = shapely.STRtree(self.polys)
        self.lines = np.array([LineString(roads[i]["c"]) for i in idx], dtype=object)
        self.kind = np.array([SLOW if roads[i]["cls"] in SLOW_CLS else FOOT if roads[i]["cls"] in FOOT_CLS
                              else MOTOR for i in idx], dtype=np.int8)
        fh = rules.data().get("free_height", {})
        dflt = (fh.get("default") or {}).get("normal", 4.5)
        self.free = np.array([float((fh.get(roads[i]["cls"]) or {}).get("normal", dflt)) for i in idx])
        # all road profiles in one array: road k's s is offset by k * OFF so one np.interp serves all
        self.OFF = 1.0e6
        s_all, h_all = [], []
        for k, i in enumerate(idx):
            s = np.asarray(roads[i]["s"], float)
            s_all.append(s + k * self.OFF)
            h_all.append(np.asarray(roads[i]["h"], float))
        self.s_all = np.concatenate(s_all) if s_all else np.zeros(1)
        self.h_all = np.concatenate(h_all) if h_all else np.zeros(1)
        self.pos = {int(i): k for k, i in enumerate(idx)}     # road index -> position in the arrays
        # end nodes: straight-on continuations that succ/pred miss (pieces at different levels)
        self.ends = {}
        for i in idx:
            co = roads[i]["line"].coords
            for p in (co[0], co[-1]):
                self.ends.setdefault((round(p[0], 1), round(p[1], 1)), []).append(int(i))
        self._rel = {}

    def related(self, i):
        """Road i and its straight-on continuations (they are the same road)."""
        if i is None or i < 0:
            return set()
        i = int(i)
        if i in self._rel:
            return self._rel[i]
        r = self.roads[i]
        out = {x for x in (i, r.get("pred"), r.get("succ")) if x is not None}
        co = r["line"].coords
        c = r["c"]
        for p, t in ((co[0], c[0] - c[1]), (co[-1], c[-1] - c[-2])):      # t points away from the road
            t = t / max(float(np.hypot(*t)), 1e-9)
            at = [j for j in self.ends.get((round(p[0], 1), round(p[1], 1)), ()) if j != i]
            if len(at) != 1:
                continue      # a split / merge / junction: the branches are different roads (their
                              # walls and rails must be cut out of each other's lanes)
            for j in at:
                o = self.roads[j]
                if j in out or o["cls"] != r["cls"]:
                    continue
                cj, coj = o["c"], o["line"].coords
                if (round(coj[0][0], 1), round(coj[0][1], 1)) == (round(p[0], 1), round(p[1], 1)):
                    tj = cj[1] - cj[0]
                else:
                    tj = cj[-2] - cj[-1]
                tj = tj / max(float(np.hypot(*tj)), 1e-9)
                if float(t @ tj) > 0.866:           # carries on within 30 degrees
                    out.add(j)
        self._rel[i] = out
        return out

    def height_at(self, k, pts):
        """Surface height of road position k (array) at points pts (n, 2) (projected on its line)."""
        s = shapely.line_locate_point(self.lines[k], shapely.points(pts))
        return np.interp(s + k * self.OFF, self.s_all, self.h_all)

    def clash_many(self, geoms, zmin, zmax, owner=None, ignore=None, kinds=ALL, top_margin=0.1,
                   measure="area", free_scale=1.0):
        """Vectorised clash test. geoms: array of 2D geometries (already grown by the caller's
        clearance), zmin/zmax: arrays (or scalars) of their height bands, owner: road index per geom
        (its own road and straight-on continuations are ignored; -1 = none), ignore: list of sets of
        road indices per geom. Returns (gi, road, overlap, hmin, hmax) arrays of clashing pairs;
        overlap = area (polygons) or length (lines) of the 2D overlap."""
        geoms = np.asarray(geoms, dtype=object)
        n = len(geoms)
        empty = (np.zeros(0, int), np.zeros(0, int), np.zeros(0), np.zeros(0), np.zeros(0))
        if n == 0:
            return empty
        zmin = np.broadcast_to(np.asarray(zmin, float), (n,))
        zmax = np.broadcast_to(np.asarray(zmax, float), (n,))
        gi, pk = self.tree.query(geoms, predicate="intersects")
        if not len(gi):
            return empty
        keep = np.isin(self.kind[pk], np.asarray(kinds))
        rj = self.idx[pk]
        if owner is not None or ignore is not None:
            own = np.broadcast_to(np.asarray(owner if owner is not None else -1), (n,))
            rel_cache = {}
            for m in np.nonzero(keep)[0]:
                g = gi[m]
                o = int(own[g])
                if o >= 0:
                    rs = rel_cache.get(o)
                    if rs is None:
                        rs = rel_cache[o] = self.related(o)
                    if rj[m] in rs:
                        keep[m] = False
                        continue
                if ignore is not None and ignore[g] and rj[m] in ignore[g]:
                    keep[m] = False
        gi, pk, rj = gi[keep], pk[keep], rj[keep]
        if not len(gi):
            return empty
        inter = shapely.intersection(geoms[gi], self.polys[pk])
        ok = ~shapely.is_empty(inter)
        gi, pk, rj, inter = gi[ok], pk[ok], rj[ok], inter[ok]
        if not len(gi):
            return empty
        co, ci = shapely.get_coordinates(inter, return_index=True)
        # plus a representative point (small overlaps of thin pieces have few vertices)
        rp = shapely.get_coordinates(shapely.point_on_surface(inter))
        co = np.vstack([co, rp])
        ci = np.r_[ci, np.arange(len(gi))]
        kk = pk[ci]
        h = self.height_at(kk, co)
        hmin = np.full(len(gi), np.inf)
        hmax = np.full(len(gi), -np.inf)
        np.minimum.at(hmin, ci, h)
        np.maximum.at(hmax, ci, h)
        hit = (zmax[gi] > hmin + top_margin) & (zmin[gi] < hmax + self.free[pk] * free_scale)
        ov = shapely.area(inter) if measure == "area" else shapely.length(inter)
        return gi[hit], rj[hit], ov[hit], hmin[hit], hmax[hit]

    def clash(self, geom, zmin, zmax, ignore=(), kinds=ALL, top_margin=0.1, owner=None):
        """[(road index, overlap)] for roads whose drive space meets geom in the band zmin..zmax."""
        g, rj, ov, _, _ = self.clash_many([geom], zmin, zmax, owner=None if owner is None else [owner],
                                          ignore=[set(ignore)], kinds=kinds, top_margin=top_margin)
        return list(zip(rj.tolist(), ov.tolist()))

    def free_intervals(self, P0, P1, zlo, zhi, owner, clearance=0.5, kinds=ALL, min_len=0.3, detect=0.1):
        """Wall/rail segments P0[k] -> P1[k] (arrays (n, 2)) in height bands zlo..zhi: the parts
        (t0, t1 in 0..1) that stay clear of other roads' drive space. A road counts where its surface
        comes within `detect` of the segment (passes through it, not just runs alongside further
        out); the segment is then cut `clearance` beyond the overlap on both sides. Returns a list per
        segment: [(t0, t1), ...] (one (0, 1) when nothing clashes, [] when all of it does)."""
        P0 = np.asarray(P0, float).reshape(-1, 2)
        P1 = np.asarray(P1, float).reshape(-1, 2)
        n = len(P0)
        out = [[(0.0, 1.0)] for _ in range(n)]
        if n == 0:
            return out
        segs = shapely.linestrings(np.stack([P0, P1], axis=1))
        geoms = shapely.buffer(segs, detect, quad_segs=2)
        gi, rj, _, _, _ = self.clash_many(geoms, zlo, zhi, owner=owner, kinds=kinds)
        if not len(gi):
            return out
        # blocked t range per pair: the overlap projected onto the segment
        pk = np.array([self.pos[int(j)] for j in rj], dtype=np.int64)
        inter = shapely.intersection(geoms[gi], self.polys[pk])
        co, ci = shapely.get_coordinates(inter, return_index=True)
        g = gi[ci]
        d = P1[g] - P0[g]
        L2 = np.maximum((d * d).sum(axis=1), 1e-9)
        t = ((co - P0[g]) * d).sum(axis=1) / L2
        tmin = np.full(len(gi), np.inf)
        tmax = np.full(len(gi), -np.inf)
        np.minimum.at(tmin, ci, t)
        np.maximum.at(tmax, ci, t)
        blocked = {}
        for a, b, gg in zip(tmin, tmax, gi):
            if np.isfinite(a):
                blocked.setdefault(int(gg), []).append((float(a), float(b)))
        Lseg = np.hypot(*(P1 - P0).T)
        for gg, bl in blocked.items():
            L = max(float(Lseg[gg]), 1e-6)
            bl = [(max(0.0, a - clearance / L), min(1.0, b + clearance / L)) for a, b in bl]
            bl.sort()
            free, t0 = [], 0.0
            for a, b in bl:
                if a > t0:
                    free.append((t0, a))
                t0 = max(t0, b)
            if t0 < 1.0:
                free.append((t0, 1.0))
            out[gg] = [(a, b) for a, b in free if (b - a) * L >= min_len]
        return out


# ---- geometry helpers -------------------------------------------------------------
def rect(c, ax, az, hx, hz):
    """Rectangle polygon centred at c with half sizes hx (across, unit ax) and hz (along, unit az)."""
    c = np.asarray(c, float)
    return Polygon([c + ax * hx + az * hz, c - ax * hx + az * hz, c - ax * hx - az * hz, c + ax * hx - az * hz])


def cut_quad(q, t0, t1):
    """Quad (4, 3) whose vertices 0, 3 lie at the segment start and 1, 2 at its end, cut to t0..t1."""
    a0 = q[0] + (q[1] - q[0]) * t0
    a1 = q[0] + (q[1] - q[0]) * t1
    b0 = q[3] + (q[2] - q[3]) * t0
    b1 = q[3] + (q[2] - q[3]) * t1
    return np.array([a0, a1, b1, b0])


def pier_footprint(kind, pc, along, width, ztop, foot):
    """[(polygon, zlo, zhi)] of a kit pier (columns from the footing to the cap, cap under the deck)
    and its collision boxes [(centre, hx, hz)] (across, along half sizes). kind None = old box."""
    import infra
    az = np.asarray(along, float) / max(np.hypot(*along), 1e-9)
    ax = np.array([-az[1], az[0]])
    pc = np.asarray(pc, float)
    if kind is None:
        return [(rect(pc, ax, az, 0.7, 0.7), foot, ztop)], [(pc, 0.7, 0.7)]
    p = infra.kit()["parts"][kind]
    d = p["dims"]
    nodes = p["nodes"]
    seat = d["deck_seat_above_cap_origin"]
    sx = 1.0
    if kind == "pier_wall":
        sx = float(np.clip(width / 10.0, 0.75, 1.6))
    if kind == "pier_hammerhead":
        sx = float(np.clip((width + 1.2) / d["cap_width_x"], 0.7, 1.5))
    cb = nodes["Cap"]["bounds"]
    cap = (rect(pc, ax, az, max(abs(cb[0][0]), abs(cb[1][0])) * sx, max(abs(cb[0][2]), abs(cb[1][2]))),
           ztop - seat, ztop)
    sb = nodes["Shaft"]["bounds"]
    hz = max(abs(sb[0][2]), abs(sb[1][2]))
    if kind == "pier_bent":
        r_ = d["column_diameter"] / 2
        cols = [(pc + ax * x, r_, hz) for x in d["column_x"]]
    else:
        hx = max(abs(sb[0][0]), abs(sb[1][0])) * (sx if kind == "pier_wall" else 1.0)
        cols = [(pc, hx, hz)]
    parts = [(rect(c, ax, az, hx, hz_), foot, ztop - seat) for c, hx, hz_ in cols] + [cap]
    return parts, [(c, max(hx, 0.3), max(hz_, 0.3)) for c, hx, hz_ in cols]


def get(B):
    """B's drive space (built on first use after Builder.__init__ dropped it)."""
    ds = getattr(B, "ds", None)
    if ds is None:
        ds = B.ds = DriveSpace(B)
    return ds


PASSAGE = ("building_passage",)


def filter_buildings(B, frac=0.5):
    """Drop buildings that clearly stand inside a road's drive space at road level: at least `frac`
    of the footprint on motor roads whose surface lies within the building's height band (not
    building passages / covered roads, not bridges over it - those are cut to fit later)."""
    blds = B.R.buildings
    if not blds:
        return
    ds = B.ds
    polys = np.array([b[0] for b in blds], dtype=object)
    if len(blds[0]) >= 5:            # after _fit_buildings_under_bridges: (poly, top y, colour, base y, style)
        top = np.array([float(b[1]) for b in blds])
        g = np.array([float(b[3]) for b in blds]) + 0.3
    else:                            # (poly, height, colour, style)
        cen = shapely.get_coordinates(shapely.centroid(polys))
        g = B.T.raster(cen[:, 0], cen[:, 1])
        top = g + np.array([float(b[1]) for b in blds])
    gi, rj, ov, _, _ = ds.clash_many(polys, g - 0.3, top, kinds=(MOTOR,))
    if not len(gi):
        return
    area = shapely.area(polys)
    tot = np.zeros(len(blds))
    for b, j, o in zip(gi, rj, ov):
        t = ds.roads[j]["tags"]
        if t.get("tunnel") in PASSAGE or t.get("covered") == "yes" or ds.roads[j].get("H", 0) > 0:
            continue
        tot[b] += o
    drop = tot >= frac * np.maximum(area, 1e-6)
    if drop.any():
        B.R.buildings = [b for k, b in enumerate(blds) if not drop[k]]
        count("buildings", "dropped", int(drop.sum()))
