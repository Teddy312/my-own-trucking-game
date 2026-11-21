"""Traffic signal export: map_data/<name>.signals.json for the game (AI stops, lamp states).

Built from the junction templates' sign spots of kind "signals" (junctions.marks: one per inbound leg,
p = middle of the stop line) and the head positions furniture.junction_signs recorded (B.signal_heads).

{"version": 1, "junctions": [
   {"id": n, "p": [E, N],                      # middle of the signal nodes of this intersection
    "groups": [[approach idx, ...], ...],       # phases: approaches that get green together
    "approaches": [{"p": [E, N], "t": [tE, tN], # stop line middle, driving direction (unit)
                    "z": h, "lo": m, "hi": m,   # surface height; inbound part, m right of the centre line
                    "road": osm id, "group": g,
                    "heads": [[E, N, y, yaw], ...]}]}]}   # signal head frames (kit traffic_light frame)

Intersections: one controller per junction area (junctions.areas: the OSM nodes of one crossing as one
box, approaches = its real legs only); signal nodes outside an area: within CLUSTER m of each other. Phases: approaches running parallel or opposite (within GROUP_DEG)
share a group, so through traffic of opposite legs gets green together.
"""
import json
import math
from collections import defaultdict

import numpy as np

CLUSTER = 45.0
GROUP_DEG = 35.0


def _clusters(nodes):
    """Single-linkage clusters of 2D points within CLUSTER m -> list of index lists."""
    n = len(nodes)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    if n:
        P = np.asarray(nodes)
        order = np.argsort(P[:, 0])
        for a in range(n):
            i = order[a]
            for b in range(a + 1, n):
                j = order[b]
                if P[j, 0] - P[i, 0] > CLUSTER:
                    break
                if np.hypot(*(P[j] - P[i])) <= CLUSTER:
                    parent[find(i)] = find(j)
    out = {}
    for i in range(n):
        out.setdefault(find(i), []).append(i)
    return list(out.values())


def _groups(dirs):
    cos = math.cos(math.radians(GROUP_DEG))
    gid = [-1] * len(dirs)
    axes = []
    for i, t in enumerate(dirs):
        for g, a in enumerate(axes):
            if abs(float(np.dot(t, a))) >= cos:
                gid[i] = g
                break
        else:
            gid[i] = len(axes)
            axes.append(t)
    return gid, len(axes)


def export(B, path):
    spots = [(i, sp) for i, sp in enumerate(getattr(B, "sign_spots", [])) if sp["kind"] == "signals"]
    heads = getattr(B, "signal_heads", {})
    roads = B.R.roads
    out = []
    # one controller per junction area (junctions.areas); signal nodes outside any area: within CLUSTER m
    by_area = defaultdict(list)
    loose = []
    for m, (_, sp) in enumerate(spots):
        if sp.get("cluster", -1) >= 0:
            by_area[sp["cluster"]].append(m)
        else:
            loose.append(m)
    groups = list(by_area.values()) + [[loose[i] for i in g] for g in _clusters([spots[m][1]["node"] for m in loose])]
    for members in groups:
        app = []
        for m in members:
            si, sp = spots[m]
            t = np.asarray(sp["t"], float)
            t = t / (np.linalg.norm(t) or 1.0)
            app.append({"p": [round(float(sp["p"][0]), 2), round(float(sp["p"][1]), 2)],
                        "t": [round(float(t[0]), 4), round(float(t[1]), 4)],
                        "z": round(float(sp["z"]), 2), "lo": round(float(sp["lo"]), 2),
                        "hi": round(float(sp["hi"]), 2),
                        "road": int(roads[sp["road"]].get("id", -1)) if isinstance(roads[sp["road"]], dict) else -1,
                        "heads": [[round(h[0], 2), round(h[1], 2), round(h[2], 2), round(h[3], 4)]
                                  for h in heads.get(si, [])]})
        gid, ng = _groups([np.array(a["t"]) for a in app])
        for a, g in zip(app, gid):
            a["group"] = g
        ctr = np.mean([spots[m][1]["node"] for m in members], axis=0)
        out.append({"id": len(out), "p": [round(float(ctr[0]), 2), round(float(ctr[1]), 2)],
                    "groups": [[i for i, g in enumerate(gid) if g == k] for k in range(ng)],
                    "approaches": app})
    with open(path, "w") as f:
        json.dump({"version": 1, "junctions": out}, f, separators=(",", ":"))
    n_app = sum(len(j["approaches"]) for j in out)
    n_heads = sum(len(a["heads"]) for j in out for a in j["approaches"])
    print(f"signals: {len(out)} intersections, {n_app} approaches, {n_heads} heads -> {path}", flush=True)
