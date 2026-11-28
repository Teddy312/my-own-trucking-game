"""
Motorway signage with real text (2026-11-28): blue direction panels on cantilever gantries before
exits, exit-number signs at the gores, and MSI matrix gantries over the lanes.

  * Exits: B.ramps (junctions.ramps: (link, main, s on main, kind)) of kind "exit". The destinations come
    from the slip road's OSM destination (";" separated), the exit number from its junction:ref or the
    highway=motorway_junction node at the diverge (R.exits), the route numbers from destination:ref.
    A cantilever (infra gantry_cantilever) stands on the right of the main carriageway ~PRE m before
    the diverge with the exit panel over the right lane; when the main carriageway carries destinations
    after the diverge, a second panel over the other lanes shows those ("straight on").
  * Exit number: road_kit sign_exit on the gore (where the slip road has parted 6 m from the main road),
    black text on the white plate.
  * Matrix gantries: on ground pieces of one-way motorway carriageways with >= 2 lanes, a cantilever with
    one Matrix head per lane roughly every MATRIX_EVERY m (greedy, per driving direction), not within
    150 m of a panel gantry. They are written to <out>/<name>.matrix.json for the game (MatrixBoards:
    blank, or a speed in a red ring with flashing amber lamps when traffic is slow downstream).
Text rows go through furniture.Placer.label (tile section 12).
"""
import json
import math
from collections import Counter

import numpy as np
import shapely
from shapely import Point

import drivespace
import infra
import rules

PRE = 300.0                 # m before the diverge: the direction panel
MATRIX_EVERY = 750.0
LEG_OUT = 1.6               # leg stands this far right of the paved edge
CAP = 0.36                  # cap height of destination text on panels (m)
PITCH = 0.62                # line pitch
PAD = 0.32
WHITE = (0.96, 0.96, 0.96)
BLACK = (0.06, 0.06, 0.07)
A_RED = (0.78, 0.07, 0.09)
N_YELLOW = (0.98, 0.74, 0.05)
S_BLUE_WHITE = (0.96, 0.96, 0.96)
GANTRY = "gantry_cantilever"

BOARDS = []                 # matrix heads for the json (filled by build)


def _at(r, s):
    """Point, unit direction and height at arc length s along road r (its driving direction = c order)."""
    S, c = r["s"], r["c"]
    s = float(np.clip(s, 0.0, S[-1]))
    j = int(np.clip(np.searchsorted(S, s), 1, len(c) - 1))
    t = c[j] - c[j - 1]
    t = t / max(float(np.hypot(*t)), 1e-6)
    p = np.array([np.interp(s, S, c[:, 0]), np.interp(s, S, c[:, 1])])
    return p, t, float(np.interp(s, S, r["h"]))


def _built_at(r, s):
    b = r.get("built")
    if b is None:
        return bool(r.get("elev"))
    j = int(np.clip(np.searchsorted(r["s"], s), 0, len(b) - 1))
    return bool(b[j]) or bool(b[max(0, j - 1)])


_ENDS = {}


def _pred(roads, i):
    """pred, else the main road of the same class ending where road i starts, carrying on within 30 deg
    (pred/succ are not set where a slip road joins at the node)."""
    p = roads[i].get("pred")
    if p is not None:
        return p
    if not _ENDS:
        for k, r in enumerate(roads):
            if r["oneway"] and len(r["c"]) >= 2 and r["cls"] in ("motorway", "trunk", "primary"):
                co = r["line"].coords[-1]
                _ENDS.setdefault((round(co[0], 2), round(co[1], 2)), []).append(k)
    r = roads[i]
    co = r["line"].coords[0]
    t = r["c"][1] - r["c"][0]
    best, best_a = None, math.radians(30)
    for k in _ENDS.get((round(co[0], 2), round(co[1], 2)), []):
        if k == i or roads[k]["cls"] != r["cls"]:
            continue
        u = roads[k]["c"][-1] - roads[k]["c"][-2]
        a = abs(math.atan2(t[0] * u[1] - t[1] * u[0], t[0] * u[0] + t[1] * u[1]))
        if a < best_a:
            best, best_a = k, a
    return best


def _upstream(roads, mi, sm, d):
    """(road, s) d m upstream of s = sm on main road mi, following pred."""
    i, s = mi, sm - d
    for _ in range(20):
        if s >= 0:
            return i, s
        p = _pred(roads, i)
        if p is None:
            return None
        i = p
        s += roads[i]["s"][-1]
    return None


def _lanes_geom(r):
    lanes = max(1, int(r.get("lanes") or 1))
    W = float(r["width"])
    lw = float(rules.normal(r["cls"], "lane_width", 3.5) or 3.5)
    right_sh = float(rules.normal(r["cls"], "shoulder_right", 0.0) or 0.0)
    if lanes * lw + right_sh > W:
        lw = W / (lanes + 0.5)
        right_sh = 0.0
    return lanes, lw, W, right_sh


def _leg_spot(B, i, r, s):
    """Base of a cantilever leg right of road i at s: (p, t, z, leg offset from the centre line) or None."""
    if _built_at(r, s) or r.get("H", 0) < 0:
        return None
    p, t, z = _at(r, s)
    nrm = np.array([t[1], -t[0]])          # right
    W = float(r["width"])
    ds = drivespace.get(B)
    ign = ds.related(i)
    for extra in (0.0, 1.0, 2.0, 3.5, 5.0):
        off = W / 2 + LEG_OUT + extra
        q = p + nrm * off
        pt = Point(*q)
        hit = [k for k in B.road_tree.query(pt.buffer(0.8), predicate="intersects") if k != i]
        if hit:
            continue
        if ds.clash(pt.buffer(0.8, quad_segs=2), z, z + 9.0, ignore=ign, kinds=(drivespace.MOTOR,)):
            continue
        return q, t, z, off
    return None



def _panel(P, base, t, x_mid, lines, number=None, refs=()):
    """Blue panel centred at x_mid (local X of the gantry frame), bottom at the kit panel height, with
    `lines` of white text, an exit number (black on a white plate) on the left and route-number boxes."""
    K = P.K_infra["parts"][GANTRY]
    pz = K["assembly"]["Panel"]["position"]
    py, pzz = float(pz[1]), float(pz[2])
    widths = [infra_text_width(x) * CAP for x in lines]
    ref_w = sum(infra_text_width(rf) * CAP * 0.8 + 0.45 for rf in refs)
    num_w = (infra_text_width(number) * 1.05 * 0.42 + 0.55) if number else 0.0
    tw = max(widths + [ref_w])
    n = len(lines) + (1 if refs else 0)
    w = min(max(2.4, tw + num_w + 2 * PAD), 9.0)
    h = 2 * PAD + (n - 1) * PITCH + CAP
    P.put(f"{GANTRY}/Panel", base, t, x_mid, py, pzz, (w, h, 1))
    face_z = pzz - 0.04
    # reading direction is -X: the reader's left edge is at +X
    left = x_mid + w / 2 - PAD
    text_left = left - num_w
    y = py + h - PAD - CAP
    if number:
        nw = infra_text_width(number) * 1.05 * 0.42 + 0.3
        P.put("plate/Body", base, t, left - nw / 2, y - 0.12, face_z + 0.004, (nw, 0.42 * 1.0 + 0.24, 1),
              colour=WHITE)
        P.label(number, base, t, left - nw / 2, y, face_z - 0.014, 0.42, BLACK, bold=1)    # in front of the plate
    maxw = max(0.5, w - 2 * PAD - num_w)
    k = 0
    if refs:
        x = text_left
        for rf in refs:
            col, fg = (A_RED, WHITE) if rf[:1] == "A" else (N_YELLOW, BLACK) if rf[:1] == "N" else (WHITE, BLACK)
            bw = infra_text_width(rf) * CAP * 0.8 + 0.3
            P.put("plate/Body", base, t, x - bw / 2, y - 0.1, face_z + 0.004, (bw, CAP * 0.8 + 0.2, 1), colour=col)
            P.label(rf, base, t, x - bw / 2, y, face_z - 0.014, CAP * 0.8, fg, bold=1)
            x -= bw + 0.15
        y -= PITCH
        k += 1
    for ln in lines:
        P.label(ln, base, t, text_left, y, face_z, CAP, WHITE, align=1, max_w=maxw)
        y -= PITCH
    P.stats["panel_lines"] += len(lines)
    return w


_ADV = None


def infra_text_width(s):
    """Rough width of s in cap heights (Barlow Semi Condensed SemiBold; the game condenses to max_w anyway)."""
    if not s:
        return 0.0
    narrow = set("iljtfr'.,:;!|-()/ ")
    wide = set("mwMW")
    caps = sum(1 for ch in s if ch.isupper())
    w = 0.0
    for ch in s:
        w += 0.36 if ch in narrow else 1.0 if ch in wide else 0.80 if ch.isupper() or ch.isdigit() else 0.66
    return w * 0.92 + 0.0 * caps


def _dest(tags):
    d = tags.get("destination") or tags.get("destination:forward") or ""
    out = []
    for x in d.split(";"):
        x = x.strip()
        if x and x not in out:
            out.append(x)
    return out[:3]


def _refs(tags):
    d = tags.get("destination:ref") or tags.get("destination:ref:to") or ""
    return [x.strip() for x in d.replace(",", ";").split(";") if x.strip()][:2]


def export(path):
    with open(path, "w") as f:
        json.dump({"about": "MSI matrix heads (tools/map/signage.py): grid E/N of the face centre, y (m NAP), kit "
                            "yaw (the face looks along -Z of Basis(UP, yaw)), lane 0 = rightmost of lanes",
                   "boards": BOARDS}, f)
    print(f"  matrix boards: {len(BOARDS)} heads -> {path}")


def build(B, P, out_json=None):
    roads = B.R.roads
    _ENDS.clear()
    BOARDS.clear()
    P.K_infra = infra.kit("infra_kit")
    exits = [(float(e), float(n), t) for e, n, t in getattr(B.R, "exits", [])]
    ex_tree = shapely.STRtree([Point(e, n) for e, n, _ in exits]) if exits else None
    gantries = []          # (p, t) of placed gantries, for spacing
    stats = Counter()

    def near_gantry(p, t, d):
        for q, u in gantries:
            if float(np.dot(t, u)) > 0.8 and float(np.hypot(*(p - q))) < d:
                return True
        return False

    def gantry(i, r, s, panels=(), matrix=False):
        spot = _leg_spot(B, i, r, s)
        if spot is None:
            stats["gantry dropped"] += 1
            return False
        q, t, z, off = spot
        lanes, lw, W, rsh = _lanes_geom(r)
        reach = off + W / 2 - 0.3
        base = np.array([*q, z])
        P.put(f"{GANTRY}/Leg", base, t, 0, 0, 0)
        P.put(f"{GANTRY}/Arm", base, t, 0, 0, 0, (reach / 10.0, 1, 1))
        # lane centres in the leg frame (+X = left)
        lane_x = [off - W / 2 + rsh + (k + 0.5) * lw for k in range(lanes)]
        if matrix:
            Mz = P.K_infra["parts"][GANTRY]["assembly"]["Matrix"]["position"]
            my, mz = float(Mz[1]), float(Mz[2])
            yaw = infra.yaw_of(t)
            ax = np.array([-t[1], t[0]])
            for k, x in enumerate(lane_x):
                P.put(f"{GANTRY}/Matrix", base, t, x, my, mz)
                c = q + ax * x + t * (mz - 0.27)
                BOARDS.append({"e": round(float(c[0]), 2), "n": round(float(c[1]), 2), "y": round(z + my + 0.78, 2),
                               "yaw": round(yaw, 4), "lane": k, "lanes": lanes, "road": int(i)})
            stats["matrix heads"] += lanes
        for pn in panels:
            lo, hi, lines, number, refs = pn
            xs = lane_x[lo:hi + 1] or lane_x[:1]
            _panel(P, base, t, float(np.mean(xs)), lines, number, refs)
            stats["panels"] += 1
        gantries.append((q, t))
        stats["gantries"] += 1
        return True

    # --- exits: every slip road leaving a motorway / trunk carriageway on the right (any lane count)
    main_at = {}
    for k, r in enumerate(roads):
        if r["cls"] in ("motorway", "trunk") and r["oneway"] and r["tags"].get("oneway") != "-1" and len(r["c"]) >= 2:
            for p in r["line"].coords:
                main_at.setdefault((round(p[0], 2), round(p[1], 2)), []).append(k)
    seen_nodes = set()
    for li, L in enumerate(roads):
        if L["cls"] not in ("motorway_link", "trunk_link") or not L["oneway"] or len(L["c"]) < 2:
            continue
        co = L["line"].coords
        first = co[-1] if L["tags"].get("oneway") == "-1" else co[0]
        key = (round(first[0], 2), round(first[1], 2))
        mains = [k for k in main_at.get(key, []) if k != li]
        if not mains:
            continue
        # the main piece the slip road leaves: the one the node is not the last point of, if any
        mi = mains[0]
        for k in mains:
            if roads[k]["line"].coords[-1] != tuple(first):
                mi = k
                break
        M = roads[mi]
        if int(M.get("lanes") or 1) < 2:
            continue
        sm = float(shapely.LineString(M["c"]).project(Point(*first)))
        p0, t0, z0 = _at(M, sm)
        q = _at(L, min(40.0, L["s"][-1]))[0]
        if t0[0] * (q[1] - p0[1]) - t0[1] * (q[0] - p0[0]) > 0:
            continue                        # leaves on the left
        stats["exits"] += 1
        dest = _dest(L["tags"])
        number = L["tags"].get("junction:ref")
        if ex_tree is not None:
            k = ex_tree.query_nearest(Point(*p0), max_distance=60.0)
            if len(k):
                tg = exits[int(k[0])][2]
                number = number or tg.get("ref")
                name = tg.get("name")
                if not dest:
                    dest = _dest(tg) or ([name] if name else [])
        if not dest:
            stats["exit without destination"] += 1
            continue
        if key in seen_nodes:
            continue
        seen_nodes.add(key)
        refs = _refs(L["tags"])
        for pre in (PRE, PRE - 80.0, PRE + 120.0, PRE - 160.0):
            up = _upstream(roads, mi, sm, pre)
            if up is None:
                continue
            ui, us = up
            U = roads[ui]
            if U["cls"] not in ("motorway", "trunk") or int(U.get("lanes") or 1) < 2:
                continue
            lanes = int(U.get("lanes") or 1)
            pans = [(0, 0, dest, number, refs)]
            nd = M.get("succ")
            main_dest = (_dest(roads[nd]["tags"]) if nd is not None else []) or _dest(M["tags"])
            if main_dest and lanes >= 2:
                pans.append((1, lanes - 1, main_dest, None, _refs(roads[nd]["tags"]) if nd is not None else []))
            if gantry(ui, U, us, pans):
                stats["exit panels"] += 1
                break
        # exit number at the gore: where the slip road is ~3 m clear of the main road's edge
        if number:
            Ls = L["s"]
            for sl in np.arange(10.0, min(160.0, Ls[-1]), 4.0):
                pl, tl, zl = _at(L, sl)
                d = float(M["line"].distance(Point(*pl)))
                if d > M["width"] / 2 + L["width"] / 2 + 3.0:
                    qg = pl + np.array([-tl[1], tl[0]]) * (L["width"] / 2 + 1.5)    # left of the slip road
                    if not list(B.road_tree.query(Point(*qg).buffer(0.4), predicate="intersects")):
                        base = np.array([*qg, zl])
                        P.put("sign_exit/Poles", base, tl, 0, 0, 0, (1, 1.6 + 0.25, 1))
                        P.put("sign_exit/Sign", base, tl, 0, 1.6, 0)
                        nf = P.K["parts"]["sign_exit"]["attach"]["number_face"]
                        P.label(number, base, tl, 0, 1.6 + nf["centre"][1] - 0.11, nf["centre"][2] - 0.003, 0.22,
                                BLACK, bold=1, max_w=0.7)
                        stats["exit numbers"] += 1
                    break

    # --- matrix gantries
    cand = []
    for i, r in enumerate(roads):
        if r["cls"] != "motorway" or not r["oneway"] or r["tags"].get("oneway") == "-1":
            continue
        if int(r.get("lanes") or 1) < 2 or r["s"][-1] < 120.0:
            continue
        for s in np.arange(60.0, r["s"][-1] - 60.0, 60.0):
            cand.append((i, float(s)))
    cand.sort(key=lambda c: (round(_at(roads[c[0]], c[1])[0][0] / 50.0), c[1]))
    for i, s in cand:
        r = roads[i]
        p, t, _ = _at(r, s)
        if near_gantry(p, t, MATRIX_EVERY):
            continue
        gantry(i, r, s, (), matrix=True)
    print("  motorway signage: " + ", ".join(f"{k} {v:,}" for k, v in sorted(stats.items())), flush=True)
    if out_json:
        with open(out_json, "w") as f:
            json.dump({"about": "MSI matrix heads (signage.py): grid E/N of the face centre, y, kit yaw (face "
                                "looks along -Z of Basis(UP, yaw)), lane 0 = rightmost", "boards": BOARDS}, f)
