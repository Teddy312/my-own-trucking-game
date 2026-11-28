"""
Cuts the BGT (Basisregistratie Grootschalige Topografie, PDOK download in GML / CityGML) down to compact
files the map builder can read. Standard library only (runs with Blender's Python, like extract_official).

  python extract_bgt.py <folder with bgt_*.gml> <out folder> [layer ...] [--bbox x0,y0,x1,y1]

Writes <out folder>/bgt_<layer>.ndjson.gz per layer, one object per line:
  {"cls": class / type, "fn": function (roads), "phys": surface, "lvl": relatieveHoogteligging,
   "kind": brug / tunnel ..., "mov": movable bridge, "t": "p" polygon | "l" line | "pt" point,
   "g": polygon = [exterior, hole, ...] / line = [[x, y], ...] / point = [x, y]}   (RD New, metres)
Objects with an end date (history) are skipped. Default layers: the ones the builder uses or will use
(bridge decks + piers, tunnels, structures, road surfaces, verges, water). Default bbox = the Rotterdam
map (RD 52-106 km x 426-448 km).
"""
import gzip
import json
import os
import re
import sys
import time

LAYERS = ["overbruggingsdeel", "tunneldeel", "kunstwerkdeel", "wegdeel", "ondersteunendwegdeel",
          "waterdeel", "ondersteunendwaterdeel", "weginrichtingselement", "overigescheiding", "scheiding"]
BBOX = (52000.0, 426000.0, 106000.0, 448000.0)

RE_TAG = {
    "cls": re.compile(r"<(?:[\w-]+:)?class[^>]*>([^<]+)<"),
    "fn": re.compile(r"<(?:[\w-]+:)?function[^>]*>([^<]+)<"),
    "phys": re.compile(r"<(?:[\w-]+:)?(?:surfaceMaterial|bgt-fysiekVoorkomen)[^>]*>([^<]+)<"),
    "type": re.compile(r"<imgeo:(?:bgt-type|plus-type|plus-functieWegdeel|plus-fysiekVoorkomenWegdeel)[^>]*>([^<]+)<"),
    "kind": re.compile(r"<imgeo:hoortBijTypeOverbrugging[^>]*>([^<]+)<"),
}
RE_LVL = re.compile(r"<imgeo:relatieveHoogteligging>(-?\d+)<")
RE_MOV = re.compile(r"<imgeo:overbruggingIsBeweegbaar>(\w+)<")
RE_END = re.compile(r"<(?:imgeo:eindRegistratie|terminationDate)")
RE_GEOM = re.compile(r"<imgeo:geometrie2d\w*>(.*?)</imgeo:geometrie2d\w*>", re.S)
RE_EXT = re.compile(r"<gml:exterior>(.*?)</gml:exterior>", re.S)
RE_INT = re.compile(r"<gml:interior>(.*?)</gml:interior>", re.S)
RE_POS = re.compile(r"<gml:pos(?:List)?[^>]*>([^<]+)<")


def _coords(xml):
    out = []
    for m in RE_POS.finditer(xml):
        v = m.group(1).split()
        pts = [[round(float(v[k]), 2), round(float(v[k + 1]), 2)] for k in range(0, len(v) - 1, 2)]
        if out and pts and out[-1] == pts[0]:
            pts = pts[1:]
        out.extend(pts)
    return out


def parse(block):
    if RE_END.search(block):
        return None
    g = RE_GEOM.search(block)
    if not g:
        return None
    gx = g.group(1)
    o = {}
    ext = RE_EXT.findall(gx)
    if ext:
        rings = [_coords(ext[0])] + [_coords(x) for x in RE_INT.findall(gx)]
        if len(rings[0]) < 3:
            return None
        o["t"], o["g"] = "p", rings
    else:
        c = _coords(gx)
        if not c:
            return None
        o["t"], o["g"] = ("pt", c[0]) if len(c) == 1 else ("l", c)
    for k, rx in RE_TAG.items():
        m = rx.search(block)
        if m and m.group(1) not in ("waardeOnbekend", "niet-bgt", "geenWaarde"):
            o[k] = m.group(1)
    m = RE_LVL.search(block)
    o["lvl"] = int(m.group(1)) if m else 0
    m = RE_MOV.search(block)
    if m and m.group(1) == "true":
        o["mov"] = True
    return o


def _first_xy(o):
    g = o["g"]
    return g if o["t"] == "pt" else g[0][0] if o["t"] == "p" else g[0]


def blocks(path, chunk=8 << 20):
    end = "</cityObjectMember>"
    buf = ""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        while True:
            data = f.read(chunk)
            if not data:
                break
            buf += data
            parts = buf.split(end)
            buf = parts.pop()
            for p in parts:
                yield p


def extract(src, out, layer, bbox):
    path = os.path.join(src, f"bgt_{layer}.gml")
    if not os.path.exists(path):
        print(f"  {layer}: no {path}, skipped")
        return
    t0 = time.time()
    n = kept = 0
    dst = os.path.join(out, f"bgt_{layer}.ndjson.gz")
    with gzip.open(dst, "wt", encoding="utf-8", compresslevel=5) as f:
        for b in blocks(path):
            n += 1
            o = parse(b)
            if o is None:
                continue
            x, y = _first_xy(o)
            if not (bbox[0] <= x <= bbox[2] and bbox[1] <= y <= bbox[3]):
                continue
            f.write(json.dumps(o, separators=(",", ":")) + "\n")
            kept += 1
    print(f"  {layer}: {kept:,} of {n:,} objects -> {dst} ({os.path.getsize(dst) / 1e6:.1f} MB, "
          f"{time.time() - t0:.0f}s)", flush=True)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    bbox = BBOX
    if "--bbox" in sys.argv:
        bbox = tuple(float(v) for v in sys.argv[sys.argv.index("--bbox") + 1].split(","))
        args = [a for a in args if "," not in a]
    src, out = args[0], args[1]
    os.makedirs(out, exist_ok=True)
    for layer in (args[2:] or LAYERS):
        extract(src, out, layer, bbox)


if __name__ == "__main__":
    main()
