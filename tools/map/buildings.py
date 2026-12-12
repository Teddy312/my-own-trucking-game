"""
Buildings vs roads, water and each other (one rule: at ground level the road wins).

OSM footprints and the generator's roads don't agree: the rulebook widens roads (lane widths,
shoulders, corner fillets, swept-path paving, carriageway separation) beyond what OSM drew, some
outlines are mapped twice or overlap their neighbours, and some lie over water. resolve(B) runs in
Builder.__init__ right after the drive space is built (before _fit_buildings_under_bridges and the
roof pass) and decides per building:

  lifted   the building is tagged as standing above the ground (layer >= 1, building:min_level >= 1,
           min_height, building=bridge: skybridges, stores on stilts over their car park) and a road
           really passes under it (its centre line crosses the footprint >= PASS_MIN m): the base is
           raised to that road's surface + its free height (rulebook); the top stays (at least
           LIFT_MIN_H above the base). min_height / min_level alone also raise the base (no road needed).
  capped   a road runs on top of it (its surface >= ON_TOP above the building's ground: roof / deck
           parking mapped without levels): the building's top is held 0.25 m below that road
  kept     the road passes through it as tunnel=building_passage / covered=yes, or runs over it on a
           bridge (cut to fit by _fit_buildings_under_bridges)
  trimmed  footprint minus (road surfaces + KERB m) of the at-grade motor roads it clashes with
           (drive space: overlap within the building's height band); pieces thinner than THIN m or
           smaller than MIN_AREA m2 go
  dropped  less than KEEP_FRAC of the footprint is left (it was mostly on the road)
Then water (footprint minus water areas that aren't piers/quays; houseboats exempt), then overlaps
between buildings: the bigger building wins, the smaller is trimmed by it (a smaller one inside a
bigger, lower one by >= 2 m is a tower on a podium and both stay). Finally every footprint is cut into
hole-free pieces (tile section 9 / the game only take an exterior ring).

meta (5th element of the style tuple, from meta_of at load time): oid, b (building=), layer,
minh (min_height), minlv (building:min_level); resolve adds base_abs (absolute base height, NAP)
on lifted pieces and top_abs (absolute top) on capped ones. Counts land in `stats` and are printed by resolve.
"""
import os
from collections import Counter

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union, split

import drivespace

KERB = 0.5            # m kept clear between a road surface and a trimmed wall
THIN = 1.5            # m: pieces narrower than this (2 x area / perimeter) are dropped
MIN_AREA = 6.0        # m2
KEEP_FRAC = 0.4       # less than this share of the footprint left -> the whole building goes
MIN_CUT = 0.3         # m2 of overlap below which a building is left alone
ON_TOP = 2.5         # m: a road surface this far above the building's ground runs on top of it (roof parking)
PASS_MIN = 3.0        # m of road centre line inside the footprint for "the road passes under it"
LIFT_MIN_H = 3.0      # m: a lifted building is at least this tall
LEVEL_H = 3.0         # m per building:min_level
OVERLAP_MIN = 1.0     # m2 of building-on-building overlap that counts
TOWER_DH = 2.0        # m: a smaller building that much taller than the one it stands in = tower on a podium
EXEMPT_WATER = ("houseboat", "floating_home", "boathouse", "pontoon")

stats = Counter()
where = []            # (what, e, n) for the build log / debugging


def _num(s):
    if s is None:
        return None
    try:
        return float(str(s).split(";")[0].replace(",", ".").split()[0])
    except (ValueError, IndexError):
        return None


def meta_of(oid, t):
    """The tags resolve() needs, kept per building at load time."""
    m = {"oid": int(oid), "b": t.get("building", "yes")}
    lay = _num(t.get("layer"))
    if lay:
        m["layer"] = lay
    mh = _num(t.get("min_height"))
    if mh and mh > 0:
        m["minh"] = mh
    ml = _num(t.get("building:min_level"))
    if ml is None:
        ml = _num(t.get("min_level"))
    if ml and ml > 0:
        m["minlv"] = ml
    if t.get("floating") == "yes":
        m["floating"] = True
    return m


def _meta(b):
    st = b[3]
    return st[4] if len(st) > 4 and isinstance(st[4], dict) else {}


def elevated(m):
    """Tagged as (partly) above the ground: may span a road."""
    return (m.get("layer", 0) >= 1 or m.get("minlv", 0) >= 1 or m.get("minh", 0) >= 2.0
            or m.get("b") == "bridge")


def width_ok(p):
    return p.area >= MIN_AREA and 2.0 * p.area / max(p.length, 1e-6) >= THIN


def pieces(g):
    """Polygons of g that are big and wide enough to stay a building."""
    out = []
    for q in _polys(g):
        if width_ok(q):
            out.append(q)
    return out


def _polys(g):
    if g is None or g.is_empty:
        return []
    if isinstance(g, Polygon):
        return [g]
    if hasattr(g, "geoms"):
        out = []
        for x in g.geoms:
            out.extend(_polys(x))
        return out
    return []


def hole_free(p, depth=0):
    """p cut into pieces without holes (a cut through each hole's middle, across the shorter side)."""
    if not len(p.interiors) or depth > 12:
        return [Polygon(p.exterior)] if len(p.interiors) else [p]
    h = Polygon(p.interiors[0])
    c = h.representative_point()
    x0, y0, x1, y1 = p.bounds
    hx0, hy0, hx1, hy1 = h.bounds
    if (hx1 - hx0) >= (hy1 - hy0):        # wide hole: cut north-south through it
        cut = LineString([(c.x, y0 - 1), (c.x, y1 + 1)])
    else:
        cut = LineString([(x0 - 1, c.y), (x1 + 1, c.y)])
    try:
        parts = _polys(split(p, cut))
    except Exception:
        parts = []
    if len(parts) < 2:                     # split failed: cut with two half boxes
        if (hx1 - hx0) >= (hy1 - hy0):
            halves = [box(x0 - 1, y0 - 1, c.x, y1 + 1), box(c.x, y0 - 1, x1 + 1, y1 + 1)]
        else:
            halves = [box(x0 - 1, y0 - 1, x1 + 1, c.y), box(x0 - 1, c.y, x1 + 1, y1 + 1)]
        parts = [q for hb in halves for q in _polys(p.intersection(hb))]
    out = []
    for q in parts:
        if q.area >= 0.5:
            out.extend(hole_free(q, depth + 1))
    return out


def _with(b, poly, **meta):
    """Building tuple b with a new footprint (and meta changes, on a copy of the shared dict)."""
    st = b[3]
    if meta:
        m = dict(_meta(b))
        m.update(meta)
        st = tuple(st[:4]) + (m,)
    return (shapely.orient_polygons(poly), b[1], b[2], st)


def resolve(B):
    """See the module docstring. B.R.buildings: (polygon, height, colour, (kind, roof, levels, rh, meta))."""
    stats.clear()
    where.clear()
    blds = B.R.buildings
    if not blds:
        return
    import patches
    rm_c, rm_ids = patches.circles(getattr(B, "P", None), "building")
    if rm_c or rm_ids:
        # removed in the map editor (data/map_patches.json): by OSM id or centroid in a circle
        keep = []
        for b in blds:
            oid = _meta(b).get("oid")
            c = b[0].centroid
            if (oid is not None and int(oid) in rm_ids) or patches.in_circles(rm_c, c.x, c.y):
                continue
            keep.append(b)
        stats["removed in the map editor"] += len(blds) - len(keep)
        blds[:] = keep
        if not blds:
            return
    ds = B.ds
    roads = B.R.roads
    n0 = len(blds)
    polys = np.array([b[0] for b in blds], dtype=object)
    cen = shapely.get_coordinates(shapely.centroid(polys))
    g = B.T.raster(cen[:, 0], cen[:, 1])
    top = g + np.array([float(b[1]) for b in blds])
    metas = [_meta(b) for b in blds]

    # ---- roads (drive space of at-grade motor roads in the building's height band)
    gi, rj, ov, hmin, hmax = ds.clash_many(polys, g - 0.3, top, kinds=(drivespace.MOTOR,))
    hits = {}
    for b_idx, j, o, lo, hi in zip(gi.tolist(), rj.tolist(), ov.tolist(), hmin.tolist(), hmax.tolist()):
        hits.setdefault(b_idx, []).append((j, o, lo, hi))
    out = []
    hist = Counter()
    for k, b in enumerate(blds):
        m = metas[k]
        base_abs = None
        if m.get("minh") or m.get("minlv"):
            base_abs = float(g[k]) + max(m.get("minh", 0.0), m.get("minlv", 0.0) * LEVEL_H)
        hk = hits.get(k)
        if not hk:
            if base_abs is not None:
                out.append(_with(b, b[0], base_abs=base_abs))
                stats["lifted (min_height / min_level)"] += 1
            else:
                out.append(b)
            continue
        poly = b[0]
        tot = sum(o for _, o, _, _ in hk)
        hist["< 1 m2" if tot < 1 else "1-5 m2" if tot < 5 else "5-20 m2" if tot < 20 else
             "20-100 m2" if tot < 100 else ">= 100 m2"] += 1
        cut, under, exempt, deck = [], [], False, []
        gk = float(g[k])
        for j, o, lo, hi in hk:
            r = roads[j]
            t = r["tags"]
            if t.get("tunnel") in drivespace.PASSAGE or t.get("covered") == "yes" or r.get("H", 0) > 0:
                exempt = True       # passes through / under it, or a deck over it: fitted elsewhere
                continue
            if lo > gk + ON_TOP:
                deck.append(lo)     # the road runs on top of it (roof / deck parking): it carries the road
                continue
            if elevated(m):
                ln = LineString(r["c"]).intersection(poly).length
                if ln >= PASS_MIN:
                    fh = float(ds.free[ds.pos[j]]) if j in ds.pos else 4.5
                    under.append(hi + fh)
                    continue
            cut.append(j)
        if m.get("layer", 0) <= -1 and cut and not under:
            stats["dropped (underground, layer < 0, under a road)"] += 1
            continue
        if deck:
            top_abs = min(deck) - 0.25
            if top_abs - gk < 2.5:
                stats["dropped (under a road on top of it)"] += 1
                continue
            b = _with(b, poly, top_abs=top_abs)
            stats["capped under a road on top (roof / deck parking)"] += 1
            where.append(("capped", round(cen[k, 0], 1), round(cen[k, 1], 1)))
            if not cut and not under:
                out.append(b)
                continue
        if under:
            base = max(under + ([base_abs] if base_abs is not None else []))
            out_b = _with(b, poly, base_abs=base)
            if not cut:
                out.append(out_b)
                stats["lifted over a road"] += 1
                where.append(("lifted", round(cen[k, 0], 1), round(cen[k, 1], 1)))
                continue
            b = out_b
        elif base_abs is not None:
            b = _with(b, poly, base_abs=base_abs)
        if not cut:
            out.append(b)
            stats["kept (passage / covered / bridge over it)" if exempt else "kept"] += 1
            continue
        cg = unary_union([B.road_polys[j] for j in cut]).buffer(KERB, quad_segs=2)
        if poly.intersection(cg).area < MIN_CUT:
            out.append(b)
            stats["kept (only touches)"] += 1
            continue
        rem = pieces(poly.difference(cg))
        left = sum(q.area for q in rem)
        if left < KEEP_FRAC * poly.area:
            stats["dropped (mostly on the road)" if width_ok(poly) and poly.area >= 20 else
                  "dropped (small shed / thin outline at the road)"] += 1
            where.append(("dropped road", round(cen[k, 0], 1), round(cen[k, 1], 1)))
            continue
        stats["trimmed by a road"] += 1
        stats["trimmed m2"] += poly.area - left
        where.append(("trimmed road", round(cen[k, 0], 1), round(cen[k, 1], 1)))
        out.extend(_with(b, q) for q in rem)
    if hist:
        print("  buildings on at-grade roads (drive space, by overlap): "
              + ", ".join(f"{k} {hist[k]:,}" for k in ("< 1 m2", "1-5 m2", "5-20 m2", "20-100 m2", ">= 100 m2")
                          if hist[k]), flush=True)

    # ---- water (not piers / quays; houseboats float)
    out = _trim_water(B, out)
    # ---- each other
    out = _overlaps(B, out)
    # ---- hole-free pieces
    final = []
    for b in out:
        if len(b[0].interiors):
            ps = [q for q in hole_free(b[0]) if q.area >= MIN_AREA]
            stats["split (courtyards)"] += 1
            final.extend(_with(b, q) for q in ps)
        else:
            final.append(b)
    B.R.buildings = final
    print(f"  buildings vs roads/water/buildings: {n0:,} -> {len(final):,}; "
          + ", ".join(f"{k} {v:,.0f}" for k, v in sorted(stats.items())), flush=True)
    path = os.environ.get("NLMAP_BUILDINGS_WHERE")
    if path:
        import json
        with open(path, "w") as f:
            json.dump(where, f)


def _trim_water(B, blds):
    if not blds or not getattr(B, "water_geoms", None):
        return blds
    polys = np.array([b[0] for b in blds], dtype=object)
    bi, wi = B.water_tree.query(polys, predicate="intersects")
    if not len(bi):
        return blds
    land = getattr(B, "extra_tree_geoms", None)
    if land is None:
        land = B.R.land_extra
    land_tree = shapely.STRtree(land) if land else None
    by = {}
    for b_idx, w_idx in zip(bi.tolist(), wi.tolist()):
        by.setdefault(b_idx, []).append(w_idx)
    out = []
    for k, b in enumerate(blds):
        ws = by.get(k)
        m = _meta(b)
        if not ws or m.get("b") in EXEMPT_WATER or m.get("floating"):
            out.append(b)
            continue
        poly = b[0]
        wg = unary_union([B.water_geoms[w] for w in ws]).intersection(poly)
        if land_tree is not None and not wg.is_empty:
            ls = land_tree.query(poly, predicate="intersects")
            if len(ls):
                wg = wg.difference(unary_union([land[x] for x in ls]))
        if wg.is_empty or wg.area < 2.0:
            out.append(b)
            continue
        rem = pieces(poly.difference(wg))
        left = sum(q.area for q in rem)
        c = poly.centroid
        if left < KEEP_FRAC * poly.area:
            stats["dropped (mostly on water)"] += 1
            where.append(("dropped water", round(c.x, 1), round(c.y, 1)))
            continue
        stats["trimmed by water"] += 1
        where.append(("trimmed water", round(c.x, 1), round(c.y, 1)))
        out.extend(_with(b, q) for q in rem)
    return out


def overlap_pairs(polys, min_area, chunk=40000):
    """(i, j, overlap area) of footprints overlapping by >= min_area m2, i < j (in chunks: memory)."""
    tree = shapely.STRtree(polys)
    A, C, V = [], [], []
    for k0 in range(0, len(polys), chunk):
        a, c = tree.query(polys[k0:k0 + chunk], predicate="intersects")
        a = a + k0
        sel = a < c
        a, c = a[sel], c[sel]
        if not len(a):
            continue
        # touching neighbours (terraces) share walls: skip pairs whose interiors don't meet
        sel = ~shapely.touches(polys[a], polys[c])
        a, c = a[sel], c[sel]
        if not len(a):
            continue
        v = shapely.area(shapely.intersection(polys[a], polys[c]))
        sel = v >= min_area
        A.append(a[sel]); C.append(c[sel]); V.append(v[sel])
    if not A:
        return np.zeros(0, int), np.zeros(0, int), np.zeros(0)
    return np.concatenate(A), np.concatenate(C), np.concatenate(V)


def _overlaps(B, blds):
    """Bigger building wins; the smaller is trimmed by it or dropped (towers on podiums stay)."""
    if len(blds) < 2:
        return blds
    polys = np.array([b[0] for b in blds], dtype=object)
    a, c, inter = overlap_pairs(polys, OVERLAP_MIN)
    if not len(a):
        return blds
    area = shapely.area(polys)
    cen = shapely.get_coordinates(shapely.centroid(polys))
    g = B.T.raster(cen[:, 0], cen[:, 1])
    topv = g + np.array([float(b[1]) for b in blds])
    elev = np.array(["base_abs" in _meta(b) for b in blds])
    losers = {}
    for x, y, ar in zip(a.tolist(), c.tolist(), inter.tolist()):
        big, small = (x, y) if (area[x], -x) > (area[y], -y) else (y, x)
        if elev[big] != elev[small]:
            continue           # a skybridge / deck building meets the buildings it joins
        if ar >= 0.9 * area[small] and topv[small] > topv[big] + TOWER_DH:
            stats["kept (tower on a podium)"] += 1
            continue
        losers.setdefault(small, []).append(big)
    if not losers:
        return blds
    cur = list(polys)
    dropped = set()
    for k in sorted(losers, key=lambda i: -area[i]):       # bigger losers first: their trimmed shape counts
        wins = [cur[j] for j in losers[k] if j not in dropped]
        if not wins:
            continue
        poly = cur[k]
        rem = pieces(poly.difference(unary_union(wins)))
        left = sum(q.area for q in rem)
        if left < KEEP_FRAC * area[k]:
            dropped.add(k)
            stats["dropped (inside another building)"] += 1
            where.append(("dropped building", round(cen[k, 0], 1), round(cen[k, 1], 1)))
            continue
        stats["trimmed by another building"] += 1
        cur[k] = unary_union(rem) if len(rem) > 1 else rem[0]
    out = []
    for k, b in enumerate(blds):
        if k in dropped:
            continue
        if cur[k] is polys[k]:
            out.append(b)
        else:
            out.extend(_with(b, q) for q in _polys(cur[k]))
    return out


def dump(B, path):
    """Debug (NLMAP_DUMP_BUILDINGS): what resolve() needs, for offline replays (see replay())."""
    import pickle
    keep = ("c", "s", "h", "cls", "tags", "line", "pred", "succ", "H", "elev", "rel", "width")
    with open(path, "wb") as f:
        pickle.dump({"buildings": B.R.buildings,
                     "roads": [{k: r[k] for k in keep if k in r} for r in B.R.roads],
                     "road_polys": B.road_polys, "water_geoms": B.water_geoms,
                     "land_extra": B.R.land_extra}, f, protocol=5)
    print(f"  buildings dump -> {path}", flush=True)


def replay(path, ahn_dir):
    """Offline: rebuild a minimal Builder from a dump and run resolve() (returns it)."""
    import pickle
    from types import SimpleNamespace
    from terrain import Terrain
    d = pickle.load(open(path, "rb"))
    R = SimpleNamespace(buildings=d["buildings"], roads=d["roads"], land_extra=d["land_extra"])
    B = SimpleNamespace(R=R, road_polys=d["road_polys"], water_geoms=d["water_geoms"],
                        water_tree=shapely.STRtree(d["water_geoms"]), T=Terrain(ahn_dir))
    B.ds = drivespace.DriveSpace(B)
    B.buildings0 = list(R.buildings)
    resolve(B)
    return B
