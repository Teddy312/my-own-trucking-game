"""
List the sign text (tile section 12) of a map pack: where each string stands, how big, which way it faces.

  python3 tools/map/pack_texts.py <pack.nlmap> [substring] [--limit N]

With --kit, lists kit instances whose part/node name contains the substring instead.
Prints E N y yaw cap text per row (grid E/N; tile x/z converted back). Handy to find a spot to look at a
sign with tests/view_shot.tscn (grid e,n,h,heading).
"""
import struct
import sys
import zlib

TILE = 1000.0


def sections(blob):
    if blob[:4] != b"NLT2":
        return
    n = struct.unpack_from("<I", blob, 4)[0]
    o = 8
    for _ in range(n):
        typ, ln = struct.unpack_from("<II", blob, o)
        yield typ, blob[o + 8:o + 8 + ln]
        o += 8 + ln


def texts(p):
    ns = struct.unpack_from("<I", p, 0)[0]
    o = 4
    strs = []
    for _ in range(ns):
        ln = struct.unpack_from("<H", p, o)[0]
        strs.append(p[o + 2:o + 2 + ln].decode("utf-8"))
        o += 2 + ln
    n, st = struct.unpack_from("<II", p, o)
    o += 8
    vals = struct.unpack_from(f"<{n * st}f", p, o)
    for k in range(n):
        yield strs[int(vals[k * st])], vals[k * st:(k + 1) * st]


def kit_rows(p):
    nn = struct.unpack_from("<I", p, 0)[0]
    o = 4
    names = []
    for _ in range(nn):
        ln = p[o]
        names.append(p[o + 1:o + 1 + ln].decode())
        o += 1 + ln
    n, st = struct.unpack_from("<II", p, o)
    o += 8
    vals = struct.unpack_from(f"<{n * st}f", p, o)
    for k in range(n):
        yield names[int(vals[k * st])], vals[k * st:(k + 1) * st]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 50
    path = args[0]
    sub = args[1] if len(args) > 1 and not args[1].isdigit() else ""
    shown = 0
    with open(path, "rb") as f:
        assert f.read(4) == b"NLMP"
        ver, n = struct.unpack("<II", f.read(8))
        idx = [struct.unpack("<iiQII", f.read(24)) for _ in range(n)]
        total = 0
        for tx, ty, off, clen, rlen in idx:
            f.seek(off)
            blob = zlib.decompress(f.read(clen))
            for typ, p in sections(blob):
                if typ == 11 and "--kit" in sys.argv:
                    for nm, v in kit_rows(p):
                        if sub in nm and shown < limit:
                            print(f"{tx * TILE + v[1]:.1f} {ty * TILE - v[2]:.1f} y {v[3]:.2f} yaw {v[4]:.2f} {nm}")
                            shown += 1
                if typ != 12 or "--kit" in sys.argv:
                    continue
                for s, v in texts(p):
                    total += 1
                    if sub and sub not in s:
                        continue
                    if shown < limit:
                        e = tx * TILE + v[1]
                        nn = ty * TILE - v[2]
                        print(f"{e:.1f} {nn:.1f} y {v[3]:.2f} yaw {v[4]:.2f} cap {v[5]:.2f} {s}")
                        shown += 1
        print(f"{total} text rows")


if __name__ == "__main__":
    main()
