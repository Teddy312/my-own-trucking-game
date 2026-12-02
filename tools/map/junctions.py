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

import report
import rules

SLOW = rules.SLOW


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
            if ra.get("bgt_surf") and rb.get("bgt_surf"):
                continue        # both surfaces are the real pavement (BGT): the real corner is in it
            add[big].append(fill)
            n_done += 1
    for i, fills in add.items():
        road_polys[i] = shapely.make_valid(shapely.union_all([road_polys[i]] + fills))
    rules.log_counts[("junction", "corners", "rounded")] += n_done
    return n_done


# ---------------------------------------------------------------- junction areas
def _leg_s(r, g):
    """s of the junction node on the leg's road and +1 / -1 = direction away from it along s."""
    s = r["s"]
    if "mid" in g:
        return float(s[g["mid"]]), (1.0 if g["fwd"] else -1.0)
    return (0.0, 1.0) if g["start"] else (float(s[-1]), -1.0)


_SLOW_CACHE = {}


def _slow_index(roads):
    """STRtree over cycle paths / footways (centre lines) for crossings near junction mouths."""
    key = id(roads)
    if key not in _SLOW_CACHE:
        idx = [i for i, r in enumerate(roads) if r["tags"].get("highway") in SLOW and len(r["c"]) >= 2]
        lines = [LineString(roads[i]["c"]) for i in idx]
        _SLOW_CACHE.clear()
        _SLOW_CACHE[key] = (idx, lines, shapely.STRtree(lines) if lines else None)
    return _SLOW_CACHE[key]


_CARR = {}


def _carriageway(r):
    """The plain carriageway (centre line +- half the width): no corners, swept paving or shoulders."""
    key = id(r)
    if key not in _CARR:
        _CARR[key] = LineString(r["c"]).buffer(r["width"] / 2, cap_style="flat") if len(r["c"]) >= 2 else Point(r["c"][0]).buffer(0.1)
    return _CARR[key]


def _chord(U, p, nrm, reach):
    """Width of the surface U across p (the connected piece of the cross line through p)."""
    line = LineString([p - nrm * reach, p + nrm * reach]).intersection(U)
    if line.is_empty:
        return 0.0
    parts = getattr(line, "geoms", [line])
    pt = Point(p)
    for q in parts:
        if q.distance(pt) < 0.05:
            return q.length
    return 0.0


def stop_distance(roads, road_polys, g, src, signals=True):
    """Distance from the node to the stop line / give-way line of leg g (Dutch practice):
      1. where the leg's centre line leaves the crossing roads' plain carriageways (d0),
      2. signals: further out to where the kerb is straight again - the corner rounding / swept paving
         flare has ended (the surface across the leg is back to its own width + 0.6 m),
      3. a cycle path / footway crossing the leg there: 1 m before it (the crossing lies in front),
    never more than 15 m beyond d0. Returns None when the leg never leaves the junction (60 m)."""
    r = roads[g["road"]]
    other = [h for h in src if h != g["road"]]
    if not other:
        return 4.0
    carr = shapely.union_all([_carriageway(roads[h]) for h in other])
    d0 = _mouth(r, g, carr, start=0.5, limit=60.0)
    if d0 is None:
        return None
    L = float(r["s"][-1])
    d = d0 + 1.0
    if signals:
        U = shapely.union_all([road_polys[h] for h in src])
        half = r["width"] / 2
        p_far, t_far, _ = _leg_point(r, g, min(d0 + 30.0, L))
        own = _chord(road_polys[g["road"]], p_far, np.array([t_far[1], -t_far[0]]), half + 25.0) or r["width"]
        x = d0 + 1.0
        while x < d0 + 15.0 and x < L - 1.0:
            p, t, _ = _leg_point(r, g, x)
            if _chord(U, p, np.array([t[1], -t[0]]), half + 25.0) <= own + 0.6:
                break
            x += 1.0
        d = max(d, x)
    # cycle path / footway crossing just outside: the stop line goes in front of it
    idx, lines, tree = _slow_index(roads)
    if tree is not None:
        s0, sgn = _leg_s(r, g)
        a = float(np.clip(s0 + sgn * max(d0 - 2.0, 0.0), 0.0, L))
        b = float(np.clip(s0 + sgn * (d + 8.0), 0.0, L))
        lo_, hi_ = sorted((a, b))
        sel = (r["s"] > lo_) & (r["s"] < hi_)
        seg = np.vstack([[np.interp(lo_, r["s"], r["c"][:, 0]), np.interp(lo_, r["s"], r["c"][:, 1])], r["c"][sel],
                         [np.interp(hi_, r["s"], r["c"][:, 0]), np.interp(hi_, r["s"], r["c"][:, 1])]])
        if hi_ - lo_ > 0.5 and len(seg) >= 2:
            segl = LineString(seg)
            for k in tree.query(segl, predicate="intersects"):
                x = segl.intersection(lines[k])
                for q in getattr(x, "geoms", [x]):
                    if q.geom_type != "Point":
                        continue
                    sx = LineString(r["c"]).project(q)
                    dc = abs(sx - s0)
                    w = roads[idx[k]]["width"] / 2
                    if d0 - 2.0 <= dc <= d + 8.0:
                        d = max(d, dc + w + 1.0)
    return float(min(d, d0 + 15.0))


def _mouth(r, g, others_union, start=1.0, limit=60.0):
    """Distance from the node where the leg leaves the union of the other roads' surfaces."""
    d = start
    while d < limit:
        p, _, _ = _leg_point(r, g, d)
        if not others_union.contains(Point(p)):
            return d
        d += 1.0
    return None


def areas(junctions, roads, road_polys):
    """Group the OSM junction nodes of one intersection into one junction area.

    A big Dutch crossing (two dual carriageways, turn lanes, slip lanes) is several OSM nodes linked by
    short connector pieces; drawing every piece's lane lines, stop lines and signs on its own is what
    made the mess (lines running through the box, stop lines and light masts on the inner pieces).
    Nodes are joined when a drivable road links them within link_signals m and both are signalised, or
    within link m when that connector is one-way (turn / slip lane) or runs between the carriageways of
    dual roads at both ends; a cluster never grows beyond max_span m (no chains along a street). Per cluster:
      internal  = road pieces (or the part of a through road) between two of its nodes,
      legs      = the real approaches/exits: every other leg of its nodes,
      poly      = inner connectors + each leg's own surface up to its mouth (where it leaves the other
                  surfaces) + the core between the nodes: one junction box (islands and verges stay out).
    Roundabouts and their rings are left to their own templates. Sets J["cluster"] on every junction
    that is part of a multi-node cluster or signalised. Returns the list of clusters.
    """
    A = _J().get("area", {})
    link = float(A.get("link", 35.0))
    link_sig = float(A.get("link_signals", 55.0))
    jkey = {_key(J["p"]): k for k, J in enumerate(junctions)}
    parent = list(range(len(junctions)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    # junction nodes along each road, by s
    on_road = defaultdict(list)
    for k, J in enumerate(junctions):
        if J["type"] == "roundabout":
            continue
        for g in J["legs"]:
            r = roads[g["road"]]
            s0, _ = _leg_s(r, g)
            on_road[g["road"]].append((s0, k))
    internal_legs = set()          # (junction idx, leg idx)
    span = float(A.get("max_span", 100.0))
    pos = {k: [np.asarray(J["p"][:2], float)] for k, J in enumerate(junctions)}

    def dual(k, skip_road):
        """Node k has a one-way leg other than skip_road (a dual carriageway or a slip lane meets it)."""
        return any(roads[g["road"]]["oneway"] and g["road"] != skip_road and
                   roads[g["road"]]["cls"] not in ("service", "residential", "living_street", "unclassified")
                   for g in junctions[k]["legs"])

    def join(a, b):
        ra, rb = find(a), find(b)
        if ra == rb:
            return True
        P = np.array(pos[ra] + pos[rb])
        if np.hypot(*(P.max(axis=0) - P.min(axis=0))) > span:
            return False                 # would chain into a long strip of separate junctions
        parent[ra] = rb
        pos[rb] = pos[ra] + pos[rb]
        return True
    for k, J in enumerate(junctions):
        if J["type"] == "roundabout":
            continue
        for li, g in enumerate(J["legs"]):
            i = g["road"]
            r = roads[i]
            if r["tags"].get("junction") in ("roundabout", "circular") or r["cls"] in ("motorway", "trunk"):
                continue
            s0, sgn = _leg_s(r, g)
            best = None
            for s1, k2 in on_road[i]:
                if k2 == k:
                    continue
                d = (s1 - s0) * sgn
                if d > 0.5 and (best is None or d < best[0]):
                    best = (d, k2)
            if best is None:
                continue
            k2 = best[1]
            both_sig = J["type"] == "signals" and junctions[k2]["type"] == "signals"
            # one intersection: two signalised nodes close together, or a short connector that is a
            # turn / slip lane (one-way) or runs between the two carriageways of a dual road
            if both_sig and best[0] <= link_sig:
                ok = True
            elif best[0] <= link and (r["oneway"] or (dual(k, i) and dual(k2, i))):
                ok = True
            else:
                ok = False
            if ok and join(k, k2):
                internal_legs.add((k, li))
    groups = defaultdict(list)
    for k, J in enumerate(junctions):
        if J["type"] != "roundabout":
            groups[find(k)].append(k)
    out = []
    for members in groups.values():
        sig = any(junctions[k]["type"] == "signals" for k in members)
        if len(members) < 2 and not sig:
            continue                     # a plain T / cross: its own template is fine
        cid = len(out)
        legs = []
        roads_in = set()
        internal = set()
        for k in members:
            for li, g in enumerate(junctions[k]["legs"]):
                roads_in.add(g["road"])
                if (k, li) in internal_legs:
                    internal.add(g["road"])
                else:
                    legs.append((k, g))
        # a road with internal legs at both ends (or between two members) is internal as a whole when
        # it has no external leg left
        ext_roads = {g["road"] for _, g in legs}
        whole = {i for i in internal if i not in ext_roads}
        U = shapely.union_all([road_polys[i] for i in roads_in])
        pts = [junctions[k]["p"][:2] for k in members]
        mouths = []
        for k, g in legs:
            r = roads[g["road"]]
            d = stop_distance(roads, road_polys, g, roads_in, signals=sig)
            if d is None:
                d = 20.0
            p, t, sp = _leg_point(r, g, d)
            nrm = np.array([t[1], -t[0]])
            half = r["width"] / 2
            pts += [p + nrm * half, p - nrm * half]
            mouths.append((k, g, d))
        # the box: inner connectors whole, each leg's own surface up to its mouth (kerb corners included:
        # they are part of the bigger road's surface near the node), and the core between the nodes.
        # (A convex hull of the mouths bulged past short legs and swallowed their stop lines.)
        parts = [road_polys[i] for i in whole]
        for k, g, d in mouths:
            r = roads[g["road"]]
            s0, sgn = _leg_s(r, g)
            s1 = float(np.clip(s0 + sgn * d, 0.0, r["s"][-1]))
            a, b = sorted((s0, s1))
            sel = (r["s"] > a) & (r["s"] < b)
            line = np.vstack([[np.interp(a, r["s"], r["c"][:, 0]), np.interp(a, r["s"], r["c"][:, 1])],
                              r["c"][sel],
                              [np.interp(b, r["s"], r["c"][:, 0]), np.interp(b, r["s"], r["c"][:, 1])]])
            if len(line) >= 2 and b - a > 0.2:
                zone = LineString(line).buffer(r["width"] / 2 + 15.0, cap_style="flat")
                parts.append(road_polys[g["road"]].intersection(zone))
        core = shapely.MultiPoint([tuple(map(float, junctions[k]["p"][:2])) for k in members]).convex_hull.buffer(1.0)
        parts.append(core.intersection(U))
        poly = shapely.union_all([q for q in parts if not q.is_empty])
        if poly.is_empty or poly.area < 4.0:
            continue
        for k in members:
            junctions[k]["cluster"] = cid
        out.append({"id": cid, "members": members, "legs": legs, "mouths": mouths, "roads": roads_in,
                    "internal": whole, "poly": poly, "signals": sig,
                    "p": np.mean([junctions[k]["p"][:2] for k in members], axis=0)})
    rules.log_counts[("junction", "area", "clusters")] += len(out)
    rules.log_counts[("junction", "area", "multi-node")] += sum(1 for c in out if len(c["members"]) > 1)
    return out


def cluster_junctions(clusters, junctions, rank, roads):
    """Junction dicts for marks(): one per cluster (its external legs, major = biggest road among
    them, signals if any member is), plus every junction that isn't in a cluster."""
    out = [J for J in junctions if "cluster" not in J]
    for c in clusters:
        L = []
        for k, g in c["legs"]:
            g2 = dict(g)
            g2["node_p"] = junctions[k]["p"]      # the OSM node this leg leaves from
            L.append(g2)
        top = max((rank.get(roads[g["road"]]["cls"], 0) for g in L), default=0)
        for g in L:
            g["major"] = rank.get(roads[g["road"]]["cls"], 0) == top
        typ = "signals" if c["signals"] else "priority"
        out.append({"p": c["p"], "legs": L, "type": typ, "cluster": c["id"], "surface_roads": c["roads"]})
    return out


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


def _room(poly, p, d, probe=25.0):
    """Distance from p along the unit vector d to the edge of poly (None: p is not on it)."""
    seg = LineString([p, np.asarray(p) + np.asarray(d) * probe])
    try:
        hit = poly.intersection(seg)
    except shapely.errors.GEOSException:
        return None
    best = None
    for g in shapely.get_parts(hit):
        if g.geom_type != "LineString" or g.is_empty:
            continue
        co = np.asarray(g.coords)
        t = np.hypot(co[:, 0] - p[0], co[:, 1] - p[1])
        if t.min() < 0.05:
            best = float(t.max())
    return best


def marks(junctions, roads, road_polys, mark_z, spots=None, boxes=None):
    """Give-way triangles across the inbound lanes of minor approaches (priority junctions) and of
    every roundabout entry; a stop line at signalised junctions. Returns quads (N, 4, 3).
    spots (list): gets one dict per marked approach for the signs / traffic lights (furniture.py):
    kind (priority | roundabout | signals), p (point on the centre line at the mark), t (driving
    direction), lo/hi (inbound lanes from .. to, metres right of p), z, road, node."""
    T = _J().get("give_way_teeth", {})
    base, hgt, gap, back = (float(T.get(k, v)) for k, v in (("base", 0.5), ("height", 0.7), ("gap", 0.3), ("back", 1.0)))
    S = _J().get("stop_line", {})
    sw, sback = float(S.get("width", 0.3)), float(S.get("back", 1.5))
    quads = []
    n_teeth = n_stop = 0
    box_tree = shapely.STRtree([b.buffer(-1.0) for b in boxes]) if boxes else None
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
            # where the leg leaves the other roads' surfaces at this junction (a junction area: all
            # its roads, the inner connectors included)
            src = J.get("surface_roads") or [h["road"] for h in legs]
            if not [h for h in src if h != g["road"]]:
                continue
            d = stop_distance(roads, road_polys, g, src, signals=J["type"] == "signals")
            if d is None or d >= 60.0:
                report.skip("give-way / stop line", "leg never leaves the junction surfaces within 40 m", J["p"], road=g["road"])
                continue
            d += back if J["type"] != "signals" else 0.0
            p, t, sp = _leg_point(r, g, d)
            if box_tree is not None and "cluster" not in J and len(box_tree.query(Point(p), predicate="within")):
                report.skip("give-way / stop line", "inside a neighbouring junction box", J["p"], road=g["road"])
                continue
            nrm = np.array([t[1], -t[0]])            # right of the driving direction
            half = r["width"] / 2
            # inbound part: right half of a two-way road, all of a one-way road
            lo, hi = (0.0, half) if not r["oneway"] else (-half, half)
            sw_ = 0.0
            if "split" in g:                       # splitter island: the entry lane sits beside it
                d0_, len_, w0_, w1_ = g["split"]
                x_ = float(np.clip((d - d0_) / len_, 0.0, 1.0))
                sw_ = (w0_ + (w1_ - w0_) * x_ ** 0.8) / 2 if d <= d0_ + len_ else 0.0
            lo, hi = lo + sw_, hi + sw_
            if r.get("bgt_surf"):
                # real pavement: the marks end 0.3 m inside its kerbs, never wider than the road's own
                rr, rl = _room(road_polys[g["road"]], p, nrm), _room(road_polys[g["road"]], p, -nrm)
                if rr is not None:
                    hi = min(hi, rr)
                if rl is not None:
                    lo = max(lo, -rl)
            lo += 0.3
            hi -= 0.3
            if r.get("bgt_surf") and hi - lo < 1.0:
                report.skip("give-way / stop line", "no room on the real pavement", J["p"], road=g["road"])
                continue
            z = float(np.interp(sp, r["s"], r["h"])) + mark_z
            if spots is not None:
                spots.append({"kind": J["type"], "p": np.array(p, float), "t": np.array(t, float),
                              "lo": lo - 0.3, "hi": hi + 0.3, "z": z - mark_z, "road": g["road"],
                              "node": np.asarray(g.get("node_p", J["p"]), float)[:2], "q0": len(quads),
                              "cluster": J.get("cluster", -1)})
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


# ---------------------------------------------------------------- motorway exits / entries
MAIN = ("motorway", "trunk")
LINKS = ("motorway_link", "trunk_link")


def _flow_ends(r):
    """(first, last) OSM node of a one-way road in its driving direction."""
    co = r["line"].coords
    if r["tags"].get("oneway") == "-1":
        return co[-1], co[0]
    return co[0], co[-1]


def _next_main(roads, i, downstream, ends):
    """Straight-on continuation of main road i: its succ/pred, else a main road of the same class
    starting (ending) at its last (first) node within 30 degrees (succ/pred are only set between
    pieces at the same level, so a viaduct piece ending at grade has none)."""
    r = roads[i]
    nxt = r.get("succ") if downstream else r.get("pred")
    if nxt is not None:
        return nxt
    co = r["line"].coords
    node = co[-1] if downstream else co[0]
    c = r["c"]
    t = c[-1] - c[-2] if downstream else c[1] - c[0]
    best, best_a = None, math.radians(30)
    for j in ends[1 if downstream else 0].get(_key(node), ()):
        if j == i or roads[j]["cls"] != r["cls"] or len(roads[j]["c"]) < 2:
            continue
        cj = roads[j]["c"]
        tj = cj[1] - cj[0] if downstream else cj[-1] - cj[-2]
        a = abs(math.atan2(t[0] * tj[1] - t[1] * tj[0], t[0] * tj[0] + t[1] * tj[1]))
        if a < best_a:
            best, best_a = j, a
    return best


def _chain_ranges(roads, i, s0, length, downstream, ends):
    """Split [s0, s0 +/- length] along road i and its straight-on successors (or predecessors)
    into per-road ranges: [(road, a, b)]."""
    out = []
    left = length
    cur, s = i, s0
    for _ in range(20):
        r = roads[cur]
        total = r["s"][-1]
        if downstream:
            b = min(total, s + left)
            out.append((cur, s, b))
            left -= b - s
            nxt = _next_main(roads, cur, True, ends)
            s = 0.0
        else:
            a = max(0.0, s - left)
            out.append((cur, a, s))
            left -= s - a
            nxt = _next_main(roads, cur, False, ends)
            if nxt is not None:
                s = roads[nxt]["s"][-1]
        if left <= 1.0 or nxt is None:
            break
        cur = nxt
    return out


def _right_turn(r):
    """turn:lanes value of the rightmost lane ('' when not mapped)."""
    tl = r["tags"].get("turn:lanes")
    return tl.split("|")[-1] if tl else ""


def _lane_mapped(roads, kind, up, down):
    """Does OSM already map the acceleration lane (lanes go up after the merge, or the rightmost lane
    is merge_to_left) or the exit lane (lanes go down after the diverge, or the rightmost lane turns
    off: slight_right / right) on the main road around this node?"""
    if kind == "entry":
        if down["lanes"] > up["lanes"]:
            return True
        r = down
        for _ in range(2):           # the merge_to_left piece can start a little after the node
            if "merge_to_left" in _right_turn(r):
                return True
            if r.get("succ") is None:
                break
            r = roads[r["succ"]]
        return False
    if up["lanes"] > down["lanes"]:
        return True
    r = up
    for _ in range(2):
        if any(t in _right_turn(r) for t in ("slight_right", "right")):
            return True
        if r.get("pred") is None:
            break
        r = roads[r["pred"]]
    return False


def ramps(roads):
    """Motorway / autoweg entries and exits: where a slip road joins a one-way main carriageway and
    OSM maps no extra lane there, the main road gets an acceleration lane after the merge (exit lane
    before the diverge) of the rulebook length: r["aux"] = [(a, b, kind)] on the main pieces it
    covers (the right edge becomes block marking, the lane tapers out at its end). Returns
    [(link road, main road, s on main, kind)] for the gore markings."""
    idx = defaultdict(list)
    lines = {}
    for i, r in enumerate(roads):
        if r["cls"] in MAIN and r["oneway"] and len(r["c"]) >= 2:
            for p in r["line"].coords:
                idx[_key(p)].append(i)
    ends = (defaultdict(list), defaultdict(list))          # main roads by first node, by last node
    for i, r in enumerate(roads):
        if r["cls"] in MAIN and r["oneway"] and len(r["c"]) >= 2:
            co = r["line"].coords
            ends[0][_key(co[0])].append(i)
            ends[1][_key(co[-1])].append(i)
    ends = (ends[1], ends[0])        # downstream of a last node: roads whose FIRST node it is
    found = []
    n_acc = n_exit = n_mapped = 0
    for li, r in enumerate(roads):
        if r["cls"] not in LINKS or len(r["c"]) < 2:
            continue
        if r["lanes"] >= 2:
            continue                 # 2-lane connectors of an interchange: lane gain / drop, OSM maps it
        first, last = _flow_ends(r)
        for node, kind in ((last, "entry"), (first, "exit")):
            for mi in idx.get(_key(node), []):
                m = roads[mi]
                if m["lanes"] < 2:
                    continue         # single-lane motorway pieces are connectors themselves
                if m["cls"] == "trunk" and m["tags"].get("motorroad") != "yes" and \
                        float(rules.normal("trunk", "speed", 80) if not m["tags"].get("maxspeed", "").isdigit()
                              else m["tags"]["maxspeed"]) < 80:
                    continue         # urban trunk: slip roads end at junctions, no merging lanes
                if mi not in lines:
                    lines[mi] = LineString(m["c"])
                sm = lines[mi].project(Point(node))
                # the gore lies before a merge / after a diverge: on the piece that runs there
                gore = (li, mi, sm, kind) if (sm > 5.0 if kind == "entry" else sm < m["s"][-1] - 5.0) else None
                if any(t in _right_turn(m) for t in ("right", "merge")):
                    n_mapped += 1
                    if gore:
                        found.append(gore)
                    continue
                # only slip roads that leave / join on the right of the carriageway
                sl_ = 30.0 if (kind == "exit") != (r["tags"].get("oneway") == "-1") else r["s"][-1] - 30.0
                sl_ = float(np.clip(sl_, 0.0, r["s"][-1]))
                q = np.array([np.interp(sl_, r["s"], r["c"][:, 0]), np.interp(sl_, r["s"], r["c"][:, 1])])
                k = int(np.clip(np.searchsorted(m["s"], sm), 1, len(m["c"]) - 1))
                t = m["c"][k] - m["c"][k - 1]
                p0 = m["c"][k - 1]
                if t[0] * (q[1] - p0[1]) - t[1] * (q[0] - p0[0]) > 0:     # left of the main road
                    continue
                L = float(rules.normal(r["cls"], "accel_lane" if kind == "entry" else "exit_lane", 0.0)
                          or rules.normal("motorway_link", "accel_lane" if kind == "entry" else "exit_lane", 250.0))
                # OSM already maps the extra lane when the main road has more lanes on the link side
                nd, nu = _next_main(roads, mi, True, ends), _next_main(roads, mi, False, ends)
                down = m if sm < m["s"][-1] - 1.0 or nd is None else roads[nd]
                up = m if sm > 1.0 or nu is None else roads[nu]
                if _lane_mapped(roads, kind, up, down):
                    n_mapped += 1
                    # OSM lane gain / drop without turn:lanes: still an acceleration / exit lane
                    # (or a weaving section), so its divider gets block marks
                    lane_piece = down if kind == "entry" else up
                    if not lane_piece["tags"].get("turn:lanes") and lane_piece["s"][-1] < 1500 \
                            and lane_piece["lanes"] > (up if kind == "entry" else down)["lanes"]:
                        lane_piece["aux_block"] = True
                    if gore:
                        found.append(gore)
                    continue
                got = 0.0
                for (ri, a, b) in _chain_ranges(roads, mi, sm, L, kind == "entry", ends):
                    roads[ri].setdefault("aux", []).append((a, b, kind))
                    got += b - a
                r.setdefault("ramp_len", {})[kind] = got
                if gore:
                    found.append(gore)
                if kind == "entry":
                    n_acc += 1
                else:
                    n_exit += 1
                break
    rules.log_counts[("junction", "ramps", "acceleration lane added")] += n_acc
    rules.log_counts[("junction", "ramps", "exit lane added")] += n_exit
    rules.log_counts[("junction", "ramps", "lane already mapped")] += n_mapped
    return found


def aux_profile(r, lane_w, taper=60.0):
    """Per-vertex extra right width of an added acceleration/exit lane on main road r (0 elsewhere):
    full lane width over the range, tapering to 0 at the far end (end of an acceleration lane,
    start of an exit lane)."""
    s = r["s"]
    w = np.zeros(len(s))
    for a, b, kind in r.get("aux", ()):
        inside = (s >= a) & (s <= b)
        if kind == "entry":         # full from the merge, tapering over the last `taper` metres
            f = np.clip((b - s) / taper, 0.0, 1.0)
        else:                       # tapering in over the first metres, full up to the diverge
            f = np.clip((s - a) / taper, 0.0, 1.0)
        w = np.maximum(w, np.where(inside, lane_w * f, 0.0))
    return w


def gores(found, roads, mark_z, shoulders=None):
    """Hatched gore areas (verdrijvingsvlak) between a slip road and the main road where they part
    or meet: the strip between the main road's right lane edge and the slip road's left edge,
    from where they touch until they are apart by the main road's paved right shoulder (2.5..6 m;
    `shoulders(r)` -> per-vertex (left, right) widths), with diagonal stripes every 4 m."""
    quads = []
    n = 0
    for li, mi, sm, kind in found:
        lk, m = roads[li], roads[mi]
        hl = lk["width"] / 2
        mline = LineString(m["c"])
        sh_r = shoulders(m)[1] if shoulders is not None else np.full(len(m["c"]), 2.0)
        # walk along the slip road away from the node
        sl_node = 0.0 if kind == "exit" else lk["s"][-1]
        if lk["tags"].get("oneway") == "-1":
            sl_node = lk["s"][-1] - sl_node
        step = 2.0
        pts_l, pts_m, zs = [], [], []
        d = 0.0
        while d < 150.0:
            sp = sl_node + d if sl_node == 0.0 else sl_node - d
            if sp < 0 or sp > lk["s"][-1]:
                break
            k = int(np.clip(np.searchsorted(lk["s"], sp), 1, len(lk["c"]) - 1))
            pc = np.array([np.interp(sp, lk["s"], lk["c"][:, 0]), np.interp(sp, lk["s"], lk["c"][:, 1])])
            t = lk["c"][k] - lk["c"][k - 1]
            t = t / max(float(np.hypot(*t)), 1e-6)
            nl = np.array([-t[1], t[0]])
            sm_k = mline.project(Point(pc))
            km = int(np.clip(np.searchsorted(m["s"], sm_k), 1, len(m["c"]) - 1))
            pm = np.array([np.interp(sm_k, m["s"], m["c"][:, 0]), np.interp(sm_k, m["s"], m["c"][:, 1])])
            tm = m["c"][km] - m["c"][km - 1]
            tm = tm / max(float(np.hypot(*tm)), 1e-6)
            nm = np.array([-tm[1], tm[0]])
            hm = float(np.interp(sm_k, m["s"], m["half"])) if "half" in m else m["width"] / 2
            edge_m = pm - nm * hm                      # main road's right lane edge
            if float(np.dot(pc - pm, -nm)) < 0:        # slip road on the left: no gore here
                break
            cand = [pc + nl * hl, pc - nl * hl]        # the slip road edge nearest the main road
            edge_l = min(cand, key=lambda q: float(np.dot(q - edge_m, -nm)))
            gap = float(np.dot(edge_l - edge_m, -nm))
            if gap > float(np.clip(np.interp(sm_k, m["s"], sh_r) + 0.5, 2.5, 6.0)):
                break
            hm_ = float(np.interp(sm_k, m["s"], m["h"]))
            if abs(float(np.interp(sp, lk["s"], lk["h"])) - hm_) > 0.4:
                break                                  # slip road already above / below the main road
            if gap > 0.05:
                pts_l.append(edge_l)
                pts_m.append(edge_m)
                zs.append(float(np.interp(sm_k, m["s"], m["h"])) + mark_z)
            d += step
        if len(pts_l) < 4:
            report.skip("gore", "gore strip under 8 m (slip road apart, on the left or at another height)", (np.interp(sl_node, lk["s"], lk["c"][:, 0]), np.interp(sl_node, lk["s"], lk["c"][:, 1])), road=mi)
            continue
        poly = Polygon(np.vstack([pts_m, pts_l[::-1]]))
        if not poly.is_valid or poly.area < 2.0:
            report.skip("gore", "gore outline invalid / under 2 m2", pts_m[0], road=mi)
            continue
        if _hatch(poly, pts_m[-1] - pts_m[0], _z_along(pts_m, zs), quads):
            n += 1
    rules.log_counts[("junction", "gores", "hatched")] += n
    return np.asarray(quads, dtype=np.float64).reshape(-1, 4, 3) if quads else np.zeros((0, 4, 3))


def _z_along(pts, zs):
    """Height function for a hatched area: zs at pts (a line along the area), interpolated by the
    position along it (a gore 100 m long on a 3 % grade must follow the road, not sit at its mean)."""
    line = LineString(pts)
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(np.asarray(pts), axis=0).T))])
    zs = np.asarray(zs, float)
    return lambda p: float(np.interp(line.project(Point(p[0], p[1])), s, zs))


def _hatch(poly, axis, z, quads, every=4.0, width=0.3, edge=0.1):
    """Hatched area marking: diagonal stripes (`width` wide every `every` m along `axis`) clipped
    to poly, plus a solid outline; appended to quads as triangles (last corner doubled). z = height
    or a function of (e, n)."""
    zf = z if callable(z) else (lambda p: z)
    L = float(np.hypot(*axis))
    if L < 2.0:
        return False
    u = np.asarray(axis) / L
    v = np.array([-u[1], u[0]])
    diag = (u + v) / math.sqrt(2.0)
    across = np.array([-diag[1], diag[0]])
    x0, y0, x1, y1 = poly.bounds
    o = np.array([(x0 + x1) / 2, (y0 + y1) / 2])
    R = float(np.hypot(x1 - x0, y1 - y0)) / 2 + 2.0
    shapes = []
    for k in range(-int(R / every) - 2, int(R / every) + 3):
        c0 = o + u * (k * every)
        st = Polygon([c0 - diag * R * 2 - across * width / 2, c0 + diag * R * 2 - across * width / 2,
                      c0 + diag * R * 2 + across * width / 2, c0 - diag * R * 2 + across * width / 2])
        shapes.append(poly.intersection(st))
    shapes.append(poly.boundary.buffer(edge, cap_style="flat").intersection(poly.buffer(0.01)))
    for g in shapes:
        for pg in getattr(g, "geoms", [g]):
            if pg.geom_type != "Polygon" or pg.area < 0.01:
                continue
            for tri in shapely.constrained_delaunay_triangles(pg).geoms:
                a, b, c = np.asarray(tri.exterior.coords)[:3]
                if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) < 0:
                    b, c = c, b                  # counter-clockwise (e, n) like every other marking
                quads.append([[*a, zf(a)], [*b, zf(b)], [*c, zf(c)], [*c, zf(c)]])
    return True


def splitters(junctions, roads, road_polys, mark_z):
    """Splitter islands (druppels) on two-way roundabout approaches: a painted, hatched island
    between the entry and exit lanes, from the ring outwards, with the road widened by the island
    width around it (so the lanes keep their width). Sets leg["split"] = (d0, length, w0, w1), the island profile
    (marks() moves the give-way teeth over by half its width there). Returns marking quads."""
    S = _J().get("splitter_island", {})
    W0 = float(S.get("width", 2.0))
    W1 = float(S.get("tip_width", 0.4))
    length = float(S.get("length", 18.0))
    min_w = float(S.get("min_road_width", 5.0))
    quads = []
    n = 0
    for J in junctions:
        if J["type"] != "roundabout":
            continue
        legs = J["legs"]
        for g in legs:
            i = g["road"]
            r = roads[i]
            if (r["oneway"] or r["tags"].get("junction") in ("roundabout", "circular")
                    or r["cls"] in ("service", "track") or r["width"] < min_w or r["s"][-1] < length + 8):
                continue
            # the island starts at the ring's outer edge (the ring itself, not its rounded corners)
            others = [roads[h["road"]]["line"].buffer(roads[h["road"]]["width"] / 2 + 0.5)
                      for h in legs if h["road"] != i
                      and roads[h["road"]]["tags"].get("junction") in ("roundabout", "circular")]
            if not others:
                continue
            U = shapely.union_all(others)
            d0 = 1.0
            while d0 < 30.0 and U.contains(Point(_leg_point(r, g, d0)[0])):
                d0 += 0.5
            if d0 >= 30.0:
                continue
            if r.get("bgt_surf"):
                continue        # real pavement (BGT): a real island is a hole in it already
            half = r["width"] / 2
            ds = np.arange(d0 - 1.5, d0 + length + 0.01, 1.0)
            pts, nrms, ws, zs = [], [], [], []
            for d in ds:
                p, t, sp = _leg_point(r, g, d)
                x = float(np.clip((d - d0) / length, 0.0, 1.0))
                pts.append(p)
                nrms.append(np.array([t[1], -t[0]]))
                ws.append(W0 + (W1 - W0) * x ** 0.8)
                zs.append(float(np.interp(sp, r["s"], r["h"])))
            pts, nrms, ws = np.array(pts), np.array(nrms), np.array(ws)
            isl = Polygon(np.vstack([pts + nrms * (ws / 2)[:, None], (pts - nrms * (ws / 2)[:, None])[::-1]]))
            isl = shapely.make_valid(isl).buffer(0.2).buffer(-0.2)     # round the tip a little
            # widen the road around it (tapering back to the normal width past the tip)
            ext = np.arange(d0 + length, d0 + length + 15.01, 1.5)
            wide_p = list(pts) + [_leg_point(r, g, d)[0] for d in ext]
            wide_n = list(nrms) + [np.array([_leg_point(r, g, d)[1][1], -_leg_point(r, g, d)[1][0]]) for d in ext]
            wide_w = list(ws / 2) + list(np.linspace(W1 / 2, 0.0, len(ext)))
            wp, wn, ww = np.array(wide_p), np.array(wide_n), np.array(wide_w)
            wide = Polygon(np.vstack([wp + wn * (half + ww)[:, None], (wp - wn * (half + ww)[:, None])[::-1]]))
            wide = shapely.make_valid(wide)
            if not isl.is_valid or isl.area < 3.0:
                continue
            road_polys[i] = shapely.make_valid(road_polys[i].union(wide))
            _hatch(isl, pts[-1] - pts[0], _z_along(pts, np.asarray(zs) + mark_z), quads, every=2.5, width=0.25, edge=0.12)
            g["split"] = (d0, length, W0, W1)
            n += 1
    rules.log_counts[("junction", "splitter_island", "added")] += n
    return np.asarray(quads, dtype=np.float64).reshape(-1, 4, 3) if quads else np.zeros((0, 4, 3))
