import sys, numpy as np, shapely
sys.path.insert(0, '/home/claude/my-own-trucking-game/tools/map')
import build_map as bm, stages, surface
from shapely.geometry import box
B = stages.load(sys.argv[1], 'place', None)['B']
e, n, hd = [float(v) for v in sys.argv[2].split(',')]
back, ahead = float(sys.argv[3]), float(sys.argv[4])
step = float(sys.argv[5]) if len(sys.argv) > 5 else 1.0
tx, ty = int(e//1000), int(n//1000)
roads = B.R.roads
tb = box(tx*1000, ty*1000, tx*1000+1000, ty*1000+1000)
road_idx = B.road_tree.query(tb, predicate="intersects")
gi = [i for i in road_idx if not roads[i]["elev"] and len(roads[i]["c"]) >= 2]
cp = [B.road_polys[i] for i in gi]
from collections import defaultdict
low = defaultdict(list)
for i, q in B.low_by_tile.get((tx, ty), []): low[i].append(q)
for i, qs in low.items():
    gi.append(i); cp.append(shapely.union_all(shapely.make_valid(np.array(qs, dtype=object))))
cc = getattr(B, 'cover_clip', {})
for k, i in enumerate(gi):
    if i in cc: cp[k] = shapely.difference(shapely.make_valid(cp[k]), shapely.union_all(np.array(cc[i], dtype=object)))
gi = np.array(gi)
fits = B.fit_by_tile.get((tx, ty), [])
fa = np.asarray(fits, dtype=np.float64).reshape(-1, 10)
fp = shapely.polygons(fa[:, :8].reshape(-1, 4, 2)) if len(fa) else np.array([])
cuts = B.cut_by_tile.get((tx, ty), [])
s = np.arange(-back, ahead + 1e-6, step)
r = np.radians(hd)
pts = np.stack([e + np.sin(r) * s, n + np.cos(r) * s], axis=1)
hr, owner = surface.resolve(roads, B.road_lines, B.road_prio, gi, cp, pts)
nat = np.zeros(len(pts))
for k in range(len(pts)):
    p = shapely.Point(pts[k])
    ins = [int(gi[j]) for j in range(len(gi)) if cp[j].contains(p)]
    el = [i for i in road_idx if roads[i]["elev"] and B.road_polys[i].contains(p)]
    nf = int(sum(1 for g in fp if g.contains(p)))
    nc = int(sum(1 for g in cuts if g.contains(p)))
    lu = [k2 for k2, gs in B.R.landuse.items() if any((g[0] if isinstance(g, (tuple, list)) else g).contains(p) for g in gs)] if '--lu' in sys.argv else ''
    print(f"{s[k]:6.1f} {pts[k][0]:.1f},{pts[k][1]:.1f} owner {owner[k]:5d} hr {hr[k]:6.2f} nat {nat[k]:6.2f} in {ins} elev {el} fit {nf} cut {nc} {lu}")
