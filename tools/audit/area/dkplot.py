# dkplot.py <cache> <tag> <out> e,n,rad ...   BGT pavement per level + roads (edges, decks) + sweep problems
import sys, json, numpy as np
sys.path.insert(0, '/home/claude/my-own-trucking-game/tools/map')
import build_map as bm, stages, shapely
import matplotlib; matplotlib.use('Agg')
import matplotlib.pyplot as plt
B = stages.load(sys.argv[1], 'roads', None)['B']
RB = stages.load(sys.argv[1], 'region', None)['R'].bgt['roads']
P = np.array(RB[0], dtype=object); LV = np.array(RB[2]); T = shapely.STRtree(P)
try: SW = json.load(open(f'/home/claude/my-own-trucking-game/map_data/{sys.argv[2]}.sweep.json'))['problems']
except Exception: SW = []
COL = {0: '#d0d0d0', 1: '#a8c8f0', 2: '#7fa0e0', 3: '#5f80d0', -1: '#f0b8c8', -2: '#e090a8'}
for k, v in enumerate(sys.argv[4:]):
    e, n, rad = (float(x) for x in v.split(','))
    bx = shapely.box(e - rad, n - rad, e + rad, n + rad)
    fig, ax = plt.subplots(figsize=(16, 16))
    idx = T.query(bx, predicate='intersects')
    for j in sorted(idx, key=lambda j: LV[j]):
        for p in bm.polys_of(P[j]):
            x, y = p.exterior.xy; ax.fill(x, y, color=COL.get(int(LV[j]), '#ffff80'), alpha=0.75, zorder=1, ec='#909090', lw=0.3)
    tree = shapely.STRtree(B.road_polys)
    for i in tree.query(bx, predicate='intersects'):
        r = B.R.roads[i]
        if r['cls'] in bm.SLOW_CLS or len(r['c']) < 2: continue
        c = r['c']; fit = 'bgt_lr' in r
        ax.plot(c[:, 0], c[:, 1], color='red' if fit else 'orange', lw=0.9, zorder=5)
        try:
            L, Rr, z = B._edges(r)
            bl = B._pad_ends(r, r['built'])
            for E in (L, Rr):
                ax.plot(E[:, 0], E[:, 1], color='green' if fit else 'olive', lw=0.7, ls='--', zorder=4)
                for a in range(len(E) - 1):
                    if bl[a] and bl[a + 1]:
                        ax.plot(E[a:a + 2, 0], E[a:a + 2, 1], color='blue' if r['H'] >= 0 else 'purple', lw=1.8, zorder=6)
        except Exception as ex: print('edges', i, ex)
        m = len(c) // 2
        if bx.contains(shapely.Point(c[m])):
            ax.text(c[m, 0], c[m, 1], f"{i}\nh{r['h'][m]:.1f}", fontsize=7, zorder=9, color='black')
        ax.plot(c[0, 0], c[0, 1], 'k.', ms=3, zorder=7)
    for q in SW:
        if abs(q['e'] - e) < rad and abs(q['n'] - n) < rad:
            ax.plot(q['e'], q['n'], 'x', color='magenta' if q['sev'] == 'error' else 'gray', ms=12, mew=2.5, zorder=10)
            ax.text(q['e'] + 1, q['n'] + 1, q['kind'][6:10] + f" {q.get('hrel',0):.1f}", fontsize=8, color='magenta', zorder=10)
    ax.set_xlim(e - rad, e + rad); ax.set_ylim(n - rad, n + rad); ax.set_aspect('equal')
    fig.tight_layout(); fig.savefig(f'{sys.argv[3]}_{k}.png', dpi=60); plt.close(fig)
