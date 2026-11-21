"""Audit: draped two-way / minor roads are painted from the OSM line (r["line"].buffer), but markings, heights,
ribbons and the road graph use the smoothed centreline r["c"]. How far apart are they?"""
# Audit measurement (2026-11-21, see the project doc claude/generator-audit.md).
# Inputs, overridable by environment: AUDIT_PKL = a NLMAP_DUMP_PROFILE pickle from build_map,
# AUDIT_SWEEP = a sweep_runs/*.json, AUDIT_PROBLEMS = map_data/<name>.problems.json, AUDIT_BOT = a bot_runs/*.json.
# Run from the repo root through the heavy lock in the cloud box: python3 tools/audit/<name>.py
import os as _os
_REPO = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
AUDIT_PKL = _os.environ.get("AUDIT_PKL", "/home/claude/mapwork/prof.pkl")
AUDIT_SWEEP = _os.environ.get("AUDIT_SWEEP", _os.path.join(_REPO, "sweep_runs", "latest.json"))
AUDIT_PROBLEMS = _os.environ.get("AUDIT_PROBLEMS", _os.path.join(_REPO, "map_data", "rotterdam_a15.problems.json"))
AUDIT_BOT = _os.environ.get("AUDIT_BOT", _os.path.join(_REPO, "bot_runs", "latest.json"))
AUDIT_SPOTS = _os.path.join(_REPO, "tests", "data", "spots.json")
AUDIT_MAPTOOLS = _os.path.join(_REPO, "tools", "map")

import pickle, json, numpy as np, shapely, collections
D = pickle.load(open(AUDIT_PKL, "rb")); roads = D["roads"]
RANK = ("motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link", "tertiary", "tertiary_link")
SLOW = ("cycleway", "footway", "path", "steps", "pedestrian", "bridleway", "track")
tot = collections.Counter(); km = collections.Counter(); worst = []
for r in roads:
    if len(r.get("c", ())) < 2 or r["tags"].get("highway") in SLOW: continue
    if (r["cls"] in RANK and r.get("oneway")) or r.get("elev"): continue     # these use _edges (c)
    d = shapely.distance(shapely.points(np.asarray(r["c"])), r["line"])
    s = np.asarray(r["s"]); L = s[-1]; ds = np.gradient(s)
    tot["roads"] += 1; km["all"] += L / 1000
    for lim in (0.3, 0.5, 1.0, 2.0):
        if d.max() > lim: tot[">%.1f" % lim] += 1
        km[">%.1f" % lim] += ds[d > lim].sum() / 1000
    if d.max() > 1.0: worst.append((float(d.max()), r["id"], r["cls"], r["tags"].get("name", ""), [round(float(x)) for x in r["c"][int(d.argmax())]]))
print(dict(tot)); print({k: round(v, 1) for k, v in km.items()})
for w in sorted(worst, reverse=True)[:12]: print("  %.1f m" % w[0], w[1:])
main = [w for w in worst if w[2] in RANK]; print("main roads (tertiary+) with > 1 m:", len(main))
sp = json.load(open(AUDIT_SPOTS)); sp = sp["spots"] if isinstance(sp, dict) else sp
for x in sp:
    if "follow" in x.get("desc", "") or "marking" in x.get("desc", "").lower():
        p = shapely.Point(x["e"], x["n"]); best = None
        for r in roads:
            if len(r.get("c", ())) < 2 or r["tags"].get("highway") in SLOW: continue
            dd = r["line"].distance(p)
            if dd < 25:
                c = np.asarray(r["c"]); near = np.hypot(c[:, 0] - x["e"], c[:, 1] - x["n"]) < 60
                if near.any():
                    dv = shapely.distance(shapely.points(c[near]), r["line"]).max()
                    print("spot", x["id"], x["desc"][:50], "| road", r["id"], r["cls"], r["tags"].get("name"), "oneway", r.get("oneway"), "elev", r.get("elev"), "c vs line within 60 m: %.2f m" % dv)
