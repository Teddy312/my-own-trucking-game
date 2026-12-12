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
STEM_SHIFT = 0.55      # m: a one-sided turn arrow's stem sits this far towards the other side of the lane
REACH_ONE = 1.3        # m sideways from the stem to a turn arm's tip (one turn side) ...
REACH_TWO = 0.75       # ... and with arms to both sides


def _head(tip, u, hl, hw):
    u = np.asarray(u, float) / np.hypot(*u)
    n = np.array([-u[1], u[0]])
    base = np.asarray(tip) - u * hl
    return Polygon([tip, base + n * hw / 2, base - n * hw / 2])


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
    # the arrow stays inside its lane (+-1.3 m from the lane's middle): a single turn arm moves the stem
    # STEM_SHIFT to the other side; arms reach REACH sideways (less when both sides turn)
    shift = 0.0 if len(turns) != 1 else (-STEM_SHIFT if turns[0] == "left" else STEM_SHIFT)
    reach = REACH_ONE if len(turns) == 1 else REACH_TWO
    sa = math.sin(math.radians(TURN_ANGLE))
    hl_t = min(hl, 0.6 * reach / sa)
    arm = max(0.15, reach / sa - hl_t)
    if "through" in dirs:
        parts.append(bar((shift, -length), (shift, -hl + 0.05), sw))
        parts.append(head((shift, 0.0), (0, 1)))
        y_branch = -length * 0.55            # turn arms leave the shaft halfway
    else:
        y_branch = -length * 0.35
        parts.append(bar((shift, -length), (shift, y_branch), sw))
    for d in turns:
        a = math.radians(TURN_ANGLE) * (1 if d == "left" else -1)
        u = np.array([math.sin(a), math.cos(a)])             # (0, 1) turned towards +x (left) / -x (right)
        start = np.array([shift, y_branch])
        tip = start + u * (arm + hl_t)
        parts.append(bar(start - u * sw / 2, tip - u * (hl_t - 0.05), sw))
        parts.append(_head(tip, u, hl_t, hw))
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


# ---------------------------------------------------------------- wear (step 4b)
# B.marks_wear parallels B.marks_by_tile: per marking quad its road's wear (0 .. 1), or a negative patch shade
# code (asphalt repair patches, drawn under the paint). build_tile turns these into vertex colours.
PAINT_LEVELS = 5                       # paint colours between new and the most worn
PATCH_SHADES = ("#3a3b3f", "#505155", "#2f3034")   # repair patches: darker, lighter, fresh (codes -1, -2, -3)
PATCH_Y = -0.015                       # patches sit this far under the paint (on top of the asphalt)


def _wcfg():
    return rules.data().get("marking_wear", {}) or {}


def wear_of(r):
    """Wear 0 .. 1 of a road's paint and asphalt (rulebook marking_wear), cached in r["wear"]."""
    w = r.get("wear")
    if w is not None:
        return w
    c = _wcfg()
    w = float((c.get("class") or {}).get(r["cls"], 0.2))
    t = r.get("tags", {})
    if str(t.get("nl:kom", "")).lower() in ("yes", "true", "1", "binnen"):
        w += float(c.get("built_up", 0.15))
    lanes_one_way = r["lanes"] if r["oneway"] else max(1, r["lanes"] // 2) * 2
    w += float(c.get("per_lane", 0.05)) * max(0, lanes_one_way - 2)
    w = float(np.clip(w, 0.0, float(c.get("max", 0.9))))
    r["wear"] = w
    return w


def _hash01(x, y, salt=0):
    """Deterministic 0 .. 1 per point (vectorised)."""
    h = (np.floor(x).astype(np.int64) * 73856093) ^ (np.floor(y).astype(np.int64) * 19349663) ^ (salt * 83492791)
    h = (h ^ (h >> 13)) * 1274126177
    return ((h ^ (h >> 16)) & 0xFFFF) / 65535.0


def paint_level(quads, wear):
    """Per quad a paint colour level 0 (new) .. PAINT_LEVELS - 1 (most worn): the road's wear times a patchy
    factor per 3 m block, so neighbouring dashes differ and busy roads have more faded pieces."""
    q = np.asarray(quads)
    if not len(q):
        return np.zeros(0, np.int8)
    cen = q[:, :, :2].mean(axis=1) / 3.0
    f = 0.25 + 1.1 * _hash01(cen[:, 0], cen[:, 1], 7)
    lv = np.clip(np.asarray(wear, float) * f, 0.0, 1.0)
    return np.minimum((lv * PAINT_LEVELS).astype(np.int8), PAINT_LEVELS - 1)


def paint_colour(level, mark, asphalt):
    """Vertex colour of paint at a wear level: mixed towards the asphalt by up to paint_fade."""
    fade = float(_wcfg().get("paint_fade", 0.55))
    t = fade * level / max(PAINT_LEVELS - 1, 1)
    return tuple(float(a + (b - a) * t) for a, b in zip(mark, asphalt))


def patches(B, mark_z):
    """Asphalt repair patches on ground roads: rectangles inside one lane, patches_per_100m x wear per 100 m.
    Returns (quads (k, 4, 3), shade codes (k,) = -1 .. -3)."""
    roads = B.R.roads
    rate = float(_wcfg().get("patches_per_100m", 3.0))
    quads, codes = [], []
    n_road = 0
    for i, r in enumerate(roads):
        if "lb" not in r or r.get("elev") or len(r["c"]) < 3 or r["cls"] in rules.SLOW:
            continue
        L = float(r["s"][-1])
        w = wear_of(r)
        if L < 15.0 or w <= 0.05:
            continue
        rng = np.random.default_rng((int(r.get("id", i)) * 2654435761) & 0xFFFFFFFF)
        n = int(rng.poisson(L / 100.0 * rate * w))
        if not n:
            continue
        n_road += 1
        c, nn, s, lb, h = r["c"], r["n"], r["s"], r["lb"], r["h"]
        built = np.asarray(r.get("built", np.zeros(len(c), bool)), bool)
        nl = lb.shape[1] - 1
        for _ in range(n):
            ln = float(rng.uniform(1.5, 9.0))
            s0 = float(rng.uniform(2.0, max(2.5, L - ln - 2.0)))
            s1 = min(L - 1.0, s0 + ln)
            col = int(rng.integers(nl))
            k0, k1 = np.searchsorted(s, s0), np.searchsorted(s, s1)
            if built[max(0, k0 - 1):k1 + 1].any():
                continue
            lw = np.interp(s0, s, lb[:, col] - lb[:, col + 1])
            if lw < 2.2:
                continue
            pw = float(rng.uniform(1.0, min(lw - 0.3, 3.2)))
            mid = float(rng.uniform(-(lw - pw) / 2, (lw - pw) / 2))
            corners = []
            for ss, side in ((s0, 1), (s1, 1), (s1, -1), (s0, -1)):
                p = np.array([np.interp(ss, s, c[:, 0]), np.interp(ss, s, c[:, 1])])
                v = np.array([np.interp(ss, s, nn[:, 0]), np.interp(ss, s, nn[:, 1])])
                v /= max(np.hypot(*v), 1e-9)
                centre = (np.interp(ss, s, lb[:, col]) + np.interp(ss, s, lb[:, col + 1])) / 2 + mid
                q = p + v * (centre + side * pw / 2)
                corners.append([q[0], q[1], float(np.interp(ss, s, h)) + mark_z + PATCH_Y])
            # counter-clockwise in e, n like the other markings
            a, b, d = np.asarray(corners[0]), np.asarray(corners[1]), np.asarray(corners[2])
            if (b[0] - a[0]) * (d[1] - a[1]) - (b[1] - a[1]) * (d[0] - a[0]) < 0:
                corners = corners[::-1]
            quads.append(corners)
            codes.append(-1 - int(rng.integers(3)))
    print(f"  asphalt patches: {len(quads):,} on {n_road:,} roads", flush=True)
    q = np.asarray(quads, np.float64).reshape(-1, 4, 3) if quads else np.zeros((0, 4, 3))
    return q, np.asarray(codes, np.float32)


# ---------------------------------------------------------------- guide lines through junctions (step 4c)
GUIDE_DASH = 1.0           # m paint, then GUIDE_GAP m gap (dashed guide lines / geleidelijnen)
GUIDE_GAP = 1.0
GUIDE_W = 0.10
GUIDE_BIG = 50.0           # box at least this big across: a single turning lane gets guide lines too
GUIDE_ANGLE = (40.0, 140.0)  # a left / right turn leaves within this angle (degrees) of the approach
GUIDE_ON = 0.9             # share of a guide line's points that must lie on the junction's pavement


def _box_surface(B, box):
    """f(points) -> (height, inside) on the junction's drawn ground surface: the most important ground road whose
    surface holds the point (then the nearest centre line), at its own height there (surface.resolve's rule)."""
    import shapely
    from build_map import ROAD, GROUP_PRIO, RANK
    roads = B.R.roads
    ids = [i for i in box["roads"] if not roads[i].get("elev") and len(roads[i]["c"]) >= 2]
    polys = [B.road_polys[i] for i in ids]
    prio = np.array([GROUP_PRIO[ROAD[roads[i]["cls"]][2]] * 10 + RANK.get(roads[i]["cls"], 0) for i in ids])

    def f(pts):
        pts = np.asarray(pts, float)
        z = np.full(len(pts), np.nan)
        best = np.full(len(pts), -1e9)
        bestd = np.full(len(pts), np.inf)
        P = shapely.points(pts)
        for k, i in enumerate(ids):
            poly = polys[k]
            if poly is None or poly.is_empty:
                continue
            inn = shapely.contains_xy(poly.buffer(0.15), pts[:, 0], pts[:, 1])
            if not inn.any():
                continue
            line = B.road_lines[i]
            d = shapely.distance(line, P)
            take = inn & ((prio[k] > best) | ((prio[k] == best) & (d < bestd)))
            if take.any():
                r = roads[i]
                sp = shapely.line_locate_point(line, P[take])
                z[take] = np.interp(sp, r["s"], r["h"])
                best[take] = prio[k]
                bestd[take] = d[take]
        return z, np.isfinite(z)
    return f


def _lane_edges_world(r, s_, cols, forward):
    """World points of the boundaries of the lanes cols (travel order, contiguous) at s_: left edge of the first,
    then the right edge of each, as the driver sees them."""
    s, c, nn, lb = r["s"], r["c"], r["n"], r["lb"]
    p = np.array([np.interp(s_, s, c[:, 0]), np.interp(s_, s, c[:, 1])])
    v = np.array([np.interp(s_, s, nn[:, 0]), np.interp(s_, s, nn[:, 1])])
    v /= max(np.hypot(*v), 1e-9)
    off = [np.interp(s_, s, lb[:, k]) for k in range(lb.shape[1])]
    out = []
    if forward:               # travel = drawing direction: lane col between off[col] (left) and off[col + 1]
        out.append(off[cols[0]])
        out += [off[k + 1] for k in cols]
    else:                     # against it: the driver's left edge of lane col is off[col + 1]
        out.append(off[cols[0] + 1])
        out += [off[k] for k in cols]
    return [p + v * o for o in out], float(np.interp(s_, s, r["h"]))


def _contiguous(cols):
    return all(abs(a - b) == 1 for a, b in zip(cols, cols[1:]))


def _bezier(p0, t0, p3, t3, step=0.5):
    chord = float(np.hypot(*(p3 - p0)))
    k = 0.4 * chord
    c1, c2 = p0 + t0 * k, p3 - t3 * k
    n = max(4, int(chord * 1.6 / step))
    u = np.linspace(0.0, 1.0, n)[:, None]
    w = 1.0 - u
    return w ** 3 * p0 + 3 * w * w * u * c1 + 3 * w * u * u * c2 + u ** 3 * p3


def guides(B, mark_z):
    """Dashed guide lines through signalised junction boxes for turning lanes: two or more lanes turning the same
    way (double left / right turns), or one turning lane in a box at least GUIDE_BIG across. Each boundary of
    the turning lanes runs on a smooth curve from the approach's mouth to the matching boundary of the exit's
    lanes (left turns pair from the left, right turns from the right). Returns (quads, roads, wear)."""
    import junctions
    from build_map import stripe_var, vertex_normals
    roads = B.R.roads
    quads, owner = [], []
    n_turn = n_line = n_off = 0
    for box in getattr(B, "jareas", []) or []:
        if not box.get("signals"):
            continue
        x0, y0, x1, y1 = box["poly"].bounds
        big = max(x1 - x0, y1 - y0) >= GUIDE_BIG
        surf = None
        ends = []                 # (road, g, point, dir towards the box, s, inbound, forward)
        for k, g, d in box["mouths"]:
            r = roads[g["road"]]
            if "lb" not in r or r.get("elev"):
                continue
            p, t, sp = junctions._leg_point(r, g, d)
            kk = int(np.clip(np.searchsorted(r["s"], sp), 1, len(r["c"]) - 1))
            tan = r["c"][kk] - r["c"][kk - 1]
            ends.append({"r": r, "i": g["road"], "p": p, "t": t, "s": sp, "in": junctions._inbound(r, g),
                         "out": (not r["oneway"]) or not junctions._inbound(r, g),
                         "fwd_in": float(np.dot(tan, t)) > 0})
        for a in ends:
            if not a["in"]:
                continue
            r = a["r"]
            fwd = a["fwd_in"]
            tl = (r["tags"].get("turn:lanes") if r["oneway"] else None) or \
                r["tags"].get("turn:lanes:forward" if fwd else "turn:lanes:backward") or ""
            cols = lanes_in_travel(r, fwd)
            toks = tl.split("|") if tl else []
            if len(toks) != len(cols):
                continue
            for side, sg in (("left", 1.0), ("right", -1.0)):
                turn = [col for col, tk in zip(cols, toks) if _dirs(tk) == {side}]
                if not turn or not _contiguous(turn) or not (len(turn) >= 2 or (big and side == "left")):
                    continue
                # the exit: an outgoing leg leaving to that side, nearest to a right angle
                best, best_err = None, 1e9
                for b in ends:
                    if b is a or b["i"] == a["i"] or not b["out"]:
                        continue
                    u = -b["t"]
                    ang = math.degrees(math.atan2(a["t"][0] * u[1] - a["t"][1] * u[0], float(np.dot(a["t"], u))))
                    if GUIDE_ANGLE[0] <= sg * ang <= GUIDE_ANGLE[1] and abs(abs(ang) - 90.0) < best_err:
                        best, best_err = b, abs(abs(ang) - 90.0)
                if best is None:
                    continue
                rb = best["r"]
                fwd_out = not best["fwd_in"]                  # leaving = against the "towards the box" direction
                ecols = lanes_in_travel(rb, fwd_out)
                n = min(len(turn), len(ecols))
                if n < 1:
                    continue
                if side == "left":
                    a_cols, b_cols = turn[:n], ecols[:n]
                else:
                    a_cols, b_cols = turn[-n:], ecols[-n:]
                pa, za = _lane_edges_world(r, a["s"], a_cols, fwd)
                pb, zb = _lane_edges_world(rb, best["s"], b_cols, fwd_out)
                ta, tb = a["t"], -best["t"]
                drawn = 0
                if surf is None:
                    surf = _box_surface(B, box)
                for e0, e1 in zip(pa, pb):
                    line = _bezier(np.asarray(e0), ta, np.asarray(e1), tb)
                    seg = np.hypot(*np.diff(line, axis=0).T)
                    if seg.sum() < 4.0 or seg.sum() > 3.0 * float(np.hypot(*(line[-1] - line[0]))) + 10.0:
                        continue
                    # on the junction's surface and at its height (the box is not flat); a line that leaves the
                    # pavement for more than a few metres has the wrong exit / shape: left out
                    z, inside = surf(line)
                    if inside.mean() < GUIDE_ON:
                        n_off += 1
                        continue
                    z = np.where(inside, z, np.interp(np.arange(len(line)), np.nonzero(inside)[0], z[inside]))
                    q = stripe_var(line, vertex_normals(line), np.zeros(len(line)), GUIDE_W, GUIDE_DASH,
                                   GUIDE_GAP, valid=inside, hgt=z + mark_z)
                    if len(q):
                        quads.append(q)
                        owner.append(np.full(len(q), a["i"]))
                        drawn += 1
                if drawn:
                    n_turn += 1
                    n_line += drawn
    rules.log_counts[("junction", "guide_lines", "turns")] += n_turn
    print(f"  guide lines: {n_line:,} lines for {n_turn:,} turns through signalised junctions ({n_off:,} left out: "
          f"off the pavement)", flush=True)
    if not quads:
        return np.zeros((0, 4, 3)), np.zeros(0, np.int64)
    return np.concatenate(quads), np.concatenate(owner)
