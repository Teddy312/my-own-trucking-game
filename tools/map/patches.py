"""
Hand fixes that survive rebuilds: data/map_patches.json, applied by build_map.py on every build.

{
  "ways": {
    "<OSM way id>": {
      "note":   "why (free text, kept for people)",
      "drop":   true,                          # leave the road out completely
      "tags":   {"layer": "1", "bridge": "yes", "lanes": null},   # set tags (null removes one)
      "width":  7.5,                           # paved width in metres
      "deck":   12.0  or  [11.0, 13.5],        # bridge deck height (m NAP): flat, or start -> end
      "no_dsm": true,                          # ground profile from the terrain model only (the
                                               #   surface model saw a building site, heap, roof...)
      "heights": [[s, h], ...],                # height points (m NAP) at s metres from the way's start: the
                                               #   one height calculation holds them (between two points the
                                               #   road follows a straight line; one point = that spot only)
      "kind": [[s0, s1, "bridge"]],            # a stretch built as "bridge" / "ground" / "tunnel": the way is
                                               #   split there and the stretch retagged (layer 1 / 0 / -1)
      "move": [[s, dx], ...]                   # move the centre line dx metres to the LEFT of the drawing
                                               #   direction (linear between points, 0 outside them unless the
                                               #   first / last point is at the way's end); roads ending on a
                                               #   moved vertex move with it
    }
  },
  "terrain": [                                 # ground fixes (terrain + surface model), applied when loaded
    {"e": 430100, "n": 5755300, "r": 12, "h": 1.5, "blend": 10},   # flatten to h (m NAP) within r
    {"e": 430200, "n": 5755300, "r": 8, "dh": -2.0, "blend": 6}     # lower (raise) by dh
  ],
  "remove": [                                  # objects the generator must leave out
    {"kind": "wall", "e": 430000, "n": 5755000, "r": 6},           # retaining / tunnel / parapet walls, guardrails
    {"kind": "pillar", "e": ..., "n": ..., "r": 4},
    {"kind": "building", "id": 123456789},                         # OSM id, or e / n / r (centroid inside)
    {"kind": "tree", "e": ..., "n": ..., "r": 10}
  ],
  "ignore": [                                  # checking-pass problems that are fine as they are
    {"kind": "slope", "e": 422480, "n": 5752342, "r": 15, "note": "real steep dike ramp"}
  ]
}

In-game, Ctrl+M on a problem (after Ctrl+N) adds it to "ignore" (editor runs only).
"""
import json
import math
import os

from shapely import LineString


def load(path):
    if not path or not os.path.exists(path):
        return {"ways": {}, "ignore": [], "terrain": [], "remove": []}
    with open(path, encoding="utf-8") as f:
        p = json.load(f)
    p.setdefault("ways", {})
    p.setdefault("ignore", [])
    p.setdefault("terrain", [])
    p.setdefault("remove", [])
    p["ways"] = {int(k): v for k, v in p["ways"].items()}
    return p


def apply_ways(R, P, road_geometry, proj_ok=True):
    """Drop / retag / widen roads right after loading the region."""
    ways = P.get("ways", {})
    if not ways:
        return
    kept, n_drop, n_tag, n_w = [], 0, 0, 0
    for r in R.roads:
        p = ways.get(r["id"])
        if not p:
            kept.append(r)
            continue
        if p.get("drop"):
            n_drop += 1
            continue
        if p.get("tags"):
            t = dict(r["tags"])
            for k, v in p["tags"].items():
                if v is None:
                    t.pop(k, None)
                else:
                    t[k] = str(v)
            r["tags"] = t
            r["cls"] = t.get("highway", r["cls"])
            r["width"], r["lanes"], r["oneway"] = road_geometry(t)
            n_tag += 1
        if p.get("width"):
            r["width"] = float(p["width"])
            n_w += 1
        kept.append(r)
    moved = _apply_moves(kept, ways)
    out, n_split = [], 0
    for r in kept:
        p = ways.get(r["id"])
        pieces = _split_kinds(r, p.get("kind"), road_geometry) if p and p.get("kind") else [r]
        n_split += len(pieces) > 1
        out.extend(pieces)
    R.roads[:] = out
    print(f"  patches: {n_drop} roads dropped, {n_tag} retagged, {n_w} widened, {moved} vertices moved, "
          f"{n_split} split into bridge / ground / tunnel stretches", flush=True)


KIND_TAGS = {"bridge": {"bridge": "yes", "layer": "1", "tunnel": None},
             "tunnel": {"tunnel": "yes", "layer": "-1", "bridge": None},
             "ground": {"bridge": None, "tunnel": None, "layer": None}}


def _key(q):
    return (round(q[0], 2), round(q[1], 2))


def _densify(co, step):
    out = [co[0]]
    for a, b in zip(co[:-1], co[1:]):
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        k = int(d // step)
        for j in range(1, k + 1):
            f = j / (k + 1)
            out.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
        out.append(b)
    return out


def _apply_moves(roads, ways):
    """Sideways moves of patched ways; every road with a vertex on a moved vertex (a road ending on it,
    the next piece) gets the same move there, so the network stays joined."""
    new_at = {}
    for r in roads:
        p = ways.get(r["id"])
        if not p or not p.get("move"):
            continue
        from shapely import LineString as _LS
        co = _densify(list(r["line"].coords), 4.0)           # a move bends the road between its vertices too
        r["line"] = _LS(co)
        r["hand_moved"] = True                               # not fitted to the BGT pavement (bgtroads.fit)
        pts = sorted((float(a), float(b)) for a, b in p["move"])
        L = r["line"].length
        ss = [0.0]
        for a, b in zip(co[:-1], co[1:]):
            ss.append(ss[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        for k, q in enumerate(co):
            s = ss[k]
            if s < pts[0][0] - 1e-6 and pts[0][0] > 0.5 or s > pts[-1][0] + 1e-6 and pts[-1][0] < L - 0.5:
                continue
            if s <= pts[0][0]:
                dx = pts[0][1]
            elif s >= pts[-1][0]:
                dx = pts[-1][1]
            else:
                j = next(j for j in range(1, len(pts)) if pts[j][0] >= s)
                a, b = pts[j - 1], pts[j]
                f = (s - a[0]) / max(b[0] - a[0], 1e-9)
                dx = a[1] + (b[1] - a[1]) * f
            if abs(dx) < 1e-3:
                continue
            k0, k1 = max(k - 1, 0), min(k + 1, len(co) - 1)
            tx, ty = co[k1][0] - co[k0][0], co[k1][1] - co[k0][1]
            n = math.hypot(tx, ty) or 1.0
            new_at[_key(q)] = (q[0] - ty / n * dx, q[1] + tx / n * dx)
    if not new_at:
        return 0
    from shapely import LineString as _LS
    n_mv = 0
    for r in roads:
        co = list(r["line"].coords)
        hit = False
        for k, q in enumerate(co):
            w = new_at.get(_key(q))
            if w is not None:
                co[k] = (w[0], w[1]) + tuple(q[2:])
                hit = True
                n_mv += 1
        if hit:
            r["line"] = _LS(co)
    return n_mv


def _split_kinds(r, kinds, road_geometry):
    """Cut a way at the ends of its patched stretches; each piece gets the stretch's tags. Pieces keep the
    way's id (patch lookups, checks treat them as one way) and know where they start (s0)."""
    from shapely.ops import substring
    L = r["line"].length
    cuts = sorted({min(max(float(x), 0.0), L) for a, b, _ in kinds for x in (a, b)} | {0.0, L})
    cuts = [c for k, c in enumerate(cuts) if k == 0 or c - cuts[k - 1] > 0.5]
    if L - cuts[-1] > 1e-6:
        cuts[-1] = L
    out = []
    for a, b in zip(cuts[:-1], cuts[1:]):
        m = (a + b) / 2
        kind = next((k for s0, s1, k in kinds if float(s0) <= m <= float(s1)), None)
        q = dict(r)
        q["line"] = substring(r["line"], a, b)
        q["s0"] = r.get("s0", 0.0) + a
        if kind in KIND_TAGS:
            t = dict(r["tags"])
            for k_, v in KIND_TAGS[kind].items():
                if v is None:
                    t.pop(k_, None)
                else:
                    t[k_] = v
            q["tags"] = t
            q["width"], q["lanes"], q["oneway"] = road_geometry(t)
            if r.get("width") != road_geometry(r["tags"])[0]:
                q["width"] = r["width"]          # a patched width stays
        out.append(q)
    return out


def heights_of(P, r, s):
    """Hand height points of a road (piece) along its own s: (indices, heights) or None."""
    p = P.get("ways", {}).get(r["id"]) if P else None
    if not p or not p.get("heights"):
        return None
    import numpy as np
    s = np.asarray(s, float) + float(r.get("s0", 0.0))
    pts = sorted((float(a), float(b)) for a, b in p["heights"])
    idx, val = [], []
    if len(pts) >= 2:
        m = (s >= pts[0][0] - 0.5) & (s <= pts[-1][0] + 0.5)
        k = np.nonzero(m)[0]
        idx.extend(k.tolist())
        val.extend(np.interp(s[k], [a for a, _ in pts], [b for _, b in pts]).tolist())
    else:
        a, b = pts[0]
        k = int(np.argmin(np.abs(s - a)))
        if abs(s[k] - a) < 6.0:
            idx.append(k)
            val.append(b)
    return (np.asarray(idx, int), np.asarray(val, float)) if idx else None


def circles(P, kind):
    """Removal circles of one kind: [(e, n, r)] (+ ids for buildings: second return value)."""
    cs, ids = [], set()
    for g in (P or {}).get("remove", []):
        if g.get("kind") != kind:
            continue
        if "id" in g:
            ids.add(int(g["id"]))
        if "e" in g and "n" in g:
            cs.append((float(g["e"]), float(g["n"]), float(g.get("r", 3.0))))
    return cs, ids


def in_circles(cs, e, n):
    return any((e - a) ** 2 + (n - b) ** 2 <= r * r for a, b, r in cs)


def cut_intervals(cs, P0, P1):
    """Parts (fractions a..b of P0 -> P1) of a segment inside the circles."""
    out = []
    dx, dy = P1[0] - P0[0], P1[1] - P0[1]
    L2 = dx * dx + dy * dy
    if L2 < 1e-12:
        return [(0.0, 1.0)] if in_circles(cs, P0[0], P0[1]) else []
    for a, b, r in cs:
        fx, fy = P0[0] - a, P0[1] - b
        B_ = 2 * (fx * dx + fy * dy)
        C = fx * fx + fy * fy - r * r
        disc = B_ * B_ - 4 * L2 * C
        if disc <= 0:
            continue
        sq = math.sqrt(disc)
        t0, t1 = (-B_ - sq) / (2 * L2), (-B_ + sq) / (2 * L2)
        t0, t1 = max(t0, 0.0), min(t1, 1.0)
        if t1 > t0:
            out.append((t0, t1))
    return out


def subtract(iv, cut):
    """Intervals iv minus the intervals cut (fractions)."""
    for c0, c1 in cut:
        nxt = []
        for a, b in iv:
            if c1 <= a or c0 >= b:
                nxt.append((a, b))
                continue
            if c0 > a:
                nxt.append((a, c0))
            if c1 < b:
                nxt.append((c1, b))
        iv = nxt
    return iv


def apply_terrain(T, P):
    """Flatten / lower / raise the terrain (DTM + surface model) at the patched spots."""
    import numpy as np
    from terrain import RES
    n = 0
    for g in (P or {}).get("terrain", []):
        e, nn, r = float(g["e"]), float(g["n"]), float(g.get("r", 5.0))
        bl = float(g.get("blend", r))
        R_ = r + bl
        ny, nx = T.dtm.shape
        c0 = max(0, int((e - R_ - T.x0) / RES))
        c1 = min(nx, int((e + R_ - T.x0) / RES) + 2)
        r0 = max(0, int((T.y1 - (nn + R_)) / RES))
        r1 = min(ny, int((T.y1 - (nn - R_)) / RES) + 2)
        if c1 <= c0 or r1 <= r0:
            continue
        cx = T.x0 + (np.arange(c0, c1) + 0.5) * RES
        cy = T.y1 - (np.arange(r0, r1) + 0.5) * RES
        X, Y = np.meshgrid(cx, cy)
        d = np.hypot(X - e, Y - nn)
        w = np.clip((R_ - d) / max(bl, 1e-6), 0.0, 1.0)
        w = w * w * (3 - 2 * w)
        for arr in (T.dtm, T.dsm):
            sub = arr[r0:r1, c0:c1]
            tgt = np.full_like(sub, float(g["h"])) if "h" in g else sub + float(g.get("dh", 0.0))
            arr[r0:r1, c0:c1] = sub + (tgt - sub) * w
        n += 1
    if n:
        if hasattr(T, "_grid_cache"):
            T._grid_cache = {}
        print(f"  patches: {n} terrain spots", flush=True)


def deck_of(P, way_id, s):
    """Patched deck profile along s (metres from the way's start), or None."""
    p = P.get("ways", {}).get(way_id)
    if not p or p.get("deck") is None:
        return None
    d = p["deck"]
    if isinstance(d, (int, float)):
        return [float(d)] * len(s)
    h0, h1 = float(d[0]), float(d[-1])
    L = max(float(s[-1]), 1e-6)
    return [h0 + (h1 - h0) * float(x) / L for x in s]


def no_dsm(P, way_id):
    p = P.get("ways", {}).get(way_id)
    return bool(p and p.get("no_dsm"))


def ignored(P, prob):
    for g in P.get("ignore", []):
        if g.get("kind", prob["kind"]) != prob["kind"]:
            continue
        if math.hypot(float(g["e"]) - prob["e"], float(g["n"]) - prob["n"]) <= float(g.get("r", 10.0)):
            return True
    return False
