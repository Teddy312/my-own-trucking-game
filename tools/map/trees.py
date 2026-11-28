"""
Trees per tile (2026-11-28): where the Netherlands has them and how they are spaced there.

  * forest stands (landuse=forest / natural=wood): one stand type per polygon (mixed broadleaf, conifer
    plantation, birch / poplar on wet ground) on a 7.5 m jittered grid, thinned in patches (clearings)
  * street trees: one species per street, every ~11 m on both sides 2.4 m beyond the kerb, on about half
    of the residential / tertiary streets inside residential areas
  * rural avenues (laanbomen): one species per road (oak, lime, poplar; poplars closer), every 8-10 m,
    on ~30 % of the unclassified / tertiary roads outside the towns
  * pollard willows along some ditches in meadows and farmland, every ~7 m on one bank
  * farmyards: a windbreak row along the yard edges plus a few yard trees
  * parks / cemeteries: clumps and solitary trees; gardens: sparse trees between the houses
  * orchards: small trees in rows
  * OSM natural=tree nodes and natural=tree_row lines (after the extract keeps them)
Never on roads (crown clearance), in buildings, water or rail. Returns rows (E, N, species, scale).
Species index = scripts/world/props.gd TREES: oak, lime, poplar, conifer, willow, birch.
"""
import math

import numpy as np
import shapely
from shapely import Point
from shapely.ops import unary_union

OAK, LIME, POPLAR, CONIFER, WILLOW, BIRCH = range(6)
STANDS = [  # (weight, [(species, share)])
    (0.45, [(OAK, 0.45), (LIME, 0.15), (BIRCH, 0.25), (POPLAR, 0.15)]),
    (0.30, [(CONIFER, 0.85), (BIRCH, 0.15)]),
    (0.25, [(BIRCH, 0.45), (POPLAR, 0.30), (WILLOW, 0.10), (OAK, 0.15)]),
]
STREET = [(LIME, 0.5), (OAK, 0.2), (BIRCH, 0.15), (POPLAR, 0.15)]
AVENUE = [(OAK, 0.45), (LIME, 0.25), (POPLAR, 0.30)]
PARK = [(OAK, 0.3), (LIME, 0.25), (WILLOW, 0.15), (BIRCH, 0.15), (CONIFER, 0.15)]
GARDEN = [(BIRCH, 0.35), (CONIFER, 0.25), (LIME, 0.2), (OAK, 0.2)]
FARM = [(OAK, 0.35), (POPLAR, 0.3), (LIME, 0.2), (CONIFER, 0.15)]
STREET_CLS = ("residential", "tertiary", "living_street", "unclassified", "secondary")
AVENUE_CLS = ("unclassified", "tertiary", "secondary")
CAP_FOREST = 5000
CAP_OTHER = 4000


def _h(*v):
    x = 0
    for a in v:
        x = (x * 1000003 + int(round(a * 10.0))) & 0xFFFFFFFF
    x ^= x >> 13
    x = (x * 0x5bd1e995) & 0xFFFFFFFF
    x ^= x >> 15
    return (x & 0xFFFFFF) / float(0x1000000)


def _pick(table, u):
    acc = 0.0
    tot = sum(w for _, w in table)
    for sp, w in table:
        acc += w / tot
        if u <= acc:
            return sp
    return table[-1][0]


def _grid(poly, spacing, rng, cap, jitter=0.42):
    minx, miny, maxx, maxy = poly.bounds
    xs = np.arange(minx + spacing * 0.5, maxx, spacing)
    ys = np.arange(miny + spacing * 0.5, maxy, spacing)
    if len(xs) == 0 or len(ys) == 0:
        return np.zeros((0, 2))
    gx, gy = np.meshgrid(xs, ys)
    pts = np.column_stack([gx.ravel(), gy.ravel()])
    pts += rng.uniform(-spacing * jitter, spacing * jitter, pts.shape)
    pts = pts[shapely.contains_xy(poly, pts[:, 0], pts[:, 1])]
    if len(pts) > cap:
        pts = pts[rng.choice(len(pts), cap, replace=False)]
    return pts


def _along(line, step, start=None):
    L = line.length
    if L < step:
        return np.zeros((0, 2)), np.zeros((0, 2))
    s = np.arange(step / 2 if start is None else start, L - 1.0, step)
    pts = np.array([line.interpolate(x).coords[0] for x in s])
    ahead = np.array([line.interpolate(min(L, x + 1.0)).coords[0] for x in s])
    t = ahead - pts
    t /= np.maximum(np.hypot(t[:, 0], t[:, 1]), 1e-6)[:, None]
    return pts, t


def _noise(p, scale):
    """Smooth-ish 0..1 field for patchy thinning (sum of sines)."""
    x, y = p[:, 0] / scale, p[:, 1] / scale
    return 0.5 + 0.25 * np.sin(x * 1.7 + np.sin(y * 0.9)) + 0.25 * np.sin(y * 1.3 + np.cos(x * 1.1))


def tile_trees(B, tb, land, rng, road_idx, water_u, blds, lu, query, tree_nodes=(), tree_rows=()):
    """B: the builder / tile job (R.roads, road_polys, road_lines, R.trees_src); lu(cls) -> polygons in the tile."""
    roads = B.R.roads
    tbb = tb.buffer(5.0)
    main = {"motorway", "trunk", "primary", "secondary", "motorway_link", "trunk_link", "primary_link"}
    road_polys = [B.road_polys[i] for i in road_idx]
    import shapely as _sh
    crown_cut = unary_union([_sh.make_valid(p.buffer(4.0 if roads[i]["cls"] in main else 2.0, quad_segs=1)).intersection(tbb)
                             for i, p in zip(road_idx, road_polys)]) if len(road_idx) else None
    kerb_cut = unary_union([_sh.make_valid(p.buffer(1.4, quad_segs=1)).intersection(tbb) for p in road_polys]) \
        if len(road_idx) else None
    bld_u = unary_union([b.buffer(2.0, quad_segs=1) for b in blds]) if blds else None
    obst = [g for g in (water_u, bld_u) if g is not None and not g.is_empty]
    obst_u = unary_union(obst) if obst else None
    out = []          # (E, N, species, scale)

    def keep(pts, cut):
        if not len(pts):
            return pts
        ok = shapely.contains_xy(land, pts[:, 0], pts[:, 1]) if not land.is_empty else np.zeros(len(pts), bool)
        for g in (cut, obst_u):
            if g is not None and not g.is_empty:
                ok &= ~shapely.contains_xy(g, pts[:, 0], pts[:, 1])
        return pts[ok]

    def add(pts, species, s0, s1):
        if not len(pts):
            return
        sp = np.full(len(pts), species) if np.isscalar(species) else np.asarray(species)
        sc = rng.uniform(s0, s1, len(pts))
        out.append(np.column_stack([pts, sp, sc]))

    n_forest = 0
    # forests
    for g in query("forest"):
        if n_forest >= CAP_FOREST:
            break
        g = g.intersection(tb)
        if g.is_empty:
            continue
        c = g.representative_point()
        stand = None
        u = _h(c.x, c.y)
        acc = 0.0
        for w, mix in STANDS:
            acc += w
            if u <= acc:
                stand = mix
                break
        stand = stand or STANDS[0][1]
        spacing = 6.5 if stand[0][0] == CONIFER else 7.5
        pts = _grid(g, spacing, rng, CAP_FOREST - n_forest)
        pts = keep(pts, crown_cut)
        if len(pts):
            pts = pts[_noise(pts, 40.0) + rng.uniform(-0.25, 0.25, len(pts)) > 0.32]      # clearings
        if len(pts):
            us = rng.random(len(pts))
            add(pts, [_pick(stand, x) for x in us], 0.8, 1.3)
            n_forest += len(pts)
    n_other = 0

    def room():
        return CAP_OTHER - n_other

    urban = unary_union(list(query("residential"))) if query("residential") else None
    if urban is not None:
        urban = urban.intersection(tbb)
    # street trees and rural avenues
    for i in road_idx:
        if room() <= 0:
            break
        r = roads[i]
        cls = r["cls"]
        if r.get("elev") or r.get("H", 0) != 0 or len(r["c"]) < 2:
            continue
        line = B.road_lines[i] if hasattr(B, "road_lines") and B.road_lines is not None else None
        if line is None:
            continue
        line = line.intersection(tbb)
        if line.is_empty or line.length < 20:
            continue
        mid = line.interpolate(0.5, normalized=True)
        u = _h(r["c"][0][0], r["c"][0][1])
        in_town = urban is not None and not urban.is_empty and urban.contains(mid)
        W = float(r.get("width") or 6.0)
        if in_town and cls in STREET_CLS and u < 0.5:
            sp, step, off, sc = _pick(STREET, _h(u, 3.3)), 11.0 + u * 2.0, W / 2 + 2.4, (0.65, 0.85)
        elif not in_town and cls in AVENUE_CLS and u < 0.3:
            sp = _pick(AVENUE, _h(u, 5.1))
            step, off, sc = (7.0 if sp == POPLAR else 9.0), W / 2 + 2.2, (0.95, 1.2)
        else:
            continue
        both = _h(u, 9.9) < 0.75
        for ln in (line.geoms if hasattr(line, "geoms") else [line]):
            if ln.geom_type != "LineString" or ln.length < step * 2:
                continue
            pts, t = _along(ln, step)
            if not len(pts):
                continue
            nrm = np.column_stack([t[:, 1], -t[:, 0]])
            sides = (1, -1) if both else ((1,) if _h(u, 1.1) < 0.5 else (-1,))
            for sd in sides:
                q = keep(pts + nrm * off * sd, kerb_cut)
                q = q[:max(0, room())]
                add(q, sp, *sc)
                n_other += len(q)
    # pollard willows along ditches in the countryside
    for g, area in ((w[0], w[2]) for w in getattr(B, "_tile_water", [])):
        if room() <= 0:
            break
        if area > 6000 or g.is_empty:
            continue
        c = g.representative_point()
        if _h(c.x, c.y, 2.0) > 0.18 or (urban is not None and not urban.is_empty and urban.contains(c)):
            continue
        for ring in ([p.exterior for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon"]):
            pts, t = _along(ring, 7.0)
            if not len(pts):
                continue
            nrm = np.column_stack([t[:, 1], -t[:, 0]])
            q = pts + nrm * 1.2
            q = q[shapely.contains_xy(g.buffer(2.0), q[:, 0], q[:, 1]) & ~shapely.contains_xy(g, q[:, 0], q[:, 1])]
            q = q[np.arange(len(q)) % 2 == 0] if len(q) > 40 else q
            q = keep(q, crown_cut)[:max(0, room())]
            add(q, WILLOW, 0.75, 1.0)
            n_other += len(q)
    # farmyards: windbreak row + yard trees
    for g in query("farmyard"):
        if room() <= 0:
            break
        g = g.intersection(tb)
        if g.is_empty:
            continue
        c = g.representative_point()
        sp = _pick(FARM, _h(c.x, c.y))
        for p in getattr(g, "geoms", [g]):
            if p.geom_type != "Polygon":
                continue
            pts, t = _along(p.exterior, 6.0 if sp == POPLAR else 8.0)
            if not len(pts):
                continue
            nrm = np.column_stack([t[:, 1], -t[:, 0]])
            # windbreak on the west / south-west sides (prevailing wind): edges whose outward normal points there
            q = pts + nrm * 1.5
            outward = ~shapely.contains_xy(p, q[:, 0], q[:, 1])
            nn = np.where(outward[:, None], nrm, -nrm)
            sel = (nn[:, 0] < -0.3) | (nn[:, 1] < -0.6)
            q = keep(pts[sel] - nn[sel] * 1.5, kerb_cut)[:max(0, room())]
            add(q, sp, 0.9, 1.25)
            n_other += len(q)
            q = keep(_grid(p, 25.0, rng, 6), kerb_cut)[:max(0, room())]
            add(q, [_pick(FARM, x) for x in rng.random(len(q))], 0.8, 1.2)
            n_other += len(q)
    # parks, cemeteries: clumps; gardens: sparse
    for cls, spacing, thr, mix, sc in (("park", 10.0, 0.52, PARK, (0.8, 1.25)), ("cemetery", 12.0, 0.45, PARK, (0.8, 1.2)),
                                        ("residential", 20.0, 0.0, GARDEN, (0.55, 0.9)),
                                        ("orchard", 5.0, -1.0, [(OAK, 1.0)], (0.32, 0.42))):
        for g in query(cls):
            if room() <= 0:
                break
            g = g.intersection(tb)
            if g.is_empty:
                continue
            pts = _grid(g, spacing, rng, room(), jitter=0.2 if cls == "orchard" else 0.45)
            if cls == "residential" and len(pts):
                pts = pts[rng.random(len(pts)) < 0.4]
            elif thr > -1.0 and len(pts):
                pts = pts[_noise(pts, 35.0) + rng.uniform(-0.2, 0.2, len(pts)) > thr]
            pts = keep(pts, crown_cut if cls != "residential" else kerb_cut)
            add(pts, [_pick(mix, x) for x in rng.random(len(pts))], *sc)
            n_other += len(pts)
    # mapped trees
    if len(tree_nodes):
        tn = np.asarray([(e, n) for e, n, _ in tree_nodes], float).reshape(-1, 2)
        tags = [t for _, _, t in tree_nodes]
        ok = shapely.contains_xy(tb, tn[:, 0], tn[:, 1])
        sp = []
        for t in tags:
            g_ = (t.get("genus") or "").lower()
            lt = t.get("leaf_type")
            sp.append(OAK if g_.startswith("quercus") else LIME if g_.startswith("tilia") else
                      POPLAR if g_.startswith("populus") else WILLOW if g_.startswith("salix") else
                      BIRCH if g_.startswith("betula") else CONIFER if lt == "needleleaved" else
                      _pick(STREET, _h(len(t), 1.0)))
        sp = np.asarray(sp)[ok]
        q = tn[ok]
        if len(q):
            ok2 = ~shapely.contains_xy(kerb_cut, q[:, 0], q[:, 1]) if kerb_cut is not None else np.ones(len(q), bool)
            add(q[ok2], sp[ok2], 0.8, 1.15)
    for ln in tree_rows:
        g = ln.intersection(tb)
        if g.is_empty:
            continue
        for part in getattr(g, "geoms", [g]):
            if part.geom_type != "LineString":
                continue
            pts, _ = _along(part, 8.0)
            pts = keep(pts, kerb_cut)
            add(pts, _pick(AVENUE, _h(part.length, 2.0)), 0.9, 1.2)
    if not out:
        return np.zeros((0, 4))
    return np.concatenate(out)
