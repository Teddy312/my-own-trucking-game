"""
Map builder: turns an extracted OSM region (extract_region.py output) into a
streamable tile pack for the game.

  python build_map.py <region.ndjson.gz> <out_dir> [--name rotterdam_a15] [--only tx,ty,tx,ty]

Output (out_dir):
  <name>.nlmap   binary pack: header + tile index + zlib-compressed tile blobs
  <name>.json    manifest: tile list, bounds, spawn point

Coordinates
  World grid = Dutch RD New (EPSG:28992) metres, 1 km tiles: tile (tx, ty) covers
  E in [tx*1000, tx*1000+1000), N in [ty*1000, ty*1000+1000).
  Inside a tile blob, positions are tile-local *game* coordinates:
      x = E - tx*1000          (east)
      z = -(N - ty*1000)       (Godot -Z is north)
      y = up

Tile blob layout (little endian), see scripts/map/tile_loader.gd:
  "NLT1" u32 section_count, then sections: u32 type, u32 byte_len, payload
    1 FLAT     u32 nv, f32[nv*3] pos, f32[nv*4] colour (sRGB), u32 ni, u32[ni] idx  (all normals up)
    2 LAND     u32 nv, f32[nv*2] (x,z), u32 ni, u32[ni] idx      (ground collision, y = 0)
    3 WALLS    u32 n, f32[n*4] (x0,z0,x1,z1)                       (quay walls, water on the right)
    4 BUILDING u32 n, f32[n] height, f32[n*4] colour, u32[n+1] point offsets, f32[pts*2] (x,z)
    5 TREES    u32 n, f32[n*3] (x, z, scale)
    6 TURBINES u32 n, f32[n*3] (x, z, hub height)
"""
import argparse
import gzip
import json
import math
import os
import struct
import sys
import time
import zlib
from collections import defaultdict

if os.environ.get("OSM_PYLIB"):
    sys.path.insert(0, os.environ["OSM_PYLIB"])

import numpy as np  # noqa: E402
import shapely  # noqa: E402
from pyproj import Transformer  # noqa: E402
from shapely import LineString, Polygon, MultiPolygon, box  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

TILE = 1000.0
_tr = Transformer.from_crs(4326, 28992, always_xy=True)

# ---------------------------------------------------------------- palette (sRGB)
def rgb(h):
    h = h.lstrip("#")
    return (int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255, 1.0)

C_LAND = rgb("#7f9a5c")
C_WATER = rgb("#3d6f8f")
C_ASPHALT = rgb("#45464b")
C_ASPHALT_MINOR = rgb("#55565a")
C_CYCLE = rgb("#9b4a40")         # red Dutch fietspad
C_FOOT = rgb("#a39d92")
C_PAVING = rgb("#958b7d")
C_TRACK = rgb("#857560")
C_RAIL = rgb("#6d645b")
C_MARK = rgb("#e8e8e4")
C_MARK_YELLOW = rgb("#e0c040")

# landuse class -> (colour, y-offset). Higher y draws on top.
LANDUSE = {
    "industrial": (rgb("#9c968b"), -0.070),
    "port":       (rgb("#9c968b"), -0.070),
    "railway":    (rgb("#8f877c"), -0.070),
    "commercial": (rgb("#a59d93"), -0.070),
    "retail":     (rgb("#a59d93"), -0.070),
    "construction": (rgb("#a8946f"), -0.068),
    "brownfield": (rgb("#a8946f"), -0.068),
    "residential": (rgb("#93977f"), -0.070),
    "farmland":   (rgb("#a5a65e"), -0.066),
    "farmyard":   (rgb("#97916f"), -0.064),
    "meadow":     (rgb("#86a85a"), -0.066),
    "grass":      (rgb("#7fa656"), -0.062),
    "park":       (rgb("#76a050"), -0.062),
    "pitch":      (rgb("#6ea84c"), -0.058),
    "cemetery":   (rgb("#6f8f55"), -0.062),
    "forest":     (rgb("#4f7a3c"), -0.060),
    "scrub":      (rgb("#6f8a4c"), -0.061),
    "wetland":    (rgb("#6b8b62"), -0.061),
    "sand":       (rgb("#d4c49a"), -0.060),
    "allotments": (rgb("#8aa05a"), -0.062),
    "orchard":    (rgb("#7c9c4c"), -0.062),
    "parking":    (rgb("#6a6b6e"), -0.040),
    "concrete":   (rgb("#a3a29c"), -0.045),
}

def landuse_class(t):
    lu = t.get("landuse")
    if lu in ("industrial", "port", "railway", "commercial", "retail", "construction", "brownfield",
              "residential", "farmland", "farmyard", "meadow", "cemetery", "allotments", "orchard", "forest"):
        return lu
    if lu in ("grass", "village_green", "recreation_ground", "flowerbed", "greenfield", "plant_nursery"):
        return "grass"
    if lu in ("education", "religious", "institutional", "military", "garages", "depot", "landfill", "quarry"):
        return "commercial"
    n = t.get("natural")
    if n in ("wood",):
        return "forest"
    if n in ("scrub", "shrubbery", "heath"):
        return "scrub"
    if n in ("grassland",):
        return "meadow"
    if n in ("wetland",):
        return "wetland"
    if n in ("sand", "beach", "dune"):
        return "sand"
    le = t.get("leisure")
    if le in ("park", "garden", "playground", "dog_park", "golf_course"):
        return "park"
    if le in ("pitch", "sports_centre", "stadium", "track"):
        return "pitch"
    a = t.get("amenity")
    if a in ("parking",) and t.get("parking") not in ("underground", "multi-storey"):
        return "parking"
    if a in ("school", "university", "college", "hospital"):
        return "commercial"
    if t.get("man_made") in ("pier", "breakwater", "quay", "wharf"):
        return "concrete"
    if t.get("aeroway") in ("apron",):
        return "concrete"
    return None

def is_water_area(t):
    if t.get("natural") == "water" or "water" in t:
        return t.get("tunnel") is None
    if t.get("landuse") in ("basin", "reservoir", "salt_pond"):
        return True
    if t.get("waterway") in ("riverbank", "dock", "canal") and "area" in t or t.get("waterway") == "riverbank":
        return True
    return False

WATERWAY_WIDTH = {"river": 25.0, "canal": 10.0, "stream": 3.0, "ditch": 2.0, "drain": 2.5}

# ---------------------------------------------------------------- roads
ROAD = {
    # class: (default lanes total, lane width, group, colour, markings)
    "motorway":       (2, 3.5, "major", C_ASPHALT, "motorway"),
    "motorway_link":  (1, 3.75, "major", C_ASPHALT, "link"),
    "trunk":          (2, 3.4, "major", C_ASPHALT, "major"),
    "trunk_link":     (1, 3.6, "major", C_ASPHALT, "link"),
    "primary":        (2, 3.3, "major", C_ASPHALT, "major"),
    "primary_link":   (1, 3.5, "major", C_ASPHALT, "link"),
    "secondary":      (2, 3.2, "major", C_ASPHALT, "major"),
    "secondary_link": (1, 3.5, "major", C_ASPHALT, "link"),
    "tertiary":       (2, 3.1, "minor", C_ASPHALT_MINOR, "center"),
    "tertiary_link":  (1, 3.5, "minor", C_ASPHALT_MINOR, None),
    "unclassified":   (2, 2.8, "minor", C_ASPHALT_MINOR, None),
    "residential":    (2, 2.7, "minor", C_ASPHALT_MINOR, None),
    "living_street":  (2, 2.4, "minor", C_PAVING, None),
    "busway":         (2, 3.2, "minor", C_ASPHALT_MINOR, None),
    "service":        (1, 3.8, "minor", C_ASPHALT_MINOR, None),
    "road":           (2, 3.0, "minor", C_ASPHALT_MINOR, None),
    "track":          (1, 3.0, "path", C_TRACK, None),
    "pedestrian":     (1, 5.0, "path", C_PAVING, None),
    "cycleway":       (1, 2.6, "path", C_CYCLE, None),
    "footway":        (1, 1.8, "path", C_FOOT, None),
    "path":           (1, 1.6, "path", C_FOOT, None),
    "bridleway":      (1, 2.0, "path", C_TRACK, None),
    "steps":          (1, 2.0, "path", C_FOOT, None),
}
GROUP_Y = {"path": -0.020, "minor": -0.008, "major": 0.0}
MARK_Y = 0.012

def parse_float(s, default=None):
    if s is None:
        return default
    try:
        return float(str(s).split(";")[0].replace(",", ".").split()[0])
    except (ValueError, IndexError):
        return default

def road_geometry(t):
    """Return (paved_width, lanes, oneway) for a highway way."""
    cls = t["highway"]
    lanes_def, lane_w, *_ = ROAD[cls]
    oneway = t.get("oneway") in ("yes", "1", "true", "-1") or cls in ("motorway", "motorway_link") \
        or t.get("junction") == "roundabout"
    if cls == "service" and t.get("service") == "parking_aisle":
        lane_w = 2.8; lanes_def = 2
    lanes = parse_float(t.get("lanes"))
    lanes = int(lanes) if lanes and lanes > 0 else (lanes_def if (oneway or lanes_def == 1) else lanes_def)
    if not oneway and lanes == 1 and cls in ("tertiary", "unclassified", "residential", "secondary", "primary"):
        lanes = 2
    w = lanes * lane_w
    if cls == "motorway":
        w += 3.5 + 0.8          # hard shoulder + left verge strip
    elif cls in ("motorway_link", "trunk"):
        w += 1.5
    explicit = parse_float(t.get("width"))
    if explicit and 1.0 < explicit < 40.0 and cls not in ("motorway", "motorway_link"):
        w = explicit
    return w, lanes, oneway

# ---------------------------------------------------------------- buildings
BRICK = [rgb("#9a5a44"), rgb("#8c4f3c"), rgb("#a3684e"), rgb("#7f4a3a"), rgb("#b07a5c"), rgb("#9b8a76")]
INDUSTRIAL = [rgb("#b8bcbf"), rgb("#9fa7ad"), rgb("#7e8b96"), rgb("#c9c6bd"), rgb("#6d7e8c"), rgb("#a9b3a0")]
OFFICE = [rgb("#c2c4c6"), rgb("#9aa6b2"), rgb("#d0cbc1"), rgb("#8a9299")]
TANK = [rgb("#e4e6e6"), rgb("#d2d6d8"), rgb("#c8ccd0")]

RESIDENTIAL_TYPES = {"house", "detached", "semidetached_house", "terrace", "residential", "apartments",
                     "bungalow", "farm", "dormitory"}
INDUSTRIAL_TYPES = {"industrial", "warehouse", "hangar", "manufacture", "storage_tank", "silo", "factory",
                    "transportation", "service", "barn", "farm_auxiliary", "greenhouse"}

def building_style(t, area, oid):
    b = t.get("building", "yes")
    h = parse_float(t.get("height"))
    if h is None:
        lv = parse_float(t.get("building:levels"))
        if lv:
            h = lv * 3.1 + (1.5 if b in RESIDENTIAL_TYPES else 0.5)
    if t.get("man_made") in ("storage_tank", "silo") or b in ("storage_tank", "silo"):
        if h is None:
            d = 2 * math.sqrt(area / math.pi)
            h = max(8.0, min(28.0, d * 0.65))
        return h, TANK[oid % len(TANK)]
    if h is None:
        if b in ("house", "detached", "semidetached_house", "terrace", "bungalow", "farm"):
            h = 7.5
        elif b in ("apartments", "residential", "dormitory"):
            h = 14.0
        elif b in ("garage", "garages", "shed", "carport", "roof", "hut", "kiosk", "toilets", "cabin"):
            h = 3.0
        elif b in ("church", "cathedral"):
            h = 18.0
        elif b in INDUSTRIAL_TYPES:
            h = 11.0 if area > 400 else 6.0
        elif b in ("office", "commercial", "retail", "hospital", "school", "university", "hotel", "public"):
            h = 13.0
        else:
            h = 5.5 if area < 80 else (8.0 if area < 600 else 11.0)
    h = max(2.5, min(h, 200.0))
    if b in INDUSTRIAL_TYPES or (area > 1500 and b == "yes"):
        col = INDUSTRIAL[oid % len(INDUSTRIAL)]
    elif b in ("office", "commercial", "retail", "hospital", "school", "university", "hotel", "public") or h > 25:
        col = OFFICE[oid % len(OFFICE)]
    else:
        col = BRICK[oid % len(BRICK)]
    return h, col

# ---------------------------------------------------------------- helpers
def proj(coords):
    a = np.asarray(coords, dtype=np.float64)
    x, y = _tr.transform(a[:, 0], a[:, 1])
    return np.column_stack([x, y])

def tile_of(e, n):
    return int(math.floor(e / TILE)), int(math.floor(n / TILE))

def polys_of(g):
    if g is None or g.is_empty:
        return []
    if isinstance(g, Polygon):
        return [g]
    if isinstance(g, MultiPolygon):
        return list(g.geoms)
    if hasattr(g, "geoms"):
        out = []
        for x in g.geoms:
            out.extend(polys_of(x))
        return out
    return []


class MeshBuf:
    """Indexed flat mesh (normals up) in tile-local game coordinates."""
    def __init__(self):
        self.pos = []
        self.col = []
        self.idx = []
        self.n = 0

    def add_polygon(self, poly, e0, n0, y, colour):
        if poly.is_empty or poly.area < 0.05:
            return
        try:
            tris = shapely.constrained_delaunay_triangles(poly)
        except shapely.errors.GEOSException:
            return
        for tri in tris.geoms:
            c = np.asarray(tri.exterior.coords)[:3]
            self._tri(c, e0, n0, y, colour)

    def _tri(self, c, e0, n0, y, colour):
        # c: 3x2 (E,N). Godot front faces are clockwise seen from above (+Y).
        a, b, d = c[0], c[1], c[2]
        cross = (b[0] - a[0]) * (d[1] - a[1]) - (b[1] - a[1]) * (d[0] - a[0])
        pts = (a, b, d) if cross < 0 else (a, d, b)   # CW in E/N == CW seen from above
        for p in pts:
            self.pos.extend((p[0] - e0, y, -(p[1] - n0)))
            self.col.extend(colour)
            self.idx.append(self.n)
            self.n += 1

    def add_quads(self, quads, e0, n0, y, colour):
        """quads: array (k, 4, 2) of E/N corners in order."""
        for q in quads:
            self._tri(q[[0, 1, 2]], e0, n0, y, colour)
            self._tri(q[[0, 2, 3]], e0, n0, y, colour)

    def pack(self):
        nv = self.n
        return (struct.pack("<I", nv) + np.asarray(self.pos, np.float32).tobytes()
                + np.asarray(self.col, np.float32).tobytes()
                + struct.pack("<I", len(self.idx)) + np.asarray(self.idx, np.uint32).tobytes())


def stripe_quads(coords, offset, half_w, dash=0.0, gap=0.0, trim=0.0):
    """Quads for a line marking parallel to polyline coords (N x 2, E/N) at lateral
    offset (positive = left). Dashed when dash > 0. trim skips metres at both ends."""
    pts = np.asarray(coords, dtype=np.float64)
    if len(pts) < 2:
        return np.zeros((0, 4, 2))
    seg = np.diff(pts, axis=0)
    lens = np.hypot(seg[:, 0], seg[:, 1])
    keep = lens > 1e-3
    if not keep.any():
        return np.zeros((0, 4, 2))
    total = lens.sum()
    out = []
    dist = 0.0
    period = dash + gap
    for (p0, d, L) in zip(pts[:-1][keep], seg[keep], lens[keep]):
        u = d / L
        left = np.array([-u[1], u[0]])
        p0o = p0 + left * offset
        # pieces of this segment that are "on"
        if dash <= 0:
            pieces = [(0.0, L)]
        else:
            pieces = []
            s = 0.0
            while s < L:
                ph = (dist + s) % period
                if ph < dash:
                    e = min(L, s + (dash - ph))
                    pieces.append((s, e))
                else:
                    e = min(L, s + (period - ph))
                s = e
        for s, e in pieces:
            gs, ge = dist + s, dist + e
            if ge < trim or gs > total - trim:
                continue
            s = max(s, trim - dist)
            e = min(e, total - trim - dist)
            if e - s < 0.2:
                continue
            a = p0o + u * s
            b = p0o + u * e
            out.append([a - left * half_w, b - left * half_w, b + left * half_w, a + left * half_w])
        dist += L
    return np.asarray(out) if out else np.zeros((0, 4, 2))


def scatter_points(poly, spacing, rng, cap):
    minx, miny, maxx, maxy = poly.bounds
    xs = np.arange(minx + spacing * 0.5, maxx, spacing)
    ys = np.arange(miny + spacing * 0.5, maxy, spacing)
    if len(xs) == 0 or len(ys) == 0:
        return np.zeros((0, 2))
    gx, gy = np.meshgrid(xs, ys)
    pts = np.column_stack([gx.ravel(), gy.ravel()])
    pts += rng.uniform(-spacing * 0.45, spacing * 0.45, pts.shape)
    inside = shapely.contains_xy(poly, pts[:, 0], pts[:, 1])
    pts = pts[inside]
    if len(pts) > cap:
        pts = pts[rng.choice(len(pts), cap, replace=False)]
    return pts


# ---------------------------------------------------------------- load
class Region:
    def __init__(self):
        self.water = []        # polygons
        self.waterlines = []   # (LineString, width)
        self.landuse = defaultdict(list)
        self.land_extra = []   # piers, bridge decks: always land
        self.roads = []        # dict(line, width, lanes, oneway, cls, tags, id)
        self.rails = []        # LineString
        self.buildings = []    # (Polygon, height, colour)
        self.turbines = []     # (E, N, height)
        self.trees_src = []    # polygons that get trees


def load_region(path):
    R = Region()
    t0 = time.time()
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for i, line in enumerate(f):
            o = json.loads(line)
            t = o["tags"]
            kind = o["t"]
            try:
                if kind == "a":
                    _load_area(R, o, t)
                elif kind == "w":
                    _load_way(R, o, t)
                elif kind == "n":
                    if t.get("power") == "generator" and t.get("generator:source") == "wind":
                        e, n = proj([o["c"]])[0]
                        h = parse_float(t.get("height"), None) or parse_float(t.get("generator:height"), None) or 100.0
                        R.turbines.append((e, n, min(max(h, 40.0), 160.0)))
            except (ValueError, shapely.errors.GEOSException):
                continue
            if i % 100000 == 0 and i:
                print(f"  loaded {i:,} objects ({time.time() - t0:.0f}s)", flush=True)
    print(f"Loaded: {len(R.water)} water areas, {len(R.roads)} roads, {len(R.buildings)} buildings, "
          f"{sum(len(v) for v in R.landuse.values())} landuse, {len(R.turbines)} turbines ({time.time() - t0:.0f}s)")
    return R


def _poly_from_rings(rings):
    outers, inners = [], []
    for r in rings:
        if len(r["c"]) < 4:
            continue
        p = proj(r["c"])
        (outers if r["o"] else inners).append(p)
    if not outers:
        return None
    polys = [Polygon(o) for o in outers]
    holes = [Polygon(h) for h in inners]
    g = unary_union([shapely.make_valid(p) for p in polys])
    if holes:
        g = g.difference(unary_union([shapely.make_valid(h) for h in holes]))
    return g


def _load_area(R, o, t):
    if "building" in t or t.get("man_made") in ("storage_tank", "silo"):
        if t.get("building") in ("no", "roof", "construction") or t.get("location") == "underground":
            return
        outer = next((r for r in o["rings"] if r["o"]), None)
        if outer is None or len(outer["c"]) < 4:
            return
        p = Polygon(proj(outer["c"])).simplify(0.25)
        if not p.is_valid:
            p = shapely.make_valid(p)
            p = max(polys_of(p), key=lambda q: q.area, default=None)
            if p is None:
                return
        if p.area < 6:
            return
        h, col = building_style(t, p.area, o["oid"])
        R.buildings.append((shapely.orient_polygons(Polygon(p.exterior)), h, col))
        return
    if is_water_area(t):
        g = _poly_from_rings(o["rings"])
        if g is not None and not g.is_empty:
            R.water.append(g)
        return
    if t.get("man_made") in ("pier", "breakwater", "bridge", "quay", "wharf"):
        g = _poly_from_rings(o["rings"])
        if g is not None:
            R.land_extra.append(g)
            if t.get("man_made") != "bridge":
                R.landuse["concrete"].append(g)
        return
    cls = landuse_class(t)
    if cls:
        g = _poly_from_rings(o["rings"])
        if g is not None and not g.is_empty:
            R.landuse[cls].append(g)
            if cls == "forest":
                R.trees_src.append(g)


def _load_way(R, o, t):
    hw = t.get("highway")
    if hw in ROAD:
        if t.get("area") == "yes" or t.get("access") == "no" and hw in ("footway", "path"):
            return
        if hw in ("footway", "path", "steps", "bridleway") and t.get("tunnel") in ("yes", "building_passage"):
            return
        line = LineString(proj(o["c"]))
        if line.length < 0.5:
            return
        w, lanes, oneway = road_geometry(t)
        R.roads.append({"line": line, "width": w, "lanes": lanes, "oneway": oneway, "cls": hw, "tags": t, "id": o["id"]})
        return
    rw = t.get("railway")
    if rw in ("rail", "light_rail", "tram", "narrow_gauge", "preserved") and t.get("tunnel") != "yes":
        R.rails.append(LineString(proj(o["c"])))
        return
    ww = t.get("waterway")
    if ww in WATERWAY_WIDTH and t.get("tunnel") is None and t.get("layer", "0")[:1] != "-":
        w = parse_float(t.get("width"), WATERWAY_WIDTH[ww])
        R.waterlines.append((LineString(proj(o["c"])), min(max(w, 1.0), 60.0)))


# ---------------------------------------------------------------- build
class Builder:
    def __init__(self, R):
        self.R = R
        print("Indexing + buffering geometry...", flush=True)
        t0 = time.time()
        self.water_geoms = R.water + [l.buffer(w / 2, quad_segs=2, cap_style="flat") for l, w in R.waterlines]
        self.water_tree = shapely.STRtree(self.water_geoms)
        self.road_polys = [r["line"].buffer(r["width"] / 2, quad_segs=3, cap_style="round") for r in R.roads]
        self.road_tree = shapely.STRtree(self.road_polys)
        self.rail_polys = [l.buffer(1.7, quad_segs=1, cap_style="flat") for l in R.rails]
        self.rail_tree = shapely.STRtree(self.rail_polys) if self.rail_polys else None
        self.extra_tree = shapely.STRtree(R.land_extra) if R.land_extra else None
        self.lu_trees = {k: (v, shapely.STRtree(v)) for k, v in R.landuse.items()}
        self.trees_tree = shapely.STRtree(R.trees_src) if R.trees_src else None
        # bin point features by tile
        self.bld_by_tile = defaultdict(list)
        for b in R.buildings:
            c = b[0].centroid
            self.bld_by_tile[tile_of(c.x, c.y)].append(b)
        self.turb_by_tile = defaultdict(list)
        for e, n, h in R.turbines:
            self.turb_by_tile[tile_of(e, n)].append((e, n, h))
        # markings, binned by quad centre
        self.marks_by_tile = defaultdict(list)
        self._build_markings()
        print(f"  done ({time.time() - t0:.0f}s)", flush=True)

    def _build_markings(self):
        for r in self.R.roads:
            kind = ROAD[r["cls"]][4]
            if kind is None:
                continue
            coords = np.asarray(r["line"].coords)
            w, lanes, oneway = r["width"], r["lanes"], r["oneway"]
            quads = []
            if kind == "motorway" or (oneway and kind in ("major",)):
                lane_w = ROAD[r["cls"]][1]
                drive_w = lanes * lane_w
                left_edge = drive_w / 2 if kind != "motorway" else drive_w / 2
                quads.append(stripe_quads(coords, left_edge, 0.10))           # left edge, solid
                quads.append(stripe_quads(coords, -left_edge, 0.10))          # right edge, solid
                for i in range(1, lanes):
                    off = left_edge - i * lane_w
                    quads.append(stripe_quads(coords, off, 0.075, 3.0, 9.0, trim=2.0))
            elif kind == "link":
                quads.append(stripe_quads(coords, w / 2 - 0.5, 0.08))
                quads.append(stripe_quads(coords, -(w / 2 - 0.5), 0.08))
            elif kind in ("major", "center"):
                if kind == "major":
                    quads.append(stripe_quads(coords, w / 2 - 0.3, 0.06, 1.0, 1.0, trim=8.0))
                    quads.append(stripe_quads(coords, -(w / 2 - 0.3), 0.06, 1.0, 1.0, trim=8.0))
                if not oneway:
                    quads.append(stripe_quads(coords, 0.0, 0.06, 3.0, 9.0, trim=8.0))
            for q in quads:
                if len(q) == 0:
                    continue
                centres = q.mean(axis=1)
                tx = np.floor(centres[:, 0] / TILE).astype(int)
                ty = np.floor(centres[:, 1] / TILE).astype(int)
                for k in set(zip(tx.tolist(), ty.tolist())):
                    sel = (tx == k[0]) & (ty == k[1])
                    self.marks_by_tile[k].append(q[sel])

    def _query(self, tree, geoms, area):
        if tree is None:
            return []
        return [geoms[i] for i in tree.query(area, predicate="intersects")]

    def build_tile(self, tx, ty):
        e0, n0 = tx * TILE, ty * TILE
        tb = box(e0, n0, e0 + TILE, n0 + TILE)
        rng = np.random.default_rng(tx * 100003 + ty)

        water = [g.intersection(tb) for g in self._query(self.water_tree, self.water_geoms, tb)]
        water_u = unary_union([w for w in water if not w.is_empty]) if water else Polygon()
        roads_here = self._query(self.road_tree, self.road_polys, tb)
        rails_here = self._query(self.rail_tree, self.rail_polys, tb)
        extra = self._query(self.extra_tree, self.R.land_extra, tb)
        always_land = unary_union([g.intersection(tb) for g in roads_here + rails_here + extra]) \
            if (roads_here or rails_here or extra) else Polygon()
        land = tb.difference(water_u).union(always_land) if not water_u.is_empty else tb
        land = shapely.make_valid(land.intersection(tb))
        land = unary_union(polys_of(land)).buffer(0)
        land_polys = [p for p in polys_of(land) if p.area > 0.5]
        land = MultiPolygon(land_polys) if land_polys else Polygon()

        flat = MeshBuf()
        # water surface: whole tile minus land, slightly below quay
        water_vis = tb.difference(land) if land_polys else tb
        for p in polys_of(water_vis):
            flat.add_polygon(p, e0, n0, -1.4, C_WATER)
        for p in land_polys:
            flat.add_polygon(p, e0, n0, -0.09, C_LAND)

        # landuse (clipped to land), lowest y first
        for cls, (colour, y) in sorted(LANDUSE.items(), key=lambda kv: kv[1][1]):
            if cls not in self.lu_trees:
                continue
            geoms, tree = self.lu_trees[cls]
            hits = self._query(tree, geoms, tb)
            if not hits:
                continue
            g = unary_union([h.intersection(tb) for h in hits])
            if not land_polys:
                continue
            g = g.intersection(land)
            for p in polys_of(g):
                flat.add_polygon(p, e0, n0, y, colour)

        # rails (ballast)
        if rails_here:
            g = unary_union([p.intersection(tb) for p in rails_here])
            for p in polys_of(g):
                flat.add_polygon(p, e0, n0, -0.03, C_RAIL)

        # roads by group, each group unioned per colour
        by_key = defaultdict(list)
        for i in self.road_tree.query(tb, predicate="intersects"):
            r = self.R.roads[i]
            _, _, group, colour, _ = ROAD[r["cls"]]
            by_key[(group, colour)].append(self.road_polys[i].intersection(tb))
        for (group, colour), geoms in sorted(by_key.items(), key=lambda kv: GROUP_Y[kv[0][0]]):
            for p in polys_of(unary_union(geoms)):
                flat.add_polygon(p, e0, n0, GROUP_Y[group], colour)

        # markings
        for q in self.marks_by_tile.get((tx, ty), []):
            flat.add_quads(q, e0, n0, MARK_Y, C_MARK)

        # land collision triangles + quay walls
        land_v, land_i, vmap = [], [], {}
        walls = []
        for p in land_polys:
            try:
                tris = shapely.constrained_delaunay_triangles(p)
            except shapely.errors.GEOSException:
                continue
            for tri in tris.geoms:
                c = np.asarray(tri.exterior.coords)[:3]
                cross = (c[1][0] - c[0][0]) * (c[2][1] - c[0][1]) - (c[1][1] - c[0][1]) * (c[2][0] - c[0][0])
                order = (0, 1, 2) if cross < 0 else (0, 2, 1)
                for k in order:
                    key = (round(c[k][0], 3), round(c[k][1], 3))
                    vi = vmap.get(key)
                    if vi is None:
                        vi = len(land_v) // 2
                        vmap[key] = vi
                        land_v.extend((key[0] - e0, -(key[1] - n0)))
                    land_i.append(vi)
            if not water_u.is_empty:
                op = shapely.orient_polygons(p)
                for ring in [op.exterior] + list(op.interiors):
                    c = np.asarray(ring.coords)
                    for a, b in zip(c[:-1], c[1:]):
                        on_edge = ((abs(a[0] - b[0]) < 0.01 and (abs(a[0] - e0) < 0.01 or abs(a[0] - e0 - TILE) < 0.01)) or
                                   (abs(a[1] - b[1]) < 0.01 and (abs(a[1] - n0) < 0.01 or abs(a[1] - n0 - TILE) < 0.01)))
                        if not on_edge:
                            walls.extend((a[0] - e0, -(a[1] - n0), b[0] - e0, -(b[1] - n0)))

        # buildings
        blds = self.bld_by_tile.get((tx, ty), [])
        heights, cols, offs, pts = [], [], [0], []
        for poly, h, col in blds:
            c = np.asarray(poly.exterior.coords)[:-1]
            if len(c) < 3:
                continue
            heights.append(h)
            cols.extend(col)
            for e, n in c:
                pts.extend((e - e0, -(n - n0)))
            offs.append(offs[-1] + len(c))

        # trees
        trees = []
        road_cut = unary_union([r.intersection(tb) for r in roads_here]) if roads_here else None
        for g in self._query(self.trees_tree, self.R.trees_src, tb):
            g2 = g.intersection(tb)
            if land_polys:
                g2 = g2.intersection(land)
            for p in polys_of(g2):
                if road_cut is not None and not road_cut.is_empty:
                    p = p.difference(road_cut)
                    if p.is_empty:
                        continue
                cap = 5000 - len(trees) // 3
                if cap <= 0:
                    break
                for pt in scatter_points(p, 9.0, rng, cap):
                    trees.extend((pt[0] - e0, -(pt[1] - n0), rng.uniform(0.75, 1.3)))
                if len(trees) >= 5000 * 3:
                    break

        turbines = []
        for e, n, h in self.turb_by_tile.get((tx, ty), []):
            turbines.extend((e - e0, -(n - n0), h))

        # ---- serialise
        sections = [(1, flat.pack())]
        if land_i:
            sections.append((2, struct.pack("<I", len(land_v) // 2) + np.asarray(land_v, np.float32).tobytes()
                             + struct.pack("<I", len(land_i)) + np.asarray(land_i, np.uint32).tobytes()))
        if walls:
            sections.append((3, struct.pack("<I", len(walls) // 4) + np.asarray(walls, np.float32).tobytes()))
        if heights:
            sections.append((4, struct.pack("<I", len(heights)) + np.asarray(heights, np.float32).tobytes()
                             + np.asarray(cols, np.float32).tobytes() + np.asarray(offs, np.uint32).tobytes()
                             + np.asarray(pts, np.float32).tobytes()))
        if trees:
            sections.append((5, struct.pack("<I", len(trees) // 3) + np.asarray(trees, np.float32).tobytes()))
        if turbines:
            sections.append((6, struct.pack("<I", len(turbines) // 3) + np.asarray(turbines, np.float32).tobytes()))
        blob = b"NLT1" + struct.pack("<I", len(sections))
        for typ, payload in sections:
            blob += struct.pack("<II", typ, len(payload)) + payload
        stats = {"tris": flat.n // 3, "buildings": len(heights), "trees": len(trees) // 3, "walls": len(walls) // 4}
        return blob, stats


def find_spawn(R, prefer_lon=4.14):
    """Eastbound A15 carriageway near the given longitude: right-hand lane."""
    target_e = proj([[prefer_lon, 51.89]])[0][0]
    best = None
    for r in R.roads:
        t = r["tags"]
        if r["cls"] != "motorway" or "A15" not in t.get("ref", ""):
            continue
        c = np.asarray(r["line"].coords)
        for a, b in zip(c[:-1], c[1:]):
            d = b - a
            L = math.hypot(*d)
            if L < 40 or d[0] / L < 0.85:      # long segment heading roughly east
                continue
            mid = (a + b) / 2
            score = abs(mid[0] - target_e)
            if best is None or score < best[0]:
                u = d / L
                right = np.array([u[1], -u[0]])
                lane_w = ROAD["motorway"][1]
                off = r["lanes"] * lane_w / 2 - lane_w / 2
                p = a + u * min(30.0, L / 3) + right * off
                best = (score, p, math.degrees(math.atan2(u[0], u[1])), t.get("ref"))
    if best is None:
        raise SystemExit("No A15 spawn found")
    _, p, heading, ref = best
    return {"e": round(float(p[0]), 2), "n": round(float(p[1]), 2), "heading_deg": round(heading, 2), "road": ref}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out_dir")
    ap.add_argument("--name", default="rotterdam_a15")
    ap.add_argument("--only", help="tx0,ty0,tx1,ty1 inclusive tile range (debug)")
    args = ap.parse_args()

    R = load_region(args.src)
    B = Builder(R)
    # tile range = extent of roads (the extract bbox)
    allb = shapely.total_bounds(B.road_polys)
    tx0, ty0 = tile_of(allb[0], allb[1])
    tx1, ty1 = tile_of(allb[2], allb[3])
    if args.only:
        tx0, ty0, tx1, ty1 = map(int, args.only.split(","))
    tiles = [(x, y) for y in range(ty0, ty1 + 1) for x in range(tx0, tx1 + 1)]
    print(f"Building {len(tiles)} tiles ({tx0}..{tx1} x {ty0}..{ty1})", flush=True)

    os.makedirs(args.out_dir, exist_ok=True)
    pack_path = os.path.join(args.out_dir, args.name + ".nlmap")
    index = []
    t0 = time.time()
    totals = defaultdict(int)
    with open(pack_path, "wb") as f:
        header_size = 4 + 4 + 4 + len(tiles) * (4 + 4 + 8 + 4 + 4)
        f.write(b"\0" * header_size)
        for i, (tx, ty) in enumerate(tiles):
            blob, stats = B.build_tile(tx, ty)
            comp = zlib.compress(blob, 6)
            index.append((tx, ty, f.tell(), len(comp), len(blob)))
            f.write(comp)
            for k, v in stats.items():
                totals[k] += v
            if (i + 1) % 20 == 0 or i + 1 == len(tiles):
                el = time.time() - t0
                print(f"  {i + 1}/{len(tiles)} tiles  {el:.0f}s  (eta {el / (i + 1) * (len(tiles) - i - 1):.0f}s)", flush=True)
        f.seek(0)
        f.write(b"NLMP" + struct.pack("<II", 1, len(tiles)))
        for tx, ty, off, clen, rlen in index:
            f.write(struct.pack("<iiQII", tx, ty, off, clen, rlen))

    spawn = find_spawn(R)
    manifest = {
        "name": args.name, "version": 1, "tile_size": TILE, "crs": "EPSG:28992",
        "pack": args.name + ".nlmap",
        "tiles": {"x0": tx0, "y0": ty0, "x1": tx1, "y1": ty1, "count": len(tiles)},
        "spawn": spawn,
        "built": time.strftime("%Y-%m-%d %H:%M"),
        "stats": dict(totals),
        "attribution": "Map data (c) OpenStreetMap contributors, ODbL",
    }
    with open(os.path.join(args.out_dir, args.name + ".json"), "w") as f:
        json.dump(manifest, f, indent=2)
    size = os.path.getsize(pack_path) / 1e6
    print(f"Done: {pack_path} ({size:.1f} MB), {dict(totals)}, spawn {spawn}")


if __name__ == "__main__":
    main()
