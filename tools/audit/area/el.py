import sys, numpy as np
sys.path.insert(0, '/home/claude/my-own-trucking-game/tools/map')
import build_map as bm, stages
B = stages.load(sys.argv[1], 'place', None)['B']
e, n = [float(v) for v in sys.argv[2].split(',')]; R = float(sys.argv[3]) if len(sys.argv)>3 else 4
t = (int(e//1000), int(n//1000))
it = B.elev_by_tile.get(t, {})
for key in ('coll',):
    tris = it.get(key, [])
    print(key, len(tris))
    for tr in tris:
        a = np.asarray(tr, float).reshape(-1, 3)
        d = np.hypot(a[:,0]-e, a[:,1]-n)
        if d.min() < R: print('   tri', np.round(a,1).tolist())
