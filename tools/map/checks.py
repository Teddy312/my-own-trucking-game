"""
Checking pass: inspects the prepared map (Builder after heights and structures) and lists
problems with coordinates, so they can be visited in-game (Ctrl+N) instead of found by driving.

  clearance   two roads (or road over rail) at different levels with too little room between them
  joint       connected road pieces at different heights where they meet (a step)
  bump        a sudden kink in a road's own height profile
  slope       steeper than the road rulebook allows for that class (over 20 m)
  building    a building standing on an at-grade drivable road
  overlap     two drivable road surfaces overlap at one height (|dz| < 1 m) without being connected
              there (no shared node within 30 m / 150 m for slip roads, not pred/succ/neighbours)
  marking     a marking quad off the pavement, off the surface height there (> 0.25 m; > 4 m = on a
              bridge above / road below), a lane/edge line across another road outside junctions,
              give-way teeth pointing away from the approaching traffic
  missing     a placer skipped something beside a main road (placement report, tools/map/report.py)
  rule        the rulebook overrode the map data: a mapped width outside the allowed range (clamped),
              a bend still tighter than the minimum radius after smoothing, a bridge raised / tunnel
              lowered by more than a metre for clearance

Every rule in data/road_rules.json has a test here; the build prints a table with how many roads /
crossings each test checked and how many failed.

Written as <name>.problems.json next to the pack:
  {"version": 1, "counts": {kind: n}, "placement": [{source, found, placed, unit, skipped: {reason: n}}],
   "problems": [{kind, sev, e, n, h, heading, msg}, ...]}
sev is "error" (you will notice it / it can catch the truck) or "warn". Errors first, then by kind in
the order above. Not checked yet: flickering coplanar surfaces, yards unreachable from each other.
"""
import json
import math
from collections import Counter, defaultdict

import numpy as np
import shapely

import rules
from shapely import LineString, Point

SLOW = rules.SLOW
NOT_DRIVEN = SLOW + ("service",)


def _heading(c, k):
    k = int(np.clip(k, 1, len(c) - 1))
    d = c[k] - c[k - 1]
    return round(math.degrees(math.atan2(d[0], d[1])) % 360.0, 1)


def _at(r, s):
    """(e, n, h, heading) on road r at distance s along its centreline."""
    c, ss = r["c"], r["s"]
    e = float(np.interp(s, ss, c[:, 0]))
    n = float(np.interp(s, ss, c[:, 1]))
    h = float(np.interp(s, ss, r["h"]))
    return e, n, h, _heading(c, int(np.searchsorted(ss, s)))


def _speed(r):
    import re
    v = r["tags"].get("maxspeed", "")
    m = re.match(r"(\d+)", str(v))
    if m:
        return int(m.group(1))
    return int(rules.normal(r["cls"], "speed", 50))


def _name(r):
    t = r["tags"]
    return t.get("ref") or t.get("name") or t.get("highway", "road")


def run(B, out_path=None):
    roads = B.R.roads
    probs = []

    def add(kind, sev, e, n, h, hd, msg, ways=()):
        probs.append({"kind": kind, "sev": sev, "e": round(e, 2), "n": round(n, 2), "h": round(h, 2),
                      "heading": hd, "msg": msg, "ways": [int(roads[w]["id"]) for w in ways]})
        return probs[-1]

    # -- clearance at level crossings (the rule in _compute_heights should have fixed these)
    tests = defaultdict(lambda: [0, 0, 0.0])      # rule -> [checked, failed, worst]

    def tested(name, failed, worst=0.0):
        t = tests[name]
        t[0] += 1
        if failed:
            t[1] += 1
            t[2] = max(t[2], worst)

    clearance(B, add, tested)

    # -- joints: connected pieces must meet at one height
    at_vertex = defaultdict(list)
    for i, r in enumerate(roads):
        if len(r["c"]) < 2:
            continue
        co = np.asarray(r["line"].coords)
        for k in (0, len(co) - 1):
            at_vertex[(round(co[k][0], 2), round(co[k][1], 2))].append(i)
    lines = [LineString(r["c"]) if len(r["c"]) >= 2 else None for r in roads]
    for v, ids in at_vertex.items():
        ids = sorted(set(ids))
        if len(ids) < 2:
            continue
        p = Point(v)
        hs = []
        for i in ids:
            r = roads[i]
            if r["tags"].get("highway") in SLOW:
                continue
            s = lines[i].project(p)
            hs.append((float(np.interp(s, r["s"], r["h"])), i, s))
        if len(hs) < 2:
            continue
        hs.sort()
        d = hs[-1][0] - hs[0][0]
        if d > 0.25:
            e, n, h, hd = _at(roads[hs[0][1]], hs[0][2])
            add("joint", "error" if d > 0.6 else "warn", e, n, h, hd,
                f"{_name(roads[hs[0][1]])} / {_name(roads[hs[-1][1]])}: pieces meet {d:.2f} m apart in height",
                (hs[0][1], hs[-1][1]))

    # -- bumps and slopes along each drivable road
    for i, r in enumerate(roads):
        if len(r["c"]) < 3 or r["tags"].get("highway") in SLOW or r["s"][-1] < 6.0:
            continue
        ss = r["s"]
        u = np.arange(0.0, ss[-1], 2.0)
        hu = np.interp(u, ss, r["h"])
        if len(u) >= 3:
            k2 = np.abs(hu[2:] - 2 * hu[1:-1] + hu[:-2])
            k = int(np.argmax(k2))
            if k2[k] > 0.25:
                e, n, h, hd = _at(r, u[k + 1])
                add("bump", "error" if k2[k] > 0.5 else "warn", e, n, h, hd,
                    f"{_name(r)}: height kinks by {k2[k]:.2f} m within 4 m", (i,))
        if r["tags"].get("highway") in NOT_DRIVEN or ss[-1] < 20.0:
            continue
        w = 10                                        # 20 m window in 2 m steps
        if len(u) > w:
            gr = np.abs(hu[w:] - hu[:-w]) / (u[w:] - u[:-w])
            k = int(np.argmax(gr))
            lim = (rules.rule(r["cls"], "max_grade") or (0.07, 0.0, 0.08))[2]
            tested("max grade", gr[k] > lim + 0.005, gr[k] - lim)
            if gr[k] > lim + 0.005:
                e, n, h, hd = _at(r, u[k] + 10.0)
                add("slope", "error" if gr[k] > lim + 0.04 else "warn", e, n, h, hd,
                    f"{_name(r)}: {gr[k] * 100:.0f} % over 20 m (rulebook max for {r['cls']}: {lim * 100:.1f} %)", (i,))
        # curve radius (checked, not enforced yet): smallest radius over 3 points 15 m apart
        if ss[-1] >= 40.0 and r["tags"].get("junction") != "roundabout":
            q = np.arange(0.0, ss[-1], 15.0)
            if len(q) >= 3:
                P = np.column_stack([np.interp(q, ss, r["c"][:, 0]), np.interp(q, ss, r["c"][:, 1])])
                a = np.linalg.norm(P[1:-1] - P[:-2], axis=1)
                b = np.linalg.norm(P[2:] - P[1:-1], axis=1)
                c2 = np.linalg.norm(P[2:] - P[:-2], axis=1)
                cross = np.abs((P[1:-1, 0] - P[:-2, 0]) * (P[2:, 1] - P[:-2, 1]) - (P[1:-1, 1] - P[:-2, 1]) * (P[2:, 0] - P[:-2, 0]))
                rad = np.where(cross > 1e-6, a * b * c2 / np.maximum(2 * cross, 1e-9), 1e9)
                k = int(np.argmin(rad))
                spd = _speed(r)
                need_r = rules.min_radius_for(r["cls"], spd)
                if need_r:                 # town streets have no curve rule (their corners are junctions)
                    bad = rad[k] < need_r * 0.8
                    tested("min curve radius", bad, need_r - rad[k])

    # -- junction templates: roundabouts within the rulebook's size range
    rb = rules.data().get("junctions", {}).get("roundabout", {}).get("inscribed_diameter", {})
    for (cx, cy), rad, ids in getattr(B, "rings", []):
        dia = 2 * rad + max(roads[i]["width"] for i in ids)
        tested("roundabout diameter", not (rb.get("min", 0) <= dia <= rb.get("max", 999)),
               max(rb.get("min", 0) - dia, dia - rb.get("max", 999)))

    # -- acceleration / exit lanes the generator added: as long as the rulebook asks
    for r in roads:
        for kind, got in r.get("ramp_len", {}).items():
            key = "accel_lane" if kind == "entry" else "exit_lane"
            rl = rules.rule(r["cls"], key) or rules.rule("motorway_link", key)
            if rl:
                tested("acceleration / exit lane length", got < rl[1] - 1.0, rl[1] - got)

    # -- swept path of the design semi through every truck turn (computed during the build)
    sw = getattr(B, "swept", None)
    if sw is None and getattr(B, "junctions", None) is not None:
        import swept as swept_mod
        sw = swept_mod.run(B)
    if sw is not None:
        sprobs, sstats, sres = sw
        for p in sprobs:
            q = dict(p)
            q.pop("road_in", None)
            probs.append(q)
        for r_ in sres:
            tested("swept path: design semi stays on the road", r_[4] > 0.5, r_[4])
            tested("swept path: into the oncoming lane (info)", r_[5] > 1.0, r_[5])

    # -- lane widths: every road's width must fit its class (mapped widths outside are clamped)
    for i, r in enumerate(roads):
        lw = rules.rule(r["cls"], "lane_width")
        if not lw or len(r["c"]) < 2 or "bgt_lr" in r:      # (a width measured from the BGT is the real one)
            continue
        sh = sum((rules.rule(r["cls"], k) or (0, 0, 0))[2] for k in ("shoulder_right", "shoulder_left")) + 1.0 + 0.8
        lo = r["lanes"] * lw[1] - 0.01
        hi = r["lanes"] * lw[2] + sh + 0.01
        tested("road width", not (lo <= r["width"] <= hi), max(lo - r["width"], r["width"] - hi))
    # official data (WKD, tools/map/official.py): our width / lane count vs Rijkswaterstaat's
    for j2, r in enumerate(roads):
        o = r.get("official")
        if not o or o.get("cover", 0) < 0.6 or len(r["c"]) < 2 or r["cls"] in SLOW:
            continue
        if "width" in o and o["width"] > 0.5:
            d = r["width"] - o["width"]
            # statistic only for now: WKD widths differ both ways by ~3.5 m (what they measure isn't settled)
            tested("width vs official (WKD), within 2 m (info)", abs(d) > 2.0, abs(d))
        if "lanes" in o and r.get("lanes"):
            d = int(r["lanes"]) - int(o["lanes"])
            tested("lanes vs official (rijkswegen)", d != 0, abs(d))
            if d != 0 and r["cls"] in ("motorway", "trunk") and o.get("cover", 0) >= 0.8 and lines[j2].length >= 300:
                e, n, h, hd = _at(r, lines[j2].length / 2)
                add("official", "warn", e, n, h, hd,
                    f"{_name(r)}: {r['lanes']} lanes, official {o['lanes']}", (j2,))
    # other overrides: bends still tighter than the rulebook after smoothing, structures raised or
    # lowered by more than a metre for clearance (both worth a look in-game)
    by_id = {int(r["id"]): j for j, r in enumerate(roads)}
    for cls, key, where, msg, way in rules.notes:
        j = by_id.get(int(way)) if way is not None else None
        if j is None or len(roads[j]["c"]) < 2:
            continue
        r = roads[j]
        e, n, h, hd = _at(r, lines[j].project(Point(where)))
        add("rule", "warn", e, n, h, hd, f"{_name(r)}: {msg}", (j,))
    for cls, key, osm, used, where in rules.clamps:
        if where and cls not in SLOW:
            add("rule", "warn", where[0], where[1], 0.0, 0.0,
                f"{cls} {key.replace('_', ' ')}: mapped {osm:.1f} m is outside the rulebook range, used {used:.1f} m")

    # -- buildings on at-grade drivable roads
    drive = [i for i, r in enumerate(roads)
             if len(r["c"]) >= 2 and not r["elev"] and r["tags"].get("highway") not in NOT_DRIVEN
             and r["tags"].get("tunnel") in (None, "no") and r["tags"].get("covered") in (None, "no")]
    if drive and B.R.buildings:
        tree = shapely.STRtree([B.road_polys[i] for i in drive])
        # (skybridges / buildings on min_height, kind 10 = build_map.B_SKYBRIDGE, stand over the road)
        polys = np.array([b[0] if len(b) < 5 or b[4][0] != 10 else Point(0, 0).buffer(0.01)
                          for b in B.R.buildings], dtype=object)
        bi, ri = tree.query(polys, predicate="intersects")
        seen = set()
        lifted = {k for k, b in enumerate(B.R.buildings) if len(b) > 4 and len(b[4]) > 1 and int(b[4][1]) & 0x80}
        for b_idx, r_idx in zip(bi, ri):
            if b_idx in seen or b_idx in lifted:      # lifted over the road (buildings.resolve)
                continue
            i = drive[r_idx]
            a = polys[b_idx].intersection(B.road_polys[i]).area
            if a > 4.0:
                c = polys[b_idx].centroid
                r = roads[i]
                e, n, h, hd = _at(r, lines[i].project(c))
                if float(B.R.buildings[b_idx][1]) < h + 0.1:
                    continue                    # the road runs on top of it (roof / deck parking)
                seen.add(b_idx)
                add("building", "error" if a > 20 else "warn", e, n, h, hd,
                    f"building on {_name(r)} ({a:.0f} m2)", (i,))
    # -- buildings through each other (buildings.resolve trims the smaller; towers on podiums stay)
    if B.R.buildings:
        bl = B.R.buildings
        polys = np.array([b[0] for b in bl], dtype=object)
        import buildings as _bm
        a_, c_, ar = _bm.overlap_pairs(polys, 4.0)
        area = shapely.area(polys)
        n_ov = 0
        for x, y, v in zip(a_.tolist(), c_.tolist(), ar.tolist()):
            if v <= 4.0:
                continue
            sm, bg = (x, y) if area[x] < area[y] else (y, x)
            if v >= 0.9 * area[sm] and float(bl[sm][1]) > float(bl[bg][1]) + 2.0:
                continue                    # tower on a podium
            lx = len(bl[x]) > 4 and len(bl[x][4]) > 1 and int(bl[x][4][1]) & 0x80
            ly = len(bl[y]) > 4 and len(bl[y][4]) > 1 and int(bl[y][4][1]) & 0x80
            if bool(lx) != bool(ly):
                continue                    # a lifted skybridge meeting a building
            n_ov += 1
            c = polys[sm].centroid
            add("building", "warn", c.x, c.y, float(bl[sm][3]), 0.0,
                f"buildings through each other ({v:.0f} m2)")
        t_ = tests["buildings: no two through each other (> 4 m2)"]
        t_[0] += len(polys)
        t_[1] += n_ov

    def tested_many(name, n, bad, worst=0.0):
        t = tests[name]
        t[0] += n
        t[1] += bad
        t[2] = max(t[2], worst)

    # -- overlapping roads, road markings, placement report (detect step)
    import time
    t0 = time.time()
    n_ov = overlaps(B, add, tested_many)
    print(f"  checks: {n_ov} overlapping road pairs ({time.time() - t0:.0f}s)", flush=True)
    t0 = time.time()
    markings(B, add, tested, tested_many)
    junction_boxes(B, add, tested)
    surface_sweep(B, add, tested_many)
    lanes(B, add, tested_many)
    print(f"  checks: markings ({time.time() - t0:.0f}s)", flush=True)
    place_rows = placement(B, add)
    print_placement(place_rows)

    P = getattr(B, "P", None)
    if P and P.get("ignore"):
        import patches
        n0 = len(probs)
        probs[:] = [p for p in probs if not patches.ignored(P, p)]
        print(f"  checks: {n0 - len(probs)} problems ignored (data/map_patches.json)", flush=True)
    area = getattr(B, "check_area", None)
    if area:            # small-area build (build_map --area): only problems inside the area itself
        n0 = len(probs)
        probs[:] = [p for p in probs if area[0] <= p["e"] <= area[2] and area[1] <= p["n"] <= area[3]]
        print(f"  checks: {n0 - len(probs)} problems outside the area left out (rule tests count the whole "
              f"prepared area)", flush=True)
    order = {"error": 0, "warn": 1}
    rank = {"clearance": 0, "joint": 1, "bump": 2, "slope": 3, "building": 4, "swept": 5, "overlap": 6, "marking": 7, "rule": 8,
            "official": 9, "missing": 10, "lane": 7}
    probs.sort(key=lambda p: (order[p["sev"]], rank.get(p["kind"], 9), p["e"], p["n"]))
    counts = defaultdict(lambda: [0, 0])
    for p in probs:
        counts[p["kind"]][order[p["sev"]]] += 1
    print("  checks: " + (", ".join(f"{k} {v[0]} errors / {v[1]} warnings" for k, v in sorted(counts.items()))
                          or "no problems"), flush=True)
    print("  rule tests (data/road_rules.json):", flush=True)
    for name, (n_, bad, worst) in sorted(tests.items()):
        print(f"    {name:32s} {n_:7d} checked, {bad:5d} fail" + (f" (worst {worst:.2f})" if bad else ""), flush=True)
    for line in rules.summary():
        print("    rulebook " + line, flush=True)
    if out_path:
        with open(out_path, "w") as f:
            json.dump({"version": 1, "counts": {k: {"error": v[0], "warn": v[1]} for k, v in counts.items()},
                       "placement": place_rows,
                       "rule_tests": {k: {"checked": v[0], "failed": v[1], "worst": round(v[2], 2)} for k, v in tests.items()},
                       "problems": probs}, f, indent=0)
    return probs


# ---------------------------------------------------------------- overlapping roads
MAIN_CLS = ("motorway", "trunk", "primary", "secondary",
            "motorway_link", "trunk_link", "primary_link", "secondary_link")
JUNCTION_R = 30.0            # overlap this close to a node both roads share belongs to that junction
MERGE_R = 150.0              # slip road + main road sharing a node: the merge taper / gore



def _layer_kind(r):
    """'road' or 'path' (cycle / foot / steps ...) for the clearance tests by layer pair."""
    return "path" if r["tags"].get("highway") in SLOW else "road"


def clearance(B, add, tested):
    """Clearance at every level crossing (the rule in _compute_heights should have fixed these):
    structures (bridge over / tunnel under) and ramps (an untagged way on another layer that the
    heights lifted off the ground) over roads, paths and railways. One rule test per layer pair."""
    roads = B.R.roads
    n = 0
    for iu, jl, pt, su, sl, need, need_norm in getattr(B, "_crossings", []):
        ru = roads[iu]
        hu = float(np.interp(su, ru["s"], ru["h"]))
        if jl >= 0:
            rl = roads[jl]
            hl = float(np.interp(sl, rl["s"], rl["h"]))
            below = _name(rl)
        else:
            hl = getattr(B, "_rail_h", {}).get(tuple(pt))
            if hl is None:
                hl = float(B.T.raster(np.array([pt[0]]), np.array([pt[1]]))[0])
            below = "railway"
        room = hu - hl
        structural = ru["H"] != 0 or (jl >= 0 and roads[jl]["H"] < 0)
        lifted = hu - float(np.interp(su, ru["s"], ru["g"])) > 0.5 or (
            jl >= 0 and float(np.interp(sl, roads[jl]["s"], roads[jl]["g"])) - hl > 0.5)
        if not structural and not lifted:
            continue        # layers differ but both lie on their ground there: an at-grade crossing
        pair = f"{_layer_kind(ru)} over {_layer_kind(roads[jl]) if jl >= 0 else 'rail'}"
        tested("clearance (free height + deck)", room < need - 0.1, need - room)
        tested(f"clearance {pair}", room < need - 0.1, need - room)
        if room < need - 0.1:
            n += 1
            # surfaces closer than ~2.5 m: the road below runs into the deck
            sev = "error" if room < 4.2 and jl >= 0 and roads[jl]["tags"].get("highway") not in SLOW else (
                "error" if room < 2.3 else "warn")
            if jl >= 0:
                e, n_, h, hd = _at(roads[jl], sl)       # stand on the road below, looking along it
            else:
                e, n_, h, hd = _at(ru, su)
            add("clearance", sev, e, n_, h, hd,
                f"{_name(ru)} over {below}: {room:.1f} m between the surfaces, needs {need:.1f} m ({pair})",
                (iu, jl) if jl >= 0 else (iu,))
    return n

def _nkey(p):
    return (round(p[0], 1), round(p[1], 1))


def _road_h(B, idx, pts):
    """Surface height of road idx[k] at point pts[k] (vectorised; centreline profile)."""
    roads = B.R.roads
    idx = np.asarray(idx)
    s = shapely.line_locate_point(B.road_lines[idx], shapely.points(pts))
    out = np.zeros(len(idx))
    order = np.argsort(idx, kind="stable")
    js, starts = np.unique(idx[order], return_index=True)
    for j, a, b in zip(js.tolist(), starts.tolist(), list(starts[1:]) + [len(order)]):
        m = order[a:b]
        out[m] = np.interp(s[m], roads[j]["s"], roads[j]["h"])
    return out


def overlaps(B, add, tested_many):
    """Two drivable roads whose driving lanes (centreline +- the lanes' half width, so shoulders,
    rounded junction corners, swept-path paving and paved medians don't count) overlap at one
    height without being connected there: no node both share within 30 m (a junction, also via a
    short connector piece), not pred/succ/neighbours, and for slip roads / same-direction
    parallel pieces no node of theirs or their neighbours shared within 150 m (merge tapers)."""
    roads = B.R.roads
    drv = [i for i, r in enumerate(roads) if r["tags"].get("highway") not in SLOW and len(r["c"]) >= 2
           and not B.road_polys[i].is_empty]
    if not drv:
        return 0

    def core_hw(r):
        if "half" in r and r["oneway"] and np.ndim(r["half"]):
            hw = float(np.mean(r["half"]))
        else:
            hw = r["width"] / 2
        return max(0.5, min(hw, r["width"] / 2) - 0.2)
    polys = shapely.buffer(np.array([LineString(roads[i]["c"]) for i in drv], dtype=object),
                           np.array([core_hw(roads[i]) for i in drv]), cap_style="flat", quad_segs=2)
    polys = shapely.make_valid(polys)
    tree = shapely.STRtree(polys)
    qa, qb = tree.query(polys, predicate="intersects")
    keep = qa < qb
    qa, qb = qa[keep], qb[keep]
    nodes = {}
    for i in drv:
        nodes[i] = {_nkey(p) for p in roads[i]["line"].coords}
    by_node = defaultdict(set)
    for i in drv:
        for k in nodes[i]:
            by_node[k].add(i)

    def nbr_nodes(i):
        """Nodes of road i and of every road sharing a node with it."""
        out = set(nodes[i])
        for k in nodes[i]:
            for c in by_node[k]:
                out |= nodes[c]
        return out
    ramp_pairs = {frozenset((f[0], f[1])) for f in getattr(B, "ramps", [])}
    n_found = 0
    sel = []
    for x, (a_, b_) in enumerate(zip(qa.tolist(), qb.tolist())):
        a, b = drv[a_], drv[b_]
        ra, rb = roads[a], roads[b]
        if b in (ra["pred"], ra["succ"]) or b in ra.get("nbrs", ()) or ra["id"] == rb["id"]:
            continue
        sel.append(x)
    sel = np.array(sel, dtype=np.int64)
    qa, qb = qa[sel], qb[sel]
    ovs = shapely.intersection(polys[qa], polys[qb])
    big = shapely.area(ovs) >= 1.0
    for a_, b_, ov in zip(qa[big].tolist(), qb[big].tolist(), ovs[big]):
        a, b = drv[a_], drv[b_]
        ra, rb = roads[a], roads[b]
        # sample the overlap on a grid: only the part where both surfaces are within 1 m in height
        x0, y0, x1, y1 = ov.bounds
        st = max(0.7, math.sqrt(ov.area / 150.0))
        gx, gy = np.meshgrid(np.arange(x0 + st / 2, x1, st), np.arange(y0 + st / 2, y1, st))
        gx, gy = gx.ravel(), gy.ravel()
        inside = shapely.contains_xy(ov, gx, gy)
        P = np.column_stack([gx[inside], gy[inside]])
        if not len(P):
            rp = ov.representative_point()
            P = np.array([[rp.x, rp.y]])
        dz = np.abs(_road_h(B, np.full(len(P), a), P) - _road_h(B, np.full(len(P), b), P))
        same = dz < 1.0
        if ov.area * float(same.mean()) <= 1.0:
            continue
        P = P[same]
        # connected at a junction: drop the overlap within 30 m of a node both share (also through
        # a short connector piece between them)
        shared = nodes[a] & nodes[b]
        for k in nodes[a]:
            for c in by_node[k]:
                if c not in (a, b) and roads[c]["s"][-1] < 60.0 and nodes[c] & nodes[b]:
                    shared |= {k} | (nodes[c] & nodes[b])
        if shared:
            S = np.array(list(shared))
            d2 = ((P[:, None, :] - S[None, :, :]) ** 2).sum(axis=2).min(axis=1)
            P = P[d2 > JUNCTION_R ** 2]
        if len(P) * st * st <= 1.0:
            continue
        # slip roads and same-direction pieces merging / splitting: connected within 150 m
        c = P.mean(axis=0)
        ta = _tangent(ra, B.road_lines[a], c)
        tb = _tangent(rb, B.road_lines[b], c)
        if (ra["cls"].endswith("_link") or rb["cls"].endswith("_link") or frozenset((a, b)) in ramp_pairs
                or (ra["oneway"] and rb["oneway"] and float(ta @ tb) > 0.8)):
            S = nbr_nodes(a) & nbr_nodes(b)
            if S:
                S = np.array(list(S))
                if (((S - c) ** 2).sum(axis=1) < MERGE_R ** 2).any():
                    continue
        area = len(P) * st * st
        n_found += 1
        main = ra["cls"] in MAIN_CLS or rb["cls"] in MAIN_CLS
        lo, hi = (a, b) if RANK_OF(ra) <= RANK_OF(rb) else (b, a)
        e, n, h, hd = _at(roads[lo], B.road_lines[lo].project(Point(c)))
        cross = abs(float(ta @ tb)) < 0.5
        add("overlap", "error" if main and area > 5.0 else "warn", float(c[0]), float(c[1]), h, hd,
            f"{_name(roads[lo])} ({roads[lo]['cls']}) and {_name(roads[hi])} ({roads[hi]['cls']}): lanes overlap "
            f"{area:.0f} m2 at one height, {'crossing' if cross else 'side by side'} without a shared node", (lo, hi))
    tested_many("overlap: unconnected roads at one height (pairs)", len(qa), n_found)
    return n_found


def _tangent(r, line, p):
    sk = line.project(Point(p))
    k = int(np.clip(np.searchsorted(r["s"], sk), 1, len(r["c"]) - 1))
    t = r["c"][k] - r["c"][k - 1]
    return t / max(float(np.hypot(*t)), 1e-6)


def RANK_OF(r):
    return MAIN_CLS.index(r["cls"]) if r["cls"] in MAIN_CLS else 99


# ---------------------------------------------------------------- road markings
MARK_GROUND = 0.03          # build_map.GROUND_MARK
TOL_Z = 0.25


LINE_EVERY = 4


def markings(B, add, tested, tested_many):
    """Marking quads (B.marks_by_tile + B.marks_meta): on the pavement, at the height of the surface
    there, lane/edge lines not running across another road outside junctions, give-way teeth
    pointing at the approaching traffic."""
    meta_by = getattr(B, "marks_meta", None)
    if meta_by is None:
        print("  checks: markings not checked (builder without marks_meta)", flush=True)
        return
    roads = B.R.roads
    import build_map as bm
    Q, ROADI, SRC, EDGE = [], [], [], []       # SRC 0 line, 1 junction, 2 gore, 3 splitter, EDGE 1 = edge line
    JIDX = []
    for k, chunks in B.marks_by_tile.items():
        metas = meta_by.get(k, [])
        for q, m in zip(chunks, metas):
            if not len(q):
                continue
            Q.append(q)
            if m[0] == "line":
                ROADI.append(np.full(len(q), m[1]))
                SRC.append(np.zeros(len(q), np.int8))
                EDGE.append(np.asarray(m[2], np.int8))
                JIDX.append(np.full(len(q), -1))
            elif m[0] == "junction":
                ROADI.append(np.full(len(q), -1))
                SRC.append(np.ones(len(q), np.int8))
                EDGE.append(np.zeros(len(q), np.int8))
                JIDX.append(m[1])
            else:
                ROADI.append(np.full(len(q), -1))
                SRC.append(np.where(m[1] < m[2], 2, 3).astype(np.int8))
                EDGE.append(np.zeros(len(q), np.int8))
                JIDX.append(np.full(len(q), -1))
    if not Q:
        return
    Q = np.concatenate(Q)
    ROADI, SRC, EDGE, JIDX = (np.concatenate(x) for x in (ROADI, SRC, EDGE, JIDX))
    # memory: lane/edge lines are continuous, so every LINE_EVERY-th quad finds the same problems
    # (2.4 M quads on the Rotterdam map as shapely points on top of the builder ran out of 7 GB)
    keep = (SRC != 0) | (np.arange(len(Q)) % LINE_EVERY == 0)
    Q = Q[keep]
    ROADI, SRC, EDGE, JIDX = ROADI[keep], SRC[keep], EDGE[keep], JIDX[keep]
    # (junction marks in full precision for the give-way teeth test: float32 has ~0.5 m steps at
    # northings near 5.75 million, so a 0.7 m tooth's apex vector came out as 0 or 1 m - false alarms)
    JQ_AT = np.nonzero(SRC == 1)[0]
    JQ = Q[JQ_AT, :, :2].copy()
    Q = Q.astype(np.float32)
    del keep
    # junction marks: their road from the sign spots (q0 = first quad of each approach)
    spots = getattr(B, "sign_spots", [])
    q0 = np.array([sp.get("q0", -1) for sp in spots])
    if len(q0) and (q0 >= 0).all():
        jm = JIDX >= 0
        sk = np.searchsorted(q0, JIDX[jm], side="right") - 1
        ROADI[jm] = np.array([spots[x]["road"] for x in sk])
    cen = Q[:, :, :2].mean(axis=1)
    zq = Q[:, :, 2].mean(axis=1)
    N = len(Q)
    print(f"  checks: {N:,} marking quads (lane/edge lines: every {LINE_EVERY}th)", flush=True)
    srcname = ("line", "junction mark", "gore hatching", "splitter island")
    pts = shapely.points(cen)
    drv = [i for i, r in enumerate(roads) if len(r["c"]) >= 2 and not B.road_polys[i].is_empty]
    drv = np.array(drv)
    surf = list(B.road_polys[i] for i in drv)
    apr = [g for g in B.R.landuse.get("apron", [])]
    tree = shapely.STRtree(np.array(surf + apr, dtype=object))
    pi, gi = tree.query(pts, predicate="dwithin", distance=0.3)
    on = np.zeros(N, bool)
    on[pi] = True
    # candidate (quad, road) pairs, roads only
    rm = gi < len(surf)
    pi, ri = pi[rm], drv[gi[rm]]
    # (a) off the pavement
    reported = defaultdict(int)

    def where_road(k):
        if ROADI[k] >= 0:
            return int(ROADI[k])
        j = B.road_tree.query_nearest(pts[k])
        return int(j[0]) if len(j) else -1

    def put(k, kind_msg, main_force=None, extra_ways=()):
        j = where_road(k)
        key = (kind_msg, j, int(cen[k, 0] // 50), int(cen[k, 1] // 50))
        reported[key] += 1
        if reported[key] > 1:
            return
        main = (roads[j]["cls"] in MAIN_CLS) if j >= 0 else False
        if main_force is not None:
            main = main_force
        if j >= 0:
            e, n, h, hd = _at(roads[j], B.road_lines[j].project(pts[k]))
        else:
            e, n, h, hd = float(cen[k, 0]), float(cen[k, 1]), float(zq[k]), 0.0
        nm = _name(roads[j]) if j >= 0 else "?"
        what = ("edge line" if EDGE[k] else "lane line") if SRC[k] == 0 else srcname[SRC[k]]
        q = add("marking", "error" if main else "warn", e, n, h, hd,
                f"{nm}: {what} {kind_msg}", ((j,) if j >= 0 else ()) + tuple(extra_ways))
        q["at"] = [round(float(cen[k, 0]), 2), round(float(cen[k, 1]), 2), round(float(zq[k]), 2)]

    off = np.nonzero(~on)[0]
    # only report quads clearly beside the asphalt: in hairpin bends (R < ~15 m) the road outline
    # and the edge-line offsets differ by 0.3-0.6 m (stats keep the 0.3 m test)
    far = shapely.distance(tree.geometries.take(tree.query_nearest(pts[off], return_distance=False, all_matches=False)[1]),
                           pts[off]) > 0.6 if len(off) else np.zeros(0, bool)
    for k in off[far]:
        put(k, "off the pavement")
    tested_many("marking on the pavement (0.3 m)", N, len(off))
    # (b) height of the visible surface there: the draped at-grade cover (highest priority, then
    # nearest centreline) or any built (elevated / sunken) road surface
    r_elev = np.array([bool(r["elev"]) for r in roads])
    r_yoff = np.array([B._yoff(r) if r["elev"] else MARK_GROUND for r in roads])
    r_prio = np.array([bm.GROUP_PRIO[bm.ROAD[r["cls"]][2]] * 10 + bm.RANK.get(r["cls"], 0) for r in roads])
    elev = r_elev[ri]
    hs = _road_h(B, ri, cen[pi])
    # own markings on a built road sit at its render offset; junction marks / gores at GROUND_MARK
    zoff = np.where(SRC[pi] == 0, r_yoff[np.maximum(ROADI[pi], 0)], MARK_GROUND)
    # draped candidate: lexsort by -prio then distance, first per quad
    prio = r_prio[ri]
    dist = shapely.distance(B.road_lines[ri], pts[pi])
    g = ~elev
    best_dz = np.full(N, np.inf)
    dz = np.abs(zq[pi] - zoff - hs)
    if g.any():
        gp, gd, gpr, gdz = pi[g], dist[g], prio[g], dz[g]
        order = np.lexsort((gd, -gpr, gp))
        gp, gdz = gp[order], gdz[order]
        first = np.r_[True, gp[1:] != gp[:-1]]
        np.minimum.at(best_dz, gp[first], gdz[first])
    if elev.any():
        np.minimum.at(best_dz, pi[elev], dz[elev])
    # a line of a built road is at home on that road even where its quad centre lies a few cm outside the
    # ribbon's outline (stacked roads: the only surface "found" there was the road underneath)
    own = np.nonzero((SRC == 0) & (ROADI >= 0) & r_elev[np.maximum(ROADI, 0)])[0]
    if len(own):
        h_own = _road_h(B, ROADI[own], cen[own])
        best_dz[own] = np.minimum(best_dz[own], np.abs(zq[own] - r_yoff[ROADI[own]] - h_own))
    ok = best_dz <= TOL_Z
    has = np.isfinite(best_dz)
    jn = [J["p"] for J in getattr(B, "junctions", [])]
    jtree = shapely.STRtree([Point(p) for p in jn]) if jn else None
    near_j = np.zeros(N, bool)
    if jtree is not None:
        a_, _ = jtree.query(pts, predicate="dwithin", distance=30.0)
        near_j[a_] = True
    bad = np.nonzero(has & ~ok)[0]
    bins = Counter()
    for k in bad:
        d = best_dz[k]
        bins[("> 4 m" if d > 4 else "1-4 m" if d > 1 else "0.25-1 m", "near a junction" if near_j[k] else "elsewhere",
              ("edge" if EDGE[k] else "lane") if SRC[k] == 0 else srcname[SRC[k]])] += 1
        if d > 1.0 or not near_j[k]:      # near junctions a few dm under a crossing road's edge is common
            # under 1 m: mostly a slip road's edge line on the main road's shoulder before the gore,
            # where the two profiles differ (the terrain takes the main road's height): warn only
            put(k, f"{d:.1f} m off the road surface there" + (" (on a bridge above / road below)" if d > 4.0 else ""),
                main_force=None if d > 1.0 else False)
    print("  checks: markings off the surface height: " + ", ".join(f"{'/'.join(k)} {v}" for k, v in sorted(bins.items())), flush=True)
    n_b = len(bad)
    tested_many("marking at the surface height (0.25 m)", int(has.sum()), n_b)
    # (c) lane/edge lines across another road's surface outside junctions
    lm = np.nonzero(SRC == 0)[0]
    inner = shapely.buffer(np.array([B.road_polys[i] for i in drv], dtype=object), -0.6)
    itree = shapely.STRtree(inner)
    cand = lm[~near_j[lm]]
    ci, cj = itree.query(pts[cand], predicate="within")
    pairs = defaultdict(list)
    for x, y in zip(ci.tolist(), cj.tolist()):
        k = cand[x]
        i = int(ROADI[k])
        j = int(drv[y])
        r = roads[i]
        if j == i or j in (r["pred"], r["succ"]) or j in r.get("nbrs", ()) or roads[j]["id"] == r["id"]:
            continue
        if roads[j]["tags"].get("highway") in SLOW:
            continue
        pairs[(i, j)].append(k)
    n_c = 0
    for (i, j), ks in pairs.items():
        if len(ks) < 3:
            continue
        ks = np.array(ks)
        hj = _road_h(B, np.full(len(ks), j), cen[ks])
        hi = _road_h(B, np.full(len(ks), i), cen[ks])
        same = np.abs(hj - hi) < 1.5
        if same.sum() < 3:
            continue
        n_c += 1
        k = ks[same][len(ks[same]) // 2]
        put(k, f"runs across {_name(roads[j])} ({int(same.sum())} quads, not at a junction)", extra_ways=(j,))
    # (d) give-way teeth: apex towards the approaching traffic (away from the junction node)
    n_d = 0
    nd_checked = 0
    if len(q0):
        # teeth are triangles (last corner doubled) among the junction quads
        jm = np.nonzero((SRC == 1) & np.all(Q[:, 2] == Q[:, 3], axis=1))[0]
        sk = np.searchsorted(q0, JIDX[jm], side="right") - 1
        for k, x in zip(jm.tolist(), sk.tolist()):
            sp = spots[x]
            node = np.asarray(sp["node"], float)
            qj = JQ[np.searchsorted(JQ_AT, k)]
            base = (qj[0] + qj[1]) / 2
            ap = qj[2] - base
            out = base - node
            nd_checked += 1
            r = roads[sp["road"]]
            # driving direction of a one-way road near the mark (independent of the leg geometry)
            # (two-way: away from the node; one-way: against the traffic only - a road end moved onto
            # the real pavement can lie metres beside the OSM node, so "away from the node" is sideways)
            wrong = float(ap @ out) <= 0 if not r["oneway"] else False
            if r["oneway"]:
                sl = B.road_lines[sp["road"]].project(Point(base))
                kk = int(np.clip(np.searchsorted(r["s"], sl), 1, len(r["c"]) - 1))
                t = r["c"][kk] - r["c"][kk - 1]
                if r["tags"].get("oneway") == "-1":
                    t = -t
                wrong |= float(ap @ t) >= 0              # apex must face against the traffic
            tested("give-way teeth face the approaching traffic", wrong)
            if wrong:
                n_d += 1
                put(k, "give-way teeth point away from the approaching traffic")
    print(f"  checks: markings: {len(off)} off the pavement, {n_b} at the wrong height, {n_c} lines across "
          f"other roads, {n_d} of {nd_checked} give-way teeth the wrong way", flush=True)


# ---------------------------------------------------------------- placement report
def junction_boxes(B, add, tested):
    """Junction areas (junctions.areas): every stop line / give-way sits at a real approach (outside the
    box), lights and signs are not inside the box, a signalised box has its approaches marked, and the
    box isn't so big that clustering joined two separate junctions."""
    roads = B.R.roads
    areas = getattr(B, "jareas", [])
    if not areas:
        return
    boxes = [c["poly"].buffer(-1.0) for c in areas]
    tree = shapely.STRtree(boxes)
    spots = getattr(B, "sign_spots", [])
    by_cluster = defaultdict(int)
    for sp in spots:
        if sp.get("cluster", -1) >= 0:
            by_cluster[sp["cluster"]] += 1
        inside = tree.query(shapely.Point(sp["p"]), predicate="within")
        tested("junction box: stop line / give-way at an approach, not inside the box", len(inside) > 0)
        if len(inside):
            r = roads[sp["road"]]
            add("junction", "error", float(sp["p"][0]), float(sp["p"][1]), float(sp["z"]),
                math.degrees(math.atan2(sp["t"][0], sp["t"][1])) % 360,
                f"{_name(r)}: {sp['kind']} mark inside the junction box", [sp["road"]])
    for c in areas:
        ext_in = 0
        for k, g in c["legs"]:
            r = roads[g["road"]]
            towards_end = (not g["fwd"]) if "mid" in g else (not g["start"])
            if not r["oneway"] or towards_end != (r["tags"].get("oneway") == "-1"):
                ext_in += 1
        if c["signals"]:
            ok = by_cluster.get(c["id"], 0) > 0 or ext_in == 0
            tested("junction box: signalised box has stop lines", not ok)
            if not ok:
                add("junction", "warn", float(c["p"][0]), float(c["p"][1]), 0.0, 0.0,
                    f"signalised junction ({len(c['members'])} nodes, {ext_in} approaches) without stop lines")
        x0, y0, x1, y1 = c["poly"].bounds
        big = max(x1 - x0, y1 - y0) > 160.0
        tested("junction box: smaller than 160 m (no two junctions joined)", big, max(x1 - x0, y1 - y0))
        if big:
            add("junction", "warn", float(c["p"][0]), float(c["p"][1]), 0.0, 0.0,
                f"junction box {max(x1 - x0, y1 - y0):.0f} m across ({len(c['members'])} nodes): two junctions joined?")


def placement(B, add):
    """Rows (source, found, placed, unit, {reason: n}) from the report.py hooks + the data; kind
    "missing" problems for skips beside main roads. Returns the rows."""
    import report
    import junctions as jmod
    rep = getattr(B, "placement", None) or report.Report()
    roads = B.R.roads
    rows = []
    spots_missing = []                         # (src, reason, e, n, road)

    def row(src, found, placed, reasons, unit=""):
        rows.append({"source": src, "found": round(float(found), 1), "placed": round(float(placed), 1),
                     "unit": unit, "skipped": {k: round(float(v), 1) for k, v in reasons.items() if v}})

    def hooked(src):
        return {r_: v for (s_, r_), v in rep.skipped.items() if s_ == src}

    def spots_of(src):
        for (s_, r_), lst in rep.spots.items():
            if s_ == src:
                for e, n, j, amt in lst:
                    spots_missing.append((src, r_, e, n, j, amt))

    # -- junction approaches: give-way signs (minor legs, roundabout entries) and traffic lights
    found = Counter()
    # per junction box (inner connectors carry no marks), else per junction node
    for J in getattr(B, "mark_junctions", None) or getattr(B, "junctions", []):
        for g in J["legs"]:
            r = roads[g["road"]]
            if J["type"] == "roundabout" and r["tags"].get("junction") in ("roundabout", "circular"):
                continue
            if J["type"] == "priority" and g["major"]:
                continue
            if not jmod._inbound(r, g) or (r["cls"] == "service" and J["type"] != "roundabout"):
                continue
            found["signals" if J["type"] == "signals" else "give-way"] += 1
    sp = getattr(B, "sign_spots", [])
    n_sig = sum(1 for s in sp if s["kind"] == "signals")
    n_gw = len(sp) - n_sig
    # the marks() hook doesn't say which kind: split by what is unmarked
    gw_r = hooked("give-way signs")
    gw_unmarked = found["give-way"] - n_gw
    gw_r["no give-way mark (leg never leaves the junction surfaces within 40 m)"] = max(0, gw_unmarked)
    row("minor legs -> give-way signs", found["give-way"], found["give-way"] - sum(gw_r.values()), gw_r)
    tl_r = hooked("traffic lights")
    tl_r["no stop line (leg never leaves the junction surfaces within 40 m)"] = max(0, found["signals"] - n_sig)
    row("signal approaches -> traffic lights", found["signals"], found["signals"] - sum(tl_r.values()), tl_r)
    spots_of("give-way signs")
    spots_of("traffic lights")
    for (s_, r_), lst in rep.spots.items():
        if s_ == "give-way / stop line":
            for e, n, j, amt in lst:
                spots_missing.append(("junction marks", r_, e, n, j, amt))
    # signal nodes in OSM: at a junction the generator found?
    sig = getattr(B.R, "signals", [])
    if sig:
        jp = [J["p"] for J in B.junctions if J["type"] == "signals"]
        jt = shapely.STRtree([Point(p) for p in jp]) if jp else None
        hit = np.zeros(len(sig), bool)
        if jt is not None:
            a_, _ = jt.query(shapely.points(np.asarray(sig)[:, :2]), predicate="dwithin", distance=30.0)
            hit[a_] = True
        bad = np.nonzero(~hit)[0]
        row("OSM traffic_signals nodes -> signal junctions", len(sig), int(hit.sum()),
            {"not within 30 m of an at-grade junction of drivable roads": len(bad)})
        for k in bad:
            spots_missing.append(("traffic_signals node", "not at an at-grade junction", float(sig[k][0]), float(sig[k][1]), -1, 1.0))
    # -- gores
    gr = hooked("gore")
    nr = len(getattr(B, "ramps", []))
    row("slip road merges / diverges -> hatched gores", nr, nr - sum(gr.values()), gr)
    spots_of("gore")
    # -- linear features (metres)
    for part in ("noise_barrier", "fence_mesh", "fence_wood", "fence_farm", "hedge"):
        src = part + " m"
        if rep.found.get(src):
            rs = hooked(src)
            row(src.replace("_", " "), rep.found[src], rep.placed.get(src, 0.0), rs, "m")
    spots_of("noise_barrier m")
    # -- official guardrails (WKD geleiderails) -> metres placed
    placed_k = defaultdict(set)
    seg_len = {}
    for i, side, k, L in rep.segs.get("guardrail", []):
        placed_k[(i, side)].add(k)
        seg_len[(i, side, k)] = L
    import build_map as bm
    want_m = got_m = 0.0
    gr_r = Counter()
    for i, r in enumerate(roads):
        orl = r.get("official_rails")
        if not orl or len(r["c"]) < 3:
            continue
        why = None
        if r["cls"] not in bm.RANK:
            why = "road class gets no guardrails (not a main road class)"
        elif r["H"] != 0:
            why = "bridge / tunnel piece (has parapets / walls)"
        elif r["tags"].get("junction") in ("roundabout", "circular"):
            why = "roundabout"
        left, right, z = B._edges(r)
        for side, P in ((1, left), (-1, right)):
            ors = [(f0, f1) for f0, f1, sd in orl if sd == side]
            if not ors:
                continue
            seg = np.hypot(*np.diff(P, axis=0).T)
            tot = float(seg.sum())
            frac = np.concatenate([[0.0], np.cumsum(seg)]) / max(tot, 1e-6)
            fm = (frac[:-1] + frac[1:]) / 2
            inrun = np.zeros(len(seg), bool)
            for f0, f1 in ors:
                inrun |= (fm >= f0) & (fm <= f1)
            w = float(seg[inrun].sum())
            want_m += w
            pk = placed_k.get((i, side), set())
            got = np.array([k in pk for k in range(len(seg))])
            g_ = float(seg[inrun & got].sum())
            got_m += g_
            miss = inrun & ~got
            if not miss.any():
                continue
            if why:
                gr_r[why] += float(seg[miss].sum())
            else:
                built = B._pad_ends(r, r["built"]) if r["elev"] else np.zeros(len(P), bool)
                bm_ = built[:-1] | built[1:]
                gr_r["structure (deck / tunnel)"] += float(seg[miss & bm_].sum())
                gr_r["another road begins there / run under 12 m"] += float(seg[miss & ~bm_].sum())
            # one spot per missing run of >= 30 m
            k = 0
            while k < len(miss):
                if not miss[k]:
                    k += 1
                    continue
                k1 = k
                while k1 + 1 < len(miss) and miss[k1 + 1]:
                    k1 += 1
                L = float(seg[k:k1 + 1].sum())
                if L >= 30.0:
                    m = (P[k] + P[k1 + 1]) / 2
                    spots_missing.append(("official guardrail m", why or "another road begins there / built part / run under 12 m", float(m[0]), float(m[1]), i, L))
                k = k1 + 1
    row("official guardrails (WKD) m", want_m, got_m, gr_r, "m")
    # -- structures: piers under deep spans
    pr = rep.piers or {}
    if pr:
        n_roads = len(pr)
        allb = [j for j, v in pr.items() if v[1] == v[0]]
        ncand = sum(v[0] for v in pr.values())
        nblk = sum(v[1] for v in pr.values())
        row("deep spans (roads) -> at least one pier", n_roads, n_roads - len(allb),
            {"every pier would stand in a road below": len(allb)})
        row("pier positions -> piers", ncand, ncand - nblk,
            {"stands in another road at that height (left out)": nblk})
        nbox = sum(v[0] - v[2] for v in pr.values())
        if nbox:
            rows[-1]["skipped"]["(info) placed as the old box: no kit pier fits"] = nbox
        for j in allb:
            p = pr[j][3]
            if p is not None:
                spots_missing.append(("piers", "every pier would stand in a road below", p[0], p[1], j, 1.0))
    nb = [i for i, r in enumerate(roads) if r["H"] > 0 and len(r["c"]) >= 2 and r["s"][-1] >= 2 * bm.PILLAR_SPACING
          and r["tags"].get("highway") not in SLOW]
    if pr or nb:
        without = [i for i in nb if i not in pr]
        row("bridges >= 70 m -> piers", len(nb), len(nb) - len(without),
            {"no deep span (deck under 2 m above the ground: walls)": len(without)})
        for i in without:
            e, n, h, hd = _at(roads[i], roads[i]["s"][-1] / 2)
            spots_missing.append(("bridge piers", "bridge without piers (no deep span)", e, n, i, 1.0))
    # -- hectometre posts (NWB hectopunten)
    hecto = getattr(B.R, "hectopunten", None) or []
    if hecto:
        placed = defaultdict(list)
        for lst in B.props_by_tile.values():
            for e, n, y, yaw, kind, v in lst:
                if kind == 1:
                    placed[round(float(v), 1)].append((e, n))
        hr = Counter()
        ok = 0
        for e, n, v, side, ri in hecto:
            cand = placed.get(round(float(v), 1), ())
            if any((e - a) ** 2 + (n - b) ** 2 < 30.0 ** 2 for a, b in cand):
                ok += 1
                continue
            if ri < 0:
                why = "not matched to an OSM road"
            elif roads[ri]["H"] != 0:
                why = "road there is a bridge / tunnel piece"
            elif len(roads[ri]["c"]) < 2:
                why = "road too short"
            else:
                why = "on a ramp / structure part, inside another road or at a building"
            hr[why] += 1
            if ri >= 0:
                spots_missing.append(("hm post", why, e, n, ri, 1.0))
        row("NWB hectopunten -> hm posts", len(hecto), ok, hr)
    # -- port cranes
    feats = getattr(B.R, "features", [])
    nc = sum(1 for f in feats if f["kind"] == "crane")
    if nc:
        cr = hooked("port cranes")
        row("OSM cranes -> port cranes", nc, nc - sum(cr.values()), cr)
    # -- "missing" problems: skips beside main roads (motorway .. secondary)
    main_idx = [i for i, r in enumerate(roads) if r["cls"] in MAIN_CLS and len(r["c"]) >= 2]
    n_miss = 0
    if main_idx and spots_missing:
        mtree = shapely.STRtree([B.road_polys[i] for i in main_idx])
        P = shapely.points(np.array([(s[2], s[3]) for s in spots_missing]))
        near = mtree.query_nearest(P, max_distance=15.0, return_distance=False, all_matches=False)
        hit = dict(zip(near[0].tolist(), near[1].tolist()))
        seen = set()
        for k, s in enumerate(spots_missing):
            if k not in hit:
                continue
            src, why, e, n, j, amt = s
            key = (src, why, int(e // 100), int(n // 100))
            if key in seen:
                continue
            seen.add(key)
            m = main_idx[hit[k]]
            rr = j if j >= 0 else m
            sl = B.road_lines[rr].project(Point(e, n))
            _, _, h, hd = _at(roads[rr], sl)
            amount = f" ({amt:.0f} m)" if src.endswith(" m") else ""
            add("missing", "warn", e, n, h, hd, f"{_name(roads[m])}: {src[:-2] if src.endswith(' m') else src} not placed{amount}: {why}",
                tuple(sorted({rr, m})))
            n_miss += 1
    return rows


def print_placement(rows):
    print("  placement report (found / placed, skipped with reasons):", flush=True)
    for r in rows:
        u = " m" if r["unit"] == "m" else ""
        f, p = r["found"], r["placed"]
        pct = f" {100 * p / f:5.1f} %" if f else ""
        print(f"    {r['source']:46s} {f:12,.0f}{u} found {p:12,.0f}{u} placed{pct}", flush=True)
        for why, v in sorted(r["skipped"].items(), key=lambda kv: -kv[1]):
            print(f"        - {why}: {v:,.0f}{u}", flush=True)


def surface_sweep(B, add, tested_many):
    """Every lane of the draped roads over the surface that is actually drawn (surface.lane_sweep): where
    the surface is not the road's own profile (markings / traffic float or sink there), and steps in the
    surface where the lane passes from one road's surface onto another's. One problem per road and kind,
    at the worst point. (Steps within a road's own profile are the slope / bump checks' business.)"""
    import surface
    roads = B.R.roads
    if not hasattr(B, "road_prio"):
        return

    def half_of(i, r):
        if r["tags"].get("highway") in NOT_DRIVEN or r["cls"] in SLOW:
            return None
        n = max(1, int(r.get("lanes", 1)))
        lw = r["width"] / n
        return [(k + 0.5) * lw - r["width"] / 2 for k in range(n)]
    out, n_pts = surface.lane_sweep(roads, B.road_polys, B.road_lines, B.road_prio, half_of,
                                    log=lambda m: print(m, flush=True))
    idx = np.array([i for i, r in enumerate(roads) if len(r.get("c", ())) >= 2 and not r.get("elev")
                    and r.get("H", 0) == 0 and not B.road_polys[i].is_empty], dtype=np.int64)
    worst = {}
    n_off = n_step = 0
    if out:
        tree = shapely.STRtree(np.asarray([B.road_polys[i] for i in idx], dtype=object))
        st = [o for o in out if o[5] == "step"]
        own_step = set()
        if st:
            P = np.array([(o[1], o[2]) for o in st])
            hd = np.radians([o[4] for o in st])
            P2 = P + 4.0 * np.c_[np.sin(hd), np.cos(hd)]
            _, o1 = surface.resolve(roads, B.road_lines, B.road_prio, idx, None, P, tree=tree)
            _, o2 = surface.resolve(roads, B.road_lines, B.road_prio, idx, None, P2, tree=tree)
            own_step = {k for k, o in enumerate(st) if o1[k] == o[0] and o2[k] == o[0]}
        k_st = 0
        for o in out:
            if o[5] == "step":
                k_st += 1
                if k_st - 1 in own_step:
                    continue
                n_step += 1
            else:
                n_off += 1
            key = (o[0], o[5])
            if key not in worst or abs(o[6]) > abs(worst[key][6]):
                worst[key] = o
    for (i, kind), o in worst.items():
        r = roads[i]
        main = r["cls"] in MAIN_CLS
        if kind == "step":
            msg = f"{_name(r)}: the surface steps {abs(o[6]):.2f} m within 4 m where the lane passes onto another road"
        else:
            msg = (f"{_name(r)}: the surface is {abs(o[6]):.2f} m {'above' if o[6] > 0 else 'below'} the road's own "
                   f"height (another road's surface wins here)")
        add("surface", "error" if main and abs(o[6]) > 0.45 else "warn", o[1], o[2], o[3], round(o[4], 1), msg, (i,))
    tested_many("surface: lanes without a step between two roads (0.45 m / 4 m)", n_pts, n_step)
    tested_many("surface: drawn surface = the road's own height (0.25 m)", n_pts, n_off)


# ---------------------------------------------------------------- lane continuity (junction lanes step 1)
AI_LANE_W = 3.4               # scripts/traffic/traffic_manager.gd LANE_W (AI lanes: even spread round the centre line)
LANE_JUMP = 0.3               # a lane centre moving sideways more than this at a join = a jump
LANE_JUMP_ERR = 1.0
LANE_CONT_COS = math.cos(math.radians(25.0))


def _marked_centres(r, k):
    """Left offsets (+ = left of the centre line, in the road's drawing direction) of the lane centres the
    markings imply at vertex k (same formulas as Builder._build_markings)."""
    h = float(np.broadcast_to(np.asarray(r["half"], float), (len(r["c"]),))[k])
    if "fade" in r:
        h *= float(np.asarray(r["fade"], float)[k])
    n = max(1, int(r["lanes"]))
    if r["oneway"]:
        if r["cls"] in RANK_CLS:
            lw = float(r.get("lane_w", ROAD_LW(r)))
            cs = [h - (j + 0.5) * lw for j in range(n)]
            return [x for x in cs if x > -h] or [0.0]
        return [h - (j + 0.5) * (2 * h / n) for j in range(n)]       # no dividers: lanes share the width
    nd = max(1, n // 2)
    w = h / nd
    return [(j + 0.5) * w for j in range(nd)] + [-(j + 0.5) * w for j in range(nd)]


def _ai_centres(r):
    """Left offsets of the AI lane centres (TrafficManager.lane_offset; + = left of the drawn centre line)."""
    n = max(1, int(r["lanes"]))
    if r["oneway"]:
        return [-((n - 1) / 2.0 - j) * AI_LANE_W for j in range(n)]
    nd = max(1, n // 2)
    return [(j + 0.5) * AI_LANE_W for j in range(nd)] + [-(j + 0.5) * AI_LANE_W for j in range(nd)]


def ROAD_LW(r):
    return float(rules.normal(r["cls"], "lane_width", 3.0) or 3.0)


RANK_CLS = ("motorway", "trunk", "primary", "secondary", "tertiary", "unclassified",
            "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link")


def _set_jump(pa, pb):
    """Largest distance from a lane centre of the side with fewer lanes to the nearest one on the other
    side (the lanes that carry on; an added / dropped lane is allowed)."""
    if len(pa) > len(pb):
        pa, pb = pb, pa
    d = np.hypot(pa[:, None, 0] - pb[None, :, 0], pa[:, None, 1] - pb[None, :, 1])
    return float(d.min(axis=1).max())


def lanes(B, add, tested_many, report=None):
    """Junction lanes step 1 (claude/junction-lanes-plan.md): measure where lanes don't line up.
    (1) joins: two road pieces carrying straight on at a node (also an approach and the connector through a
    junction box): the lane centres the markings imply / the AI drives, in the world, must meet within
    LANE_JUMP; (2) the AI's lane centre vs the marked lane along one-way main roads; (3) mapped lanes x the
    rulebook's minimum width vs the measured (BGT) pavement. Classified by place (junction box or not),
    lane count change and BGT fit, so the build log says which pattern dominates."""
    roads = B.R.roads
    drive = [i for i, r in enumerate(roads)
             if len(r["c"]) >= 2 and "half" in r and r["cls"] not in rules.SLOW
             and r["cls"] not in ("footway", "cycleway", "path", "pedestrian", "steps", "bridleway", "track")
             and not r.get("H", 0) < 0]
    areas = getattr(B, "jareas", []) or []
    box_tree = shapely.STRtree([c["poly"].buffer(1.0) for c in areas]) if areas else None
    internal = set()
    for c in areas:
        internal |= set(c["internal"])
    ends = defaultdict(list)          # node -> [(road, at_end)]
    for i in drive:
        c = roads[i]["c"]
        for at_end, k in ((False, 0), (True, len(c) - 1)):
            ends[(round(float(c[k][0]), 1), round(float(c[k][1]), 1))].append((i, at_end))
    stats = defaultdict(lambda: [0, 0, 0, 0.0])     # class -> [joins, marking jumps, ai jumps, worst]
    worst_list = []
    for node, lst in ends.items():
        if len(lst) < 2:
            continue
        in_box = bool(box_tree is not None and len(box_tree.query(shapely.Point(node), predicate="within")))
        for a in range(len(lst)):
            for b in range(len(lst)):
                if a >= b:
                    continue
                (i, ea), (j, eb) = lst[a], lst[b]
                ri, rj = roads[i], roads[j]
                if ri["oneway"] != rj["oneway"]:
                    continue                    # carriageway split: lanes move on purpose
                if ri["oneway"] and ea == eb:
                    continue                    # two one-way ends / starts: a merge or a fork, not a join
                ki = len(ri["c"]) - 1 if ea else 0
                kj = len(rj["c"]) - 1 if eb else 0
                ti = np.asarray(ri["c"][ki], float) - np.asarray(ri["c"][ki - 1 if ea else 1], float)
                tj = np.asarray(rj["c"][kj + 1 if not eb else kj - 1], float) - np.asarray(rj["c"][kj], float)
                if not ea:
                    ti = -ti
                if eb:
                    tj = -tj
                li, lj = np.hypot(*ti), np.hypot(*tj)
                if li < 1e-6 or lj < 1e-6 or float(ti @ tj) / (li * lj) < LANE_CONT_COS:
                    continue
                ci, ni = np.asarray(ri["c"][ki], float), np.asarray(ri["n"][ki], float)
                cj, nj = np.asarray(rj["c"][kj], float), np.asarray(rj["n"][kj], float)
                mi = np.array([ci + ni * o for o in _marked_centres(ri, ki)])
                mj = np.array([cj + nj * o for o in _marked_centres(rj, kj)])
                ai = np.array([ci + ni * o for o in _ai_centres(ri)])
                aj = np.array([cj + nj * o for o in _ai_centres(rj)])
                jm, ja = _set_jump(mi, mj), _set_jump(ai, aj)
                place = "box" if (in_box or i in internal or j in internal) else "plain"
                cnt = "count change" if ri["lanes"] != rj["lanes"] else "same count"
                fit = "BGT" if (ri.get("bgt_surf") or rj.get("bgt_surf")) else "OSM"
                key = f"{place}, {cnt}, {fit}"
                s = stats[key]
                s[0] += 1
                s[1] += jm > LANE_JUMP
                s[2] += ja > LANE_JUMP
                s[3] = max(s[3], jm)
                main = ri["cls"] in MAIN_CLS or rj["cls"] in MAIN_CLS
                tested_many("lanes: marked lanes line up at a join (0.3 m)", 1, int(jm > LANE_JUMP), jm)
                tested_many("lanes: AI lanes line up at a join (0.3 m)", 1, int(ja > LANE_JUMP), ja)
                if jm > LANE_JUMP or ja > LANE_JUMP:
                    big = max(jm, ja)
                    hd = math.degrees(math.atan2(ti[0], ti[1])) % 360
                    z = float(np.asarray(ri["h"], float)[ki])
                    add("lane", "warn",                       # (measuring: errors once lane objects exist)
                         float(node[0]), float(node[1]),
                        z, hd, f"{_name(ri)} -> {_name(rj)}: lanes jump sideways at a join (markings {jm:.1f} m, "
                        f"AI {ja:.1f} m; {ri['lanes']} -> {rj['lanes']} lanes, {place})", [i, j])
                    worst_list.append((big, key, node))
    # (2) AI lane centre vs the marked lane (one-way main roads with lane lines)
    n_ai = bad_ai = 0
    for i in drive:
        r = roads[i]
        if not r["oneway"] or r["cls"] not in RANK_CLS or r["lanes"] < 2:
            continue
        k = len(r["c"]) // 2
        m = sorted(_marked_centres(r, k))
        a = sorted(_ai_centres(r))
        if len(m) != len(a):
            continue
        d = max(abs(x - y) for x, y in zip(m, a))
        n_ai += 1
        if d > LANE_JUMP:
            bad_ai += 1
            if r["cls"] in MAIN_CLS and d > LANE_JUMP_ERR:
                p = r["c"][k]
                add("lane", "warn", float(p[0]), float(p[1]), float(np.asarray(r["h"], float)[k]), 0.0,
                    f"{_name(r)}: AI drives {d:.1f} m off the marked lane ({r['lanes']} lanes)", [i])
    tested_many("lanes: AI lane centre on the marked lane (0.3 m)", n_ai, bad_ai)
    # (3) mapped lanes on the measured pavement
    n_pv = bad_pv = 0
    for i in drive:
        r = roads[i]
        lr = r.get("bgt_lr")
        if lr is None or r["elev"]:
            continue
        width = np.asarray(lr[0], float) + np.asarray(lr[1], float)
        lwr = rules.rule(r["cls"], "lane_width")
        lmin = lwr[1] if lwr else 2.5
        need = max(1, int(r["lanes"])) * lmin
        n_pv += 1
        frac = float(np.mean(width < need - 0.1))
        if frac > 0.2:
            bad_pv += 1
    tested_many("lanes: mapped lanes fit on the real pavement (rulebook min width)", n_pv, bad_pv)
    print("  checks: lane joins (place, lanes, surface): joins / marking jumps / AI jumps (worst marking jump)", flush=True)
    for key, (n_, jm_, ja_, w) in sorted(stats.items()):
        print(f"    {key:36s} {n_:7d} {jm_:6d} {ja_:6d}  ({w:.1f} m)", flush=True)
    print(f"  checks: AI lane off the marked lane on {bad_ai} of {n_ai} multi-lane one-way roads; "
          f"lanes too wide for the real pavement on {bad_pv} of {n_pv} fitted roads", flush=True)
    if report is not None:
        report.update({"joins": {k: v for k, v in stats.items()}, "ai_off": [bad_ai, n_ai], "pavement": [bad_pv, n_pv]})
