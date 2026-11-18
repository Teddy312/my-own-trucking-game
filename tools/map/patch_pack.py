"""
Replace some tiles of a map pack with the same tiles from a smaller pack (e.g. built with --only).

  python patch_pack.py <full.nlmap> <patch.nlmap> <out.nlmap>
"""
import struct
import sys


def read_index(f):
    if f.read(4) != b"NLMP":
        raise SystemExit("not a map pack")
    ver, n = struct.unpack("<II", f.read(8))
    idx = {}
    for _ in range(n):
        tx, ty, off, clen, rlen = struct.unpack("<iiQII", f.read(24))
        idx[(tx, ty)] = (off, clen, rlen)
    return ver, idx


def main():
    full_p, patch_p, out_p = sys.argv[1:4]
    with open(full_p, "rb") as ff, open(patch_p, "rb") as pf, open(out_p, "wb") as of:
        ver, full = read_index(ff)
        _, patch = read_index(pf)
        order = list(full.keys()) + [k for k in patch if k not in full]
        of.write(b"\0" * (12 + 24 * len(order)))
        out_idx = []
        for k in order:
            src, (off, clen, rlen) = (pf, patch[k]) if k in patch else (ff, full[k])
            src.seek(off)
            data = src.read(clen)
            out_idx.append((k[0], k[1], of.tell(), clen, rlen))
            of.write(data)
        of.seek(0)
        of.write(b"NLMP" + struct.pack("<II", ver, len(order)))
        for tx, ty, off, clen, rlen in out_idx:
            of.write(struct.pack("<iiQII", tx, ty, off, clen, rlen))
    print(f"patched {len(patch)} of {len(order)} tiles -> {out_p}")


if __name__ == "__main__":
    main()
