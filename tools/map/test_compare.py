"""
Compare two lane-sweep runs (tests/lane_sweep_test.tscn) of two builds of the map, e.g. the normal map and the
BGT road trial, and sort every problem by the kind of place it is in (from each build's road graph).

  python test_compare.py <sweep A.json> <roads A> <sweep B.json> <roads B> <out folder> [label A] [label B]

Writes <out>/compare.txt (readable), <out>/compare.json (numbers for Claude) and <out>/visit_new.json (a Ctrl+N
tour of the problems only B has: copy it to sweep_runs/visit.json to drive past them in the game).
Run by tools/map/test_map.bat; works with Blender's Python (numpy only).

Places (first that applies): tunnel, bridge, "bridge/tunnel joint" (within 60 m of where a bridge or tunnel
piece meets a ground piece), junction (within 40 m of a node in a junction box), roundabout, "narrow street"
(two-way, narrower than 5.5 m), "slip road", plain.
"""
import json
import os
import sys
from collections import Counter, defaultdict

import numpy as np

if os.environ.get("OSM_PYLIB"):            # Blender's Python: shapely etc. in data\pylib (test_map.bat sets it)
    sys.path.insert(0, os.environ["OSM_PYLIB"])
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import road_graph  # noqa: E402

ONEWAY, ROUNDABOUT, BRIDGE, TUNNEL = 1, 2, 4, 8
JOINT_R = 60.0
BOX_R = 40.0
CELL = 25.0                    # problems in the same 25 m square of the same kind count as "the same problem"
PLACES = ["tunnel", "bridge", "bridge/tunnel joint", "junction", "roundabout", "narrow street", "slip road", "plain"]


def load(path):
    d = json.load(open(path, encoding="utf-8"))
    return d if isinstance(d, dict) else {"problems": d}


class Places:
    def __init__(self, roads_path):
        G = road_graph.read(roads_path)
        self.G = G
        be, bn = G["base"]
        nodes = G["nodes"][:, :2].astype(np.float64) + np.array([be, bn])
        self.nodes = nodes
        fl = G["flags"]
        struct_ = (fl & (BRIDGE | TUNNEL)) != 0
        # nodes where a bridge / tunnel piece meets a ground piece
        touch_s = np.zeros(len(nodes), bool)
        touch_g = np.zeros(len(nodes), bool)
        for ends in (G["a"], G["b"]):
            touch_s[ends[struct_]] = True
            touch_g[ends[~struct_]] = True
        self.joints = nodes[touch_s & touch_g]
        nb = G.get("node_box")
        self.boxes = nodes[nb >= 0] if nb is not None else np.zeros((0, 2))
        from road_graph import DRIVABLE
        self.cls = [DRIVABLE[c] for c in G["cls"]]

    @staticmethod
    def _near(pts, p, r):
        if not len(pts):
            return False
        return bool((np.hypot(pts[:, 0] - p[0], pts[:, 1] - p[1]) < r).any())

    def place(self, q):
        G = self.G
        e = None
        for ln in q.get("lanes", []) or []:
            try:
                e = int(str(ln).split(":")[0])
                break
            except ValueError:
                pass
        p = (float(q["e"]), float(q["n"]))
        if e is not None and 0 <= e < len(G["flags"]):
            f = int(G["flags"][e])
            if f & TUNNEL:
                return "tunnel"
            if f & BRIDGE:
                return "bridge"
        if self._near(self.joints, p, JOINT_R):
            return "bridge/tunnel joint"
        if self._near(self.boxes, p, BOX_R):
            return "junction"
        if e is not None and 0 <= e < len(G["flags"]):
            f = int(G["flags"][e])
            if f & ROUNDABOUT:
                return "roundabout"
            w = G["width_dm"][e] / 10.0 if "width_dm" in G else 0.0
            if not f & ONEWAY and 0 < w < 5.5:
                return "narrow street"
            if self.cls[e].endswith("_link"):
                return "slip road"
        return "plain"


def key(q):
    return (q["kind"], int(float(q["e"]) // CELL), int(float(q["n"]) // CELL))


def summary(P, places):
    by = defaultdict(lambda: [0, 0.0])
    for q in P:
        k = (q["kind"].replace("sweep_", ""), q["sev"])
        by[k][0] += 1
        by[k][1] += float(q.get("length", 0) or 0)
    pl = defaultdict(lambda: Counter())
    for q in P:
        pl[places.place(q)][q["sev"]] += 1
    return by, pl


def main():
    a = sys.argv[1:]
    if len(a) < 5:
        print(__doc__)
        return 1
    sa, ra, sb, rb, out = a[:5]
    la = a[5] if len(a) > 5 else "A"
    lb = a[6] if len(a) > 6 else "B"
    os.makedirs(out, exist_ok=True)
    A, B = load(sa), load(sb)
    PA, PB = A.get("problems", []), B.get("problems", [])
    pla, plb = Places(ra), Places(rb)
    ka = {key(q) for q in PA}
    kb = {key(q) for q in PB}
    new = [q for q in PB if key(q) not in ka]
    gone = [q for q in PA if key(q) not in kb]
    for q in PA:
        q["place"] = pla.place(q)
    for q in PB:
        q["place"] = plb.place(q)
    sa_, pa_ = summary(PA, pla)
    sb_, pb_ = summary(PB, plb)
    L = []
    w = L.append
    w(f"Lane sweep compare: {la} ({len(PA)} problems) vs {lb} ({len(PB)} problems)")
    w(f"  {la}: {A.get('time', '?')}  map {A.get('map', '?')}  area {A.get('area', '?')}")
    w(f"  {lb}: {B.get('time', '?')}  map {B.get('map', '?')}  area {B.get('area', '?')}")
    w("")
    w(f"{'kind':<22}{'sev':<7}{la:>10}{lb:>10}   length {la} -> {lb}")
    tot = {la: [0, 0, 0.0, 0.0], lb: [0, 0, 0.0, 0.0]}
    for k in sorted(set(sa_) | set(sb_)):
        x, y = sa_.get(k, [0, 0.0]), sb_.get(k, [0, 0.0])
        w(f"{k[0]:<22}{k[1]:<7}{x[0]:>10}{y[0]:>10}   {x[1]:7.0f} m -> {y[1]:7.0f} m")
        i = 0 if k[1] == "error" else 1
        tot[la][i] += x[0]
        tot[lb][i] += y[0]
        tot[la][2 + i] += x[1]
        tot[lb][2 + i] += y[1]
    w(f"{'TOTAL errors':<29}{tot[la][0]:>10}{tot[lb][0]:>10}   {tot[la][2]:7.0f} m -> {tot[lb][2]:7.0f} m")
    w(f"{'TOTAL warnings':<29}{tot[la][1]:>10}{tot[lb][1]:>10}   {tot[la][3]:7.0f} m -> {tot[lb][3]:7.0f} m")
    w("")
    w(f"By place (errors / warnings):   {la:>14} {lb:>14}")
    for p in PLACES:
        x, y = pa_.get(p, Counter()), pb_.get(p, Counter())
        w(f"  {p:<28} {x['error']:>6} / {x['warn']:<6} {y['error']:>6} / {y['warn']:<6}")
    w("")
    for nm, S in ((f"only in {lb} (new)", new), (f"only in {la} (gone in {lb})", gone)):
        c = Counter((q["place"], q["kind"].replace("sweep_", ""), q["sev"]) for q in S)
        w(f"{nm}: {len(S)} ({sum(1 for q in S if q['sev'] == 'error')} errors)")
        for (p, k, s), v in sorted(c.items(), key=lambda t: (-t[1], t[0])):
            w(f"  {v:5d}  {p:<22} {k:<16} {s}")
        w("")
    w(f"Biggest new errors in {lb}:")
    for q in sorted([q for q in new if q["sev"] == "error"], key=lambda q: -float(q.get("length", 0) or 0))[:40]:
        w(f"  {float(q['e']):.0f},{float(q['n']):.0f}  {q['place']:<20} {q['msg'][:110]}")
    txt = "\n".join(L)
    open(os.path.join(out, "compare.txt"), "w", encoding="utf-8").write(txt + "\n")
    print(txt)
    json.dump({"a": la, "b": lb, "count_a": len(PA), "count_b": len(PB), "totals": tot,
               "by_kind": {f"{k[0]} {k[1]}": [sa_.get(k, [0, 0])[0], sb_.get(k, [0, 0])[0]] for k in set(sa_) | set(sb_)},
               "by_place": {p: [dict(pa_.get(p, {})), dict(pb_.get(p, {}))] for p in PLACES},
               "new": new, "gone": gone}, open(os.path.join(out, "compare.json"), "w", encoding="utf-8"))
    tour = sorted(new, key=lambda q: (q["sev"] != "error", -float(q.get("length", 0) or 0)))
    tour = [dict(q, msg=f"[{lb}, {q['place']}] {q['msg']}") for q in tour]
    json.dump({"note": f"problems in {lb} that {la} doesn't have", "problems": tour},
              open(os.path.join(out, "visit_new.json"), "w", encoding="utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
