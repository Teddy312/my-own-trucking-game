"""Audit: where do the remaining errors sit? Classify each error location by the generator feature there."""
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

import pickle, json, sys, collections
import numpy as np
from scipy.spatial import cKDTree
sys.path.insert(0, AUDIT_MAPTOOLS)
D = pickle.load(open(AUDIT_PKL, "rb"))
roads = D["roads"]
SLOW = ("cycleway", "footway", "path", "steps", "pedestrian", "bridleway", "track")
MAIN = ("motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link")
drv = [i for i, r in enumerate(roads) if len(r.get("c", ())) >= 2 and r["tags"].get("highway") not in SLOW]
key = lambda p: (round(p[0], 1), round(p[1], 1))
ends = collections.defaultdict(list)
for i in drv:
    co = roads[i]["line"].coords
    ends[key(co[0])].append((i, 0)); ends[key(co[-1])].append((i, 1))
cross = np.array([c[2] for c in D["crossings"]]) if D["crossings"] else np.zeros((0, 2))
seam, s_end, merge, junc = [], [], [], []
for i in drv:
    r = roads[i]; c = np.asarray(r["c"])
    if r.get("elev") and r.get("H", 0) == 0:
        rel = np.asarray(r["h"]) - np.asarray(r["g"])
        lo = np.maximum(np.abs(rel[:-1]), np.abs(rel[1:])) < 0.5
        for k in np.nonzero(lo[1:] != lo[:-1])[0]:
            seam.append(c[k + 1])
for k, lst in ends.items():
    ids = [i for i, _ in lst]
    el = {bool(roads[i].get("elev")) for i in ids}
    st = [roads[i].get("H", 0) != 0 for i in ids]
    p = roads[lst[0][0]]["line"].coords[0 if lst[0][1] == 0 else -1]
    if len(el) == 2: seam.append(p)                      # built road meets draped road
    if any(st) and not all(st): s_end.append(p)          # structure meets non-structure
    ow = [i for i in ids if roads[i].get("oneway") and roads[i]["cls"] in MAIN]
    if len(ow) >= 3: merge.append(p)
    elif len(ids) >= 3: junc.append(p)
T = {n: cKDTree(np.array(a)[:, :2]) for n, a in (("cross", cross), ("seam", seam), ("s_end", s_end), ("merge", merge), ("junc", junc)) if len(a)}
# all drivable road points every ~20 m, with attributes
P, A = [], []
for i in drv:
    r = roads[i]; c = np.asarray(r["c"]); s = np.asarray(r["s"])
    u = np.arange(0, s[-1], 20.0)
    P.append(np.c_[np.interp(u, s, c[:, 0]), np.interp(u, s, c[:, 1])])
    A.append(np.c_[np.full(len(u), r.get("H", 0) != 0), np.full(len(u), bool(r.get("elev"))), np.full(len(u), r["cls"] in MAIN)])
P = np.concatenate(P); A = np.concatenate(A); TP = cKDTree(P)
def classify(pts):
    pts = np.asarray(pts)[:, :2]
    out = np.full(len(pts), "plain road", dtype=object)
    d, j = TP.query(pts)
    near = lambda n, r: (T[n].query(pts)[0] < r) if n in T else np.zeros(len(pts), bool)
    out[near("junc", 30)] = "at-grade junction"
    out[near("merge", 60)] = "slip road split / merge"
    out[A[j, 1].astype(bool) & (d < 15)] = "built ramp / trough"
    out[A[j, 0].astype(bool) & (d < 15)] = "on a bridge / in a tunnel"
    out[near("s_end", 40)] = "where a structure meets the road"
    out[near("seam", 20)] = "seam: built surface meets draped surface"
    out[near("cross", 40)] = "roads crossing at two levels"
    return out
ORDER = ["roads crossing at two levels", "seam: built surface meets draped surface", "where a structure meets the road", "on a bridge / in a tunnel",
         "built ramp / trough", "slip road split / merge", "at-grade junction", "plain road"]
base = collections.Counter(classify(P[A[:, 2].astype(bool)]))
tot = sum(base.values())
res = {"network_share_main_roads": {k: round(base[k] / tot * 100, 1) for k in ORDER}}
print("share of main-road length:", res["network_share_main_roads"])
est = []
for i in drv:
    r = roads[i]
    if r.get("H", 0) > 0 and r["s"][-1] > 15 and np.ptp(np.asarray(r["h"])) < 0.05:
        c = np.asarray(r["c"]); est.extend(c[::3].tolist())
TE = cKDTree(np.array(est)[:, :2]); print("estimated (flat, not measured) deck pieces points:", len(est))
bm = P[A[:, 2].astype(bool)]; print("main-road length within 80 m of an estimated deck: %.1f %%" % ((TE.query(bm)[0] < 80).mean() * 100))
def table(name, ev):
    if not ev: return
    pe = np.array([(e["e"], e["n"]) for e in ev]); ne = int((TE.query(pe)[0] < 80).sum())
    print("   [%s: %d of %d within 80 m of an estimated deck]" % (name, ne, len(ev)))
    cl = classify([(e["e"], e["n"]) for e in ev]); c = collections.Counter(cl)
    res[name] = {k: c[k] for k in ORDER}; res[name]["total"] = len(ev)
    print("%-34s n=%4d  " % (name, len(ev)) + "  ".join("%s %d%%" % (k.split(":")[0][:22], round(c[k] / len(ev) * 100)) for k in ORDER))
sw = json.load(open(AUDIT_SWEEP))["problems"]
print("sweep counts", collections.Counter((e["kind"], e["sev"]) for e in sw).most_common(8))
for k in ("sweep_obstacle", "sweep_surface_step", "sweep_no_surface", "sweep_headroom"):
    table("sweep " + k[6:] + " (errors)", [e for e in sw if e["kind"] == k and e["sev"] == "error"])
table("sweep all main-road errors", [e for e in sw if e["sev"] == "error"])
table("sweep warnings (smaller roads)", [e for e in sw if e["sev"] == "warn" and e["kind"] != "sweep_narrow"])
pr = json.load(open(AUDIT_PROBLEMS))["problems"]
for k in ("slope", "joint", "bump", "clearance", "overlap", "marking"):
    table("check " + k + " (errors)", [e for e in pr if e["kind"] == k and e["sev"] == "error"])
bot = json.load(open(AUDIT_BOT))["problems"]
for k in ("fell", "bump", "offroad"):
    table("bot " + k, [e for e in bot if e["kind"] == k])
sp = json.load(open(AUDIT_SPOTS)); sp = sp["spots"] if isinstance(sp, dict) else sp
rep = [x for x in sp if x.get("kind") == "report"]
for gname in sorted({x.get("group", "?") for x in rep}):
    table("Jessie's reports: " + gname, [x for x in rep if x.get("group", "?") == gname])
json.dump(res, open(_os.environ.get("AUDIT_OUT", "/tmp/audit_causes.json"), "w"), indent=1)
