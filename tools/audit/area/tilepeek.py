"""tilepeek.py <pack.nlmap> <e,n> [R=0.01]  - what the finished tile has at a point: every ground-mesh
(FLAT, collision part first) and structure-collision (COLL) triangle over the point (or within R m of it),
with the height there. Use it when the generator's own view (tr.py) looks right but the game disagrees."""
import struct, sys, zlib
import numpy as np
sys.path.insert(0, __file__.rsplit('/', 3)[0] + '/map')
from pack_texts import sections
e, n = [float(v) for v in sys.argv[2].split(',')]
R = float(sys.argv[3]) if len(sys.argv) > 3 else 0.01
tx, ty = int(e // 1000), int(n // 1000)
with open(sys.argv[1], 'rb') as f:
    assert f.read(4) == b'NLMP'
    ver, cnt = struct.unpack('<II', f.read(8))
    idx = [struct.unpack('<iiQII', f.read(24)) for _ in range(cnt)]
    hit = [i for i in idx if (i[0], i[1]) == (tx, ty)]
    if not hit:
        sys.exit(f'tile {tx},{ty} not in the pack')
    f.seek(hit[0][2]); blob = zlib.decompress(f.read(hit[0][3]))
x, z = e - tx * 1000.0, -(n - ty * 1000.0)
S = dict()
for typ, p in sections(blob):
    S[typ] = p
def over(tri):
    a, b, c = tri[:, [0, 2]]
    d = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
    if abs(d) < 1e-9: return None
    u = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (z - c[1])) / d
    v = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (z - c[1])) / d
    w = 1 - u - v
    if min(u, v, w) < -1e-6:
        if R > 0.02 and np.hypot(tri[:, 0] - x, tri[:, 2] - z).min() < R: return float(tri[:, 1].mean())
        return None
    return float(u * tri[0, 1] + v * tri[1, 1] + w * tri[2, 1])
p = S[1]
nv = struct.unpack_from('<I', p, 0)[0]
pos = np.frombuffer(p, np.float32, nv * 3, 4).reshape(-1, 3)
col = np.frombuffer(p, np.float32, nv * 4, 4 + nv * 12).reshape(-1, 4)
ni = struct.unpack_from('<I', p, 4 + nv * 28)[0]
ind = np.frombuffer(p, np.uint32, ni, 8 + nv * 28).reshape(-1, 3)
ncoll = struct.unpack_from('<I', S[2], 0)[0] // 3 if 2 in S else 0
T = pos[ind]
near = (T[:, :, 0].min(1) <= x + R) & (T[:, :, 0].max(1) >= x - R) & (T[:, :, 2].min(1) <= z + R) & (T[:, :, 2].max(1) >= z - R)
for k in np.nonzero(near)[0]:
    h = over(T[k])
    if h is not None:
        c = (col[ind[k][0]][:3] * 255).astype(int)
        en = [(round(float(tx * 1000 + a), 1), round(float(ty * 1000 - b), 1)) for a, b in T[k][:, [0, 2]]]
        print(f"FLAT {'ground+coll' if k < ncoll else 'visual     '} y {h:7.2f}  colour #{c[0]:02x}{c[1]:02x}{c[2]:02x}  tri y {np.round(T[k][:, 1].astype(float), 2).tolist()} at {en}")
if 8 in S:
    p = S[8]; nv = struct.unpack_from('<I', p, 0)[0]
    C = np.frombuffer(p, np.float32, nv * 3, 4).reshape(-1, 3, 3)
    near = (C[:, :, 0].min(1) <= x + R) & (C[:, :, 0].max(1) >= x - R) & (C[:, :, 2].min(1) <= z + R) & (C[:, :, 2].max(1) >= z - R)
    for k in np.nonzero(near)[0]:
        h = over(C[k])
        if h is not None:
            print(f"COLL             y {h:7.2f}  tri y {np.round(C[k][:, 1].astype(float), 2).tolist()}")
