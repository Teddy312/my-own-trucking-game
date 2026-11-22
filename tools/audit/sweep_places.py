"""
Where are the lane-sweep problems, by what the generator built there? For a sweep run (sweep_runs/*.json)
and a NLMAP_DUMP_ROADS pickle of the same tiles: each problem is put in the first class that fits -
tunnel (in / within 30 m of a tunnel way), deck (on a structure vertex), joint (within 30 m of where a
road changes between deck and ground), two levels (roads at the spot more than 2 m apart), overlap (two
ground roads at the spot 0.3-2 m apart), earthwork (a ground road more than 0.5 m off its ground
profile: bank or wall), plain.

  python3 tools/audit/sweep_places.py <sweep.json> <dump.pkl> [error|warn]
"""
import collections
import json
import pickle
import sys

import numpy as np
import shapely


def main():
    S = json.load(open(sys.argv[1]))["problems"]
    D = pickle.load(open(sys.argv[2], "rb"))
    sev = sys.argv[3] if len(sys.argv) > 3 else "error"
    roads, polys = D["roads"], D["polys"]
    tree = shapely.STRtree(np.array(polys, dtype=object))
    lines = [shapely.LineString(r["c"]) if len(r["c"]) >= 2 else None for r in roads]
    cnt = collections.Counter()
    length = collections.Counter()
    ex = collections.defaultdict(list)
    for p in S:
        if p["sev"] != sev:
            continue
        pt = shapely.Point(p["e"], p["n"])
        here = []
        for i in tree.query(pt, predicate="dwithin", distance=2.0).tolist():
            r = roads[i]
            if lines[i] is None or "built" not in r or len(r.get("s", ())) != len(r["c"]):
                continue
            s = lines[i].project(pt)
            k = int(np.argmin(np.abs(np.asarray(r["s"]) - s)))
            b = np.asarray(r["built"])
            w = np.abs(np.asarray(r["s"]) - s) < 30.0
            here.append(dict(i=i, H=r.get("H", 0), h=float(np.interp(s, r["s"], r["h"])),
                             rel=float(np.interp(s, r["s"], r["rel"])), built=bool(b[k]),
                             joint=bool(b[w].any() and not b[w].all()),
                             end=min(s, r["s"][-1] - s)))
        hs = [x["h"] for x in here]
        gnd = [x for x in here if not x["built"]]
        if any(x["H"] < 0 for x in here) or any(
                roads[j].get("H", 0) < 0 for j in tree.query(pt, predicate="dwithin", distance=30.0).tolist()):
            c = "tunnel (in / near)"
        elif hs and max(hs) - min(hs) > 2.0:
            c = "two levels"
        elif any(x["joint"] for x in here):
            c = "deck / ground joint"
        elif any(x["built"] for x in here):
            c = "deck"
        elif len(gnd) >= 2 and max(x["h"] for x in gnd) - min(x["h"] for x in gnd) > 0.3:
            c = "overlap of ground roads"
        elif any(abs(x["rel"]) > 0.5 for x in gnd):
            c = "earthwork (bank / wall)"
        else:
            c = "plain"
        cnt[(c, p["kind"][6:])] += 1
        length[c] += p["length"]
        ex[c].append((p["e"], p["n"], p["kind"][6:], p["cls"]))
    tot = sum(length.values()) or 1
    for c, m in length.most_common():
        kinds = ", ".join(f"{k[1]} {v}" for k, v in sorted(cnt.items()) if k[0] == c)
        print(f"{c:28s} {m:6.0f} m {100 * m / tot:4.0f} %   {kinds}")
        for e in ex[c][:3]:
            print("      %.0f,%.0f %s %s" % e)


if __name__ == "__main__":
    main()
