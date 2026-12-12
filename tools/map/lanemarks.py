"""Junction lanes step 4 (2026-12-12): markings on junction approaches, from the lane model (lanes.py r["lb"]).

  approaches(B)   per road the approaches with a stop line or give-way teeth (B.sign_spots): the arc length
                  of the mark on the road's centre line and which way the traffic runs (with / against the
                  road's drawing direction). Builder._build_markings turns the lane lines of that direction
                  solid over the last rulebook junctions.approach_marks.solid_* metres (doorgetrokken streep).
  arrows(B)       painted lane arrows (voorsorteerpijlen) from turn:lanes (turn:lanes:forward / :backward on
                  two-way roads) on those approaches: one per lane before the stop line, repeated while the
                  lane is there. Triangles in the marks format (quads with the last corner doubled, counter-
                  clockwise in e, n).

Lane order: OSM lists turn lanes left to right in the travel direction; r["lb"] columns are left to right in the
drawing direction. One-way roads drawn with the traffic: columns 0 .. L-1; oneway=-1: reversed; two-way roads:
forward lanes = columns lane_nb .. L-1, backward = lane_nb - 1 .. 0.
"""
import math
from collections import defaultdict

import numpy as np
import shapely
from shapely import Point, Polygon
from shapely.ops import unary_union

import rules

FAST_KMH = 50          # faster than this: the longer solid stretch / arrows
MIN_ARROW_LANE = 2.3   # m: a lane narrower than this (still opening) gets no arrow there
ARROW_W = 0.22         # shaft width (m, for a 5 m arrow; scaled with the length)
HEAD_W = 0.80          # arrowhead width
HEAD_L = 1.45          # arrowhead length
TURN_ANGLE = 50.0      # degrees a turn arm leaves the shaft


def _cfg():
    c = (rules.data().get("junctions", {}) or {}).get("approach_marks", {}) or {}
    g = lambda k, v: float(c.get(k, v))
    return {k: g(k, v) for k, v in (("solid_slow", 30.0), ("solid_fast", 50.0), ("length_slow", 5.0),
                                     ("length_fast", 7.5), ("first_gap", 5.0), ("repeat_slow", 25.0),
                                     ("repeat_fast", 45.0), ("count", 2))}


def _speed(r):
    import road_graph
    try:
        return road_graph.speed_of(r["tags"], r["cls"]) if r["cls"] in road_graph.DRIVABLE else 50
    except Exception:
        return 50


def approaches(B):
    """road -> [(s_stop, forward)] for every stop line / give-way mark on it (forward = traffic runs in the
    road's drawing direction)."""
    out = defaultdict(list)
    roads = B.R.roads
    for sp in getattr(B, "sign_spots", []) or []:
        i = sp.get("road", -1)
        if i is None or i < 0 or len(roads[i]["c"]) < 2:
            continue
        r = roads[i]
        s = float(B.road_lines[i].project(Point(sp["p"])))
        k = int(np.clip(np.searchsorted(r["s"], s), 1, len(r["c"]) - 1))
        tan = r["c"][k] - r["c"][k - 1]
        fwd = float(np.dot(tan, sp["t"])) > 0
        out[i].append((s, fwd))
    return out


def lanes_in_travel(r, forward):
    """Column indices of r["lb"] lanes for traffic in that direction, left to right as the driver sees them."""
    L = r["lb"].shape[1] - 1
    if r["oneway"]:
        cols = list(range(L))
        return cols if forward else cols[::-1]
    nb = int(r.get("lane_nb", L // 2))
    return list(range(nb, L)) if forward else list(range(nb - 1, -1, -1))


def solid_mask(B, r, i, appr, cfg=None):
    """Per vertex x divider (lb columns 1 .. L-1): True where the divider is solid before a stop line."""
    cfg = cfg or _cfg()
    nv, L1 = r["lb"].shape
    mask = np.zeros((nv, L1), bool)
    if i not in appr:
        return mask
    Ls = cfg["solid_fast"] if _speed(r) > FAST_KMH else cfg["solid_slow"]
    s = r["s"]
    for s_stop, fwd in appr[i]:
        cols = lanes_in_travel(r, fwd)
        if len(cols) < 2:
            continue
        lo, hi = min(cols), max(cols)
        # (dividers between that direction's lanes only: columns lo+1 .. hi)
        near = (s >= s_stop - Ls) & (s <= s_stop + 2.0) if fwd else (s <= s_stop + Ls) & (s >= s_stop - 2.0)
        mask[np.ix_(near, np.arange(lo + 1, hi + 1))] = True
    return mask


def _dirs(token):
    """Arrow branches for one OSM turn-lane token: set of 'left' / 'through' / 'right', or None (no arrow)."""
    out = set()
    for t in token.split(";"):
        t = t.strip()
        if t in ("through",):
            out.add("through")
        elif t in ("left", "slight_left", "sharp_left"):
            out.add("left")
        elif t in ("right", "slight_right", "sharp_right"):
            out.add("right")
        elif t in ("merge_to_left", "merge_to_right", "reverse"):
            return None
    return out or None


_SHAPES = {}


def shape(dirs, length):
    """Arrow outline (shapely Polygon) in a local frame: x = left, y = forward, tip of the arrow at y = 0,
    its tail at y = -length."""
    key = (tuple(sorted(dirs)), round(length, 2))
    if key in _SHAPES:
        return _SHAPES[key]
    f = length / 5.0
    sw, hw, hl = ARROW_W * f ** 0.5, HEAD_W * f ** 0.5, HEAD_L * f
    parts = []

    def bar(a, b, w):
        a, b = np.asarray(a, float), np.asarray(b, float)
        d = b - a
        n = np.array([-d[1], d[0]]) / max(np.hypot(*d), 1e-9) * w / 2
        return Polygon([a + n, b + n, b - n, a - n])

    def head(tip, u):
        u = np.asarray(u, float) / np.hypot(*u)
        n = np.array([-u[1], u[0]])
        base = np.asarray(tip) - u * hl
        return Polygon([tip, base + n * hw / 2, base - n * hw / 2])

    turns = [d for d in ("left", "right") if d in dirs]
    if "through" in dirs:
        parts.append(bar((0, -length), (0, -hl + 0.05), sw))
        parts.append(head((0.0, 0.0), (0, 1)))
        y_branch = -length * 0.55            # turn arms leave the shaft halfway
    else:
        y_branch = -length * 0.45
        parts.append(bar((0, -length), (0, y_branch), sw))
    arm = length * 0.42
    for d in turns:
        a = math.radians(TURN_ANGLE) * (1 if d == "left" else -1)
        u = np.array([-math.sin(a), math.cos(a)])            # rotate (0, 1) towards +x (left) / -x (right)
        start = np.array([0.0, y_branch])
        tip = start + u * (arm + hl)
        parts.append(bar(start - u * sw / 2, tip - u * (hl - 0.05), sw))
        parts.append(head(tip, u))
    g = unary_union(parts).buffer(0.0)
    if g.geom_type != "Polygon":
        g = max(getattr(g, "geoms", [g]), key=lambda x: x.area)
    _SHAPES[key] = g
    return g


def _tris(poly):
    out = []
    for tri in shapely.constrained_delaunay_triangles(poly).geoms:
        a, b, c = np.asarray(tri.exterior.coords)[:3]
        if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) < 0:
            b, c = c, b
        out.append((a, b, c))
    return out


def arrows(B, appr, mark_z, cfg=None):
    """Arrow triangles (k, 4, 3) and the road of each: (quads, roads)."""
    import report
    cfg = cfg or _cfg()
    roads = B.R.roads
    quads, owner = [], []
    n_arrow = n_lane = n_skip = 0
    for i, lst in appr.items():
        r = roads[i]
        if "lb" not in r or r.get("elev"):
            continue
        t = r.get("tags", {})
        fast = _speed(r) > FAST_KMH
        Lw = cfg["length_fast"] if fast else cfg["length_slow"]
        rep = cfg["repeat_fast"] if fast else cfg["repeat_slow"]
        c, n, s, lb = r["c"], r["n"], r["s"], r["lb"]
        for s_stop, fwd in lst:
            if r["oneway"]:
                tl = t.get("turn:lanes") or t.get("turn:lanes:forward" if fwd else "turn:lanes:backward") or ""
            else:
                tl = t.get("turn:lanes:forward" if fwd else "turn:lanes:backward") or ""
            if not tl:
                continue
            cols = lanes_in_travel(r, fwd)
            toks = tl.split("|")
            if len(toks) != len(cols):
                n_skip += 1
                report.skip("lane arrows", "turn:lanes does not match the lane count", c[len(c) // 2], road=i)
                continue
            dirs = [_dirs(x) for x in toks]
            if all(d is None or d == {"through"} for d in dirs):
                continue                        # nothing but through lanes: no arrows
            sg = 1.0 if fwd else -1.0
            for col, d in zip(cols, dirs):
                if d is None:
                    continue
                placed = 0
                for q in range(int(cfg["count"])):
                    tip_s = s_stop - sg * (cfg["first_gap"] + q * rep)
                    tail_s = tip_s - sg * Lw
                    if not (0.0 <= min(tip_s, tail_s) and max(tip_s, tail_s) <= s[-1]):
                        break
                    w_tip = np.interp(tip_s, s, lb[:, col] - lb[:, col + 1])
                    w_tail = np.interp(tail_s, s, lb[:, col] - lb[:, col + 1])
                    if min(w_tip, w_tail) < MIN_ARROW_LANE:
                        break
                    # the arrow's axis: the lane's middle at its tip and tail
                    pts = []
                    for ss in (tip_s, tail_s):
                        p = np.array([np.interp(ss, s, c[:, 0]), np.interp(ss, s, c[:, 1])])
                        nn = np.array([np.interp(ss, s, n[:, 0]), np.interp(ss, s, n[:, 1])])
                        nn /= max(np.hypot(*nn), 1e-9)
                        off = (np.interp(ss, s, lb[:, col]) + np.interp(ss, s, lb[:, col + 1])) / 2
                        pts.append(p + nn * off)
                    tip, tail = pts
                    u = tip - tail
                    if np.hypot(*u) < 0.5 * Lw:
                        break
                    u /= np.hypot(*u)
                    v = np.array([-u[1], u[0]])                 # left of the travel direction
                    zt = float(np.interp(tip_s, s, r["h"])) + mark_z
                    zb = float(np.interp(tail_s, s, r["h"])) + mark_z
                    for a, b, cc in _tris(shape(d, Lw)):
                        tri = []
                        for x, y in (a, b, cc):
                            w = tip + v * x + u * y
                            tri.append([w[0], w[1], zt + (zb - zt) * (-y / Lw)])
                        quads.append([tri[0], tri[1], tri[2], tri[2]])
                        owner.append(i)
                    placed += 1
                    n_arrow += 1
                n_lane += placed > 0
    rules.log_counts[("junction", "lane_arrows", "arrows")] += n_arrow
    rules.log_counts[("junction", "lane_arrows", "lanes")] += n_lane
    print(f"  lane arrows: {n_arrow:,} arrows on {n_lane:,} lanes ({n_skip} approaches skipped: turn:lanes "
          f"doesn't match the lanes)", flush=True)
    q = np.asarray(quads, np.float64).reshape(-1, 4, 3) if quads else np.zeros((0, 4, 3))
    return q, np.asarray(owner, np.int64)
