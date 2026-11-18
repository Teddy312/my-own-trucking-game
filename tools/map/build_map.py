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
    7 LIT      u32 nv, f32[nv*3] pos, f32[nv*3] normal, f32[nv*4] colour   (bridge/tunnel structures)
    8 COLL     u32 nv, f32[nv*3] triangle vertices                         (decks, ramps, walls, pillars)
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
GROUND_Y = -0.09

# --- elevation (bridges, tunnels, ramps)
C_CONCRETE = rgb("#a7a59f")
C_CONCRETE_DARK = rgb("#6f6d68")
C_PARAPET = rgb("#c6c5bf")
C_TUNNEL = rgb("#8d8b85")
DECK_THICKNESS = 1.2       # deck slab under high bridges
DEEP_BRIDGE = 3.5          # above this: slab + pillars; below: retaining walls to the ground
PARAPET = 0.9
TUNNEL_CLEARANCE = 5.6     # road surface to tunnel roof
PILLAR_SPACING = 35.0
GRADE = {"motorway": 0.04, "trunk": 0.04, "motorway_link": 0.05, "trunk_link": 0.05,
         "primary": 0.05, "secondary": 0.05, "primary_link": 0.06, "secondary_link": 0.06}


def grade_of(cls):
    if cls in GRADE:
        return GRADE[cls]
    return 0.08 if ROAD[cls][2] == "path" else 0.07


def eff_layer(t):
    lv = parse_float(t.get("layer"))
    if lv is not None:
        return int(lv)
    if t.get("bridge") not in (None, "no"):
        return 1
    if t.get("tunnel") not in (None, "no", "building_passage", "culvert"):
        return -1
    return 0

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
        # c: 3x2 (E,N) or 3x3 (E,N,dy). Godot front faces are clockwise seen from above (+Y).
        a, b, d = c[0], c[1], c[2]
        cross = (b[0] - a[0]) * (d[1] - a[1]) - (b[1] - a[1]) * (d[0] - a[0])
        pts = (a, b, d) if cross < 0 else (a, d, b)   # CW in E/N == CW seen from above
        for p in pts:
            self.pos.extend((p[0] - e0, y + (p[2] if len(p) > 2 else 0.0), -(p[1] - n0)))
            self.col.extend(colour)
            self.idx.append(self.n)
            self.n += 1

    def add_quads(self, quads, e0, n0, y, colour):
        """quads: array (k, 4, 2|3) of E/N(/height) corners in order."""
        for q in quads:
            self._tri(q[[0, 1, 2]], e0, n0, y, colour)
            self._tri(q[[0, 2, 3]], e0, n0, y, colour)

    def pack(self):
        nv = self.n
        return (struct.pack("<I", nv) + np.asarray(self.pos, np.float32).tobytes()
                + np.asarray(self.col, np.float32).tobytes()
                + struct.pack("<I", len(self.idx)) + np.asarray(self.idx, np.uint32).tobytes())


class LitBuf:
    """Non-indexed flat-shaded triangles with explicit normals (walls, decks, pillars)."""
    def __init__(self):
        self.pos, self.nrm, self.col = [], [], []

    def quad(self, q, normal, colour, e0, n0):
        """q: (4,3) E,N,y corners; normal: (nE, nY, nN)."""
        g = np.column_stack([q[:, 0] - e0, q[:, 2], -(q[:, 1] - n0)])
        ng = np.array([normal[0], normal[1], -normal[2]])
        for a, b, d in ((g[0], g[1], g[2]), (g[0], g[2], g[3])):
            if np.dot(np.cross(b - a, d - a), ng) > 0:      # make clockwise seen from the front
                b, d = d, b
            self.pos.extend((*a, *b, *d))
            self.nrm.extend((*ng, *ng, *ng))
            self.col.extend((*colour, *colour, *colour))

    def empty(self):
        return not self.pos

    def pack(self):
        nv = len(self.pos) // 3
        return (struct.pack("<I", nv) + np.asarray(self.pos, np.float32).tobytes()
                + np.asarray(self.nrm, np.float32).tobytes() + np.asarray(self.col, np.float32).tobytes())



RANK = {"motorway": 6, "trunk": 5, "motorway_link": 4, "primary": 4, "trunk_link": 3, "secondary": 3,
        "primary_link": 2, "tertiary": 2, "secondary_link": 1, "tertiary_link": 1}
TAPER = 80.0          # metres over which lane-count changes are blended


def densify(coords, step=6.0):
    """Remove duplicate points and add vertices so no segment is longer than step."""
    c = np.asarray(coords, dtype=np.float64)
    keep = np.r_[True, np.hypot(*np.diff(c, axis=0).T) > 0.05]
    c = c[keep]
    if len(c) < 2:
        return c
    return np.asarray(shapely.segmentize(LineString(c), step).coords)


def smooth_line(c, sigma=6.0, pin=12.0):
    """Gaussian-smooth a densified polyline along its length (removes the angular kinks
    of hand-drawn OSM ways). Ends stay pinned so connected roads still meet exactly."""
    if len(c) < 5:
        return c
    s = cumdist(c)
    total = s[-1]
    if total < 3 * sigma:
        return c
    out = np.empty_like(c)
    for k in range(len(c)):
        lo = np.searchsorted(s, s[k] - 3 * sigma)
        hi = np.searchsorted(s, s[k] + 3 * sigma, side="right")
        w = np.exp(-0.5 * ((s[lo:hi] - s[k]) / sigma) ** 2)
        out[k] = (c[lo:hi] * w[:, None]).sum(axis=0) / w.sum()
    keep = smoothstep(np.minimum(s, total - s) / pin)
    return c + (out - c) * keep[:, None]


def vertex_normals(c):
    """Left-pointing unit normals per vertex, mitred at corners (clamped)."""
    d = np.diff(c, axis=0)
    u = d / np.hypot(d[:, 0], d[:, 1])[:, None]
    ns = np.column_stack([-u[:, 1], u[:, 0]])
    n = np.empty_like(c)
    n[0], n[-1] = ns[0], ns[-1]
    if len(c) > 2:
        avg = ns[:-1] + ns[1:]
        ln = np.hypot(avg[:, 0], avg[:, 1])
        ln[ln < 1e-6] = 1.0
        avg /= ln[:, None]
        cosh = np.clip((avg * ns[1:]).sum(axis=1), 0.5, 1.0)   # miter, max 2x
        n[1:-1] = avg / cosh[:, None]
    return n


def cumdist(c):
    return np.r_[0.0, np.cumsum(np.hypot(*np.diff(c, axis=0).T))]


def stripe_var(c, n, off, half_w, dash=0.0, gap=0.0, trim=0.0, valid=None, hgt=None):
    """Quads (k,4,2) for a marking that runs at a per-vertex lateral offset `off`
    (positive = left) along polyline c with vertex normals n. Dashed when dash > 0.
    `valid` (per vertex bool) hides the marking where False (e.g. a lane that isn't there yet)."""
    if len(c) < 2:
        return np.zeros((0, 4, 3))
    if hgt is None:
        hgt = np.zeros(len(c))
    d = np.diff(c, axis=0)
    lens = np.hypot(d[:, 0], d[:, 1])
    total = lens.sum()
    period = dash + gap
    out = []
    dist = 0.0
    for i in range(len(c) - 1):
        L = lens[i]
        if L < 1e-3:
            continue
        u = d[i] / L
        ns = np.array([-u[1], u[0]])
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
            if valid is not None and not (valid[i] and valid[i + 1]):
                continue
            ta, tb = s / L, e / L
            a = c[i] + d[i] * ta + (n[i] * off[i]) * (1 - ta) + (n[i + 1] * off[i + 1]) * ta
            b = c[i] + d[i] * tb + (n[i] * off[i]) * (1 - tb) + (n[i + 1] * off[i + 1]) * tb
            za = hgt[i] * (1 - ta) + hgt[i + 1] * ta
            zb = hgt[i] * (1 - tb) + hgt[i + 1] * tb
            out.append([[*(a - ns * half_w), za], [*(b - ns * half_w), zb], [*(b + ns * half_w), zb], [*(a + ns * half_w), za]])
        dist += L
    return np.asarray(out) if out else np.zeros((0, 4, 3))


def cross2(a, b):
    return float(a[0] * b[1] - a[1] * b[0])


def smoothstep(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3 - 2 * x)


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
    if t.get("man_made") == "bridge":
        return          # bridge outlines: the deck is built from the road itself
    if t.get("man_made") in ("pier", "breakwater", "quay", "wharf"):
        g = _poly_from_rings(o["rings"])
        if g is not None:
            R.land_extra.append(g)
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
        self._link_roads()
        self._compute_heights()
        self.road_polys = [self._road_polygon(r) for r in R.roads]
        self.road_tree = shapely.STRtree(self.road_polys)
        self.rail_polys = [l.buffer(1.7, quad_segs=1, cap_style="flat") for l in R.rails]
        self.rail_tree = shapely.STRtree(self.rail_polys) if self.rail_polys else None
        self.extra_tree = shapely.STRtree(R.land_extra) if R.land_extra else None
        self.lu_trees = {k: (v, shapely.STRtree(v)) for k, v in R.landuse.items()}
        self.trees_tree = shapely.STRtree(R.trees_src) if R.trees_src else None
        self._fit_buildings_under_bridges()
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
        self.elev_by_tile = defaultdict(lambda: {"flat": [], "lit": [], "coll": []})
        self._build_elevated()
        print(f"  done ({time.time() - t0:.0f}s)", flush=True)

    # ---- road chains + lane profiles ------------------------------------------
    def _link_roads(self):
        """Find the straight-on predecessor/successor of each one-way major road, so
        lane-count changes can be tapered and continuations don't cut markings."""
        roads = self.R.roads
        key = lambda p: (round(p[0] * 2), round(p[1] * 2))
        starts, ends = defaultdict(list), defaultdict(list)
        for i, r in enumerate(roads):
            r["pred"] = r["succ"] = None
            c = densify(r["line"].coords, 4.0)
            c = smooth_line(c, 6.0 if r["cls"] in RANK else 4.0)
            r["c"] = c
            if len(c) < 2:
                continue
            r["n"] = vertex_normals(c)
            r["s"] = cumdist(c)
            if r["cls"] in RANK and r["oneway"]:
                starts[key(c[0])].append(i)
                ends[key(c[-1])].append(i)

        def direction(c, at_end):
            s = cumdist(c)
            if at_end:
                p = c[np.searchsorted(s, max(0.0, s[-1] - 15.0))]
                v = c[-1] - p
            else:
                p = c[min(len(c) - 1, np.searchsorted(s, min(15.0, s[-1])))]
                v = p - c[0]
            L = math.hypot(*v)
            return v / L if L > 1e-6 else np.array([1.0, 0.0])

        for r in roads:
            r["lat_refs"] = []      # (shift amount, sibling road, separation, at_end)
            r["nbrs"] = set()
        for k in set(starts) | set(ends):
            ins, outs = ends.get(k, []), starts.get(k, [])
            for a_ in ins:
                for b_ in outs:
                    if a_ != b_:
                        roads[a_]["nbrs"].add(b_)
                        roads[b_]["nbrs"].add(a_)
            if len(ins) == 1 and len(outs) == 1 and ins[0] != outs[0]:
                a_, b_ = ins[0], outs[0]
                if float(np.dot(direction(roads[a_]["c"], True), direction(roads[b_]["c"], False))) > 0.82:
                    roads[a_]["succ"] = b_
                    roads[b_]["pred"] = a_
            elif len(ins) == 1 and len(outs) >= 2:
                # split: branches continue the parent's left/right lanes
                p_ = roads[ins[0]]
                dp = direction(p_["c"], True)
                side = lambda j: cross2(dp, direction(roads[j]["c"], False))
                order = sorted(outs, key=side, reverse=True)       # leftmost first
                hp = self._drive_half(p_)
                lf, rt = order[0], order[-1]
                sep = self._drive_half(roads[lf]) + self._drive_half(roads[rt])
                roads[lf]["lat_refs"].append((hp - self._drive_half(roads[lf]), rt, sep, False))
                roads[rt]["lat_refs"].append((-(hp - self._drive_half(roads[rt])), lf, sep, False))
            elif len(ins) >= 2 and len(outs) == 1:
                # merge: incoming roads arrive on the child's left/right lanes
                c_ = roads[outs[0]]
                dc = direction(c_["c"], False)
                node = c_["c"][0]

                def side(j):
                    cj, sj = roads[j]["c"], roads[j]["s"]
                    back = cj[np.searchsorted(sj, max(0.0, sj[-1] - 20.0))]
                    return cross2(dc, back - node)
                order = sorted(ins, key=side, reverse=True)
                hc = self._drive_half(c_)
                lf, rt = order[0], order[-1]
                sep = self._drive_half(roads[lf]) + self._drive_half(roads[rt])
                roads[lf]["lat_refs"].append((hc - self._drive_half(roads[lf]), rt, sep, True))
                roads[rt]["lat_refs"].append((-(hc - self._drive_half(roads[rt])), lf, sep, True))
        for r in roads:
            r["half"] = self._drive_half_profile(r)
            if len(r["c"]) >= 2 and r["lat_refs"]:
                # At a split/merge the branch rides alongside its sibling's lanes until the real
                # (OSM) roads are a lane-width apart, then follows its own geometry: no S-bends.
                pts = shapely.points(r["c"])
                off = np.zeros(len(r["c"]))
                for amount, sib, sep, at_end in r["lat_refs"]:
                    d = shapely.distance(pts, roads[sib]["line"])
                    f = np.clip(1.0 - d / max(sep, 1e-3), 0.0, 1.0)
                    f = np.minimum.accumulate(f[::-1])[::-1] if at_end else np.minimum.accumulate(f)
                    off += amount * smoothstep(f)
                r["c"] = r["c"] + r["n"] * off[:, None]
        self._merge_tapers()

    def _merge_tapers(self):
        """Slip roads that start/end inside a bigger road narrow down to a point there,
        so merges and diverges get a pointed gore instead of a square notch."""
        roads = self.R.roads
        ranked = [i for i, r in enumerate(roads) if r["cls"] in RANK and len(r["c"]) >= 2]
        quick = [roads[i]["line"].buffer(roads[i]["width"] / 2, quad_segs=1) for i in ranked]
        tree = shapely.STRtree(quick)
        for i in ranked:
            r = roads[i]
            r["fade"] = np.ones(len(r["c"]))
            if not r["oneway"]:
                continue
            for at_end in (False, True):
                if (r["succ"] if at_end else r["pred"]) is not None or r["nbrs"]:
                    continue
                pt = shapely.Point(r["c"][-1] if at_end else r["c"][0])
                inside = False
                for g in tree.query(pt, predicate="within"):
                    j = ranked[g]
                    if j != i and RANK[roads[j]["cls"]] >= RANK[r["cls"]]:
                        inside = True
                        break
                if not inside:
                    continue
                s, total = r["s"], r["s"][-1]
                L = min(60.0, total * 0.6)
                x = (total - s) / L if at_end else s / L
                r["fade"] = np.minimum(r["fade"], 0.15 + 0.85 * smoothstep(x))

    def _drive_half(self, r):
        return r["lanes"] * ROAD[r["cls"]][1] / 2

    def _drive_half_profile(self, r):
        c = r["c"]
        if len(c) < 2:
            return np.zeros(len(c))
        s, total = r["s"], r["s"][-1]
        h = np.full(len(c), self._drive_half(r) if (r["cls"] in RANK and r["oneway"]) else r["width"] / 2)
        if not (r["cls"] in RANK and r["oneway"]):
            return h
        T = min(TAPER, total * 0.5)
        roads = self.R.roads
        # Only the wider of two joined pieces tapers, so widths match at the joint.
        if r["pred"] is not None:
            hp = self._drive_half(roads[r["pred"]])
            if hp < h[0]:
                h = hp + (h - hp) * smoothstep(s / T)
        if r["succ"] is not None:
            hn = self._drive_half(roads[r["succ"]])
            if hn < self._drive_half(r):
                h = np.minimum(h, hn + (self._drive_half(r) - hn) * smoothstep((total - s) / T))
        return h

    def _shoulders(self, r):
        extra = max(0.0, r["width"] - r["lanes"] * ROAD[r["cls"]][1])
        if r["cls"] == "motorway":
            return 0.8, max(0.0, extra - 0.8)       # narrow left verge, hard shoulder right
        return extra / 2, extra / 2

    def _shoulder_profile(self, r):
        """Per-vertex (left, right) shoulder widths, blended into the neighbours'."""
        sl, sr = self._shoulders(r)
        n = len(r["c"])
        L, Rr = np.full(n, sl), np.full(n, sr)
        s, total = r["s"], r["s"][-1]
        T = min(TAPER, total * 0.5)
        roads = self.R.roads
        if r["pred"] is not None:
            pl, pr = self._shoulders(roads[r["pred"]])
            w = smoothstep(s / T)
            L, Rr = pl + (L - pl) * w, pr + (Rr - pr) * w
        return L, Rr

    def _yoff(self, r):
        """Small render offset so overlapping elevated ribbons don't z-fight."""
        return GROUP_Y[ROAD[r["cls"]][2]] + 0.012 + 0.004 * RANK.get(r["cls"], 0)

    def _edges(self, r):
        """Left/right road edges (E/N) and heights per vertex, with short straight
        extensions at joints so consecutive pieces meet without wedges."""
        c, n = r["c"], r["n"]
        if r["cls"] in RANK and r["oneway"]:
            sl, sr = self._shoulder_profile(r)
            hh, f = r["half"], r["fade"]
            lw, rw = (hh + sl) * f, (hh + sr) * f
            e0 = 1.5 if r["pred"] is not None else 0.0
            e1 = 1.5 if r["succ"] is not None else 0.0
        else:
            lw = rw = np.full(len(c), r["width"] / 2)
            e0 = e1 = 0.4
        left = c + n * lw[:, None]
        right = c - n * rw[:, None]
        z = r["h"]
        u0 = c[1] - c[0]; u0 = u0 / max(np.hypot(*u0), 1e-6)
        u1 = c[-1] - c[-2]; u1 = u1 / max(np.hypot(*u1), 1e-6)
        if e0:
            left = np.vstack([left[:1] - u0 * e0, left]); right = np.vstack([right[:1] - u0 * e0, right])
            z = np.r_[z[0], z]
        if e1:
            left = np.vstack([left, left[-1:] + u1 * e1]); right = np.vstack([right, right[-1:] + u1 * e1])
            z = np.r_[z, z[-1]]
        return left, right, z

    def _road_polygon(self, r):
        c = r["c"]
        if len(c) < 2:
            return r["line"].buffer(r["width"] / 2, quad_segs=3)
        if not (r["cls"] in RANK and r["oneway"]) and not r["elev"]:
            return r["line"].buffer(r["width"] / 2, quad_segs=3, cap_style="round")
        left, right, _ = self._edges(r)
        return shapely.make_valid(Polygon(np.vstack([left, right[::-1]])))

    def _fit_buildings_under_bridges(self):
        """Buildings mapped under a viaduct are cut to fit below the deck (or dropped)."""
        roads = self.R.roads
        kept, cut, dropped = [], 0, 0
        polys = [b[0] for b in self.R.buildings]
        hits = defaultdict(list)
        bi, ri = self.road_tree.query(polys, predicate="intersects")
        for b_idx, r_idx in zip(bi, ri):
            if roads[r_idx]["elev"] and roads[r_idx]["h"].max() > 2.0:
                hits[b_idx].append(r_idx)
        for k, (poly, h, col) in enumerate(self.R.buildings):
            if k in hits:
                c = poly.centroid
                deck = min(float(np.interp(LineString(roads[j]["c"]).project(c), roads[j]["s"], roads[j]["h"]))
                           for j in hits[k])
                limit = deck - DECK_THICKNESS - 0.4
                if deck > 2.0 and h > limit:
                    if limit < 2.5:
                        dropped += 1
                        continue
                    h = limit
                    cut += 1
            kept.append((poly, h, col))
        self.R.buildings = kept
        print(f"  buildings under bridges: {cut} lowered, {dropped} removed", flush=True)

    # ---- heights ------------------------------------------------------------------
    def _structure_height(self, i, r, line_tree, rail_tree):
        """Deck height (> 0) for bridges, road depth (< 0) for tunnels, 0 for at-grade."""
        t = r["tags"]
        br = t.get("bridge") not in (None, "no")
        tu = t.get("tunnel") not in (None, "no", "building_passage", "culvert")
        if not br and not tu:
            return 0.0
        layer = eff_layer(t)
        line = r["line"]
        diff_down = 0
        crosses_above = False
        for j in line_tree.query(line, predicate="crosses"):
            if j == i:
                continue
            ol = eff_layer(self.R.roads[j]["tags"])
            if ol < layer:
                diff_down = max(diff_down, layer - ol)
            elif ol > layer:
                crosses_above = True
        if rail_tree is not None and len(rail_tree.query(line, predicate="crosses")):
            if layer > 0:
                diff_down = max(diff_down, layer)
            elif layer < 0:
                crosses_above = True
        wlen = sum(line.intersection(self.water_geoms[k]).length
                   for k in self.water_tree.query(line, predicate="intersects"))
        if br:
            if diff_down:
                return float(min(18.0, max(5.8, 6.0 * diff_down)))
            if wlen > 250:
                return 10.0
            if wlen > 40:
                return 3.5
            return 0.0
        if wlen > 30:
            return -14.0
        return -8.0 if (crosses_above or line.length > 60) else 0.0

    def _compute_heights(self):
        """Fixed heights on bridges/tunnels, then ramps spread along the connected
        road graph at a class-dependent gradient (multi-source Dijkstra)."""
        import heapq
        t0 = time.time()
        roads = self.R.roads
        vid = {}
        adj = defaultdict(list)
        way_vids, way_s = [], []
        for r in roads:
            co = np.asarray(r["line"].coords)
            ids = [vid.setdefault((round(p[0], 2), round(p[1], 2)), len(vid)) for p in co]
            sd = cumdist(co)
            way_vids.append(ids)
            way_s.append(sd)
            g = grade_of(r["cls"])
            for a_, b_, L in zip(ids[:-1], ids[1:], np.diff(sd)):
                adj[a_].append((b_, L * g))
                adj[b_].append((a_, L * g))
        line_tree = shapely.STRtree([r["line"] for r in roads])
        rail_tree = shapely.STRtree(self.R.rails) if self.R.rails else None
        H = [self._structure_height(i, r, line_tree, rail_tree) for i, r in enumerate(roads)]

        # connected structure pieces share one height (max for bridges, min for tunnels)
        parent = list(range(len(roads)))
        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        by_vertex = defaultdict(list)
        for i, h in enumerate(H):
            if h:
                for v in (way_vids[i][0], way_vids[i][-1]):
                    by_vertex[v].append(i)
        for ws in by_vertex.values():
            for a_ in ws[1:]:
                if (H[a_] > 0) == (H[ws[0]] > 0):
                    parent[find(a_)] = find(ws[0])
        group = defaultdict(list)
        for i, h in enumerate(H):
            if h:
                group[find(i)].append(i)
        for members in group.values():
            hs = [H[m] for m in members]
            v = max(hs) if hs[0] > 0 else min(hs)
            for m in members:
                H[m] = v

        fixed = {}
        for i, h in enumerate(H):
            if h:
                for v in way_vids[i]:
                    if abs(h) > abs(fixed.get(v, 0.0)):
                        fixed[v] = h

        def propagate(sign):
            best = defaultdict(float)
            heap = []
            for v, h in fixed.items():
                if h * sign > 0 and abs(h) > best[v]:
                    best[v] = abs(h)
                    heap.append((-abs(h), v))
            heapq.heapify(heap)
            while heap:
                nv_, v = heapq.heappop(heap)
                val = -nv_
                if val < best[v]:
                    continue
                for u, w in adj[v]:
                    nval = val - w
                    if nval > 0.02 and nval > best[u]:
                        best[u] = nval
                        heapq.heappush(heap, (-nval, u))
            return best

        up, dn = propagate(1), propagate(-1)
        elevated = 0
        for i, r in enumerate(roads):
            ids = way_vids[i]
            hv = np.array([fixed[v] if v in fixed else (up[v] if up.get(v, 0) >= dn.get(v, 0) else -dn.get(v, 0))
                           for v in ids])
            r["H"] = H[i]
            if len(r["c"]) >= 2:
                r["h"] = np.interp(r["s"], way_s[i], hv)
            else:
                r["h"] = np.zeros(len(r["c"]))
            r["elev"] = bool(len(r["h"]) and np.abs(r["h"]).max() > 0.05)
            elevated += r["elev"]
        nb = sum(1 for h in H if h > 0)
        nt = sum(1 for h in H if h < 0)
        print(f"  heights: {nb} bridge ways, {nt} tunnel ways, {elevated} elevated/sunken ways ({time.time() - t0:.0f}s)", flush=True)

    # ---- 3D structures --------------------------------------------------------------
    def _build_elevated(self):
        roads = self.R.roads
        ends = defaultdict(list)
        for i, r in enumerate(roads):
            if len(r["c"]) >= 2:
                ends[(round(r["line"].coords[0][0], 1), round(r["line"].coords[0][1], 1))].append(i)
                ends[(round(r["line"].coords[-1][0], 1), round(r["line"].coords[-1][1], 1))].append(i)

        def tunnel_continues(i, at_end):
            p = roads[i]["line"].coords[-1 if at_end else 0]
            return any(j != i and roads[j]["H"] < 0 for j in ends[(round(p[0], 1), round(p[1], 1))])

        segs = 0
        self._cands = []           # walls/pillars that may clash with other roads: (i, mid, zlo, zhi, bin, lit, coll)
        for i, r in enumerate(roads):
            if not r["elev"] or len(r["c"]) < 2:
                continue
            left, right, z = self._edges(r)
            colour = ROAD[r["cls"]][3]
            yoff = self._yoff(r)
            is_tunnel = r["H"] < 0
            dist = 0.0
            next_pillar = PILLAR_SPACING * 0.5
            width = float(np.hypot(*(left[len(left) // 2] - right[len(right) // 2])))
            for k in range(len(left) - 1):
                L0, L1, R0, R1 = left[k], left[k + 1], right[k], right[k + 1]
                z0, z1 = z[k], z[k + 1]
                cm0, cm1 = (L0 + R0) / 2, (L1 + R1) / 2
                d = cm1 - cm0
                seglen = float(np.hypot(*d))
                if seglen < 1e-3:
                    continue
                u = d / seglen
                nl = np.array([-u[1], u[0]])
                tile = tile_of(*((cm0 + cm1) / 2))
                bin_ = self.elev_by_tile[tile]
                segs += 1
                surf = np.array([[*L0, z0 + yoff], [*L1, z1 + yoff], [*R1, z1 + yoff], [*R0, z0 + yoff]])
                bin_["flat"].append((surf, colour))
                bin_["coll"].append(np.array([[*L0, z0], [*L1, z1], [*R1, z1]]))
                bin_["coll"].append(np.array([[*L0, z0], [*R1, z1], [*R0, z0]]))
                hh = (z0 + z1) / 2
                if hh > 0.3:
                    deep = hh >= DEEP_BRIDGE
                    b0 = z0 - DECK_THICKNESS if deep else GROUND_Y
                    b1 = z1 - DECK_THICKNESS if deep else GROUND_Y
                    t0_, t1_ = z0 + PARAPET, z1 + PARAPET
                    for side, P0, P1, out in ((1, L0, L1, nl), (-1, R0, R1, -nl)):
                        outer = np.array([[*P0, t0_], [*P1, t1_], [*P1, b1], [*P0, b0]])
                        inner = np.array([[*P0, z0], [*P1, z1], [*P1, t1_], [*P0, t0_]])
                        self._cands.append((i, (P0 + P1) / 2, min(b0, b1), max(t0_, t1_), bin_,
                                            [(outer, (out[0], 0.0, out[1]), C_CONCRETE if not deep else C_PARAPET),
                                             (inner, (-out[0], 0.0, -out[1]), C_PARAPET)],
                                            [inner[[0, 1, 2]], inner[[0, 2, 3]]]))
                    if deep:
                        under = np.array([[*L0, b0], [*L1, b1], [*R1, b1], [*R0, b0]])
                        bin_["lit"].append((under, (0.0, -1.0, 0.0), C_CONCRETE_DARK))
                        while next_pillar < dist + seglen:
                            t = (next_pillar - dist) / seglen
                            pc = cm0 + d * t
                            ztop = z0 + (z1 - z0) * t - DECK_THICKNESS
                            offs = [0.0] if width < 14 else [-width * 0.3, width * 0.3]
                            for o in offs:
                                self._pillar(i, bin_, pc + nl * o, u, nl, ztop)
                            next_pillar += PILLAR_SPACING
                elif hh < -0.3:
                    top0 = min(0.0, z0 + TUNNEL_CLEARANCE) if is_tunnel else GROUND_Y
                    top1 = min(0.0, z1 + TUNNEL_CLEARANCE) if is_tunnel else GROUND_Y
                    for P0, P1, inward in ((L0, L1, -nl), (R0, R1, nl)):
                        wall = np.array([[*P0, z0 - 0.05], [*P1, z1 - 0.05], [*P1, top1], [*P0, top0]])
                        self._cands.append((i, (P0 + P1) / 2, min(z0, z1), max(top0, top1), bin_,
                                            [(wall, (inward[0], 0.0, inward[1]), C_TUNNEL)],
                                            [wall[[0, 1, 2]], wall[[0, 2, 3]]]))
                    if is_tunnel:
                        roof = np.array([[*L0, top0], [*L1, top1], [*R1, top1], [*R0, top0]])
                        bin_["lit"].append((roof, (0.0, -1.0, 0.0), C_CONCRETE_DARK))
                dist += seglen
            if is_tunnel:
                for at_end in (False, True):
                    if tunnel_continues(i, at_end):
                        continue
                    k = len(left) - 1 if at_end else 0
                    kk = k - 1 if at_end else 1
                    dvec = ((left[k] + right[k]) - (left[kk] + right[kk])) / 2
                    dvec = dvec / max(np.hypot(*dvec), 1e-6)
                    roof = min(0.0, z[k] + TUNNEL_CLEARANCE)
                    portal = np.array([[*left[k], roof], [*right[k], roof], [*right[k], 0.3], [*left[k], 0.3]])
                    self.elev_by_tile[tile_of(*left[k])]["lit"].append((portal, (dvec[0], 0.0, dvec[1]), C_CONCRETE))
        # phase 2: leave out walls/pillars that would stand inside another road at that height
        # (stacked interchanges, merges on viaducts, roads passing under low ramps)
        pts = shapely.points(np.array([c[1] for c in self._cands])) if self._cands else []
        blocked = set()
        if len(self._cands):
            pi, gi = self.road_tree.query(pts, predicate="within")
            for p_idx, j in zip(pi, gi):
                i, mid, zlo, zhi = self._cands[p_idx][:4]
                if j == i or j == roads[i]["pred"] or j == roads[i]["succ"]:
                    continue                          # straight-on continuation: same road
                o = roads[j]
                oh = float(np.interp(LineString(o["c"]).project(shapely.Point(mid)), o["s"], o["h"])) if o["elev"] else 0.0
                if zlo - 4.2 < oh < zhi - 0.1:        # a 4 m tall truck on that road would hit it
                    blocked.add(p_idx)
        for k, (i, mid, zlo, zhi, bin_, lit, coll) in enumerate(self._cands):
            if k in blocked:
                continue
            bin_["lit"].extend(lit)
            bin_["coll"].extend(coll)
        print(f"  structures: {segs:,} elevated/sunken road segments, {len(blocked):,} of "
              f"{len(self._cands):,} walls/pillars left out where roads cross", flush=True)
        self._cands = []

    def _pillar(self, i, bin_, pc, u, nl, ztop):
        hw = 0.7
        base = -1.45
        corners = [pc + u * hw + nl * hw, pc - u * hw + nl * hw, pc - u * hw - nl * hw, pc + u * hw - nl * hw]
        lit, coll = [], []
        for a_, b_ in zip(corners, corners[1:] + corners[:1]):
            mid = (a_ + b_) / 2 - pc
            nrm = mid / max(np.hypot(*mid), 1e-6)
            q = np.array([[*a_, ztop], [*b_, ztop], [*b_, base], [*a_, base]])
            lit.append((q, (nrm[0], 0.0, nrm[1]), C_CONCRETE))
            coll.extend([q[[0, 1, 2]], q[[0, 2, 3]]])
        self._cands.append((i, pc, base, ztop, bin_, lit, coll))

    # ---- markings ----------------------------------------------------------------
    def _build_markings(self):
        roads = self.R.roads
        ranked = [i for i, r in enumerate(roads) if r["cls"] in RANK]
        inner = [self.road_polys[i].buffer(-0.6) for i in ranked]
        inner_tree = shapely.STRtree(inner)
        dropped = kept = 0
        for i, r in enumerate(roads):
            kind = ROAD[r["cls"]][4]
            if kind is None or len(r["c"]) < 2:
                continue
            c, n, h = r["c"], r["n"], r["half"]
            if "fade" in r:
                h = h * r["fade"]
            z = r["h"] + (self._yoff(r) if r["elev"] else 0.0)
            quads = []
            if r["oneway"] and r["cls"] in RANK:
                lane_w = ROAD[r["cls"]][1]
                quads.append(stripe_var(c, n, h, 0.10 if kind == "motorway" else 0.08, hgt=z))
                quads.append(stripe_var(c, n, -h, 0.10 if kind == "motorway" else 0.08, hgt=z))
                lanes_max = max(r["lanes"],
                                roads[r["pred"]]["lanes"] if r["pred"] is not None else 0,
                                roads[r["succ"]]["lanes"] if r["succ"] is not None else 0)
                for k in range(1, lanes_max):
                    off = h - k * lane_w
                    quads.append(stripe_var(c, n, off, 0.075, 3.0, 9.0, valid=off > -h + 0.8, hgt=z))
            else:
                w = r["width"]
                const = lambda v: np.full(len(c), v)
                if kind == "major":
                    quads.append(stripe_var(c, n, const(w / 2 - 0.3), 0.06, 1.0, 1.0, trim=8.0, hgt=z))
                    quads.append(stripe_var(c, n, const(-(w / 2 - 0.3)), 0.06, 1.0, 1.0, trim=8.0, hgt=z))
                if not r["oneway"]:
                    quads.append(stripe_var(c, n, const(0.0), 0.06, 3.0, 9.0, trim=8.0, hgt=z))
            quads = [q for q in quads if len(q)]
            if not quads:
                continue
            q = np.concatenate(quads)
            centres = q[:, :, :2].mean(axis=1)
            zc = q[:, :, 2].mean(axis=1) - (self._yoff(r) if r["elev"] else 0.0)
            # drop markings that lie inside another road of equal or higher rank
            # (junction boxes, slip roads merging, carriageway splits)
            my_rank = RANK.get(r["cls"], 0)
            keep = np.ones(len(q), bool)
            pi, gi = inner_tree.query(shapely.points(centres), predicate="within")
            for p_idx, g_idx in zip(pi, gi):
                j = ranked[g_idx]
                if j == i or j in r.get("nbrs", ()):
                    continue
                if RANK[roads[j]["cls"]] >= my_rank:
                    o = roads[j]
                    if r["elev"] or o["elev"]:          # different levels: flyover, not a junction
                        oh = float(np.interp(LineString(o["c"]).project(shapely.Point(centres[p_idx])), o["s"], o["h"]))
                        if abs(oh - zc[p_idx]) > 1.5:
                            continue
                    keep[p_idx] = False
            dropped += int((~keep).sum())
            kept += int(keep.sum())
            q, centres = q[keep], centres[keep]
            if not len(q):
                continue
            tx = np.floor(centres[:, 0] / TILE).astype(int)
            ty = np.floor(centres[:, 1] / TILE).astype(int)
            for k in set(zip(tx.tolist(), ty.tolist())):
                sel = (tx == k[0]) & (ty == k[1])
                self.marks_by_tile[k].append(q[sel])
        print(f"  markings: {kept:,} kept, {dropped:,} dropped inside other roads", flush=True)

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
        road_idx = self.road_tree.query(tb, predicate="intersects")
        roads_here = [self.road_polys[i] for i in road_idx]
        rails_here = self._query(self.rail_tree, self.rail_polys, tb)
        extra = self._query(self.extra_tree, self.R.land_extra, tb)
        # roads make land (causeways over ditches) except bridge decks and sunken roads
        landish = [self.road_polys[i] for i in road_idx
                   if not (self.R.roads[i]["H"] > 0 or (self.R.roads[i]["elev"] and self.R.roads[i]["h"].min() < -0.1))]
        always_land = unary_union([g.intersection(tb) for g in landish + rails_here + extra]) \
            if (landish or rails_here or extra) else Polygon()
        land = tb.difference(water_u).union(always_land) if not water_u.is_empty else tb
        troughs = [self.road_polys[i] for i in road_idx
                   if self.R.roads[i]["elev"] and self.R.roads[i]["H"] == 0 and self.R.roads[i]["h"].min() < -0.1]
        trough_u = unary_union([t.intersection(tb) for t in troughs]) if troughs else Polygon()
        if troughs:
            land = land.difference(trough_u)
        land = shapely.make_valid(land.intersection(tb))
        land = unary_union(polys_of(land)).buffer(0)
        land_polys = [p for p in polys_of(land) if p.area > 0.5]
        land = MultiPolygon(land_polys) if land_polys else Polygon()

        flat = MeshBuf()
        # water surface: whole tile minus land, slightly below quay
        water_vis = tb.difference(land) if land_polys else tb
        if not trough_u.is_empty:
            water_vis = water_vis.difference(trough_u)      # open tunnel approaches are dry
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
        for i in road_idx:
            r = self.R.roads[i]
            if r["elev"]:
                continue
            _, _, group, colour, _ = ROAD[r["cls"]]
            by_key[(group, colour)].append(self.road_polys[i].intersection(tb))
        for (group, colour), geoms in sorted(by_key.items(), key=lambda kv: GROUP_Y[kv[0][0]]):
            for p in polys_of(unary_union(geoms)):
                flat.add_polygon(p, e0, n0, GROUP_Y[group], colour)

        # elevated / sunken road surfaces, structures and their collision
        lit = LitBuf()
        coll = []
        eb = self.elev_by_tile.get((tx, ty))
        if eb:
            for surf, colour in eb["flat"]:
                flat.add_quads([surf], e0, n0, 0.0, colour)
            for q, nrm, colour in eb["lit"]:
                lit.quad(q, nrm, colour, e0, n0)
            for t in eb["coll"]:
                coll.extend((t[0][0] - e0, t[0][2], -(t[0][1] - n0), t[1][0] - e0, t[1][2], -(t[1][1] - n0),
                             t[2][0] - e0, t[2][2], -(t[2][1] - n0)))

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
        if not lit.empty():
            sections.append((7, lit.pack()))
        if coll:
            sections.append((8, struct.pack("<I", len(coll) // 3) + np.asarray(coll, np.float32).tobytes()))
        blob = b"NLT1" + struct.pack("<I", len(sections))
        for typ, payload in sections:
            blob += struct.pack("<II", typ, len(payload)) + payload
        stats = {"tris": flat.n // 3, "buildings": len(heights), "trees": len(trees) // 3, "walls": len(walls) // 4}
        return blob, stats


def find_spawn(R, prefer_lon=4.14):
    """Eastbound A15 carriageway near the given longitude, on the ground, right-hand lane."""
    return _find_spawn(R, prefer_lon)


def _find_spawn(R, prefer_lon):
    """Eastbound A15 carriageway near the given longitude: right-hand lane."""
    target_e = proj([[prefer_lon, 51.89]])[0][0]
    best = None
    for r in R.roads:
        t = r["tags"]
        if r["cls"] != "motorway" or "A15" not in t.get("ref", ""):
            continue
        if r.get("elev"):
            continue            # spawn on an at-grade stretch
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
