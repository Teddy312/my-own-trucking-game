"""
What does the generator have at a point? For a NLMAP_DUMP_ROADS pickle (roads + surfaces + bank strips +
cut strips), lists every road whose surface lies within R m of the point: class, name, structure sign H,
whether it has structure parts (elev), its height there, height above its ground profile (rel) and above
the bare-earth model (reld), and whether that vertex is a structure (built). Then the bank strips
(terrain fitted to a road) and cut strips (retaining walls, tunnel mouths) near the point.

  python3 tools/audit/probe_point.py <dump.pkl> <e> <n> [R=6]   (several "e,n" pairs also work)
"""
import pickle
import sys

import numpy as np
import shapely


def main():
    D = pickle.load(open(sys.argv[1], "rb"))
    a = sys.argv[2:]
    if "," in a[0]:
        pts = [tuple(map(float, s.split(","))) for s in a if "," in s]
        R = float(a[-1]) if "," not in a[-1] else 6.0
    else:
        pts = [(float(a[0]), float(a[1]))]
        R = float(a[2]) if len(a) > 2 else 6.0
    roads, polys = D["roads"], D["polys"]
    tree = shapely.STRtree(np.array(polys, dtype=object))
    for e, n in pts:
        p = shapely.Point(e, n)
        tile = (int(e // 1000), int(n // 1000))
        print(f"--- {e:.0f}, {n:.0f}")
        for i in sorted(tree.query(p, predicate="dwithin", distance=R).tolist()):
            r = roads[i]
            if len(r["c"]) < 2 or "s" not in r:
                continue
            s = shapely.LineString(r["c"]).project(p)
            f = lambda k: float(np.interp(s, r["s"], r[k])) if k in r and len(r[k]) == len(r["s"]) else float("nan")
            k = int(np.argmin(np.abs(np.asarray(r["s"]) - s)))
            print(f"  road {r.get('idx', i):6d} {r['cls']:14s} {str(r['tags'].get('name') or r['tags'].get('ref') or ''):22.22s} "
                  f"H {r.get('H', 0):5.1f} elev {int(bool(r.get('elev')))} h {f('h'):7.2f} rel {f('rel'):6.2f} "
                  f"reld {f('h') - f('gd'):6.2f} built {int(bool(r['built'][k])) if 'built' in r else -1} "
                  f"inside {int(polys[i].contains(p))} d {polys[i].distance(p):.1f} way {r.get('id')}"
                  + (" CLIPPED at a tunnel mouth" if r.get("idx", i) in D.get("clip", {}) else ""))
        for name, fmt in (("fit", lambda f: f"bank strip z {f[3]:.2f}..{f[4]:.2f}, {f[0].distance(p):.1f} m away"),
                          ("cut", lambda c: f"cut strip {c.area:.1f} m2, {c.distance(p):.1f} m away")):
            items = D.get(name, {}).get(tile, [])
            near = [x for x in items if (x[0] if name == "fit" else x).distance(p) < R]
            print(f"  {name}: {len(near)} within {R:.0f} m (of {len(items)} in the tile)")
            for x in near[:4]:
                print("     ", fmt(x))


if __name__ == "__main__":
    main()
