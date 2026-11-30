import sys, numpy as np, shapely
sys.path.insert(0, '/home/claude/my-own-trucking-game/tools/map')
import build_map as bm, stages
B = stages.load(sys.argv[1], 'roads', None)['B']
R = B.R.roads
for a in sys.argv[2:]:
    wid, e, n = a.split(','); e=float(e); n=float(n); p=np.array([e,n])
    for i, r in enumerate(R):
        if str(r.get('id')) != wid: continue
        c = r['c']; k = int(np.argmin(np.linalg.norm(c-p,axis=1)))
        if np.linalg.norm(c[k]-p) > 40: continue
        lr = r.get('bgt_lr'); main = r['cls'] in bm.RANK and r['oneway']
        sl, sr = B._shoulders(r) if main else (0,0)
        print(f"== way {wid} road {i} {r['cls']} ow {r['oneway']} ln {r['lanes']} (osm {r.get('lanes_osm')}) lane_w {r.get('lane_w')} width {r['width']} sh {sl:.1f}/{sr:.1f} surf {r.get('bgt_surf')} why {r.get('bgt_why')} elev {r.get('elev')} k {k}/{len(c)} side {float(np.dot(p-c[k], r['n'][k])):.2f} (+ = left)")
        shp = B._shoulder_profile(r) if main else None
        for j in range(max(0,k-3), min(len(c),k+4)):
            # chord of polygon across the road
            N = r['n'][j]; ln = shapely.LineString([c[j]-N*30, c[j]+N*30]); it = B.road_polys[i].intersection(ln)
            ts = sorted(float(np.dot(np.array(q)-c[j], N)) for g in shapely.get_parts(it) for q in g.coords) if not it.is_empty else []
            half = np.atleast_1d(r['half']); fade = np.atleast_1d(r.get('fade',1.0))
            print(f"   v{j} half {half[min(j,len(half)-1)]:.2f} fade {fade[min(j,len(fade)-1)]:.2f} "
                  + (f"L {lr[0][j]:.2f} R {lr[1][j]:.2f} valid {bool(r['bgt_valid'][j])} " if lr else '')
                  + (f"shoulder L {shp[0][j]:.2f} R {shp[1][j]:.2f} " if shp is not None else '')
                  + f"poly chord {[round(t,1) for t in ts]}")
