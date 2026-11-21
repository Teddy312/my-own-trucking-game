"""Audit: how stale are r["rel"] / r["elev"] after _profile_pass? (they are set in finish() only)"""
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

import pickle, sys, types, importlib.util
sys.path.insert(0, AUDIT_MAPTOOLS)
import numpy as np
spec = importlib.util.spec_from_file_location("bm", _os.path.join(AUDIT_MAPTOOLS, "build_map.py"))
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
D = pickle.load(open(AUDIT_PKL, "rb"))
roads = D["roads"]
before = [np.array(r["h"]).copy() for r in roads]
fake = types.SimpleNamespace(R=types.SimpleNamespace(roads=roads), _crossings=D["crossings"], T=None, SLOW=mod.Builder.SLOW)
fake._grade_network = types.MethodType(mod.Builder._grade_network, fake)
mod.Builder._profile_pass(fake)
SLOW = mod.Builder.SLOW
n = flag_up = flag_dn = 0
seg_tot = seg_flip_low2built = seg_flip_built2low = 0
m_low2built = m_built2low = 0.0
moved = []
for r, hb in zip(roads, before):
    if len(r.get("c", ())) < 2: continue
    n += 1
    g = np.asarray(r["g"]); h = np.asarray(r["h"]); s = np.asarray(r["s"])
    rel_old = hb - g; rel_new = h - g
    elev_old = bool(r.get("elev"))
    elev_new = bool(r.get("H", 0) != 0 or rel_new.max() > 0.3 or rel_new.min() < -0.3)
    if elev_new and not elev_old: flag_up += 1
    if elev_old and not elev_new: flag_dn += 1
    moved.append(np.abs(h - hb).max())
    if elev_old and r.get("H", 0) == 0:
        lo_old = np.maximum(np.abs(rel_old[:-1]), np.abs(rel_old[1:])) < 0.5
        lo_new = np.maximum(np.abs(rel_new[:-1]), np.abs(rel_new[1:])) < 0.5
        ds = np.diff(s)
        seg_tot += len(ds)
        a = lo_old & ~lo_new; b = ~lo_old & lo_new
        seg_flip_low2built += a.sum(); m_low2built += ds[a].sum()
        seg_flip_built2low += b.sum(); m_built2low += ds[b].sum()
moved = np.array(moved)
print("roads", n, "| moved > 0.3 m by the profile pass:", int((moved > 0.3).sum()), "> 1 m:", int((moved > 1).sum()))
print("elev flag stale: would become elevated", flag_up, "| would become at-grade", flag_dn)
print("ramp segments (elev, not structure):", seg_tot, "| draped by stale rel but now > 0.5 m off the ground: %d (%.0f m)" % (seg_flip_low2built, m_low2built),
      "| built as ribbon but now within 0.5 m: %d (%.0f m)" % (seg_flip_built2low, m_built2low))
