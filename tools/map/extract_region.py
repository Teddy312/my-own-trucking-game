"""
Cut a region out of the big Geofabrik Netherlands extract.

Output: newline-delimited JSON, gzip-compressed, one OSM object per line:
  {"t":"w","id":..,"tags":{..},"c":[[lon,lat],..]}            line features (roads, rail, waterways, ...)
  {"t":"a","id":..,"tags":{..},"rings":[[outer],[inner],..]}  areas (water, landuse, buildings, ...)
                                                              rings[i] = {"o":bool outer, "c":[[lon,lat],..]}
  {"t":"n","id":..,"tags":{..},"c":[lon,lat]}                 point features (signals, exits, pylons, ...)

Usage:
  python extract_region.py <input.osm.pbf> <output.ndjson.gz> <min_lon> <min_lat> <max_lon> <max_lat>
"""
import gzip
import json
import os
import sys
import time

if os.environ.get("OSM_PYLIB"):          # set by extract_rotterdam.bat
    sys.path.insert(0, os.environ["OSM_PYLIB"])
import osmium  # noqa: E402

LINE_KEYS = ("highway", "railway", "waterway", "barrier", "power", "aerialway", "route", "natural")
AREA_KEYS = ("building", "landuse", "natural", "water", "leisure", "amenity", "man_made",
             "aeroway", "place", "industrial", "harbour", "bridge", "area:highway", "landcover")
NODE_KEYS = ("highway", "railway", "barrier", "power", "amenity", "man_made", "traffic_signals", "crossing",
             "natural")     # natural: single trees (2026-11-28; tree rows + coastline come in as lines)
ALL_KEYS = tuple(sorted(set(LINE_KEYS + AREA_KEYS + NODE_KEYS)))


def main():
    if len(sys.argv) != 7:
        print(__doc__)
        sys.exit(1)
    src, dst = sys.argv[1], sys.argv[2]
    x0, y0, x1, y1 = map(float, sys.argv[3:7])

    def inside(lon, lat):
        return x0 <= lon <= x1 and y0 <= lat <= y1

    def tags_of(o):
        return {t.k: t.v for t in o.tags}

    def coords(refs):
        out = []
        for n in refs:
            if n.location.valid():
                out.append([round(n.lon, 7), round(n.lat, 7)])
        return out

    counts = {"w": 0, "a": 0, "n": 0}
    start = last = time.time()
    seen = 0
    print(f"Reading {src}")
    print(f"Region lon {x0}..{x1}, lat {y0}..{y1}")
    print("This takes roughly 5-15 minutes for the whole Netherlands file. Progress below:")

    fp = (osmium.FileProcessor(src)
          .with_locations()
          .with_areas()
          .with_filter(osmium.filter.KeyFilter(*ALL_KEYS)))

    with gzip.open(dst, "wt", encoding="utf-8", compresslevel=6) as out:
        for o in fp:
            seen += 1
            now = time.time()
            if now - last > 10:
                last = now
                print(f"  {now - start:5.0f}s  scanned {seen:,} tagged objects  kept: "
                      f"{counts['w']:,} lines, {counts['a']:,} areas, {counts['n']:,} points", flush=True)

            if o.is_node():
                if not any(k in o.tags for k in NODE_KEYS):
                    continue
                if not o.location.valid() or not inside(o.lon, o.lat):
                    continue
                rec = {"t": "n", "id": o.id, "tags": tags_of(o), "c": [round(o.lon, 7), round(o.lat, 7)]}
                counts["n"] += 1

            elif o.is_way():
                if not any(k in o.tags for k in LINE_KEYS):
                    continue
                c = coords(o.nodes)
                if len(c) < 2 or not any(inside(lon, lat) for lon, lat in c):
                    continue
                rec = {"t": "w", "id": o.id, "tags": tags_of(o), "c": c}
                counts["w"] += 1

            elif o.is_area():
                if not any(k in o.tags for k in AREA_KEYS):
                    continue
                rings = []
                hit = False
                for outer in o.outer_rings():
                    oc = coords(outer)
                    if len(oc) < 4:
                        continue
                    xs = [p[0] for p in oc]
                    ys = [p[1] for p in oc]
                    if max(xs) >= x0 and min(xs) <= x1 and max(ys) >= y0 and min(ys) <= y1:
                        hit = True
                    rings.append({"o": True, "c": oc})
                    for inner in o.inner_rings(outer):
                        ic = coords(inner)
                        if len(ic) >= 4:
                            rings.append({"o": False, "c": ic})
                if not hit:
                    continue
                rec = {"t": "a", "id": o.id, "src": "w" if o.from_way() else "r",
                       "oid": o.orig_id(), "tags": tags_of(o), "rings": rings}
                counts["a"] += 1
            else:
                continue

            out.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")))
            out.write("\n")

    print(f"Done in {time.time() - start:.0f}s: {counts['w']:,} lines, {counts['a']:,} areas, "
          f"{counts['n']:,} points -> {dst}")


if __name__ == "__main__":
    main()
