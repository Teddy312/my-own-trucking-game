"""
<map>.edit: what the in-game map editor needs to show and pick (scripts/editor/edit_data.gd reads it).

Written in the export stage. gzip of:
  "NLED" u32 version 1, f64 base_e, f64 base_n,
  u32 n_roads, u32 n_points, u32 n_buildings, u32 names_len, names (utf-8 JSON array; 0 = "")
  roads   (struct of arrays, n_roads each):
          i64 OSM way id, u8 class (index in CLASSES), u8 flags (1 one-way, 2 bridge tag, 4 tunnel tag,
          8 roundabout, 16 patched), i8 layer, u8 lanes, f32 width, f32 s0 (where this piece starts on the
          OSM way: pieces split by a "kind" patch), u32 first point, u32 point count, u32 name index,
          f32 x 4 bounding box (x0, y0, x1, y1)
  points  (n_points each): i32 x, i32 y (cm east / north of base), i32 h (road height, cm NAP),
          i32 g (ground profile, cm), f32 s (m along the piece), u8 built (1 = deck / tunnel ribbon)
  buildings (n_buildings each): i64 OSM id, f32 x, f32 y (centroid), f32 radius (half the longest side of
          the bounding box), f32 height

Points are the generator's centre line r["c"] thinned (Douglas-Peucker: 0.15 m in plan, 0.05 m in height, every
built change kept), so the editor shows the line markings, heights and the road graph use.
"""
import gzip
import json
import struct
import time

import numpy as np

CLASSES = ["motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary",
           "secondary_link", "tertiary", "tertiary_link", "unclassified", "residential", "living_street",
           "service", "road", "busway", "track", "cycleway", "footway", "path", "pedestrian", "steps",
           "bridleway", "construction", "other"]


def _thin(c, built, h, tol_xy=0.15, tol_h=0.05, max_gap=30.0):
    """Vertices to keep: Douglas-Peucker on the plan (tol_xy) and the profile (tol_h) together, every built
    change, and no gap over max_gap."""
    n = len(c)
    if n <= 2:
        return np.arange(n)
    keep = np.zeros(n, bool)
    keep[0] = keep[-1] = True
    ch = np.nonzero(built[1:] != built[:-1])[0]
    keep[ch] = True
    keep[ch + 1] = True
    d = np.hypot(*np.diff(c, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(d)])
    stack = []
    kk = np.nonzero(keep)[0]
    for a, b in zip(kk[:-1], kk[1:]):
        stack.append((a, b))
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        m = np.arange(a + 1, b)
        ab = c[b] - c[a]
        L = max(float(np.hypot(*ab)), 1e-9)
        perp = np.abs((c[m, 0] - c[a, 0]) * ab[1] - (c[m, 1] - c[a, 1]) * ab[0]) / L
        f = (s[m] - s[a]) / max(s[b] - s[a], 1e-9)
        dh = np.abs(h[m] - (h[a] + (h[b] - h[a]) * f))
        err = np.maximum(perp / tol_xy, dh / tol_h)
        j = int(np.argmax(err))
        if err[j] > 1.0 or s[b] - s[a] > max_gap:
            k = int(m[j]) if err[j] > 1.0 else int(m[len(m) // 2])
            keep[k] = True
            stack.append((a, k))
            stack.append((k, b))
    return np.nonzero(keep)[0]


def export(B, path, base_e, base_n):
    t0 = time.time()
    R = B.R
    P = getattr(B, "P", None) or {}
    patched = {int(k) for k in P.get("ways", {})}
    names = [""]
    name_id = {"": 0}
    cls_ix = {c: k for k, c in enumerate(CLASSES)}
    ids, cls, flags, layer, lanes, width, s0, first, count, nm = ([] for _ in range(10))
    X, Y, H, G, S, BU = ([] for _ in range(6))
    bbox = []
    npts = 0
    for r in R.roads:
        c = np.asarray(r.get("c", ()), float)
        if len(c) < 2 or r.get("h") is None:
            continue
        h = np.atleast_1d(np.asarray(r["h"], float))
        if len(h) != len(c):
            continue
        g = np.atleast_1d(np.asarray(r.get("g", h), float))
        if len(g) != len(c):
            g = h
        s = np.asarray(r.get("s", np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(c, axis=0).T))])), float)
        built = np.atleast_1d(np.asarray(r.get("built", np.zeros(len(c), bool)), bool))
        if len(built) != len(c):
            built = np.zeros(len(c), bool)
        k = _thin(c, built, h)
        t = r["tags"]
        f = (1 if r.get("oneway") else 0) | (2 if t.get("bridge") not in (None, "no") else 0) \
            | (4 if t.get("tunnel") not in (None, "no") else 0) | (8 if t.get("junction") == "roundabout" else 0) \
            | (16 if int(r["id"]) in patched else 0)
        name = t.get("name") or t.get("ref") or ""
        if name not in name_id:
            name_id[name] = len(names)
            names.append(name)
        try:
            lay = int(float(t.get("layer", 0)))
        except ValueError:
            lay = 0
        ids.append(int(r["id"]))
        cls.append(cls_ix.get(r["cls"], len(CLASSES) - 1))
        flags.append(f)
        layer.append(max(-128, min(127, lay)))
        lanes.append(max(0, min(255, int(r.get("lanes") or 0))))
        width.append(float(r.get("width") or 0.0))
        s0.append(float(r.get("s0", 0.0)))
        first.append(npts)
        count.append(len(k))
        nm.append(name_id[name])
        bbox.append((c[k, 0].min() - base_e, c[k, 1].min() - base_n, c[k, 0].max() - base_e, c[k, 1].max() - base_n))
        X.append(c[k, 0] - base_e)
        Y.append(c[k, 1] - base_n)
        H.append(h[k])
        G.append(g[k])
        S.append(s[k])
        BU.append(built[k])
        npts += len(k)
    bl = []
    for b in R.buildings:
        st = b[4] if len(b) > 4 else (b[3] if len(b) > 3 else ())
        oid = None
        if isinstance(st, (tuple, list)):
            if len(st) > 10:
                oid = st[10]                                     # after the roofs (Builder._building_roofs)
            elif len(st) > 4 and isinstance(st[4], dict):
                oid = st[4].get("oid")
        if oid is None:
            continue
        x0, y0, x1, y1 = b[0].bounds
        cen = b[0].centroid
        bl.append((int(oid), cen.x - base_e, cen.y - base_n, max(x1 - x0, y1 - y0) / 2, float(b[1])))
    nb = json.dumps(names, ensure_ascii=False).encode("utf-8")
    cat = lambda a, dt: (np.concatenate(a) if a else np.zeros(0)).astype(dt).tobytes()
    with gzip.open(path + ".tmp", "wb", compresslevel=5) as fh:
        fh.write(b"NLED" + struct.pack("<IddIIII", 1, base_e, base_n, len(ids), npts, len(bl), len(nb)))
        fh.write(nb)
        fh.write(np.asarray(ids, "<i8").tobytes())
        fh.write(np.asarray(cls, "u1").tobytes())
        fh.write(np.asarray(flags, "u1").tobytes())
        fh.write(np.asarray(layer, "i1").tobytes())
        fh.write(np.asarray(lanes, "u1").tobytes())
        fh.write(np.asarray(width, "<f4").tobytes())
        fh.write(np.asarray(s0, "<f4").tobytes())
        fh.write(np.asarray(first, "<u4").tobytes())
        fh.write(np.asarray(count, "<u4").tobytes())
        fh.write(np.asarray(nm, "<u4").tobytes())
        fh.write(np.asarray(bbox, "<f4").reshape(-1, 4).T.copy().tobytes())     # x0[], y0[], x1[], y1[]
        cm = lambda a, dt: np.round((np.concatenate(a) if a else np.zeros(0)) * 100.0).astype(dt).tobytes()
        fh.write(cm(X, "<i4"))
        fh.write(cm(Y, "<i4"))
        fh.write(cm(H, "<i4"))
        fh.write(cm(G, "<i4"))
        fh.write(cat(S, "<f4"))
        fh.write(cat(BU, "u1"))
        ba = np.asarray(bl, dtype=object) if bl else None
        fh.write(np.asarray([b[0] for b in bl], "<i8").tobytes())
        for j in range(1, 5):
            fh.write(np.asarray([b[j] for b in bl], "<f4").tobytes())
        del ba
    import os
    os.replace(path + ".tmp", path)
    print(f"  editor data: {len(ids):,} roads, {npts:,} points, {len(bl):,} buildings -> {path} "
          f"({os.path.getsize(path) / 1e6:.1f} MB, {time.time() - t0:.0f} s)", flush=True)


def read(path):
    """Read a .edit file back (tests)."""
    with gzip.open(path, "rb") as fh:
        d = fh.read()
    assert d[:4] == b"NLED"
    ver, be, bn, nr, npt, nbl, nlen = struct.unpack_from("<IddIIII", d, 4)
    o = 4 + struct.calcsize("<IddIIII")
    names = json.loads(d[o:o + nlen].decode("utf-8"))
    o += nlen
    E = {"base": (be, bn), "names": names}

    def take(key, dt, n):
        nonlocal o
        a = np.frombuffer(d, dt, n, o)
        o += a.nbytes
        E[key] = a
    for key, dt in (("id", "<i8"), ("cls", "u1"), ("flags", "u1"), ("layer", "i1"), ("lanes", "u1"),
                    ("width", "<f4"), ("s0", "<f4"), ("first", "<u4"), ("count", "<u4"), ("name", "<u4")):
        take(key, dt, nr)
    for key in ("bx0", "by0", "bx1", "by1"):
        take(key, "<f4", nr)
    take("x", "<i4", npt)
    take("y", "<i4", npt)
    take("h", "<i4", npt)
    take("g", "<i4", npt)
    take("s", "<f4", npt)
    take("built", "u1", npt)
    take("b_id", "<i8", nbl)
    for key in ("b_x", "b_y", "b_r", "b_h"):
        take(key, "<f4", nbl)
    assert o == len(d), (o, len(d))
    return E
