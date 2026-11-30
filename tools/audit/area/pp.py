import sys, numpy as np, shapely
sys.path.insert(0, '/home/claude/my-own-trucking-game/tools/map')
import build_map as bm, stages
B = stages.load(sys.argv[1], 'roads', None)['B']
R = B.R.roads
RAD = float(sys.argv[3]) if len(sys.argv) > 3 and not ',' in sys.argv[3] else 25.0
for a in sys.argv[2:]:
    if ',' not in a: continue
    e, n = [float(v) for v in a.split(',')]
    p = np.array([e, n]); pt = shapely.Point(e, n)
    print(f"== {e:.0f},{n:.0f}")
    for i, r in enumerate(R):
        c = r.get('c')
        if c is None or len(c) < 2 or r['cls'] in bm.SLOW_CLS: continue
        if abs(c[:, 0] - e).min() > 200 and abs(c[:,1]-n).min() > 200: continue
        d = shapely.LineString(c).distance(pt)
        inp = (not B.road_polys[i].is_empty) and B.road_polys[i].contains(pt)
        if d > RAD and not inp: continue
        k = int(np.argmin(np.linalg.norm(c - p, axis=1)))
        lr = r.get('bgt_lr')
        t = r['tags']
        print(f"  {i} {r['cls']} {t.get('name', t.get('ref',''))} id {r.get('id')} {'ow' if r['oneway'] else '2w'} ln {r['lanes']}"
              f" w {r['width']:.1f} d {d:.1f} inpoly {inp} H {r.get('H',0):.1f} elev {bool(r.get('elev'))}"
              f" h {r['h'][k]:.2f} built {bool(np.any(r.get('built', [False])[max(0,k-1):k+2]))} tags { {x: t[x] for x in ('bridge','tunnel','layer') if x in t} }"
              f" bgt {'L %.1f R %.1f v %.2f' % (lr[0][k], lr[1][k], r['bgt_valid'].mean()) if lr else '-'} surf {bool(r.get('bgt_surf'))}"
              f" why {r.get('bgt_why','')}"
              f" half {float(np.atleast_1d(r['half'])[min(k, len(np.atleast_1d(r['half']))-1)]):.1f} lane_w {r.get('lane_w','-')} k {k}/{len(c)}")
