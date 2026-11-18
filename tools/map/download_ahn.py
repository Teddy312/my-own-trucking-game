"""
Download AHN (Actueel Hoogtebestand Nederland) height grids for the map region
from the PDOK web coverage service, as 2 km GeoTIFF blocks at 5 m resolution.

  DTM = ground level ("maaiveld"): no buildings, trees or bridges (holes there)
  DSM = top surface: includes bridge decks, buildings, trees

Usage (normally via download_ahn.bat):
  python download_ahn.py <out_dir> <min_x> <min_y> <max_x> <max_y> [resolution_m]

Coordinates are RD New (EPSG:28992) metres. Already-downloaded blocks are skipped,
so the script can simply be run again after an interruption.
Data: AHN, CC-0 (Rijkswaterstaat / Het Waterschapshuis), via PDOK.
"""
import os
import sys
import time
import urllib.request

WCS = "https://service.pdok.nl/rws/ahn/wcs/v1_0"
BLOCK = 2000          # metres per block


def urls(cov, x, y, px):
    """Request variants, most likely to work first (the working one is remembered)."""
    b = f"{x},{y},{x + BLOCK},{y + BLOCK}"
    yield (f"{WCS}?SERVICE=WCS&VERSION=1.0.0&REQUEST=GetCoverage&COVERAGE={cov}&CRS=EPSG:28992"
           f"&RESPONSE_CRS=EPSG:28992&BBOX={b}&WIDTH={px}&HEIGHT={px}&FORMAT=image/tiff")
    for ax, ay in (("x", "y"), ("X", "Y")):
        yield (f"{WCS}?SERVICE=WCS&VERSION=2.0.1&REQUEST=GetCoverage&COVERAGEID={cov}"
               f"&SUBSET={ax}({x},{x + BLOCK})&SUBSET={ay}({y},{y + BLOCK})"
               f"&SCALESIZE={ax}({px}),{ay}({px})&FORMAT=image/tiff")


_good_variant = [None]


def fetch(cov, x, y, px, path, tries=4):
    variants = list(urls(cov, x, y, px))
    order = ([_good_variant[0]] if _good_variant[0] is not None else []) + \
        [i for i in range(len(variants)) if i != _good_variant[0]]
    last = None
    for attempt in range(tries):
        for vi in order:
            try:
                with urllib.request.urlopen(variants[vi], timeout=120) as resp:
                    data = resp.read()
                if not data.startswith((b"II*\x00", b"MM\x00*")):
                    raise RuntimeError("not a GeoTIFF: " + data[:300].decode("latin-1", "replace"))
                tmp = path + ".part"
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, path)
                _good_variant[0] = vi
                return len(data)
            except Exception as e:  # noqa: BLE001
                last = e
        print(f"    retry ({last})", flush=True)
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"giving up on {os.path.basename(path)}: {last}")


def main():
    if len(sys.argv) < 6:
        print(__doc__)
        sys.exit(1)
    out = sys.argv[1]
    x0, y0, x1, y1 = (int(float(v)) for v in sys.argv[2:6])
    res = float(sys.argv[6]) if len(sys.argv) > 6 else 5.0
    os.makedirs(out, exist_ok=True)
    x0 -= x0 % BLOCK
    y0 -= y0 % BLOCK
    px = int(BLOCK / res)
    blocks = [(x, y) for y in range(y0, y1, BLOCK) for x in range(x0, x1, BLOCK)]
    total = len(blocks) * 2
    done = 0
    t0 = time.time()
    print(f"{len(blocks)} blocks of {BLOCK} m at {res} m resolution ({total} files) -> {out}")
    for x, y in blocks:
        for cov, prefix in (("dtm_05m", "dtm"), ("dsm_05m", "dsm")):
            path = os.path.join(out, f"{prefix}_{x}_{y}.tif")
            done += 1
            if os.path.exists(path):
                continue
            n = fetch(cov, x, y, px, path)
            el = time.time() - t0
            print(f"  [{done}/{total}] {os.path.basename(path)} {n / 1e6:.1f} MB   ({el:.0f}s)", flush=True)
    print("All height blocks downloaded.")


if __name__ == "__main__":
    main()
