"""
Junction templates (road rulebook, data/road_rules.json "junctions" + per-class corner_radius).

OpenStreetMap only says which roads meet and how (roundabout, traffic signals); these functions add
the standard parts a Dutch junction has, sized by the rulebook:

  snap_roundabouts(roads)  before the roads are densified: a roundabout ring mapped as a rough
                           polygon becomes a true circle (and the roads joining it follow its nodes).
  aprons(rings, ...)       paved truck apron (overrijdbare rand) inside each ring, around the island.
  find(...)                every at-grade junction of drivable roads: its legs (road, direction,
                           bearing) and its type: roundabout entry, signalised, priority.
  corners(...)             rounded kerbs between neighbouring legs (corner_radius of the bigger road),
                           so trucks can turn; added to the bigger road's surface.
  marks(...)               give-way triangles (haaientanden) on minor approaches and roundabout
                           entries, stop lines at traffic lights.

Every template use is counted in the rulebook log (rules.note), so the build prints how many
junctions got which template, and odd ones (roundabouts outside the size range) are listed.
"""
import math
from collections import defaultdict

import numpy as np
import shapely
from shapely import LineString, Point, Polygon

import rules

SLOW = ("cycleway", "footway", "path", "steps", "pedestrian", "bridleway", "track")


def _J():
    return rules.data().get("junctions", {})


def _key(p):
    return (round(p[0], 2), round(p[1], 2))


# ---------------------------------------------------------------- roundabouts
def _fit_circle(P):
    """Least-squares circle (algebraic fit): centre, radius, max distance of P from it."""
    x, y = P[:, 0], P[:, 1]
    A = np.column_stack([x, y, np.ones(len(P))])
    b = x * x + y * y
    sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    cx, cy = sol[0] / 2, sol[1] / 2
    r = math.sqrt(max(sol[2] + cx * cx + cy * cy, 0.0))
    d = np.abs(np.hypot(x - cx, y - cy) - r)
    return (cx, cy), r, float(d.max())


def snap_roundabouts(roads):
    """Make roundabout rings true circles. Ways tagged junction=roundabout are grouped by shared
    nodes; a group whose nodes lie within fit_tolerance of a circle (radius 6..40 m) is moved onto
    it, and every other road's nodes at those places move with them (so approaches stay joined).
    Returns [(centre, radius, ring road indices)]."""
    tol = float(_J().get("roundabout", {}).get("fit_tolerance", 4.0))
    ring = [i for i, r in enumerate(roads) if r["tags"].get("junction") in ("roundabout", "circular")]
    # group by shared end nodes
    parent = {i: i for i in ring}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    at = defaultdict(list)
    for i in ring:
        co = roads[i]["line"].coords
        at[_key(co[0])].append(i)
        at[_key(co[-1])].append(i)
    for ids in at.values():
        for j in ids[1:]:
            parent[find(j)] = find(ids[0])
    groups = defaultdict(list)
    for i in ring:
        groups[find(i)].append(i)
    out = []
    moved = {}
    for ids in groups.values():
        P = np.array([p for i in ids for p in roads[i]["line"].coords])
        if len(P) < 5:
            continue
        (cx, cy), rad, err = _fit_circle(P)
        if not (6.0 <= rad <= 40.0) or err > tol:
            rules.note("roundabout", "template", "not circular, kept as mapped")
            continue
        for p in P:
            v = np.array(p) - (cx, cy)
            L = float(np.hypot(*v))
            if L > 1e-6:
                moved[_key(p)] = (cx + v[0] / L * rad, cy + v[1] / L * rad)
        out.append(((cx, cy), rad, ids))
        dia = 2 * rad + max(roads[i]["width"] for i in ids)         # inscribed (outer kerb) diameter
        lo, hi = (_J().get("roundabout", {}).get("inscribed_diameter", {}).get(k) for k in ("min", "max"))
        rules.note("roundabout", "template", "made circular",
                   (cx, cy) if (lo and dia < lo) or (hi and dia > hi) else None,
                   f"roundabout {dia:.0f} m across, rulebook {lo}-{hi} m", roads[ids[0]]["id"])
    # move the ring nodes, and the same nodes on every road that shares them
    if moved:
        for r in roads:
            co = list(r["line"].coords)
            changed = False
            for k, p in enumerate(co):
                q = moved.get(_key(p))
                if q is not None:
                    co[k] = q
                    changed = True
            if changed:
                r["line"] = LineString(co)
    return out


def aprons(rings, roads):
    """Paved truck apron inside each circular ring: an annulus from the ring's inner edge inwards."""
    w = float(_J().get("roundabout", {}).get("apron_width", {}).get("normal", 2.0))
    polys = []
    for (cx, cy), rad, ids in rings:
        half = max(roads[i]["width"] for i in ids) / 2
        r_in = rad - half
        if r_in - w < 2.0:
            continue
        c = Point(cx, cy)
        polys.append(c.buffer(r_in + 0.05, quad_segs=16).difference(c.buffer(r_in - w, quad_segs=16)))
    return polys


# ---------------------------------------------------------------- junctions
def _leg_dir(c, from_start):
    """Unit direction away from the junction, ~10 m along the leg."""
    s = np.r_[0.0, np.cumsum(np.hypot(*np.diff(c, axis=0).T))]
    if from_start:
        p = np.array([np.interp(min(10.0, s[-1]), s, c[:, 0]), np.interp(min(10.0, s[-1]), s, c[:, 1])])
        v = p - c[0]
    else:
        q = max(0.0, s[-1] - 10.0)
        p = np.array([np.interp(q, s, c[:, 0]), np.interp(q, s, c[:, 1])])
        v = p - c[-1]
    L = float(np.hypot(*v))
    return v / L if L > 1e-6 else np.array([1.0, 0.0])


def find(roads, rank, signals):
    """At-grade junctions of drivable roads. Returns [{p, legs, type}], legs = [(road, at_start,
    dir away, bearing)] (a road passing through gives two legs)."""
    nodes = defaultdict(list)
    for i, r in enumerate(roads):
        if r["tags"].get("highway") in SLOW or len(r["c"]) < 2 or r.get("elev") or r.get("H", 0) != 0:
            continue
        co = r["line"].coords
        for k, p in enumerate(co):
            nodes[_key(p)].append((i, k, len(co)))
    sig_tree = shapely.STRtree([Point(p) for p in signals]) if signals else None
    search = float(_J().get("signal_search", 30.0))
    out = []
    for p, hits in nodes.items():
        ends = sum(1 for _, k, n in hits if k in (0, n - 1))
        through = sum(1 for _, k, n in hits if 0 < k < n - 1)
        if len({i for i, _, _ in hits}) < 2 or (ends + 2 * through) < 3:
            continue                     # just two pieces of the same road joined
        legs = []
        for i, k, n in hits:
            c = roads[i]["c"]
            if k == 0:
                legs.append((i, True))
            elif k == n - 1:
                legs.append((i, False))
            else:
                # passes through: split its densified line at the node
                s = roads[i]["s"]
                j = int(np.argmin(np.hypot(c[:, 0] - p[0], c[:, 1] - p[1])))
                legs.append((i, ("mid", j, True)))
                legs.append((i, ("mid", j, False)))
        L = []
        for i, at in legs:
            c = roads[i]["c"]
            if isinstance(at, tuple):
                _, j, fwd = at
                part = c[j:] if fwd else c[: j + 1]
                if len(part) < 2:
                    continue
                d = _leg_dir(part, fwd)
                L.append({"road": i, "mid": j, "fwd": fwd, "dir": d})
            else:
                d = _leg_dir(c, at)
                L.append({"road": i, "start": at, "dir": d})
        for g in L:
            g["bearing"] = math.atan2(g["dir"][0], g["dir"][1])
        L.sort(key=lambda g: g["bearing"])
        kinds = {roads[g["road"]]["tags"].get("junction") for g in L}
        if kinds & {"roundabout", "circular"}:
            typ = "roundabout"
        elif sig_tree is not None and len(sig_tree.query(Point(p).buffer(search))):
            typ = "signals"
        else:
            typ = "priority"
        top = max(rank.get(roads[g["road"]]["cls"], 0) for g in L)
        for g in L:
            g["major"] = rank.get(roads[g["road"]]["cls"], 0) == top
        out.append({"p": p, "legs": L, "type": typ})
    return out


def corners(junctions, roads, road_polys, buildings=()):
    """Round the kerbs between neighbouring legs of each at-grade junction: a closing (grow by R,
    shrink by R) of the two legs' surfaces, kept inside the wedge between them, is added to the
    surface of the bigger road. Neighbouring legs closer than min_leg_angle (two halves of a dual
    carriageway) are left alone, so medians aren't paved over."""
    min_ang = math.radians(float(_J().get("min_leg_angle", 20.0)))
    btree = shapely.STRtree(list(buildings)) if len(buildings) else None
    add = defaultdict(list)
    n_done = 0
    for J in junctions:
        L = J["legs"]
        if len(L) < 2 or J["type"] == "roundabout":
            continue
        px, py = J["p"]
        for a, b in zip(L, L[1:] + L[:1]):
            ang = (b["bearing"] - a["bearing"]) % (2 * math.pi)
            if ang < min_ang or ang > math.pi - math.radians(10.0):
                continue                       # nearly parallel / straight on: no corner
            ra, rb = roads[a["road"]], roads[b["road"]]
            R = max(rules.normal(ra["cls"], "corner_radius", 0.0), rules.normal(rb["cls"], "corner_radius", 0.0))
            if R < 1.0:
                continue
            reach = max(ra["width"], rb["width"]) / 2 + R * 2.0
            wedge = Polygon([(px, py),
                             (px + a["dir"][0] * reach * 1.5, py + a["dir"][1] * reach * 1.5),
                             (px + (a["dir"][0] + b["dir"][0]) * reach, py + (a["dir"][1] + b["dir"][1]) * reach),
                             (px + b["dir"][0] * reach * 1.5, py + b["dir"][1] * reach * 1.5)])
            disk = Point(px, py).buffer(reach, quad_segs=8)
            area = disk.intersection(wedge)
            if area.is_empty:
                continue
            U = road_polys[a["road"]].intersection(disk).union(road_polys[b["road"]].intersection(disk))
            closed = U.buffer(R, quad_segs=6).buffer(-R, quad_segs=6)
            fill = closed.difference(U).intersection(area)
            if btree is not None and not fill.is_empty:
                hit = btree.query(fill, predicate="intersects")
                if len(hit):                   # a corner never cuts into a building (town streets)
                    fill = fill.difference(shapely.union_all([btree.geometries[k] for k in hit]).buffer(0.5))
            if fill.is_empty or fill.area < 0.5:
                continue
            big = a["road"] if rules.normal(ra["cls"], "corner_radius", 0) >= rules.normal(rb["cls"], "corner_radius", 0) else b["road"]
            add[big].append(fill)
            n_done += 1
    for i, fills in add.items():
        road_polys[i] = shapely.make_valid(shapely.union_all([road_polys[i]] + fills))
    rules.log_counts[("junction", "corners", "rounded")] += n_done
    return n_done


def _leg_point(r, g, d):
    """(point, unit direction towards the junction, s on the road) at distance d from the junction."""
    c, s = r["c"], r["s"]
    if "mid" in g:
        s0 = s[g["mid"]]
        sp = s0 + d if g["fwd"] else s0 - d
        towards = -1.0 if g["fwd"] else 1.0
    elif g["start"]:
        sp, towards = d, -1.0
    else:
        sp, towards = s[-1] - d, 1.0
    sp = float(np.clip(sp, 0.0, s[-1]))
    p = np.array([np.interp(sp, s, c[:, 0]), np.interp(sp, s, c[:, 1])])
    k = int(np.clip(np.searchsorted(s, sp), 1, len(c) - 1))
    t = c[k] - c[k - 1]
    t = t / max(float(np.hypot(*t)), 1e-6) * towards
    return p, t, sp


def _inbound(r, g):
    """Does traffic on this leg drive towards the junction?"""
    if not r["oneway"]:
        return True
    rev = r["tags"].get("oneway") == "-1"
    if "mid" in g:
        towards_end = not g["fwd"]
    else:
        towards_end = not g["start"]
    return towards_end != rev


def marks(junctions, roads, road_polys, mark_z):
    """Give-way triangles across the inbound lanes of minor approaches (priority junctions) and of
    every roundabout entry; a stop line at signalised junctions. Returns quads (N, 4, 3)."""
    T = _J().get("give_way_teeth", {})
    base, hgt, gap, back = (float(T.get(k, v)) for k, v in (("base", 0.5), ("height", 0.7), ("gap", 0.3), ("back", 1.0)))
    S = _J().get("stop_line", {})
    sw, sback = float(S.get("width", 0.3)), float(S.get("back", 1.5))
    quads = []
    n_teeth = n_stop = 0
    for J in junctions:
        legs = J["legs"]
        for g in legs:
            r = roads[g["road"]]
            if J["type"] == "roundabout":
                if r["tags"].get("junction") in ("roundabout", "circular"):
                    continue                     # the ring itself has priority
            elif J["type"] == "priority":
                if g["major"]:
                    continue
            if not _inbound(r, g) or r["cls"] in ("service",) and J["type"] != "roundabout":
                continue
            # where the leg leaves the other roads' surfaces at this junction
            others = [road_polys[h["road"]] for h in legs if h["road"] != g["road"]]
            if not others:
                continue
            U = shapely.union_all(others)
            d = 1.0
            while d < 40.0:
                p, t, sp = _leg_point(r, g, d)
                if not U.contains(Point(p)):
                    break
                d += 1.0
            if d >= 40.0:
                continue
            d += back if J["type"] != "signals" else sback
            p, t, sp = _leg_point(r, g, d)
            nrm = np.array([t[1], -t[0]])            # right of the driving direction
            half = r["width"] / 2
            # inbound part: right half of a two-way road, all of a one-way road
            lo, hi = (0.0, half) if not r["oneway"] else (-half, half)
            lo += 0.3
            hi -= 0.3
            z = float(np.interp(sp, r["s"], r["h"])) + mark_z
            if J["type"] == "signals":
                a, b = p + nrm * lo, p + nrm * hi
                quads.append([[*(a - t * sw / 2), z], [*(b - t * sw / 2), z], [*(b + t * sw / 2), z], [*(a + t * sw / 2), z]])
                n_stop += 1
            else:
                x = lo
                while x + base <= hi + 1e-6:
                    p0 = p + nrm * x
                    p1 = p + nrm * (x + base)
                    apex = p + nrm * (x + base / 2) - t * hgt      # points at the approaching driver
                    quads.append([[*p0, z], [*p1, z], [*apex, z], [*apex, z]])
                    x += base + gap
                n_teeth += 1
    rules.log_counts[("junction", "give_way", "teeth")] += n_teeth
    rules.log_counts[("junction", "stop_line", "signals")] += n_stop
    return np.asarray(quads, dtype=np.float64).reshape(-1, 4, 3) if quads else np.zeros((0, 4, 3))
