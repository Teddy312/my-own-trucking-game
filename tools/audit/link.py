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
from scipy.spatial import cKDTree
D = pickle.load(open(AUDIT_PKL, "rb")); roads = D["roads"]
RANK = ("motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link", "tertiary", "tertiary_link")
SLOW = ("cycleway", "footway", "path", "steps", "pedestrian", "bridleway", "track")
P, DV = [], []
for r in roads:
    if len(r.get("c", ())) < 2 or r["tags"].get("highway") in SLOW: continue
    if (r["cls"] in RANK and r.get("oneway")) or r.get("elev"): continue
    c = np.asarray(r["c"]); P.append(c); DV.append(shapely.distance(shapely.points(c), r["line"]))
P = np.concatenate(P); DV = np.concatenate(DV); T = cKDTree(P)
print("baseline: share of draped two-way/minor road vertices with asphalt vs centreline > 0.5 m: %.1f %%, > 0.3 m: %.1f %%" % ((DV > 0.5).mean() * 100, (DV > 0.3).mean() * 100))
sw = json.load(open(AUDIT_SWEEP))["problems"]
for kind in ("sweep_narrow", "sweep_obstacle", "sweep_surface_step", "sweep_no_surface"):
    ev = [e for e in sw if e["kind"] == kind and e["sev"] == "warn"]
    if not ev: continue
    pts = np.array([(e["e"], e["n"]) for e in ev]); d, j = T.query(pts)
    on = d < 6
    print("%-20s warn n=%5d  on such roads %5d  of those where asphalt and centreline differ > 0.5 m: %.1f %%  > 0.3 m: %.1f %%" % (kind, len(ev), on.sum(), (DV[j[on]] > 0.5).mean() * 100, (DV[j[on]] > 0.3).mean() * 100))
    if kind == "sweep_obstacle":
        hr = np.array([e.get("hrel", 9) for e in ev]); print("   obstacle height < 1.3 m (kerb/edge wall):", int((hr < 1.3).sum()), "of", len(ev))
err = [e for e in sw if e["sev"] == "error"]
t = collections.Counter((int(e["e"] // 1000), int(e["n"] // 1000)) for e in err)
top = t.most_common()
print("main-road sweep errors:", len(err), "in", len(top), "tiles; top 10 tiles hold", sum(n for _, n in top[:10]), "; top 25:", sum(n for _, n in top[:25]))
print(top[:10])
pr = json.load(open(AUDIT_PROBLEMS))["problems"]
mk = [e for e in pr if e["kind"] == "marking"]
pts = np.array([(e["e"], e["n"]) for e in mk]); d, j = T.query(pts); on = d < 8
print("marking problems", len(mk), "on draped two-way/minor roads", int(on.sum()), "with > 0.5 m gap there: %.1f %%" % ((DV[j[on]] > 0.5).mean() * 100))
print(collections.Counter(e["msg"].split(": ", 1)[-1][:40] for e in mk).most_common(8))
