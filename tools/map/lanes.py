"""One lane model (junction lanes step 2, 2026-12-12; project doc claude/junction-lanes-plan.md).

Every drivable road gets r["lb"]: the lateral offset (+ = left of the centre line r["c"], along r["n"]) of
each of its lanes + 1 lane boundaries per centre-line vertex, left to right in the road's drawing direction.
Markings (Builder._build_markings), the checks (checks.lanes) and the road graph read these instead of
working out lane positions from the road's width on their own.

  base       the old formulas: one-way main roads count full-width lanes from the left edge, a lane drop
             taper / gore fade ends the lanes on the far side one by one (clip), a squeeze (bgtroads, r["sq"])
             narrows all of them; other roads share their width evenly.
  joins      two road ends at one OSM node that carry straight on (one-way end -> start, two-way either way),
             and the branches of a fork / merge of one-way roads. B.lane_joins.
  continuity at a join the lanes are matched (from the left edge, or from the right when the tags say the
             lane that is added / ends is the left one; two-way roads on their centre divider) and the
             boundaries of the wider side are moved onto the anchor's (the side with fewer lanes, else the
             narrower one; at a fork / merge the single road) - the change fades out along the road. A lane
             without a partner has no width at the join and opens / closes along the road.

r["lane_nb"] = lanes on the left of the centre divider (two-way roads: the lanes against the drawing
direction), 0 for one-way roads. A lane is "there" where it is wider than MIN_LANE_SHOWN.
"""
import math
from collections import defaultdict

import numpy as np

import rules

STRAIGHT = 0.7           # cos of the largest angle between two ends that carry straight on
BEND = 0.0               # ... where the two are the only road ends at the node (a road bending at a node)
FORK_COS = 0.85          # a fork / merge branch leaves within this of the single road's direction
MAX_PIN = 2.6            # a boundary is never moved further than this at a join (m): data that doesn't fit
MAX_FAR = 6.0            # ... unless the moved lanes still lie on that road's own measured pavement there
FAR_TOL = 0.5
MEET_MIN = 0.15          # centre lines are moved together from this sideways distance at a join (m)
MEET_SLANT = 0.2         # ... when the piece can come back to its own line at this sideways rate at most
FAR_RATE = 8.0           # ... and half that road is long enough to come back at 1 m sideways per this many m
MIN_BLEND = 20.0         # the change fades out over at least this (m)
RATE_MAIN = 40.0         # ... and at most 1 m sideways per this many m along motorways / trunk roads
RATE_TOWN = 15.0         # ... other roads
MIN_LANE_SHOWN = 0.8     # a lane narrower than this is not there (no divider beside it)
FAST = ("motorway", "trunk", "motorway_link", "trunk_link")


def _smooth(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3 - 2 * x)


def lanes_back(r):
    """Lanes left of the centre divider of a two-way road (against the drawing direction)."""
    if r["oneway"]:
        return 0
    L = max(1, int(r["lanes"]))
    t = r.get("tags", {})
    try:
        nb = int(float(t.get("lanes:backward", "")))
        if 0 < nb < L:
            return nb
    except (TypeError, ValueError):
        pass
    try:
        nf = int(float(t.get("lanes:forward", "")))
        if 0 < nf < L:
            return L - nf
    except (TypeError, ValueError):
        pass
    return L // 2


def base(r, main, lane_w, right_ends=(False, False), taper=150.0):
    """Lane boundaries (nv, lanes + 1) from the road's own width (see the module docstring)."""
    nv = len(r["c"])
    L = max(1, int(r["lanes"]))
    half = np.broadcast_to(np.asarray(r["half"], float), (nv,))
    fade = np.broadcast_to(np.asarray(r.get("fade", 1.0), float), (nv,))
    sq = np.broadcast_to(np.asarray(r.get("sq", 1.0), float), (nv,))
    k = np.arange(L + 1)[None, :]
    if main:
        ht = (half * fade / np.maximum(sq, 1e-3))[:, None]
        b = np.maximum(ht - k * lane_w, -ht)                      # counted from the left edge
        if right_ends[0] or right_ends[1]:
            br = np.minimum(-ht + (L - k) * lane_w, ht)           # counted from the right edge
            s = r["s"]
            T = min(taper, s[-1] * 0.5)
            m = np.zeros(nv, bool)
            if right_ends[0]:
                m |= s <= T
            if right_ends[1]:
                m |= s >= s[-1] - T
            b = np.where(m[:, None], br, b)
        b[:, 0] = ht[:, 0]
        b[:, -1] = -ht[:, 0]
        return b * sq[:, None]
    h = (np.minimum(half, r["width"] / 2) * fade)[:, None]
    nb = lanes_back(r)
    if r["oneway"] or L < 2 or nb * 2 == L:
        return h * np.linspace(1.0, -1.0, L + 1)[None, :]
    w = 2 * h / L                                                 # uneven two-way road (2 + 1): equal lanes
    return h - k * w


def _dir(c, s, at_end):
    """Unit vector pointing away from the road's end, along the road (over 15 m)."""
    if at_end:
        p = c[np.searchsorted(s, max(0.0, s[-1] - 15.0))]
        v = p - c[-1]
    else:
        p = c[min(len(c) - 1, np.searchsorted(s, min(15.0, s[-1])))]
        v = p - c[0]
    n = math.hypot(*v)
    return v / n if n > 1e-6 else np.array([1.0, 0.0])


def _turn_tokens(r):
    tl = r.get("tags", {}).get("turn:lanes")
    if not tl:
        return None
    p = tl.split("|")
    return p if len(p) == int(r["lanes"]) else None


def _left_side_changes(narrow, wide, wide_is_after, junction=False):
    """True when the lane that is added (wide after narrow) / ends or turns off (wide before narrow) is the
    LEFT one."""
    tk = _turn_tokens(wide)
    if not tk or len(tk) < 2:
        return False
    lf, rt = tk[0], tk[-1]
    left_only = "left" in lf and "through" not in lf and "merge" not in lf
    right_only = "right" in rt and "through" not in rt and "merge" not in rt
    if wide_is_after:           # a lane opens: a left-turn pocket
        return left_only and not right_only
    if junction and left_only and not right_only:
        return True             # the left-turn lane turns off here, the others carry on
    return "merge_to_right" in lf and "merge_to_left" not in rt


def find_joins(roads, idx):
    """Joins between the roads idx. Each: {"kind": "on" | "fork" | "merge", "a": (road, at_end) arriving,
    "b": (road, at_end) leaving, "side": for forks the branch's side (1 left, -1 right)}."""
    key = lambda p: (round(p[0] * 2), round(p[1] * 2))
    at = defaultdict(list)
    for i in idx:
        r = roads[i]
        co = r["line"].coords
        at[key(co[0])].append((i, False))
        at[key(co[-1])].append((i, True))
    out = []
    for node, ends in at.items():
        if len(ends) < 2:
            continue
        u = {e: _dir(roads[e[0]]["c"], roads[e[0]]["s"], e[1]) for e in ends}
        one = [e for e in ends if roads[e[0]]["oneway"]]
        two = [e for e in ends if not roads[e[0]]["oneway"]]
        ins = [e for e in one if e[1]]
        outs = [e for e in one if not e[1]]
        used = set()
        lim = BEND if len(ends) == 2 and not _at_junction(roads, ends[0]) else STRAIGHT

        def straight(a, b):
            return -float(np.dot(u[a], u[b]))

        def score(a, b):
            ra, rb = roads[a[0]], roads[b[0]]
            sc = straight(a, b)
            if ra.get("succ") == b[0] or rb.get("succ") == a[0]:
                sc += 1.0
            if ra["cls"] == rb["cls"]:
                sc += 0.03
            na = ra.get("tags", {}).get("name") or ra.get("tags", {}).get("ref")
            if na and na == (rb.get("tags", {}).get("name") or rb.get("tags", {}).get("ref")):
                sc += 0.03
            return sc

        if len(ins) == 1 and len(outs) >= 2 or len(outs) == 1 and len(ins) >= 2:
            fork = len(ins) == 1
            single = ins[0] if fork else outs[0]
            many = outs if fork else ins
            # left to right as seen in the travel direction (fork: branches leave; merge: they arrive)
            t = -u[single] if fork else u[single]
            many = [m for m in many if m[0] != single[0]]
            side = {m: t[0] * u[m][1] - t[1] * u[m][0] for m in many}
            order = sorted(many, key=lambda m: -side[m])
            for m, sd in ((order[0], 1), (order[-1], -1)) if len(order) >= 2 else ():
                if straight(single, m) < FORK_COS:
                    continue
                out.append({"kind": "fork" if fork else "merge", "a": single if fork else m,
                            "b": m if fork else single, "side": sd, "node": node})
        else:
            cand = sorted(((score(a, b), a, b) for a in ins for b in outs if a[0] != b[0]
                           and straight(a, b) >= lim), key=lambda x: -x[0])
            for _, a, b in cand:
                if a in used or b in used:
                    continue
                used |= {a, b}
                out.append({"kind": "on", "a": a, "b": b, "node": node, "junction": _at_junction(roads, a)})
        cand = sorted(((score(a, b), a, b) for x, a in enumerate(two) for b in two[x + 1:] if a[0] != b[0]
                       and straight(a, b) >= lim), key=lambda x: -x[0])
        for _, a, b in cand:
            if a in used or b in used:
                continue
            used |= {a, b}
            out.append({"kind": "on", "a": a, "b": b, "node": node, "junction": _at_junction(roads, a)})
    return out


def _at_junction(roads, e):
    """The road end e = (road, at_end) lies at a junction (Builder._link_roads r["jn"])."""
    return bool(roads[e[0]].get("jn", (False, False))[1 if e[1] else 0])


def _end(r, at_end, arriving):
    """Boundaries of a road end in the travel order through the join: (world points (L + 1, 2) left to
    right, stored index of each, index of the centre divider in that order or None)."""
    k = -1 if at_end else 0
    lb = r["lb"][k]
    L = len(lb) - 1
    order = np.arange(L + 1)
    # travelling in the drawing direction: arriving at the road's end, or leaving from its start
    if arriving != at_end:
        order = order[::-1]
    P = r["c"][k][None, :] + r["n"][k][None, :] * lb[order][:, None]
    cen = None
    if not r["oneway"] and L >= 2:
        nb = r["lane_nb"]
        cen = nb if arriving == at_end else L - nb
    return P, order, cen


def _mapping(J, roads, swap=False):
    """Per join: (anchor end, moved end, [(index in the moved end's travel order -> index in the anchor's)]).
    Indices are boundaries; a boundary of the moved side beyond the anchor's lanes maps onto its edge."""
    a, b = J["a"], J["b"]
    ra, rb = roads[a[0]], roads[b[0]]
    Pa, oa, ca = _end(ra, a[1], True)
    Pb, ob, cb = _end(rb, b[1], False)
    La, Lb = len(oa) - 1, len(ob) - 1
    if J["kind"] == "fork":
        anchor, moved = "a", "b"
    elif J["kind"] == "merge":
        anchor, moved = "b", "a"
    elif La != Lb:
        anchor, moved = ("a", "b") if La < Lb else ("b", "a")
    else:
        wa = float(np.hypot(*(Pa[0] - Pa[-1])))
        wb = float(np.hypot(*(Pb[0] - Pb[-1])))
        anchor, moved = ("a", "b") if wa <= wb else ("b", "a")
    if swap:
        anchor, moved = moved, anchor
    PA, LA, cA = (Pa, La, ca) if anchor == "a" else (Pb, Lb, cb)
    LM, cM = (Lb, cb) if anchor == "a" else (La, ca)
    rM, rA = (rb, ra) if anchor == "a" else (ra, rb)
    k = np.arange(LM + 1)
    frac = None
    if J["kind"] in ("fork", "merge"):
        j = k if J["side"] > 0 else LA - LM + k                     # the branch takes the lanes on its side
    elif cA is not None and cM is not None:
        j = cA - cM + k                                             # two-way: centre divider on centre divider
    elif not rM["oneway"]:
        j = None
        frac = k / max(LM, 1)                                       # a single-lane two-way road: edge on edge
    elif LA == LM:
        j = k
    else:
        left_changes = _left_side_changes(rA, rM, moved == "b", J.get("junction", False))
        j = (LA - LM + k) if left_changes else k
        J["from"] = "right" if left_changes else "left"
    keep = None
    if j is not None:
        if J["kind"] == "on" and J.get("junction") and LA != LM:
            keep = (j < 0) | (j > LA)           # lanes that turn off / come in at the junction keep their width
        J["_partner"] = ((j >= 0) & (j <= LA)).tolist()
        j = np.clip(j, 0, LA)
        T = PA[j]
    else:
        T = PA[0][None, :] + (PA[-1] - PA[0])[None, :] * frac[:, None]
    J["anchor"], J["moved"] = anchor, moved
    J["map"] = None if j is None else j.tolist()
    return moved, T, keep


def build(B):
    from build_map import ROAD, RANK
    roads = B.R.roads
    slow = set(rules.SLOW)
    idx = [i for i, r in enumerate(roads)
           if len(r.get("c", ())) >= 2 and "half" in r and r["cls"] not in slow
           and ROAD.get(r["cls"], (0, 0, "path"))[2] != "path"]
    joins = find_joins(roads, idx)
    # which ends count their lanes from the right (the left lane is the one that ends / opens there)
    right_end = defaultdict(lambda: [False, False])
    for J in joins:
        if J["kind"] != "on":
            continue
        ra, rb = roads[J["a"][0]], roads[J["b"][0]]
        if not (ra["oneway"] and rb["oneway"]) or ra["lanes"] == rb["lanes"]:
            continue
        wide, e = (rb, J["b"]) if rb["lanes"] > ra["lanes"] else (ra, J["a"])
        if _left_side_changes(ra if wide is rb else rb, wide, wide is rb, J.get("junction", False)):
            right_end[e[0]][1 if e[1] else 0] = True
    for i in idx:
        r = roads[i]
        main = r["cls"] in RANK and r["oneway"]
        lw = r.get("lane_w", ROAD[r["cls"]][1])
        r["lane_nb"] = lanes_back(r)
        r["lb"] = base(r, main, lw, right_end.get(i, (False, False)),
                       rules.normal(r["cls"], "lane_drop_taper", 150.0) or 150.0)
    # continuity: move the boundaries of one side of each join onto the other's
    corr = defaultdict(list)            # road -> [(at_end, d per stored boundary)]
    n_pin = n_skip = 0
    worst = 0.0
    def pin(J, swap=False):
        """(road end, d per stored boundary, largest move of a lane that carries on, the wanted offsets)."""
        moved, T, keep = _mapping(J, roads, swap)
        e = J[moved]
        r = roads[e[0]]
        _, order, _ = _end(r, e[1], moved == "a")
        k = -1 if e[1] else 0
        # across the road = across the mean direction of the two pieces: where the road bends at the node
        # each piece ends on its own perpendicular, and a boundary keeps its distance from the centre line
        o = J["b"] if moved == "a" else J["a"]
        no = roads[o[0]]["n"][-1 if o[1] else 0]
        nm = r["n"][k] + (no if e[1] != o[1] else -no)     # (two ends / two starts: drawn towards each other)
        ln = float(np.hypot(*nm))
        nm = nm / ln if ln > 1e-6 else r["n"][k]
        cs = float(nm @ r["n"][k])
        if cs < 0.5:
            nm, cs = r["n"][k], 1.0
        want = ((T - r["c"][k][None, :]) @ nm) / cs
        dt = want - r["lb"][k][order]               # in the travel order
        if keep is not None and keep.any() and not keep.all():
            ok = np.nonzero(~keep)[0]
            for q in np.nonzero(keep)[0]:           # moves along with the nearest lane that carries on
                dt[q] = dt[ok[np.argmin(np.abs(ok - q))]]
        d = np.zeros(len(order))
        d[order] = dt
        # the limit is for lanes that carry on; a lane that opens / closes here moves by its own width too
        part = np.asarray(J.get("_partner", np.ones(len(dt), bool)))
        lim = float(np.abs(dt[part]).max()) if part.any() else float(np.abs(d).max())
        J["_g"] = float(dt[part].mean()) if part.any() else 0.0      # the part a sideways move of the line takes
        return e, d, lim, want

    def on_pavement(e, want):
        """The wanted lane block of road end e lies on that road's own measured pavement (bgtroads)."""
        r = roads[e[0]]
        lr = r.get("bgt_lr")
        if lr is None:
            return False
        k = -1 if e[1] else 0
        return bool(want.max() <= float(lr[0][k]) + FAR_TOL and want.min() >= -float(lr[1][k]) - FAR_TOL)

    n_meet, far_meet = _meet(B, roads, joins, pin)
    n_far = n_swap = 0
    for J in joins:
        e, d, lim, want = pin(J)
        if lim > MAX_PIN:
            # centre lines metres apart (carriageways pushed apart / fitted to the pavement piece by piece):
            # still one road when the lanes land on the moved piece's real pavement - else the other way round
            room = lambda e_, lim_: 0.5 * float(roads[e_[0]]["s"][-1]) >= FAR_RATE * lim_
            ok = lim <= MAX_FAR and room(e, lim) and on_pavement(e, want)
            if not ok and J["kind"] == "on" and len(roads[J["a"][0]]["lb"][0]) == len(roads[J["b"][0]]["lb"][0]):
                e2, d2, lim2, want2 = pin(J, swap=True)
                if lim2 <= MAX_FAR and room(e2, lim2) and on_pavement(e2, want2):
                    e, d, lim, ok = e2, d2, lim2, True
                    n_swap += 1
                else:
                    pin(J)                          # (J["anchor"] / ["moved"] as the rule has them)
            n_far += ok
        else:
            ok = True
        r = roads[e[0]]
        J["shift"] = float(np.abs(d).max())
        if not ok or J["shift"] > MAX_FAR + 4.0:
            J["skipped"] = True
            n_skip += 1
            continue
        worst = max(worst, J["shift"])
        if J["shift"] >= 0.02:
            corr[e[0]].append((e[1], d))
            n_pin += 1
    for i, lst in corr.items():
        r = roads[i]
        s = r["s"]
        rate = RATE_MAIN if r["cls"] in FAST else RATE_TOWN
        add = np.zeros_like(r["lb"])
        for at_end, d in lst:
            Lb = min(max(MIN_BLEND, rate * float(np.abs(d).max())), s[-1] * (0.5 if len(lst) > 1 else 0.9))
            w = 1.0 - _smooth(((s[-1] - s) if at_end else s) / max(Lb, 1e-3))
            add += w[:, None] * d[None, :]
        lb = r["lb"] + add
        # boundaries never cross (a lane that closes ends with no width)
        r["lb"] = np.minimum.accumulate(lb, axis=1)
    B.lane_joins = joins
    kinds = defaultdict(int)
    for J in joins:
        kinds[J["kind"]] += 1
    print(f"    lanes: {len(idx):,} roads, joins: {kinds['on']:,} straight on, {kinds['fork']:,} fork, "
          f"{kinds['merge']:,} merge branches; {n_pin:,} ends moved onto their neighbour (most {worst:.1f} m), "
          f"{n_meet:,} centre lines moved to meet ({far_meet:,} over {MAX_PIN} m), {n_far:,} lane moves over {MAX_PIN} m on their own pavement ({n_swap:,} the other way round), {n_skip:,} too far apart", flush=True)


def _meet(B, roads, joins, pin):
    """Centre lines that meet (2026-12-12). OSM draws a slip road / fork branch from a node ON the parent's
    centre line, and the generator moves pieces sideways one by one (carriageways apart, fork branches apart, each
    piece onto its own BGT pavement), so at a join the lanes of the two pieces can lie metres beside each other.
    Moving only the lanes (the pin) leaves an unfitted road's lanes beside its own pavement, so here the LINE
    moves: the sideways distance its lanes are off at the join (J["_g"]), fading out along the road -
      fork / merge   the branch (its lanes start / end on the parent's lanes on its side),
      straight on    the piece without a measured pavement (its surface follows its line); both without: the
                     one the lane rule moves; both measured: left to the lane pin.
    Not roundabouts and tunnels, not when the piece is too short to come back at 1 : MEET_SLANT."""
    from build_map import vertex_normals, cumdist
    moves = {}
    for J in joins:
        e, d, lim, want = pin(J)
        g = J.get("_g", 0.0)
        if abs(g) < MEET_MIN or abs(g) > MAX_FAR:
            continue
        o = J["b"] if J["moved"] == "a" else J["a"]
        rm, ro = roads[e[0]], roads[o[0]]
        take, sh = e, g
        if J["kind"] == "on":
            fm, fo = rm.get("bgt_lr") is not None, ro.get("bgt_lr") is not None
            if fm and fo:
                continue
            if fm and not fo:          # the anchor is the one without a pavement of its own: it comes over
                sgn = 1.0 if float(rm["n"][-1 if e[1] else 0] @ ro["n"][-1 if o[1] else 0]) >= 0 else -1.0
                take, sh = o, -g * sgn
        r = roads[take[0]]
        t = r.get("tags", {})
        if t.get("junction") in ("roundabout", "circular") or r.get("H", 0) < 0 or t.get("tunnel") not in (None, "no"):
            continue
        if take not in moves or abs(sh) > abs(moves[take]):
            moves[take] = sh
    by_road = defaultdict(list)
    for (i, at_end), sh in moves.items():
        by_road[i].append((at_end, sh))
    n = far = 0
    for i, lst in by_road.items():
        r = roads[i]
        s = r["s"]
        rate = RATE_MAIN / 2 if r["cls"] in FAST else RATE_TOWN
        add = np.zeros(len(s))
        for at_end, sh in lst:
            Lb = min(max(MIN_BLEND, rate * abs(sh)), s[-1] * (0.5 if len(lst) > 1 else 0.9))
            if abs(sh) > MEET_SLANT * Lb:
                continue
            add += (1.0 - _smooth(((s[-1] - s) if at_end else s) / max(Lb, 1e-3))) * sh
            n += 1
            far += abs(sh) > MAX_PIN
        if not np.abs(add).max() > 0:
            continue
        r["c"] = r["c"] + r["n"] * add[:, None]
        r["n"] = vertex_normals(r["c"])
        r["s"] = cumdist(r["c"])
        r["meet"] = add
        lr = r.get("bgt_lr")
        if lr is not None:                              # the real edges stay where they are
            r["bgt_lr"] = (np.asarray(lr[0], float) - add, np.asarray(lr[1], float) + add)
    return n, far


def centres(r, k):
    """Offsets of the lane centres at vertex k (lanes that are there), left to right."""
    lb = r["lb"][k]
    w = lb[:-1] - lb[1:]
    c = (lb[:-1] + lb[1:]) / 2
    keep = w > MIN_LANE_SHOWN
    return c[keep] if keep.any() else c[:1]
