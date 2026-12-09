import sys, numpy as np
sys.path.insert(0, '/home/claude/my-own-trucking-game/tools/map')
import build_map as bm, stages
B = stages.load(sys.argv[1], 'roads', None)['B']
R = B.R.roads
np.set_printoptions(precision=1, suppress=True, linewidth=250)
for a in sys.argv[2:]:
    i = int(a); r = R[i]
    print('==', i, r['cls'], r['tags'].get('name', r['tags'].get('ref')), 'lanes', r['lanes'], 'w', r['width'], 'H', r.get('H'), 'elev', r.get('elev'), 'len', round(float(r['s'][-1])), 'pred', r.get('pred'), 'succ', r.get('succ'), 'nbrs', r.get('nbrs'), {k: r['tags'][k] for k in ('bridge','tunnel','layer') if k in r['tags']}, r.get('bgt_why'))
    for k in ('h', 'g', 'gd', 'built', 'rel', 'half', 'fade'):
        if k in r: print('  ', k, np.asarray(r[k], float)[:40])
    if 'bgt_lr' in r:
        print('   L', r['bgt_lr'][0][:40]); print('   R', r['bgt_lr'][1][:40]); print('   lev', r['bgt_lev'][:40]); print('   valid', r['bgt_valid'][:40].astype(int))
    if 'bgt_shared' in r: print('   shared', r['bgt_shared'][:40]); print('   open', r['bgt_open'][0][:40].astype(int), r['bgt_open'][1][:40].astype(int))
