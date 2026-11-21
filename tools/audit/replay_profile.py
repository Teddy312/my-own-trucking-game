"""Replay the road-profile pass (Builder._profile_pass + _grade_network) offline in ~3 min instead of a build.

    NLMAP_DUMP_PROFILE=/tmp/prof.pkl python3 tools/map/build_map.py ...   (once: dumps the pass input)
    python3 tools/audit/replay_profile.py [current | path/to/other/build_map.py] [prof.pkl]

Prints slope / bump / joint counts like checks.py and how many crossings lost clearance."""
import pickle, sys, copy, importlib.util, types, json, math
import os as _os
sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "map"))
import numpy as np
import rules
def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
import os
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
which = sys.argv[1] if len(sys.argv) > 1 else "current"
mod = load(os.path.join(HERE, "map", "build_map.py") if which == "current" else which, "bm_replay")
D = pickle.load(open(sys.argv[2] if len(sys.argv) > 2 else "/home/claude/mapwork/prof.pkl", "rb"))
roads = D["roads"]
fake = types.SimpleNamespace(R=types.SimpleNamespace(roads=roads), _crossings=D["crossings"], T=None, SLOW=mod.Builder.SLOW)
fake._grade_network = types.MethodType(mod.Builder._grade_network, fake) if hasattr(mod.Builder, "_grade_network") else None
h_before = [np.array(r["h"]).copy() for r in roads]
mod.Builder._profile_pass(fake)
SLOW = ("cycleway", "footway", "path", "steps", "pedestrian", "bridleway", "track")
slope_err = slope_warn = bump_err = bump_warn = 0
worst = []
for i, r in enumerate(roads):
    if len(r["c"]) < 3 or r["tags"].get("highway") in SLOW or r["s"][-1] < 6.0:
        continue
    ss = r["s"]; u = np.arange(0.0, ss[-1], 2.0); hu = np.interp(u, ss, r["h"])
    if len(u) >= 3:
        k2 = np.abs(hu[2:] - 2 * hu[1:-1] + hu[:-2]).max()
        if k2 > 0.5: bump_err += 1
        elif k2 > 0.25: bump_warn += 1
    if ss[-1] < 20.0: continue
    if len(u) > 10:
        gr = np.abs(hu[10:] - hu[:-10]) / (u[10:] - u[:-10])
        lim = (rules.rule(r["cls"], "max_grade") or (0.07, 0.0, 0.08))[2]
        g = gr.max()
        if g > lim + 0.04: slope_err += 1; worst.append((g, r["id"], r["cls"], r["tags"].get("name", "")))
        elif g > lim + 0.005: slope_warn += 1
# joints: heights of road ends meeting at the same OSM node
from junctions import _key
ends = {}
jbad = 0
for r in roads:
    if len(r["c"]) < 2 or r["tags"].get("highway") in SLOW: continue
    co = r["line"].coords
    for k, hv in ((0, r["h"][0]), (len(co) - 1, r["h"][-1])):
        ends.setdefault(_key(co[k]), []).append(hv)
jbad = sum(1 for v in ends.values() if len(v) > 1 and max(v) - min(v) > 0.3)
clr = 0
for c in D["crossings"]:
    iu, jl, pt, su, sl = c[:5]
    if jl < 0: continue
    a = roads[iu]; b = roads[jl]
    d0 = np.interp(su, a["s"], h_before[iu]) - np.interp(sl, b["s"], h_before[jl])
    d1 = np.interp(su, a["s"], a["h"]) - np.interp(sl, b["s"], b["h"])
    if d1 < d0 - 0.3 and d1 < c[5]:
        clr += 1; print("  lost", a["id"], a["tags"].get("name"), "over", b["id"], b["tags"].get("name"), "%.1f -> %.1f" % (d0, d1), "su %.0f/%.0f sl %.0f/%.0f" % (su, a["s"][-1], sl, b["s"][-1]), "H", a.get("H"))
print("clearance lost at", clr, "crossings")
print(which, "slope errors", slope_err, "warns", slope_warn, "| bump errors", bump_err, "warns", bump_warn, "| joints > 0.3 m", jbad)
for w in sorted(worst, reverse=True)[:8]: print("   %.0f%% %s %s %s" % (w[0] * 100, w[1], w[2], w[3]))
