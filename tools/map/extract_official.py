"""
Cuts the map region out of the official Dutch road data (Rijkswaterstaat NWB-Wegen and the
Wegkenmerkendatabase WKD), downloaded as GeoPackage zips into data/official/ (any file names:
each zip is recognised by the .gpkg inside it). Standard library only (zipfile + sqlite3), so it
runs on Blender's bundled Python without installing anything.

Output: one gzipped ndjson line per feature inside the region bbox (RD New, EPSG:28992):
  {"ds": "<gpkg table, e.g. WKD_HOOGTEBPV2 or nwb_wegen>", "p": {column: value, ...}, "g": "<WKB hex>"}
plus a first line {"meta": {...}} listing the sources (zip, gpkg, peildatum, row counts).

  python extract_official.py <official dir> <out.ndjson.gz> [x0 y0 x1 y1]   (RD New metres)
"""
import gzip
import json
import os
import sqlite3
import sys
import tempfile
import time
import zipfile

# Rotterdam port + A15 (the AHN blocks RD 54000-104000 x 428000-446000) with a 2 km margin
DEFAULT_BBOX = (52000.0, 426000.0, 106000.0, 448000.0)
ENVELOPE_BYTES = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}


def wkb_of(blob):
    """GeoPackage geometry blob -> standard WKB bytes."""
    if blob is None or len(blob) < 8 or blob[:2] != b"GP":
        return None
    flags = blob[3]
    env = (flags >> 1) & 7
    return bytes(blob[8 + ENVELOPE_BYTES.get(env, 0):])


def plain(v):
    if isinstance(v, (bytes, bytearray, memoryview)):
        return None
    return v


def extract_gpkg(path, bbox, out, label):
    con = sqlite3.connect(path)
    total = 0
    tables = con.execute("SELECT table_name FROM gpkg_contents WHERE data_type = 'features'").fetchall()
    stats = []
    for (table,) in tables:
        gcol = con.execute("SELECT column_name FROM gpkg_geometry_columns WHERE table_name = ?", (table,)).fetchone()
        if not gcol:
            continue
        gcol = gcol[0]
        cols = [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]
        rtree = f"rtree_{table}_{gcol}"
        has_rtree = con.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (rtree,)).fetchone()
        x0, y0, x1, y1 = bbox
        sel = ", ".join(f't."{c}"' for c in cols)
        if has_rtree:
            q = (f'SELECT {sel} FROM "{table}" t JOIN "{rtree}" r ON t.rowid = r.id '
                 f"WHERE r.maxx >= ? AND r.minx <= ? AND r.maxy >= ? AND r.miny <= ?")
            rows = con.execute(q, (x0, x1, y0, y1))
        else:
            rows = con.execute(f'SELECT {sel} FROM "{table}" t')
        gi = cols.index(gcol)
        n = 0
        for row in rows:
            wkb = wkb_of(row[gi])
            if wkb is None:
                continue
            props = {c: plain(v) for c, v in zip(cols, row) if c != gcol}
            out.write(json.dumps({"ds": table, "p": props, "g": wkb.hex()}, separators=(",", ":")) + "\n")
            n += 1
        stats.append({"table": table, "rows": n, "rtree": bool(has_rtree)})
        total += n
        print(f"    {table}: {n:,} features in the region")
    con.close()
    return stats, total


def main():
    src = sys.argv[1]
    dst = sys.argv[2]
    bbox = tuple(float(v) for v in sys.argv[3:7]) if len(sys.argv) >= 7 else DEFAULT_BBOX
    zips = sorted(f for f in os.listdir(src) if f.lower().endswith((".zip", ".gpkg")))
    if not zips:
        raise SystemExit(f"no .zip or .gpkg files in {src}")
    print(f"Region RD x {bbox[0]:.0f}..{bbox[2]:.0f}, y {bbox[1]:.0f}..{bbox[3]:.0f}")
    t0 = time.time()
    meta = {"bbox_rd": bbox, "sources": []}
    tmp_dst = dst + ".tmp"
    with gzip.open(tmp_dst, "wt", encoding="utf-8") as out:
        out.write(json.dumps({"meta": {"bbox_rd": bbox, "note": "sources listed in the last line"}}) + "\n")
        for name in zips:
            path = os.path.join(src, name)
            print(f"{name}")
            if name.lower().endswith(".gpkg"):
                stats, _ = extract_gpkg(path, bbox, out, name)
                meta["sources"].append({"file": name, "gpkg": name, "tables": stats})
                continue
            with zipfile.ZipFile(path) as z:
                info = {i.filename: i for i in z.infolist()}
                definitie = ""
                for fn, i in info.items():
                    if fn.lower().endswith("definitie.txt"):
                        definitie = z.read(i).decode("utf-8", "replace")
                gpkgs = [fn for fn in info if fn.lower().endswith(".gpkg")]
                if not gpkgs:
                    print("  (no .gpkg inside, skipped)")
                    continue
                for fn in gpkgs:
                    with tempfile.TemporaryDirectory() as td:
                        print(f"  unpacking {os.path.basename(fn)} ({info[fn].file_size / 1e6:.0f} MB)...")
                        local = z.extract(info[fn], td)
                        stats, _ = extract_gpkg(local, bbox, out, fn)
                    peil = ""
                    for line in definitie.splitlines():
                        if line.lower().startswith("peildatum"):
                            peil = line.split(":", 1)[1].strip()
                    meta["sources"].append({"file": name, "gpkg": os.path.basename(fn), "peildatum": peil,
                                            "tables": stats})
        out.write(json.dumps({"sources": meta["sources"]}) + "\n")
    os.replace(tmp_dst, dst)
    print(f"\nWrote {dst} ({os.path.getsize(dst) / 1e6:.1f} MB) in {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
