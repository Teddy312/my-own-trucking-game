"""
Road graph for routing (GPS, jobs, AI): the drivable roads split at junctions.

Written next to the tile pack as <name>.roads (little endian), read by scripts/nav/road_graph.gd:
  "NLRG" u32 version, f64 base_e, f64 base_n, u32 n_nodes, u32 n_edges, u32 n_points, u32 names_len
  nodes  f32[n_nodes*3]   (x, y, h)    x = E - base_e, y = N - base_n, h = m NAP
  edges  as columns of n_edges each: u32 a, u32 b, u32 first_point, u32 n_points, u32 name,
         f32 length, u8 flags, u8 cls (index in DRIVABLE), u8 lanes, u8 speed_kmh
         flags: 1 = one-way (only a -> b), 2 = roundabout, 4 = bridge, 8 = tunnel
         version 2 adds after speed: u8 width_dm (paved width incl. shoulders), u8 lane_width_dm
  points f32[n_points*3]  (x, y, h) shape of each edge from a to b (both ends included)
  names  utf-8 JSON array of road names ("A15", "Europaweg", ...); name 0 = ""
  version 3 appends u8[n_points] drive half-width per point in 0.1 m: half the width of the lanes
         as built (lane-drop tapers and slip-road gore points included; shoulders excluded)
  version 4 appends i32[n_nodes] junction box per node, u32[n_edges] x 2 turn lanes (names index)
  version 5 appends per edge: u8 maxheight in 0.1 m (0 = none), u8 maxweight in t (0 = none),
         u8 extra flags (1 = truck toll / toll:hgv, 2 = inside a built-up area / nl:kom)
         (for the map screen layers and the GPS: trucks avoid signed headroom under 4.1 m)
  version 6 appends the lane model (tools/map/lanes.py): per edge u8 lanes left of the centre divider in
         the stored direction (two-way roads; 0 = one-way), u32 first value; then f32 values: per shape
         point of the edge (lanes + 1) lane boundaries = metres LEFT of the shape line in the stored
         direction, left to right (lanes = max(1, the edge's lanes)). AI traffic, the lane sweep, the bot
         and the GPS take their lanes from these; the markings are drawn from the same boundaries.
"""
import json
import re
import struct
from collections import defaultdict

import numpy as np
import shapely
from shapely import LineString

import rules

DRIVABLE = ["motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary",
            "secondary_link", "tertiary", "tertiary_link", "unclassified", "residential", "living_street",
            "service", "road"]
DEFAULT_SPEED = {"motorway": 100, "motorway_link": 60, "trunk": 80, "trunk_link": 50, "primary": 70,
                 "primary_link": 50, "secondary": 60, "secondary_link": 50, "tertiary": 50,
                 "tertiary_link": 40, "unclassified": 50, "residential": 30, "living_street": 15,
                 "service": 20, "road": 40}
NL_ZONE = {"nl:urban": 50, "nl:rural": 80, "nl:motorway": 100, "nl:trunk": 100, "nl:living_street": 15,
           "nl:zone30": 30, "nl:zone60": 60}


def _num(v):
    """First number in a tag value ("3.5", "3,5 m", "30 t"), None when there is none."""
    if not v:
        return None
    m = re.search(r"\d+(?:[.,]\d+)?", str(v))
    return float(m.group(0).replace(",", ".")) if m else None


def limits_of(t):
    """(maxheight dm, maxweight t, extra flags) for graph v5."""
    mh = _num(t.get("maxheight:physical") or t.get("maxheight"))
    mw = _num(t.get("maxweight:hgv") or t.get("maxweight"))
    xf = (1 if str(t.get("toll:hgv", t.get("toll", ""))).lower() in ("yes", "true", "1") else 0) \
        | (2 if str(t.get("nl:kom", "")).lower() in ("yes", "true", "1", "binnen") else 0)
    return (int(np.clip(round(mh * 10), 0, 255)) if mh and 1.5 <= mh < 25 else 0,
            int(np.clip(round(mw), 0, 255)) if mw and 1 <= mw < 255 else 0, xf)


def speed_of(t, cls):
    v = t.get("maxspeed:hgv") or t.get("maxspeed")
    if v:
        v = v.strip().lower()
        if v in NL_ZONE:
            return NL_ZONE[v]
        m = re.match(r"(\d+)", v)
        if m:
            return max(5, min(130, int(m.group(1))))
    if cls == "service" and t.get("service") in ("parking_aisle", "driveway"):
        return 10
    import rules                      # the road rulebook's normal speed for the class
    r = rules.rule(cls, "speed")
    return int(r[0]) if r else DEFAULT_SPEED[cls]


def truck_allowed(t):
    if t.get("area") == "yes":
        return False
    for k in ("hgv", "motor_vehicle", "vehicle", "access"):
        v = t.get(k)
        if v in ("no", "private", "agricultural", "forestry", "delivery_no"):
            # an explicit permission for lorries further down the list overrides a general ban
            if k != "hgv" and t.get("hgv") in ("yes", "designated", "destination", "delivery"):
                continue
            return False
        if v in ("yes", "designated", "destination", "delivery", "permissive"):
            return True
    return True


def _slice(c, h, s, s0, s1, hw=None, lb=None):
    """Points of polyline c (heights h, cumulative s) between s0 and s1, ends interpolated; with hw
    (drive half-width per vertex) a 4th column, with lb (lane boundaries per vertex) more columns."""
    k0 = np.searchsorted(s, s0, side="right")
    k1 = np.searchsorted(s, s1, side="left")
    xs = np.r_[s0, s[k0:k1], s1]
    cols = [np.interp(xs, s, c[:, 0]), np.interp(xs, s, c[:, 1]), np.interp(xs, s, h)]
    if hw is not None:
        cols.append(np.interp(xs, s, hw))
    if lb is not None:
        cols += [np.interp(xs, s, lb[:, k]) for k in range(lb.shape[1])]
    pts = np.column_stack(cols)
    keep = np.r_[True, np.hypot(*np.diff(pts[:, :2], axis=0).T) > 0.05]
    keep[-1] = True
    return pts[keep]


def drive_half(B, r):
    """Half the width of r's lanes as built, per vertex of r["c"] (lane-drop tapers, gore fades)."""
    n = len(r["c"])
    if B is not None and "half" in r:
        hh = np.broadcast_to(np.asarray(r["half"], float), (n,)).copy()
        if "fade" in r:
            hh = hh * np.asarray(r["fade"], float)
        return np.minimum(hh, r["width"] / 2)
    lw = float(rules.normal(r["cls"], "lane_width", 3.0) or 3.0)
    return np.full(n, min(r["lanes"] * lw / 2, r["width"] / 2))


def _simplify(p, tol=0.3, htol=0.1):
    """Drop points that lie within tol of the line (2D) and whose height is within htol of the
    straight grade between the kept points (a Douglas-Peucker pass on the profile: keeping only
    points where the grade changes by > 1 % per step let long vertical curves drift > 1 m)."""
    if len(p) <= 2:
        return p
    ls = shapely.simplify(LineString(p[:, :2]), tol, preserve_topology=False)
    keep2d = {(round(x, 4), round(y, 4)) for x, y in np.asarray(ls.coords)}
    keep = np.array([(round(x, 4), round(y, 4)) in keep2d for x, y in p[:, :2]])
    keep[0] = keep[-1] = True
    d = np.r_[0.0, np.cumsum(np.hypot(*np.diff(p[:, :2], axis=0).T))]
    z = p[:, 2]
    w = p[:, 3:] if p.shape[1] > 3 else None           # half width + lane boundaries: kept within htol too
    stack = []
    idx = np.nonzero(keep)[0]
    stack.extend(zip(idx[:-1], idx[1:]))
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        t = (d[a + 1:b] - d[a]) / max(d[b] - d[a], 1e-6)
        err = np.abs(z[a + 1:b] - (z[a] + (z[b] - z[a]) * t))
        if w is not None:
            err = np.maximum(err, np.abs(w[a + 1:b] - (w[a] + (w[b] - w[a]) * t[:, None])).max(axis=1))
        k = int(np.argmax(err))
        if err[k] > htol:
            m = a + 1 + k
            keep[m] = True
            stack.append((a, m))
            stack.append((m, b))
    return p[keep]


def export(B, path, base_e, base_n):
    roads = B.R.roads
    sel = [i for i, r in enumerate(roads)
           if r["cls"] in DRIVABLE and len(r["c"]) >= 2 and truck_allowed(r["tags"])]
    key = lambda p: (round(p[0], 2), round(p[1], 2))
    use = defaultdict(int)
    for i in sel:
        co = roads[i]["line"].coords
        for p in co:
            use[key(p)] += 1
        use[key(co[0])] += 1           # way ends are always nodes
        use[key(co[-1])] += 1

    node_id, nodes = {}, []
    names = [""]
    name_id = {"": 0}
    edges, points, halfw, laneoff = [], [], [], []
    npts = 0

    def node(p, hgt):
        k = key(p)
        v = node_id.get(k)
        if v is None:
            v = node_id[k] = len(nodes)
            nodes.append((p[0] - base_e, p[1] - base_n, hgt))
        return v

    for i in sel:
        r = roads[i]
        t = r["tags"]
        co = np.asarray(r["line"].coords)
        so = np.r_[0.0, np.cumsum(np.hypot(*np.diff(co, axis=0).T))]
        c, h, s = r["c"], r["h"], r["s"]
        hw = drive_half(B, r)
        nl = max(1, min(int(r["lanes"]), 255))
        lb = r.get("lb")
        if lb is None or lb.shape != (len(c), nl + 1):       # (no lane model: the lanes share the drive width)
            lb = hw[:, None] * np.linspace(1.0, -1.0, nl + 1)[None, :]
        lnb = int(r.get("lane_nb", 0 if r["oneway"] else nl // 2))
        scale = s[-1] / max(so[-1], 1e-6)
        cuts = [k for k in range(len(co)) if k == 0 or k == len(co) - 1 or use[key(co[k])] >= 2]
        rev = t.get("oneway") == "-1"
        flags = (1 if r["oneway"] else 0) | (2 if t.get("junction") in ("roundabout", "circular") else 0) \
            | (4 if r["H"] > 0 else 0) | (8 if r["H"] < 0 else 0)
        nm = t.get("ref") or t.get("name") or ""
        if nm not in name_id:
            name_id[nm] = len(names)
            names.append(nm)
        spd = speed_of(t, r["cls"])
        lim = limits_of(t)
        # turn lanes per travel direction of the stored edge (v4; OSM lists them left to right)
        tf = t.get("turn:lanes:forward") or (t.get("turn:lanes") if r["oneway"] else "") or ""
        tb = t.get("turn:lanes:backward") or ""
        if rev:
            tf, tb = (t.get("turn:lanes") or t.get("turn:lanes:backward") or ""), ""
        for s_ in (tf, tb):
            if s_ not in name_id:
                name_id[s_] = len(names)
                names.append(s_)
        for k0, k1 in zip(cuts[:-1], cuts[1:]):
            p = _slice(c, h, s, so[k0] * scale, so[k1] * scale, hw, lb)
            if len(p) < 2:
                continue
            p = _simplify(p)
            a = node(co[k0], p[0, 2])
            b = node(co[k1], p[-1, 2])
            if a == b and len(p) < 3:
                continue
            lo = p[:, 4:]
            e_nb = lnb
            if rev:
                p = p[::-1]
                a, b = b, a
                lo = -p[:, 4:][:, ::-1]                    # left of the travel direction, left to right
                e_nb = 0 if r["oneway"] else nl - lnb
            length = float(np.hypot(*np.diff(p[:, :2], axis=0).T).sum())
            lane_w = min(float(rules.normal(r["cls"], "lane_width", 3.0) or 3.0), r["width"] / max(1, r["lanes"]),
                         r.get("lane_w", 99.0))
            edges.append((a, b, npts, len(p), flags, DRIVABLE.index(r["cls"]), min(r["lanes"], 255),
                          min(spd, 255), name_id[nm], length,
                          int(np.clip(round(r["width"] * 10), 0, 255)), int(np.clip(round(lane_w * 10), 0, 255)),
                          name_id[tf], name_id[tb]) + lim + (e_nb,))
            laneoff.append(np.ascontiguousarray(lo, np.float32))
            halfw.append(np.clip(np.round(p[:, 3] * 10), 0, 255).astype(np.uint8))
            p = p[:, :3]
            q = p.copy()
            q[:, 0] -= base_e
            q[:, 1] -= base_n
            points.append(q.astype(np.float32))
            npts += len(p)

    # keep the largest connected part (stray private roads, roads cut by the map edge)
    parent = list(range(len(nodes)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for e in edges:
        ra, rb = find(e[0]), find(e[1])
        if ra != rb:
            parent[ra] = rb
    roots = np.array([find(v) for v in range(len(nodes))])
    big = np.bincount(roots).argmax()
    keep_node = roots == big
    new_id = np.cumsum(keep_node) - 1
    kept_edges, kept_pts, kept_hw, off = [], [], [], 0
    kept_lo, lane0, lpos = [], [], 0
    for e, p, w, lo in zip(edges, points, halfw, laneoff):
        if not keep_node[e[0]]:
            continue
        kept_edges.append((int(new_id[e[0]]), int(new_id[e[1]]), off) + e[3:])
        kept_pts.append(p)
        kept_hw.append(w)
        kept_lo.append(lo.ravel())
        lane0.append(lpos)
        lpos += lo.size
        off += len(p)
    # junction box of each node (junctions.areas: the OSM nodes of one intersection), -1 = none
    box_of = {}
    for c_ in getattr(B, "jareas", []):
        for k_ in c_["members"]:
            box_of[key(B.junctions[k_]["p"])] = int(c_["id"])
    node_box = np.full(len(nodes), -1, np.int32)
    for k_, v_ in node_id.items():
        if k_ in box_of:
            node_box[v_] = box_of[k_]
    node_box = node_box[keep_node]
    nodes = np.asarray(nodes, np.float32)[keep_node]
    pts = np.concatenate(kept_pts) if kept_pts else np.zeros((0, 3), np.float32)
    nb = json.dumps(names, ensure_ascii=False).encode("utf-8")
    with open(path, "wb") as f:
        f.write(b"NLRG" + struct.pack("<IddIIII", 6, base_e, base_n, len(nodes), len(kept_edges), len(pts), len(nb)))
        f.write(nodes.tobytes())
        E = list(zip(*kept_edges)) if kept_edges else [[]] * 18
        for col in (0, 1, 2, 3, 8):
            f.write(np.asarray(E[col], np.uint32).tobytes())
        f.write(np.asarray(E[9], np.float32).tobytes())
        for col in (4, 5, 6, 7, 10, 11):
            f.write(np.asarray(E[col], np.uint8).tobytes())
        f.write(pts.astype(np.float32).tobytes())
        f.write(nb)
        f.write((np.concatenate(kept_hw) if kept_hw else np.zeros(0, np.uint8)).tobytes())
        # v4: junction box per node, turn-lane strings (names index) per edge direction
        f.write(node_box.astype(np.int32).tobytes())
        f.write(np.asarray(E[12], np.uint32).tobytes())
        f.write(np.asarray(E[13], np.uint32).tobytes())
        # v5: maxheight dm, maxweight t, extra flags (toll, built-up area)
        for col in (14, 15, 16):
            f.write(np.asarray(E[col], np.uint8).tobytes())
        # v6: the lane model
        f.write(np.asarray(E[17], np.uint8).tobytes())
        f.write(np.asarray(lane0, np.uint32).tobytes())
        f.write((np.concatenate(kept_lo) if kept_lo else np.zeros(0, np.float32)).astype(np.float32).tobytes())
    total = sum(e[9] for e in kept_edges) / 1000
    print(f"  road graph: {len(nodes):,} nodes, {len(kept_edges):,} edges, {total:,.0f} km, "
          f"{len(pts):,} shape points, {int((node_box >= 0).sum()):,} nodes in junction boxes, "
          f"{sum(1 for e in kept_edges if names[e[12]] or names[e[13]]):,} edges with turn lanes ({len(edges) - len(kept_edges)} edges outside the main network)", flush=True)


def read(path):
    """Read a .roads file back (tests, tools): dict of numpy arrays + names."""
    with open(path, "rb") as f:
        d = f.read()
    assert d[:4] == b"NLRG"
    ver, be, bn, nn, ne, npts, nlen = struct.unpack_from("<IddIIII", d, 4)
    o = 4 + struct.calcsize("<IddIIII")
    G = {"version": ver, "base": (be, bn)}

    def take(dt, n):
        nonlocal o
        a = np.frombuffer(d, dt, n, o)
        o += a.nbytes
        return a
    G["nodes"] = take(np.float32, nn * 3).reshape(-1, 3)
    for k in ("a", "b", "p0", "np", "name"):
        G[k] = take(np.uint32, ne)
    G["len"] = take(np.float32, ne)
    for k in ("flags", "cls", "lanes", "speed"):
        G[k] = take(np.uint8, ne)
    if ver >= 2:
        G["width_dm"] = take(np.uint8, ne)
        G["lane_w_dm"] = take(np.uint8, ne)
    G["pts"] = take(np.float32, npts * 3).reshape(-1, 3)
    G["names"] = json.loads(d[o:o + nlen].decode("utf-8"))
    o += nlen
    if ver >= 3:
        G["pt_half"] = take(np.uint8, npts)
    if ver >= 4:
        G["node_box"] = take(np.int32, nn)
        G["turn_f"] = take(np.uint32, ne)
        G["turn_b"] = take(np.uint32, ne)
    if ver >= 5:
        for k in ("maxh_dm", "maxw_t", "xflags"):
            G[k] = take(np.uint8, ne)
    if ver >= 6:
        G["lane_nb"] = take(np.uint8, ne)
        G["lane0"] = take(np.uint32, ne)
        G["lane_off"] = take(np.float32, int((G["np"].astype(np.int64) * (np.maximum(G["lanes"], 1).astype(np.int64) + 1)).sum()))
    return G
