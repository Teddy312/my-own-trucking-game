"""Heat map of a test-driving bot run (tests/drive_bot.tscn): the road network in grey and the bot's
events as coloured dots (red = fell / stuck, orange = bump, blue = off the lane, grey = timeout),
dot size growing with how many events are close together.

  python3 tools/bot/heatmap.py [bot_runs/latest.json] [map_data/rotterdam_a15.roads] [out.png] [--px 8]

Only numpy is needed (the PNG is written by hand), so Blender's Python works too.
"""
import json
import struct
import sys
import zlib

import numpy as np

COL = {"fell": (220, 30, 30), "stuck": (200, 0, 120), "bump": (255, 140, 0), "offroad": (40, 110, 255),
       "timeout": (120, 120, 120)}


def read_roads(path):
    with open(path, "rb") as f:
        assert f.read(4) == b"NLRG"
        version, be, bn, nn, ne, npts, nl = struct.unpack("<IddIIII", f.read(4 + 16 + 16))
        f.read(nn * 12)
        cols = [np.frombuffer(f.read(ne * 4), np.uint32) for _ in range(5)]
        f.read(ne * 4)
        cls = None
        for k in range(6 if version >= 2 else 4):
            c = np.frombuffer(f.read(ne), np.uint8)
            if k == 1:
                cls = c
        pts = np.frombuffer(f.read(npts * 12), np.float32).reshape(-1, 3)
    p0, n = cols[2], cols[3]
    return be, bn, [(pts[a:a + b, :2], cls[i]) for i, (a, b) in enumerate(zip(p0, n))]


def png(path, img):
    h, w, _ = img.shape
    raw = b"".join(b"\x00" + img[y].tobytes() for y in range(h))

    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    px = 8.0
    if "--px" in sys.argv:
        px = float(sys.argv[sys.argv.index("--px") + 1])
        args = [a for a in args if a != sys.argv[sys.argv.index("--px") + 1]]
    run = args[0] if len(args) > 0 else "bot_runs/latest.json"
    roads = args[1] if len(args) > 1 else "map_data/rotterdam_a15.roads"
    out = args[2] if len(args) > 2 else run.replace(".json", ".png")
    be, bn, edges = read_roads(roads)
    allp = np.concatenate([e[0] for e in edges])
    x0, y0 = allp.min(axis=0) - 200
    x1, y1 = allp.max(axis=0) + 200
    W, H = int((x1 - x0) / px) + 1, int((y1 - y0) / px) + 1
    img = np.full((H, W, 3), 250, np.uint8)

    def to_px(p):
        return ((p[:, 0] - x0) / px).astype(int), (H - 1 - (p[:, 1] - y0) / px).astype(int)
    for p, c in sorted(edges, key=lambda e: e[1], reverse=True):
        if len(p) < 2:
            continue
        # sample the polyline every pixel
        seg = np.diff(p, axis=0)
        L = np.hypot(seg[:, 0], seg[:, 1])
        q = [p[:1]]
        for k in range(len(seg)):
            m = max(1, int(L[k] / px))
            q.append(p[k] + seg[k] * (np.arange(1, m + 1)[:, None] / m))
        q = np.concatenate(q)
        xx, yy = to_px(q)
        ok = (xx >= 0) & (xx < W) & (yy >= 0) & (yy < H)
        img[yy[ok], xx[ok]] = (95, 95, 95) if c <= 6 else (180, 180, 180)
    doc = json.load(open(run, encoding="utf-8"))
    ev = doc.get("problems", [])
    pts = np.array([[e["e"] - be, e["n"] - bn] for e in ev]) if ev else np.zeros((0, 2))
    for k, e in enumerate(ev):
        near = int((np.hypot(*(pts - pts[k]).T) < 150).sum())
        r = int(min(3 + near, 12))
        cx, cy = to_px(pts[k:k + 1])
        cx, cy = int(cx[0]), int(cy[0])
        yy, xx = np.ogrid[-r:r + 1, -r:r + 1]
        m = xx * xx + yy * yy <= r * r
        ys, xs = np.nonzero(m)
        ys, xs = ys + cy - r, xs + cx - r
        ok = (xs >= 0) & (xs < W) & (ys >= 0) & (ys < H)
        img[ys[ok], xs[ok]] = COL.get(e.get("event"), (0, 0, 0))
    png(out, img)
    cnt = doc.get("counts", {})
    print(f"wrote {out} ({W}x{H}, {px:g} m/px): " + ", ".join(f"{k} {v}" for k, v in cnt.items()))


if __name__ == "__main__":
    main()
