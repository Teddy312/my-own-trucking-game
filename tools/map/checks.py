"""
Checking pass: inspects the prepared map (Builder after heights and structures) and lists
problems with coordinates, so they can be visited in-game (Ctrl+N) instead of found by driving.

  clearance   two roads (or road over rail) at different levels with too little room between them
  joint       connected road pieces at different heights where they meet (a step)
  bump        a sudden kink in a road's own height profile
  slope       steeper than the road rulebook allows for that class (over 20 m)
  building    a building standing on an at-grade drivable road
  rule        the rulebook overrode the map data: a mapped width outside the allowed range (clamped),
              a bend still tighter than the minimum radius after smoothing, a bridge raised / tunnel
              lowered by more than a metre for clearance

Every rule in data/road_rules.json has a test here; the build prints a table with how many roads /
crossings each test checked and how many failed.

Written as <name>.problems.json next to the pack:
  {"version": 1, "counts": {kind: n}, "problems": [{kind, sev, e, n, h, heading, msg}, ...]}
sev is "error" (you will notice it / it can catch the truck) or "warn". Errors first, then by kind in
the order above. Not checked yet: flickering coplanar surfaces, yards unreachable from each other.
"""
import json
import math
from collections import defaultdict

import numpy as np
import shapely

import rules
from shapely import LineString, Point

SLOW = ("cycleway", "footway", "path", "steps", "pedestrian", "bridleway", "track")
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

    # -- clearance at level crossings (the rule in _compute_heights should have fixed these)
    tests = defaultdict(lambda: [0, 0, 0.0])      # rule -> [checked, failed, worst]

    def tested(name, failed, worst=0.0):
        t = tests[name]
        t[0] += 1
        if failed:
            t[1] += 1
            t[2] = max(t[2], worst)

    for iu, jl, pt, su, sl, need, need_norm in getattr(B, "_crossings", []):
        ru = roads[iu]
        if ru["H"] == 0 and (jl < 0 or roads[jl]["H"] >= 0):
            continue        # layers differ but neither is a bridge/tunnel: they cross at grade, no clash
        hu = float(np.interp(su, ru["s"], ru["h"]))
        if jl >= 0:
            rl = roads[jl]
            hl = float(np.interp(sl, rl["s"], rl["h"]))
            below = _name(rl)
        else:
            hl = float(B.T.raster(np.array([pt[0]]), np.array([pt[1]]))[0])
            below = "railway"
        room = hu - hl
        tested("clearance (free height + deck)", room < need - 0.1, need - room)
        if room < need - 0.1:
            short = need - room
            # surfaces closer than ~2.5 m: the road below runs into the deck
            sev = "error" if room < 4.2 and jl >= 0 and roads[jl]["tags"].get("highway") not in SLOW else (
                "error" if room < 2.3 else "warn")
            if jl >= 0:
                e, n, h, hd = _at(roads[jl], sl)       # stand on the road below, looking along it
            else:
                e, n, h, hd = _at(ru, su)
            add("clearance", sev, e, n, h, hd,
                f"{_name(ru)} over {below}: {room:.1f} m between the surfaces, needs {need:.0f} m",
                (iu, jl) if jl >= 0 else (iu,))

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
        if not lw or len(r["c"]) < 2:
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
        polys = np.array([b[0] for b in B.R.buildings], dtype=object)
        bi, ri = tree.query(polys, predicate="intersects")
        seen = set()
        for b_idx, r_idx in zip(bi, ri):
            if b_idx in seen:
                continue
            i = drive[r_idx]
            a = polys[b_idx].intersection(B.road_polys[i]).area
            if a > 4.0:
                seen.add(b_idx)
                c = polys[b_idx].centroid
                r = roads[i]
                e, n, h, hd = _at(r, lines[i].project(c))
                add("building", "error" if a > 20 else "warn", e, n, h, hd,
                    f"building on {_name(r)} ({a:.0f} m2)", (i,))

    P = getattr(B, "P", None)
    if P and P.get("ignore"):
        import patches
        n0 = len(probs)
        probs[:] = [p for p in probs if not patches.ignored(P, p)]
        print(f"  checks: {n0 - len(probs)} problems ignored (data/map_patches.json)", flush=True)
    order = {"error": 0, "warn": 1}
    rank = {"clearance": 0, "joint": 1, "bump": 2, "slope": 3, "building": 4, "swept": 5, "rule": 6, "official": 7}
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
                       "rule_tests": {k: {"checked": v[0], "failed": v[1], "worst": round(v[2], 2)} for k, v in tests.items()},
                       "problems": probs}, f, indent=0)
    return probs
