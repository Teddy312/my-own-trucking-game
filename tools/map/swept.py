"""Swept-path check (work order 0c): the rulebook's design semi (data/road_rules.json "design_vehicle",
the 16.5 m EU tractor + 13.6 m trailer the game uses) drives every turn of every at-grade junction
between truck roads. For each turn a few driving lines are tried (turning early / late, like a driver
picks one), the tractor and trailer are moved along it with the low-speed kinematic model (rear axle
and trailer axle follow their leading point at fixed distances: the classic tractrix that every
swept-path tool such as AutoTURN uses) and the outline of both is tested against the paved surface
(roads incl. the rounded corners, roundabout aprons). The best line counts:

  - "off road": how far any part of the rig leaves the pavement (error > 1.0 m between main roads,
    warning > 0.5 m otherwise) -> checking-pass problems (kind "swept") on the Ctrl+N list;
  - "oncoming lane": how far the rig crosses the centre line of a two-way arm (statistics only;
    a semi swinging wide into a side street is normal in the Netherlands).

run(B) returns (problems, stats); checks.run adds them.
"""
import math
from collections import defaultdict

import numpy as np
import shapely
from shapely import LineString, Point

import rules
from junctions import _leg_point, _inbound

TRUCK = ("motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link",
         "tertiary", "tertiary_link", "unclassified")
RANKS = {"motorway_link": 4, "trunk": 5, "trunk_link": 3, "primary": 4, "primary_link": 2, "secondary": 3,
         "secondary_link": 1, "tertiary": 2, "tertiary_link": 1, "unclassified": 0}
MAIN = ("trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link", "motorway_link")
NEAR = 35.0          # only the rig's outline within this distance of the junction node is tested
APPROACH = 55.0      # straight run-in before the turn (lets the trailer line up)
EXIT = 40.0
N_STEPS = 320
BGT_PAVE = 0.5       # m off the real (BGT) pavement before a corner is paved out for the design semi


def vehicle():
    v = rules.data().get("design_vehicle", {})
    g = lambda k, d: float(v.get(k, d))
    return {"wheelbase": g("wheelbase", 3.8), "front": g("front_from_rear_axle", 5.15),
            "rear": g("rear_from_rear_axle", 1.24), "fifth_wheel": g("fifth_wheel_ahead_of_rear_axle", 0.65),
            "kingpin_axle": g("kingpin_to_trailer_axle", 7.6), "t_front": g("trailer_front_of_kingpin", 1.6),
            "t_length": g("trailer_length", 13.6), "width": g("width", 2.55)}


def _lane_offset(r, which):
    """Lateral offset (to the right of travel) of the rightmost / leftmost own-direction lane centre."""
    lanes = max(1, int(r["lanes"]))
    from build_map import ROAD
    lw = min(ROAD.get(r["cls"], (2, 3.0))[1], r["width"] / lanes)
    W = lanes * lw
    if r["oneway"]:
        return (W / 2 - lw / 2) if which == "right" else -(W / 2 - lw / 2)
    own = max(1, lanes // 2)
    return (W / 2 - lw / 2) if which == "right" else (W / 2 - own * lw + lw / 2)


_ENDS = None
_LINES = {}
_CUM = {}


def _ends(roads):
    global _ENDS
    if _ENDS is None:
        from junctions import _key
        _ENDS = defaultdict(list)
        for i, r in enumerate(roads):
            if len(r["c"]) >= 2 and r["tags"].get("highway") not in ("footway", "cycleway", "path", "steps"):
                co = r["line"].coords
                _ENDS[_key(co[0])].append((i, True))
                _ENDS[_key(co[-1])].append((i, False))
    return _ENDS


def _leg_line(roads, g, length=APPROACH + 10.0):
    """Centre line from the junction node outwards along the leg, continued onto the straightest
    following road where the leg ends early (short pieces between two junctions)."""
    key = (g["road"], g.get("start"), g.get("mid"), g.get("fwd"))
    if key in _LINES:
        return _LINES[key]
    from junctions import _key
    r = roads[g["road"]]
    c = r["c"]
    if "mid" in g:
        part = c[g["mid"]:] if g["fwd"] else c[: g["mid"] + 1][::-1]
        far = r["line"].coords[-1] if g["fwd"] else r["line"].coords[0]
    else:
        part = c if g["start"] else c[::-1]
        far = r["line"].coords[-1] if g["start"] else r["line"].coords[0]
    P = [np.asarray(part)]
    total = float(np.hypot(*np.diff(part, axis=0).T).sum())
    seen = {g["road"]}
    ends = _ends(roads)
    for _ in range(6):
        if total >= length:
            break
        last = P[-1]
        t = last[-1] - last[-2]
        best, best_a = None, math.radians(40)
        for j, at_start in ends.get(_key(far), ()):
            if j in seen:
                continue
            cj = roads[j]["c"]
            q = cj if at_start else cj[::-1]
            tj = q[1] - q[0]
            a = abs(math.atan2(t[0] * tj[1] - t[1] * tj[0], float(np.dot(t, tj))))
            if a < best_a:
                best, best_a = (j, q, at_start), a
        if best is None:
            break
        j, q, at_start = best
        seen.add(j)
        P.append(np.asarray(q))
        total += float(np.hypot(*np.diff(q, axis=0).T).sum())
        lj = roads[j]["line"].coords
        far = lj[-1] if at_start else lj[0]
    L = np.vstack(P)
    keep = np.r_[True, np.hypot(*np.diff(L, axis=0).T) > 1e-3]
    L = L[keep]
    _LINES[key] = L
    _CUM[key] = np.r_[0.0, np.cumsum(np.hypot(*np.diff(L, axis=0).T))]
    return L


def _arm(roads, g, d, off, inbound):
    """Points on the leg's lane at distances d (array) from the node (following the road network),
    with lateral offsets off (array, to the right of travel), and the travel directions there.
    Past the known road the lane is continued straight."""
    L = _leg_line(roads, g)
    s = _CUM[(g["road"], g.get("start"), g.get("mid"), g.get("fwd"))]
    d = np.atleast_1d(np.asarray(d, dtype=float))
    off = np.broadcast_to(np.asarray(off, dtype=float), d.shape)
    dd = np.minimum(d, s[-1])
    k = np.clip(np.searchsorted(s, dd), 1, len(L) - 1)
    p = np.c_[np.interp(dd, s, L[:, 0]), np.interp(dd, s, L[:, 1])]
    out = L[k] - L[k - 1]
    out = out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-6)    # outward
    p = p + out * (d - dd)[:, None]
    nrm = np.c_[-out[:, 1], out[:, 0]]     # right of a driver heading to the node (= left of outward)
    if inbound:
        return p + nrm * off[:, None], -out
    return p - nrm * off[:, None], out     # leaving: right of travel is the other side


def _bezier(a, ta, b, tb, k, n=24):
    s = np.linspace(0.0, 1.0, n)[:, None]
    p1, p2 = a + ta * k, b - tb * k
    return ((1 - s) ** 3) * a + 3 * ((1 - s) ** 2) * s * p1 + 3 * (1 - s) * s * s * p2 + (s ** 3) * b


def _resample(P, n):
    d = np.r_[0.0, np.cumsum(np.hypot(*np.diff(P, axis=0).T))]
    u = np.linspace(0.0, d[-1], n)
    return np.c_[np.interp(u, d, P[:, 0]), np.interp(u, d, P[:, 1])]


def _len(L):
    return float(np.hypot(*np.diff(L, axis=0).T).sum())


skipped = [0]


def _bend(L, d=28.0):
    """Heading change (deg) of a leg line over its first d metres (a leg that itself turns a corner
    right away is part of another junction's turn)."""
    s = np.r_[0.0, np.cumsum(np.hypot(*np.diff(L, axis=0).T))]
    k0 = int(np.clip(np.searchsorted(s, 4.0), 1, len(L) - 1))
    k1 = int(np.clip(np.searchsorted(s, d), 1, len(L) - 1))
    a, b = L[k0] - L[0], L[k1] - L[k1 - 1]
    return abs(math.degrees(math.atan2(a[0] * b[1] - a[1] * b[0], float(np.dot(a, b)))))


def _turns(B):
    """[(junction index, leg in, leg out, kind 'right'/'left', [paths per candidate])]."""
    roads = B.R.roads
    out = []
    skipped[0] = 0
    for ji, J in enumerate(B.junctions):
        if J["type"] == "roundabout":
            continue            # roundabouts are driven around the ring, not corner to corner
        legs = [g for g in J["legs"] if roads[g["road"]]["cls"] in TRUCK]
        if len(legs) < 2:
            continue
        for gi in legs:
            ri = roads[gi["road"]]
            if not _inbound(ri, gi):
                continue
            for go in legs:
                if go is gi or (go["road"] == gi["road"] and go.get("mid") == gi.get("mid")):
                    continue
                ro = roads[go["road"]]
                if ro["oneway"] and _inbound(ro, go):
                    continue            # can't drive out against a one-way
                din = -np.asarray(gi["dir"])       # travel direction arriving at the node
                dout = np.asarray(go["dir"])       # leaving
                ang = math.degrees(math.atan2(din[0] * dout[1] - din[1] * dout[0], float(np.dot(din, dout))))
                if abs(ang) < 35 or abs(ang) > 160:
                    continue            # straight on / U-turn
                kind = "left" if ang > 0 else "right"
                nm = lambda r: r["tags"].get("ref") or r["tags"].get("name")
                if abs(ang) > 120 and nm(ri) and nm(ri) == nm(ro):
                    continue            # turning back onto the same road (median opening): not a truck turn
                # pieces inside complex junctions whose road can't be followed far enough are skipped:
                # a straight extrapolation would leave the real road and flag a false problem
                li_, lo_ = _leg_line(roads, gi), _leg_line(roads, go)
                if _len(li_) < 30.0 or _len(lo_) < 25.0 or _bend(li_) > 50.0 or _bend(lo_) > 50.0:
                    skipped[0] += 1
                    continue
                oi, oo = _lane_offset(ri, kind), _lane_offset(ro, kind)
                paths = []
                # driving lines: turn early / late, and (two-way roads) swing out towards the
                # centre line before the corner and after it, as truck drivers do
                swings = (0.0, 2.0) if not (ri["oneway"] and ro["oneway"]) else (0.0,)
                for dc in (7.0, 12.0, 18.0):
                    for sw in swings:
                        swi = 0.0 if ri["oneway"] else sw
                        swo = 0.0 if ro["oneway"] else sw
                        pa, tav = _arm(roads, gi, [dc], [oi - swi], True)
                        pb, tbv = _arm(roads, go, [dc], [oo - swo], False)
                        a, ta, b, tb = pa[0], tav[0], pb[0], tbv[0]
                        di = np.arange(APPROACH, dc, -3.0)
                        run_in = _arm(roads, gi, di, oi - swi * np.clip((dc + 20.0 - di) / 15.0, 0.0, 1.0), True)[0]
                        do = np.arange(dc + 3.0, EXIT, 3.0)
                        run_out = _arm(roads, go, do, oo - swo * np.clip((dc + 20.0 - do) / 15.0, 0.0, 1.0), False)[0]
                        k = 0.55 * float(np.hypot(*(b - a)))
                        P = np.vstack([run_in, _bezier(a, ta, b, tb, k), run_out])
                        paths.append(_resample(P, N_STEPS))
                out.append((ji, gi, go, kind, paths))
    return out


def _simulate(F, V):
    """F (m, n, 2): front-axle path per turn. Returns sampled outline points (m, k, p, 2) and the
    index of the sampled steps."""
    m, n, _ = F.shape
    d0 = F[:, 1] - F[:, 0]
    u0 = d0 / np.maximum(np.linalg.norm(d0, axis=1, keepdims=True), 1e-6)
    R = F[:, 0] - u0 * V["wheelbase"]
    K = R + u0 * V["fifth_wheel"]
    T = K - u0 * V["kingpin_axle"]
    hw = V["width"] / 2
    # outline points in each body's frame: (along, left)
    tx = [V["front"], V["front"], -V["rear"], -V["rear"], V["front"] * 0.5, V["front"] * 0.5, 0.0, 0.0]
    ty = [hw, -hw, hw, -hw, hw, -hw, hw, -hw]
    zs = np.linspace(V["t_front"], V["t_front"] - V["t_length"], 9)
    rx = list(zs) * 2
    ry = [hw] * 9 + [-hw] * 9
    keep = list(range(0, n, 3))
    pts = np.zeros((m, len(keep), len(tx) + len(rx), 2))
    ki = 0
    for s in range(n):
        f = F[:, s]
        u = f - R
        u /= np.maximum(np.linalg.norm(u, axis=1, keepdims=True), 1e-6)
        R = f - u * V["wheelbase"]
        K = R + u * V["fifth_wheel"]
        ut = K - T
        ut /= np.maximum(np.linalg.norm(ut, axis=1, keepdims=True), 1e-6)
        T = K - ut * V["kingpin_axle"]
        if ki < len(keep) and s == keep[ki]:
            v = np.c_[-u[:, 1], u[:, 0]]
            vt = np.c_[-ut[:, 1], ut[:, 0]]
            for j, (a, b) in enumerate(zip(tx, ty)):
                pts[:, ki, j] = R + u * a + v * b
            for j, (a, b) in enumerate(zip(rx, ry)):
                pts[:, ki, len(tx) + j] = K + ut * a + vt * b
            ki += 1
    return pts


def _oncoming(roads, t, P, node):
    """How far the rig crosses the centre line of a two-way entry/exit arm (points 8..NEAR m out).
    Going out along an arm, arriving traffic keeps right = left of the outward direction."""
    onc = 0.0
    for g, entry in ((t[1], True), (t[2], False)):
        r = roads[g["road"]]
        if r["oneway"]:
            continue
        dv = np.asarray(g["dir"])
        rel = P - node
        along = rel @ dv
        lat = dv[0] * rel[:, 1] - dv[1] * rel[:, 0]          # + = left of outward
        on = (along > 8.0) & (np.abs(lat) < r["width"] / 2 + 1.0)
        if on.any():
            wrong = -lat[on] if entry else lat[on]
            onc = max(onc, float(wrong.max()))
    return onc


def _h_at(r, g):
    _, _, sp = _leg_point(r, g, 0.0)
    return float(np.interp(sp, r["s"], r["h"]))


PAVE = ("motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link",
        "tertiary", "tertiary_link")


def _swept_poly(pts, node):
    """Area the rig covers (steps within NEAR of the node): union of tractor and trailer rectangles."""
    near = (np.hypot(pts[:, :, 0] - node[0], pts[:, :, 1] - node[1]) < NEAR).any(axis=1)
    S = pts[near]
    if not len(S):
        return None
    trac = S[:, [0, 1, 3, 2]]
    trl = S[:, [8, 17, 25, 16]]
    rects = shapely.polygons(np.concatenate([trac, trl]))
    return shapely.union_all(shapely.make_valid(rects))


def _robust_union(parts, area, fail):
    """Union of the road surfaces around a junction, clipped to the area, + 0.05 m. GEOS can throw on the
    real (BGT) outlines ("non-noded intersection", "free hole": two full builds stopped on it on 11 Dec), so
    on an error it retries on made-valid parts snapped to 1 cm, then 5 cm, then unions them one by one
    skipping any that still fail."""
    try:
        return shapely.intersection(shapely.union_all(parts), area).buffer(0.05)
    except shapely.errors.GEOSException:
        fail[0] += 1
    for grid in (0.01, 0.05):
        try:
            ps = [shapely.make_valid(shapely.set_precision(shapely.make_valid(p), grid)) for p in parts]
            return shapely.intersection(shapely.union_all(ps, grid_size=grid), area, grid_size=grid).buffer(0.05)
        except shapely.errors.GEOSException:
            continue
    u = shapely.Polygon()
    for p in parts:
        try:
            u = shapely.union(u, shapely.intersection(shapely.make_valid(p).buffer(0), area))
        except shapely.errors.GEOSException:
            pass
    return u.buffer(0.05)


def _safe_paving(sp, area, surf, bld_tree, bld):
    """Swept area to pave: (swept outline + 0.3 m) inside the junction area, minus the surface and the
    buildings (+ 0.5 m). GEOS can fail on the real (BGT) outlines ("unable to assign free hole to a shell",
    a full build stopped on it on 11 Dec): retry on made-valid inputs snapped to 1 cm, else None (that
    corner is left unpaved and stays a "swept" problem)."""
    for grid in (None, 0.01):
        try:
            a, s_ = (area, surf) if grid is None else (shapely.make_valid(area), shapely.make_valid(surf))
            kw = {} if grid is None else {"grid_size": grid}
            add = shapely.difference(shapely.intersection(sp.buffer(0.3), a, **kw), s_, **kw)
            if bld_tree is not None and not add.is_empty:
                hit = bld_tree.query(add)
                if len(hit):
                    add = shapely.difference(add, shapely.union_all([bld[i] for i in hit]).buffer(0.5), **kw)
            return shapely.make_valid(add)
        except shapely.errors.GEOSException:
            continue
    return None


def run(B, pave=False):
    """pave=True (map build, before the road tree): where the best line between two main roads
    (PAVE classes) leaves the pavement, the part of the rig's swept area outside it is paved onto the
    bigger road's surface (minus buildings + 0.5 m), as Dutch corners are designed to the design
    vehicle's swept path. Those turns then count as fine. Polder and town streets are left as they are
    (swinging wide there is normal) and stay on the list."""
    roads = B.R.roads
    paved = []
    geos_fail = [0]
    if pave:
        road_tree = shapely.STRtree(B.road_polys)
        bld = [b[0] for b in B.R.buildings]
        bld_tree = shapely.STRtree(bld) if bld else None
    else:
        road_tree = B.road_tree
    V = vehicle()
    turns = _turns(B)
    extra = list(B.R.landuse.get("apron", []))
    extra_tree = shapely.STRtree(extra) if extra else None
    by_j = defaultdict(list)
    for t in turns:
        by_j[t[0]].append(t)
    res = []            # (ji, gi, go, kind, off, oncoming, worst point)
    jids = list(by_j)
    CH = 400
    for c0 in range(0, len(jids), CH):
        chunk = [t for ji in jids[c0:c0 + CH] for t in by_j[ji]]
        if not chunk:
            continue
        F = np.array([p for t in chunk for p in t[4]])
        pts = _simulate(F, V)
        k = 0
        for ji in jids[c0:c0 + CH]:
            J = B.junctions[ji]
            node = np.asarray(J["p"])
            area = Point(node).buffer(NEAR + 15)
            near = road_tree.query(area)
            parts = [B.road_polys[i] for i in near]
            if extra_tree is not None:
                parts += [extra[i] for i in extra_tree.query(area)]
            surf = _robust_union(parts, area, geos_fail)
            shapely.prepare(surf)
            for t in by_j[ji]:
                best = None
                nc = len(t[4])
                for ci in range(nc):
                    P = pts[k + ci].reshape(-1, 2)
                    sel = np.hypot(P[:, 0] - node[0], P[:, 1] - node[1]) < NEAR
                    P = P[sel]
                    if not len(P):
                        continue
                    inside = shapely.contains_xy(surf, P[:, 0], P[:, 1])
                    off, wp = 0.0, None
                    if not inside.all():
                        out = P[~inside]
                        d = shapely.distance(surf, shapely.points(out))
                        j = int(np.argmax(d))
                        off, wp = float(d[j]), out[j]
                    onc = _oncoming(roads, t, P, node)
                    score = off + 0.15 * onc
                    if best is None or score < best[0]:
                        best = (score, off, onc, wp, ci)
                if best is None:
                    k += nc
                    continue
                _, off, onc, wp, bc = best
                ri_, ro_ = roads[t[1]["road"]], roads[t[2]["road"]]
                # real corners (both surfaces from the BGT) are paved out only where the semi really
                # can't make the turn (> BGT_PAVE m off: in reality it runs over a mountable kerb /
                # overrun strip there, which the BGT counts as pavement-side, not as carriageway)
                both_bgt = bool(ri_.get("bgt_surf") and ro_.get("bgt_surf"))
                if pave and off > (BGT_PAVE if both_bgt else 0.3) and ri_["cls"] in PAVE and ro_["cls"] in PAVE:
                    sp = _swept_poly(pts[k + bc], node)
                    if sp is not None:
                        add = _safe_paving(sp, area, surf, bld_tree, bld)
                        if add is None:
                            geos_fail[0] += 1
                        elif not add.is_empty and add.area < 400.0:
                            big = t[1]["road"] if RANKS.get(ri_["cls"], 0) >= RANKS.get(ro_["cls"], 0) else t[2]["road"]
                            try:
                                newp = shapely.make_valid(B.road_polys[big].union(add))
                                surf = _robust_union([surf, add.buffer(0.05)], area, geos_fail)
                            except shapely.errors.GEOSException:
                                geos_fail[0] += 1
                            else:
                                B.road_polys[big] = newp
                                paved.append((ji, big, float(add.area), off))
                                off, wp = 0.0, None
                k += nc
                res.append((ji, t[1], t[2], t[3], off, onc, wp))
    probs, stats = [], {"turns": len(res), "skipped": skipped[0], "off_0.5": 0, "off_1.0": 0, "oncoming_1.0": 0,
                        "paved": len(paved), "paved_m2": round(sum(p[2] for p in paved)),
                        "geometry_errors": geos_fail[0]}
    for ji, gi, go, kind, off, onc, wp in res:
        ri, ro = roads[gi["road"]], roads[go["road"]]
        main = ri["cls"] in MAIN and ro["cls"] in MAIN
        if off > 0.5:
            stats["off_0.5"] += 1
        if off > 1.0:
            stats["off_1.0"] += 1
        if onc > 1.0:
            stats["oncoming_1.0"] += 1
        if wp is None or off <= 0.5:
            continue
        sev = "error" if (main and off > 1.0) else "warn"
        name = lambda r: r["tags"].get("ref") or r["tags"].get("name") or r["cls"]
        node = B.junctions[ji]["p"]
        probs.append({"kind": "swept", "sev": sev, "e": round(float(node[0]), 2), "n": round(float(node[1]), 2),
                      "h": round(_h_at(ri, gi), 2), "heading": round(math.degrees(math.atan2(-gi["dir"][0], -gi["dir"][1])), 1),
                      "msg": f"semi turning {kind} from {name(ri)} into {name(ro)} runs {off:.1f} m off the road "
                             f"(best of the driving lines tried; worst at {wp[0]:.0f}, {wp[1]:.0f})",
                      "ways": [int(ri["id"]), int(ro["id"])], "road_in": gi["road"]})
    return probs, stats, res
