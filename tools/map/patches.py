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
      "no_dsm": true                           # ground profile from the terrain model only (the
                                               #   surface model saw a building site, heap, roof...)
    }
  },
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
        return {"ways": {}, "ignore": []}
    with open(path, encoding="utf-8") as f:
        p = json.load(f)
    p.setdefault("ways", {})
    p.setdefault("ignore", [])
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
    R.roads[:] = kept
    print(f"  patches: {n_drop} roads dropped, {n_tag} retagged, {n_w} widened", flush=True)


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
