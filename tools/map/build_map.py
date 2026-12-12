"""
Map builder: turns an extracted OSM region (extract_region.py output) into a
streamable tile pack for the game.

  python build_map.py <region.ndjson.gz> <out_dir> [--name rotterdam_a15] [--only tx,ty,tx,ty]
         [--area e0,n0,e1,n1 | e,n | tiles:tx0,ty0,tx1,ty1] [--from region|roads|place|tiles|export]

  Stages + checkpoints (stages.py): region -> roads -> place -> tiles -> export; a checkpoint is saved
  after region, roads and place, and --from <stage> starts there (start at the first stage you changed).
  --area prepares only a small area (+ 1.5 km margin) and builds/checks the tiles inside it (a 2 x 2 km
  area: ~2-3 min in the cloud instead of ~45).

Output (out_dir):
  <name>.build.log      everything the build printed (+ code version), <name>.timings.json per stage
  <name>.score.json     scoreboard (scoreboard.py): counts per check / rule test, compared to the last build
  <name>.nlmap   binary pack: header + tile index + zlib-compressed tile blobs
  <name>.json    manifest: tile list, bounds, spawn point
  <name>.problems.json  checking pass (checks.py): problems with coordinates, Ctrl+N in-game
  <name>.signals.json   traffic signals (signals.py): stop lines, phase groups, head positions

Coordinates
  World grid = ETRS89 Transverse Mercator, central meridian 5.5 E (terrain.GRID_CRS), metres;
  1 km tiles: tile (tx, ty) covers
  E in [tx*1000, tx*1000+1000), N in [ty*1000, ty*1000+1000).
  Inside a tile blob, positions are tile-local *game* coordinates:
      x = E - tx*1000          (east)
      z = -(N - ty*1000)       (Godot -Z is north)
      y = up

Heights are metres NAP (Dutch sea level) from AHN (see terrain.py); --ahn points at the
folder with dtm_*/dsm_* GeoTIFFs from download_ahn.py.

Tile blob layout (little endian), see scripts/map/tile_builder.gd:
  "NLT2" u32 section_count, then sections: u32 type, u32 byte_len, payload
    1 FLAT     u32 nv, f32[nv*3] pos, f32[nv*4] colour (sRGB), u32 ni, u32[ni] idx
               (normals are computed per face by the ground shader)
    2 GROUND   u32 n: the first n indices of FLAT are the terrain surface = its collision mesh
    3 WALLS    u32 n, f32[n*8] (x0,z0,y0, x1,z1,y1, bottom, kind)  banks/quays, water on the right;
               kind 0 = quay (concrete), 1 = earth bank
    4 BUILDING u32 n, f32[n] top y, f32[n] base y, f32[n*4] colour, u32[n+1] point offsets, f32[pts*2] (x,z)
    5 TREES    u32 n, f32[n*4] (x, z, y, scale)
    6 TURBINES u32 n, f32[n*4] (x, z, y, hub height)
    7 LIT      u32 nv, f32[nv*3] pos, f32[nv*3] normal, f32[nv*4] colour   (bridge/tunnel structures)
    8 COLL     u32 nv, f32[nv*3] triangle vertices                         (decks, ramps, walls, pillars)
    9 BSTYLE   u32 n (= BUILDING n), per building: u8 kind, u8 roof, u8 levels, u8 seed,
               f32 roof height, f32 cx, f32 cz, f32 half length, f32 half width, f32 ridge angle
               (rad, in the x/z plane; the roof sits on that rectangle). kind: B_* below; roof: R_*
   10 PROPS    u32 n, f32[n*6] (x, z, y, yaw, kind, value)   kind: P_LAMP, P_HM (hectometre post, P_LAMP_MW = 2 motorway lamp;
               value = hectometre number from NWB, 0 = unknown)
   11 KIT      u32 nnames, nnames x (u8 len, utf8 "part/Node"), u32 n, u32 stride (9), f32[n*stride] (name index,
               x, z, y, yaw, sx, sy, sz, rgb24 or -1): kit part nodes (tools/map/infra.py + port.py, data/*_kit.json)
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
import heapq

if os.environ.get("OSM_PYLIB"):
    sys.path.insert(0, os.environ["OSM_PYLIB"])

import numpy as np  # noqa: E402
import shapely  # noqa: E402
from pyproj import Transformer  # noqa: E402
from shapely import LineString, Point, Polygon, MultiPolygon, box  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

TILE = 1000.0
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from terrain import GRID_CRS  # noqa: E402
from yards import yard_heights  # noqa: E402
import patches  # noqa: E402
import rules  # noqa: E402
import surface  # noqa: E402
import junctions  # noqa: E402
import swept  # noqa: E402
import infra  # noqa: E402
import drivespace  # noqa: E402
import buildings  # noqa: E402
import report  # noqa: E402
import bgtroads  # noqa: E402
import lanes  # noqa: E402
import lanemarks  # noqa: E402
import heights  # noqa: E402
_tr = Transformer.from_crs(4326, GRID_CRS, always_xy=True)

# ---------------------------------------------------------------- palette (sRGB)
def trim_memory(label=""):
    """Give freed memory back to the system (glibc keeps it otherwise) and print the footprint: the
    prepared region is ~5 GB and big temporary arrays pushed the 7 GB cloud box over the edge."""
    import gc
    gc.collect()
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:           # noqa: BLE001  (Windows / other libc: nothing to trim)
        pass
    try:
        rss = peak = 0.0
        for line in open("/proc/self/status"):
            if line.startswith("VmRSS:"):
                rss = float(line.split()[1]) / 1e6
            elif line.startswith("VmHWM:"):
                peak = float(line.split()[1]) / 1e6
        print(f"  memory {label}: {rss:.1f} GB (peak {peak:.1f})", flush=True)
    except OSError:
        pass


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
C_YARD = rgb("#9e9c94")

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
    "apron":      (rgb("#9b968c"), -0.030),     # roundabout truck apron (junction template)
    "asphalt":    (rgb("#4b4c51"), -0.034),     # paved area with no road on it (BGT carriageway, bgtroads.py)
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
    "tertiary":       (2, 3.25, "minor", C_ASPHALT, "center"),
    "tertiary_link":  (1, 3.5, "minor", C_ASPHALT_MINOR, None),
    "unclassified":   (2, 3.0, "minor", C_ASPHALT, "rural"),
    "residential":    (2, 2.9, "minor", C_ASPHALT_MINOR, None),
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
# lane counts and widths come from the road rulebook (data/road_rules.json)
for _cls, _v in list(ROAD.items()):
    if rules.rule(_cls, "lane_width"):
        ROAD[_cls] = (int(rules.normal(_cls, "lanes", _v[0])), rules.normal(_cls, "lane_width"), *_v[2:])
GROUP_Y = {"path": -0.020, "minor": -0.008, "major": 0.0}
GROUP_PRIO = {"path": 0, "minor": 1, "major": 2}
MARK_Y = 0.012
GROUND_MARK = 0.03         # markings on at-grade roads sit this far above the terrain surface
LOW_RAMP = 0.5             # m: ramp parts closer than this to the ground are draped, not built
SNAP = 0.01                # metres: precision grid for the ground cover overlay
GROUND_Y = -0.09

# --- elevation (bridges, tunnels, ramps)
C_CONCRETE = rgb("#a7a59f")
C_CONCRETE_DARK = rgb("#6f6d68")
C_PARAPET = rgb("#c6c5bf")
C_TUNNEL = rgb("#8d8b85")
DECK_THICKNESS = 1.2       # deck slab under high bridges
DEEP_BRIDGE = 3.5          # above this: slab + pillars; below: retaining walls to the ground
PARAPET = 0.9
EDGE_ROOM_PROBE = 25.0  # m: how far out the drawn surface is searched for an edge line
EDGE_LINE_MARGIN = 0.25  # m: edge lines of real-pavement (BGT) roads stay this far inside the edge
# Edge lines at rounded junction corners (2026-12-12, Jessie: "markings go past the start of the rounded part").
CORNER_NEAR = 35.0      # m: only within this distance of a junction point
CORNER_WIDEN = 0.8      # m: the kerb has turned away once the surface reaches this far beyond its usual edge
CORNER_GROW = 3.5       # m: ... which a corner kerb (radius ~8 m) does this far after the curve starts: runs grow by it
CORNER_PROBE = 0.3      # m: ... or another road's surface (a corner fillet) starts this far beyond it
CORNER_FILL = 3.0       # m: open stretches closer than this are joined, shorter than CORNER_MIN dropped
CORNER_MIN = 2.0
MOUTH_DASH = (1.0, 1.0)  # onderbroken kantstreep across a side road's mouth on the priority road
CLIFF_W = 0.25         # m: width of the strip between two road surfaces on different levels (Builder._cliffs)
C_RAIL = rgb("#b4b9bd")       # steel guardrail beam
C_POST = rgb("#6c7276")
MEDIAN_GAP = 1.2           # m: minimum between opposite carriageways' paved edges (barrier room)
TUNNEL_CLEARANCE = 5.6     # road surface to tunnel roof
BGT_DECK_AIR = 2.0         # m above the bare earth: a way without a bridge tag on BGT deck pavement is a deck there
TUNNEL_COVER = 6.5         # tunnel floor at least this far under the land above it (free height + roof)
TUNNEL_MIN_HEAD = 5.0      # the roof never comes lower than this above the road, even where the ground
                           # above dips (ditches, canals); it then shows a little above the ground
PILLAR_SPACING = 35.0
SLOW_CLS = rules.SLOW
WATER_NAP = 0.3            # river/harbour water level (m NAP)
BIG_WATER = 200_000.0      # m²: larger water areas are at WATER_NAP
GRADE = {"motorway": 0.04, "trunk": 0.04, "motorway_link": 0.05, "trunk_link": 0.05,
         "primary": 0.05, "secondary": 0.05, "primary_link": 0.06, "secondary_link": 0.06}


def grade_of(cls):
    """Design grade for ramps of this class (rulebook max_grade.normal)."""
    r = rules.rule(cls, "max_grade")
    if r:
        return r[0]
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

def road_geometry(t, where=None):
    """Return (paved_width, lanes, oneway) for a highway way (widths by the road rulebook)."""
    cls = t["highway"]
    lanes_def, lane_w, *_ = ROAD[cls]
    oneway = t.get("oneway") in ("yes", "1", "true", "-1") or cls in ("motorway", "motorway_link") \
        or t.get("junction") == "roundabout"
    if cls == "service" and t.get("service") == "parking_aisle":
        lane_w = 2.8; lanes_def = 2
    lanes = parse_float(t.get("lanes"))
    rules.log_counts[(cls, "lanes", "osm" if lanes and lanes > 0 else "defaulted")] += 1
    lanes = int(lanes) if lanes and lanes > 0 else (lanes_def if (oneway or lanes_def == 1) else lanes_def)
    if not oneway and lanes == 1 and cls in ("tertiary", "unclassified", "residential", "secondary", "primary"):
        lanes = 2
    w = lanes * lane_w
    if oneway and lanes == 1 and cls in ("primary", "secondary", "tertiary", "unclassified", "residential",
                                          "primary_link", "secondary_link", "tertiary_link", "trunk_link"):
        w += 0.8                # a one-lane one-way road (roundabout legs, slip roads) gets edges
    if cls in ("motorway", "motorway_link", "trunk"):
        # hard shoulder + left verge strip (motorway), shoulder (slip roads, autowegen)
        w += rules.normal(cls, "shoulder_right") + rules.normal(cls, "shoulder_left")
    lw = rules.rule(cls, "lane_width")
    explicit = parse_float(t.get("width"))
    if lw and explicit is not None:
        # a mapped width counts when it fits the rulebook for this many lanes, else it is clamped
        sh_lo = (rules.rule(cls, "shoulder_right") or (0, 0, 0))[1] + (rules.rule(cls, "shoulder_left") or (0, 0, 0))[1]
        sh_hi = (rules.rule(cls, "shoulder_right") or (0, 0, 0))[2] + (rules.rule(cls, "shoulder_left") or (0, 0, 0))[2] + 1.0
        w = rules.resolve(cls, "lane_width", explicit, where, lo=lanes * lw[1] + sh_lo, hi=lanes * lw[2] + sh_hi)
    elif lw:
        rules.log_counts[(cls, "lane_width", "defaulted")] += 1
    return w, lanes, oneway

# ---------------------------------------------------------------- buildings
BRICK = [rgb("#9a5a44"), rgb("#8c4f3c"), rgb("#a3684e"), rgb("#7f4a3a"), rgb("#b07a5c"), rgb("#9b8a76")]
INDUSTRIAL = [rgb("#b4b9bd"), rgb("#6c7276"), rgb("#c6c5bf"), rgb("#b4b9bd"), (0.46, 0.53, 0.48, 1.0), (0.10, 0.24, 0.17, 1.0),
              rgb("#9fa7ad")]   # kit GALV / GALV_DK / CONCRETE_LT, green-grey, dark green cladding
OFFICE = [rgb("#c2c4c6"), rgb("#9aa6b2"), rgb("#d0cbc1"), rgb("#8a9299")]
TANK = [rgb("#e4e6e6"), rgb("#d2d6d8"), rgb("#c8ccd0")]

RESIDENTIAL_TYPES = {"house", "detached", "semidetached_house", "terrace", "residential", "apartments",
                     "bungalow", "farm", "dormitory"}
INDUSTRIAL_TYPES = {"industrial", "warehouse", "hangar", "manufacture", "storage_tank", "silo", "factory",
                    "transportation", "service", "barn", "farm_auxiliary", "greenhouse"}

# building kinds + roof shapes (tile section 9, read by scripts/map/tile_builder.gd)
B_GENERIC, B_HOUSE, B_APARTMENTS, B_INDUSTRIAL, B_OFFICE, B_GREENHOUSE, B_CHURCH, B_TANK, B_SHED, B_FARM = range(10)
B_SKYBRIDGE = 10       # a building (part) held above the ground: skybridge over a road, min_height / min_level
R_FLAT, R_GABLED, R_HIPPED, R_PYRAMIDAL = range(4)
INDOOR_CLS = ("service", "footway", "path", "steps", "corridor", "pedestrian", "platform")
R_LIFTED = 0x80       # roof byte flag: base above the ground (lifted over a road): draw an underside
P_LAMP, P_HM, P_LAMP_MW = 0, 1, 2   # P_LAMP_MW: 12 m motorway lamp (road kit lamp_motorway)
HOUSE_TYPES = {"house", "detached", "semidetached_house", "terrace", "bungalow"}
SHED_TYPES = {"garage", "garages", "shed", "carport", "roof", "hut", "kiosk", "toilets", "cabin"}
OFFICE_TYPES = {"office", "commercial", "retail", "hospital", "school", "university", "hotel", "public",
                "civic", "government", "supermarket", "kindergarten", "college", "train_station"}
ROOF_TAGS = {"flat": R_FLAT, "gabled": R_GABLED, "hipped": R_HIPPED, "pyramidal": R_PYRAMIDAL,
             "half-hipped": R_HIPPED, "gambrel": R_GABLED, "mansard": R_HIPPED, "saltbox": R_GABLED,
             "skillion": R_FLAT, "dome": R_FLAT, "round": R_FLAT, "onion": R_PYRAMIDAL}


def building_kind(t, area, h):
    b = t.get("building", "yes")
    if t.get("man_made") in ("storage_tank", "silo") or b in ("storage_tank", "silo"):
        return B_TANK
    if b == "greenhouse":
        return B_GREENHOUSE
    if b in ("church", "cathedral", "chapel") or t.get("amenity") == "place_of_worship":
        return B_CHURCH
    if b in HOUSE_TYPES or (b == "residential" and area < 250):
        return B_HOUSE
    if b in ("apartments", "residential", "dormitory"):
        return B_APARTMENTS
    if b in ("farm", "barn", "farm_auxiliary", "stable", "cowshed"):
        return B_FARM
    if b in SHED_TYPES:
        return B_SHED
    if b in INDUSTRIAL_TYPES or (area > 1500 and b == "yes"):
        return B_INDUSTRIAL
    if b in OFFICE_TYPES or h > 25:
        return B_OFFICE
    if b == "yes" and area < 60:
        return B_SHED
    if b == "yes" and area < 220:
        return B_HOUSE
    return B_GENERIC


def building_roof(t, kind):
    """(roof shape, roof height or None, total height tagged?) from the tags / Dutch defaults."""
    shape = ROOF_TAGS.get(t.get("roof:shape"))
    rh = parse_float(t.get("roof:height"))
    if rh is None and parse_float(t.get("roof:levels")):
        rh = parse_float(t.get("roof:levels")) * 2.6
    if shape is None:
        shape = R_GABLED if kind in (B_HOUSE, B_FARM, B_CHURCH) else R_FLAT
    return shape, rh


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
            h = 6.0 if b != "bungalow" else 3.2    # walls; the pitched roof goes on top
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

def tiles_of(g):
    """All tiles a geometry's bounding box touches."""
    x0, y0, x1, y1 = g.bounds
    return [(tx, ty) for tx in range(int(math.floor(x0 / TILE)), int(math.floor(x1 / TILE)) + 1)
            for ty in range(int(math.floor(y0 / TILE)), int(math.floor(y1 / TILE)) + 1)]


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
    """Indexed mesh in tile-local game coordinates. Vertices are shared between triangles of
    the same colour (normals are computed per face in the shader). Triangles added before
    mark_collision() are the walkable ground and double as its collision mesh."""
    def __init__(self):
        self.tris = []         # (k,3,3) E,N,Y arrays
        self.cols = []         # colour id per chunk
        self.palette = {}
        self.coll_tris = 0
        self.ntris = 0

    @property
    def n(self):
        return self.ntris * 3

    def add_tris3(self, t, colour):
        """t: (k,3,3) triangles as E,N,Y (any winding)."""
        t = np.asarray(t, np.float64)
        if not len(t):
            return
        a, b, d = t[:, 0], t[:, 1], t[:, 2]
        cross = (b[:, 0] - a[:, 0]) * (d[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (d[:, 0] - a[:, 0])
        flip = cross > 0                           # Godot front faces: clockwise seen from above
        t = t.copy()
        t[flip, 1], t[flip, 2] = d[flip], b[flip]
        cid = self.palette.setdefault(tuple(colour), len(self.palette))
        self.tris.append(t)
        self.cols.append(np.full(len(t), cid, np.int32))
        self.ntris += len(t)

    def add_polygon(self, poly, e0, n0, y, colour):
        if poly.is_empty or poly.area < 0.05:
            return
        try:
            tris = shapely.constrained_delaunay_triangles(poly)
        except shapely.errors.GEOSException:
            return
        c = tri_coords(shapely.get_parts(tris))
        if len(c):
            self.add_tris3(np.concatenate([c, np.full((len(c), 3, 1), y)], axis=2), colour)

    def add_quads(self, quads, e0, n0, y, colour):
        """quads: array (k, 4, 2|3) of E/N(/height) corners in order."""
        q = np.asarray(quads, np.float64)
        if not len(q):
            return
        if q.shape[2] == 2:
            q = np.concatenate([q, np.zeros(q.shape[:2] + (1,))], axis=2)
        q = q.copy()
        q[:, :, 2] += y
        self.add_tris3(np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]]), colour)

    def mark_collision(self):
        self.coll_tris = self.ntris

    def pack(self, e0, n0):
        if not self.tris:
            return struct.pack("<I", 0) + struct.pack("<I", 0), 0
        t = np.concatenate(self.tris).reshape(-1, 3)
        cid = np.repeat(np.concatenate(self.cols), 3)
        g = np.column_stack([t[:, 0] - e0, t[:, 2], -(t[:, 1] - n0)])
        key = np.column_stack([np.round(g * 500).astype(np.int64), cid])
        _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
        pos = g[first].astype(np.float32)
        pal = np.array(sorted(self.palette, key=self.palette.get), np.float32)
        col = pal[cid[first]]
        idx = inv.astype(np.uint32).ravel()
        return (struct.pack("<I", len(pos)) + pos.tobytes() + col.tobytes()
                + struct.pack("<I", len(idx)) + idx.tobytes()), self.coll_tris * 3


def tri_coords(tris):
    """(k,3,2) corner coordinates of an array of shapely triangles."""
    if not len(tris):
        return np.zeros((0, 3, 2))
    c = shapely.get_coordinates(tris)
    if len(c) != len(tris) * 4:          # not all plain triangles: do it the slow way
        out = [np.asarray(x.exterior.coords)[:3] for x in tris if len(x.exterior.coords) == 4]
        return np.asarray(out) if out else np.zeros((0, 3, 2))
    return c.reshape(-1, 4, 2)[:, :3]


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


def bend_radius(c, step=15.0):
    """(smallest radius over three points `step` apart, distance along the line where it is)."""
    s = cumdist(c)
    if len(c) < 3 or s[-1] < 2 * step + 1.0:
        return 1e9, 0.0
    q = np.arange(0.0, s[-1], step)
    P = np.column_stack([np.interp(q, s, c[:, 0]), np.interp(q, s, c[:, 1])])
    if len(P) < 3:
        return 1e9, 0.0
    a = np.linalg.norm(P[1:-1] - P[:-2], axis=1)
    b = np.linalg.norm(P[2:] - P[1:-1], axis=1)
    c2 = np.linalg.norm(P[2:] - P[:-2], axis=1)
    cross = np.abs((P[1:-1, 0] - P[:-2, 0]) * (P[2:, 1] - P[:-2, 1]) - (P[1:-1, 1] - P[:-2, 1]) * (P[2:, 0] - P[:-2, 0]))
    rad = np.where(cross > 1e-6, a * b * c2 / np.maximum(2 * cross, 1e-9), 1e9)
    k = int(np.argmin(rad))
    return float(rad[k]), float(q[k + 1])


def road_speed(t, cls):
    """Signed speed (km/h) from OSM, else the rulebook's normal speed for the class."""
    v = parse_float(t.get("maxspeed"))
    if v and 5 <= v <= 130:
        rules.log_counts[(cls, "speed", "osm")] += 1
        return v
    rules.log_counts[(cls, "speed", "defaulted")] += 1
    return rules.normal(cls, "speed", 50.0)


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


def aux_lane_dividers(tags, lanes):
    """Lane dividers (1 = leftmost) next to an acceleration/exit lane, from turn:lanes."""
    tl = tags.get("turn:lanes")
    if not tl:
        return set()
    parts = tl.split("|")
    if len(parts) != lanes or lanes < 2:
        return set()
    out = set()
    if any(x in parts[-1] for x in ("merge_to_left", "slight_right")) and "through" not in parts[-1]:
        out.add(lanes - 1)
    if any(x in parts[0] for x in ("merge_to_right", "slight_left")) and "through" not in parts[0]:
        out.add(1)
    return out


def cross2(a, b):
    return float(a[0] * b[1] - a[1] * b[0])


def _metres(v):
    """OSM length value ('4.2', '4.2 m', '13'6"') in metres, or None."""
    if not v:
        return None
    v = str(v).strip().lower().replace(",", ".")
    try:
        if "'" in v:
            ft, _, inch = v.partition("'")
            return float(ft) * 0.3048 + float(inch.strip('" ') or 0) * 0.0254
        return float(v.replace("m", "").strip())
    except ValueError:
        return None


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
        self.rail_kinds = []   # parallel to rails: "tram" or "rail" (clearance over it)
        self.rail_layers = []  # parallel to rails: its OSM layer (a tram on the bridge it shares with a road)
        self.buildings = []    # (Polygon, height, colour)
        self.turbines = []     # (E, N, height)
        self.signals = []      # (E, N) of highway=traffic_signals nodes (junction templates)
        self.trees_src = []    # polygons that get trees
        self.features = []     # port/industry objects for the port kit: {kind, geom, tags} (port.py)
        self.furniture = []    # road furniture sources for furniture.py: {kind, geom, tags}
        self.power_nodes = {}  # (round e, round n) -> tags of power=tower/pole nodes
        self.exits = []        # highway=motorway_junction nodes: (E, N, tags) - exit numbers + destinations
        self.tree_nodes = []   # natural=tree nodes: (E, N, tags)   (extracts from 2026-11-28 on)
        self.tree_rows = []    # natural=tree_row ways: LineString


def load_region(path):
    R = Region()
    t0 = time.time()
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for i, line in enumerate(f):
            o = json.loads(line)
            t = o["tags"]
            kind = o["t"]
            try:
                mm = t.get("man_made")
                if mm in ("crane", "chimney", "flare") and "building" not in t:
                    if kind == "n":
                        g = Point(*proj([o["c"]])[0])
                    elif kind == "a":
                        g = _poly_from_rings(o["rings"])
                    else:
                        g = LineString(proj(o["c"])) if len(o["c"]) >= 2 else None
                    if g is not None and not g.is_empty:
                        R.features.append({"kind": mm, "geom": g, "tags": t})
                    if kind != "a" or mm != "crane":
                        continue
                fk = _furniture_kind(t)
                if fk:
                    if kind == "n":
                        e_, n_ = proj([o["c"]])[0]
                        if fk in ("tower", "pole"):
                            R.power_nodes[(round(e_, 1), round(n_, 1))] = t
                        else:
                            R.furniture.append({"kind": fk, "geom": Point(e_, n_), "tags": t})
                    elif kind == "w" and len(o["c"]) >= 2:
                        R.furniture.append({"kind": fk, "geom": LineString(proj(o["c"])), "tags": t})
                    elif kind == "a":
                        g_ = _poly_from_rings(o["rings"])
                        if g_ is not None and not g_.is_empty:
                            R.furniture.append({"kind": fk, "geom": g_, "tags": t})
                if kind == "a":
                    _load_area(R, o, t)
                elif kind == "w":
                    if t.get("natural") == "tree_row" and len(o["c"]) >= 2:
                        R.tree_rows.append(LineString(proj(o["c"])))
                    _load_way(R, o, t)
                elif kind == "n":
                    if t.get("highway") == "traffic_signals":
                        R.signals.append(tuple(proj([o["c"]])[0]))
                    elif t.get("highway") == "motorway_junction":
                        e_, n_ = proj([o["c"]])[0]
                        R.exits.append((e_, n_, t))
                    elif t.get("natural") == "tree":
                        e_, n_ = proj([o["c"]])[0]
                        R.tree_nodes.append((e_, n_, t))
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


def _furniture_kind(t):
    """Kind of road-furniture source (tools/map/furniture.py) an OSM object is, or None."""
    b = t.get("barrier")
    if b in ("noise_barrier", "fence", "hedge", "cattle_grid") or t.get("wall") == "noise_barrier":
        return "noise_barrier" if t.get("wall") == "noise_barrier" else b
    pw = t.get("power")
    if pw in ("line", "minor_line", "tower", "pole"):
        return pw
    if t.get("man_made") == "windmill":
        return "windmill"
    am = t.get("amenity")
    if am in ("bench", "waste_basket", "post_box") or t.get("leisure") == "picnic_table":
        return am or "picnic_table"
    if am == "recycling" and t.get("recycling_type", "container") == "container":
        return "recycling"
    if t.get("man_made") == "flagpole":
        return "flagpole"
    hw = t.get("highway")
    if hw in ("bus_stop", "stop"):
        return hw
    return None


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
        # the whole outline: every outer ring minus the inner rings (courtyards with roads, water or
        # other buildings in them); buildings.resolve splits holes / parts into hole-free pieces
        if sum(1 for r in o["rings"] if r["o"]) == 1 and len(o["rings"]) == 1:
            if len(o["rings"][0]["c"]) < 4:
                return
            g = Polygon(proj(o["rings"][0]["c"]))
        else:
            g = _poly_from_rings(o["rings"])
        if g is None:
            return
        g = g.simplify(0.25)
        if not g.is_valid:
            g = shapely.make_valid(g)
        parts = [q for q in polys_of(g) if q.area >= 6]
        if not parts:
            return
        area = sum(q.area for q in parts)
        h, col = building_style(t, area, o["oid"])
        kind = building_kind(t, area, h)
        roof, rh = building_roof(t, kind)
        if rh is not None and t.get("height"):
            h = max(2.6, h - rh)                 # tagged height includes the roof
        lv = parse_float(t.get("building:levels"))
        levels = int(lv) if lv else max(1, int(round(h / 3.0)))
        if kind == B_GREENHOUSE:
            col = (0.70, 0.78, 0.80, 1.0)
        meta = buildings.meta_of(o["id"], t)
        for q in parts:
            R.buildings.append((shapely.orient_polygons(q), h, col, (kind, roof, min(levels, 60), rh, meta)))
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
        if hw in INDOOR_CLS and (t.get("indoor") == "yes" or t.get("location") == "indoor" or (
                parse_float(t.get("level"), 0.0) != 0.0 and t.get("bridge") in (None, "no")
                and t.get("tunnel") in (None, "no"))):
            return      # inside a building / on a parking deck or roof: not built (buildings.py)
        line = LineString(proj(o["c"]))
        if line.length < 0.5:
            return
        w, lanes, oneway = road_geometry(t, tuple(line.interpolate(0.5, normalized=True).coords[0]))
        R.roads.append({"line": line, "width": w, "lanes": lanes, "oneway": oneway, "cls": hw, "tags": t, "id": o["id"]})
        return
    rw = t.get("railway")
    if rw in ("rail", "light_rail", "tram", "narrow_gauge", "preserved") and t.get("tunnel") != "yes":
        R.rails.append(LineString(proj(o["c"])))
        R.rail_kinds.append("tram" if rw == "tram" else "rail")
        R.rail_layers.append(eff_layer(t))
        return
    ww = t.get("waterway")
    if ww in WATERWAY_WIDTH and t.get("tunnel") is None and t.get("layer", "0")[:1] != "-":
        w = parse_float(t.get("width"), WATERWAY_WIDTH[ww])
        R.waterlines.append((LineString(proj(o["c"])), min(max(w, 1.0), 60.0)))


# ---------------------------------------------------------------- build
class Builder:
    def __init__(self, R, terrain):
        """The whole preparation (stages "roads" + "place", see stages.py); build_map main runs the two
        stages itself so it can save a checkpoint after each."""
        self.stage_roads(R, terrain)
        self.stage_place()

    def stage_roads(self, R, terrain):
        """Stage "roads": road lines, heights, surfaces, junctions, swept paths, conform."""
        self.placement = report.reset()       # placement report (report.py hooks, checks.py table)
        self.P = getattr(R, "patches", None) or {"ways": {}, "ignore": []}
        self.R = R
        self.T = terrain
        print("Indexing + buffering geometry...", flush=True)
        t0 = time.time()
        self.water_geoms = R.water + [l.buffer(w / 2, quad_segs=2, cap_style="flat") for l, w in R.waterlines]
        self.water_tree = shapely.STRtree(self.water_geoms)
        self._water_levels()
        # junction template: roundabout rings as true circles (before the roads are densified)
        self.rings = junctions.snap_roundabouts(R.roads)
        self._link_roads()
        # motorway exit/entry templates: acceleration / exit lanes where OSM maps none
        self.ramps = junctions.ramps(R.roads)
        self._ground_profiles()
        if os.environ.get("NLMAP_DUMP_HEIGHTS"):     # debug: inputs of _compute_heights, offline re-runs
            import pickle
            with open(os.environ["NLMAP_DUMP_HEIGHTS"], "wb") as f:
                pickle.dump({"roads": R.roads, "rails": R.rails, "rail_kinds": getattr(R, "rail_kinds", None),
                             "P": self.P, "water_geoms": self.water_geoms,
                             "water_level": self.water_level, "buildings": R.buildings,
                             "building_parts": getattr(R, "building_parts", None)}, f, protocol=5)
        self._compute_heights()
        for i in getattr(self, "_opp", {}):
            r = R.roads[i]
            if self._offgrade(r, 0.5):
                r["pave"] = self._median_pave(i, r)
        self.road_polys = [self._road_polygon(r) for r in R.roads]
        bgtroads.surfaces(self, SLOW_CLS)       # ground roads the BGT knows: the real pavement
        self.bgt_surf = None                    # (the dissolved pavement is big: not kept / checkpointed)
        if getattr(R, "bgt", None) and R.bgt.get("roads"):
            R.bgt["roads"] = None
        # junction templates: rounded corners (added to the bigger road's surface), roundabout aprons
        self.junctions = junctions.find(R.roads, RANK, getattr(R, "signals", []))
        n_corners = junctions.corners(self.junctions, R.roads, self.road_polys, [b[0] for b in R.buildings])
        R.landuse["apron"] = junctions.aprons(self.rings, R.roads)
        if getattr(self, "bgt_spare", None):
            R.landuse["asphalt"] = list(R.landuse.get("asphalt", [])) + self.bgt_spare
        self.split_quads = junctions.splitters(self.junctions, R.roads, self.road_polys, GROUND_MARK)
        # swept path of the design semi through every truck turn; corners between main roads that it
        # can't make are paved out to its swept area (the result is reported by the checking pass)
        t0 = time.time()
        self.swept = swept.run(self, pave=True)
        print(f"  swept paths: {self.swept[1]} ({time.time() - t0:.0f}s)", flush=True)
        types = defaultdict(int)
        for J in self.junctions:
            types[J["type"]] += 1
            rules.log_counts[("junction", "type", J["type"])] += 1
        print(f"  junctions: {len(self.junctions)} ({dict(types)}), {n_corners} corners rounded, "
              f"{len(self.rings)} roundabouts made circular", flush=True)
        # junction areas (junctions.areas): the OSM nodes of one intersection as one box, after every
        # kerb / corner / swept-path change to road_polys
        t0 = time.time()
        self.jareas = junctions.areas(self.junctions, R.roads, self.road_polys)
        print(f"  junction areas: {len(self.jareas)} ({sum(1 for c in self.jareas if len(c['members']) > 1)} with "
              f"several nodes, {sum(len(c['internal']) for c in self.jareas)} inner connectors) "
              f"({time.time() - t0:.0f}s)", flush=True)
        self.road_tree = shapely.STRtree(self.road_polys)
        self.road_lines = np.array([LineString(r["c"]) if len(r["c"]) >= 2 else r["line"] for r in R.roads])
        self._blend_merges()          # needs road_polys + road_lines; before anything uses the heights
        # one surface per place (tools/map/surface.py): a draped road running onto a more important draped
        # road's surface takes that road's height, so markings, signs, the road graph and the drive space
        # (which all follow a road's own profile) agree with the ground that is drawn there
        self.road_prio = np.array([GROUP_PRIO[ROAD[r["cls"]][2]] * 10 + RANK.get(r["cls"], 0) for r in R.roads])
        t0 = time.time()
        n_conf = len(surface.conform(R.roads, self.road_polys, self.road_lines, self.road_prio,
                                     log=lambda m: print(m, flush=True)))
        rules.log_counts[("profile", "surface_conform", "roads")] += n_conf
        # the same among decks: a deck running onto a bigger deck (slip road joining a viaduct, two
        # carriageways merging on a flyover) takes its height there - ribbons simply overlapped, with a
        # step where the lane passes from one to the other
        # (motor roads only: path decks keep the heights the clearance rule gave them)
        dk = [i for i, r in enumerate(R.roads) if len(r.get("c", ())) >= 2 and r.get("elev") and r.get("H", 0) >= 0
              and r["cls"] not in SLOW_CLS and self.road_polys[i] is not None and not self.road_polys[i].is_empty]
        old_h = {i: R.roads[i]["h"].copy() for i in dk}

        def kink(r_, h_):
            """Worst change of height over 2 m + 2 m along the road (what the bump check measures)."""
            s_ = np.asarray(r_["s"], float)
            if s_[-1] < 6.0:
                return 0.0
            u = np.arange(0.0, s_[-1], 2.0)
            v = np.interp(u, s_, h_)
            return float(np.abs(v[2:] - 2 * v[1:-1] + v[:-2]).max()) if len(v) >= 3 else 0.0
        ch = surface.conform(R.roads, self.road_polys, self.road_lines, self.road_prio, draped=dk, equal=True,
                             log=lambda m: print(m.replace("surface", "decks"), flush=True))
        n_back = 0
        for i in ch:
            r_ = R.roads[i]
            # do no harm: a deck that would get a worse kink than it had keeps its own profile
            if kink(r_, r_["h"]) > max(kink(r_, old_h[i]), 0.2) + 0.1:
                r_["h"] = old_h[i]
                n_back += 1
            self._set_rel(r_)
        del old_h
        print(f"  decks: {len(ch) - n_back} follow the bigger deck they join, {n_back} kept their own profile "
              f"(the change would kink them)", flush=True)
        # ... and in tunnels: two roads in one tube (one real pavement, bgt_shared) have one floor
        tk = [i for i, r in enumerate(R.roads) if len(r.get("c", ())) >= 2 and r.get("H", 0) < 0
              and r["cls"] not in SLOW_CLS and "bgt_shared" in r and self.road_polys[i] is not None
              and not self.road_polys[i].is_empty]
        tk = sorted(set(tk) | {int(j) for i in tk for j in np.unique(R.roads[i]["bgt_shared"]) if j >= 0
                               and R.roads[int(j)].get("H", 0) < 0 and len(R.roads[int(j)].get("c", ())) >= 2})
        if tk:
            ch = surface.conform(R.roads, self.road_polys, self.road_lines, self.road_prio, draped=tk, equal=True,
                                 log=lambda m: print(m.replace("surface", "tunnels"), flush=True))
            for i in ch:
                self._set_rel(R.roads[i])
        rules.log_counts[("profile", "deck_conform", "roads")] += len(ch) - n_back
        self._decks_over_roads()
        trim_memory("after heights + surfaces")

    def stage_place(self):
        """Stage "place": drive space, buildings, markings, structures, furniture (everything placed on
        and beside the roads)."""
        R = self.R
        t0 = time.time()
        # drive space (tools/map/drivespace.py): nothing may be placed inside a road's drive space
        drivespace.stats.clear()
        self.ds = drivespace.DriveSpace(self)
        if os.environ.get("NLMAP_DUMP_BUILDINGS"):    # debug: offline replays of buildings.resolve
            buildings.dump(self, os.environ["NLMAP_DUMP_BUILDINGS"])
        # buildings vs roads / water / each other (tools/map/buildings.py): at ground level the road wins
        buildings.resolve(self)
        self.rail_polys = [l.buffer(1.7, quad_segs=1, cap_style="flat") for l in R.rails]
        self.rail_tree = shapely.STRtree(self.rail_polys) if self.rail_polys else None
        self.extra_tree = shapely.STRtree(R.land_extra) if R.land_extra else None
        self.lu_trees = {k: (v, shapely.STRtree(v)) for k, v in R.landuse.items()}
        self.trees_tree = shapely.STRtree(R.trees_src) if R.trees_src else None
        self._fit_buildings_under_bridges()
        self._building_roofs()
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
        self.marks_meta = defaultdict(list)      # parallel to marks_by_tile (checks.py): source of each chunk
        self.marks_wear = defaultdict(list)      # parallel to marks_by_tile: per quad wear 0..1 / patch shade < 0
        self.sign_spots = []
        self.mark_junctions = junctions.cluster_junctions(self.jareas, self.junctions, RANK, R.roads)
        jq = junctions.marks(self.mark_junctions, R.roads, self.road_polys, GROUND_MARK, self.sign_spots,
                             [c["poly"] for c in self.jareas])
        # lane lines + arrows on junction approaches need the stop lines / give-way marks (lanemarks.py)
        self._approaches = lanemarks.approaches(self)
        self._build_markings()
        aq, ao = lanemarks.arrows(self, self._approaches, GROUND_MARK)
        if len(aq):
            cen = aq[:, :, :2].mean(axis=1)
            tx = np.floor(cen[:, 0] / TILE).astype(int)
            ty = np.floor(cen[:, 1] / TILE).astype(int)
            for k in set(zip(tx.tolist(), ty.tolist())):
                sel = (tx == k[0]) & (ty == k[1])
                self.marks_by_tile[k].append(aq[sel])
                self.marks_meta[k].append(("arrow", ao[sel]))
                self.marks_wear[k].append(np.array([lanemarks.wear_of(R.roads[x]) for x in ao[sel]], np.float32))
        # guide lines through big / double-turn signalised junctions (lanemarks.guides)
        gq_, go_ = lanemarks.guides(self, GROUND_MARK)
        if len(gq_):
            cen = gq_[:, :, :2].mean(axis=1)
            tx = np.floor(cen[:, 0] / TILE).astype(int)
            ty = np.floor(cen[:, 1] / TILE).astype(int)
            for k in set(zip(tx.tolist(), ty.tolist())):
                sel = (tx == k[0]) & (ty == k[1])
                self.marks_by_tile[k].append(gq_[sel])
                self.marks_meta[k].append(("guide", go_[sel]))
                self.marks_wear[k].append(np.array([lanemarks.wear_of(R.roads[x]) for x in go_[sel]], np.float32))
        # worn asphalt: repair patches (drawn under the paint; marks_meta "patch" so the checks skip them)
        pq, pc = lanemarks.patches(self, GROUND_MARK)
        if len(pq):
            cen = pq[:, :, :2].mean(axis=1)
            tx = np.floor(cen[:, 0] / TILE).astype(int)
            ty = np.floor(cen[:, 1] / TILE).astype(int)
            for k in set(zip(tx.tolist(), ty.tolist())):
                sel = (tx == k[0]) & (ty == k[1])
                self.marks_by_tile[k].append(pq[sel])
                self.marks_meta[k].append(("patch",))
                self.marks_wear[k].append(pc[sel])
        if len(jq):
            cen = jq[:, :, :2].mean(axis=1)
            tx = np.floor(cen[:, 0] / TILE).astype(int)
            ty = np.floor(cen[:, 1] / TILE).astype(int)
            # wear: the road of each mark from its sign spot (q0 = first quad of each approach)
            q0s = np.array([sp.get("q0", 0) for sp in self.sign_spots]) if self.sign_spots else np.zeros(1, int)
            spot_of = np.clip(np.searchsorted(q0s, np.arange(len(jq)), side="right") - 1, 0, max(0, len(q0s) - 1))
            jw = np.array([lanemarks.wear_of(R.roads[self.sign_spots[x]["road"]]) if self.sign_spots else 0.2
                           for x in spot_of], np.float32)
            for k in set(zip(tx.tolist(), ty.tolist())):
                self.marks_by_tile[k].append(jq[(tx == k[0]) & (ty == k[1])])
                self.marks_meta[k].append(("junction", np.nonzero((tx == k[0]) & (ty == k[1]))[0]))
                self.marks_wear[k].append(jw[(tx == k[0]) & (ty == k[1])])
        if os.environ.get("NLMAP_DUMP_JUNCTIONS"):     # debug: junctions + areas + surfaces, offline probing
            import pickle
            with open(os.environ["NLMAP_DUMP_JUNCTIONS"], "wb") as f:
                pickle.dump({"roads": [{k: r[k] for k in ("c", "s", "h", "cls", "tags", "oneway", "width", "lanes",
                                                          "elev", "H", "id", "line") if k in r} for r in R.roads],
                             "polys": self.road_polys, "junctions": self.junctions, "rank": RANK}, f, protocol=5)
        gq = junctions.gores(self.ramps, R.roads, GROUND_MARK, self._shoulder_profile)
        n_gore = len(gq)                         # gq = gore hatching, then splitter islands
        if len(self.split_quads):
            gq = np.concatenate([gq, self.split_quads]) if len(gq) else self.split_quads
        if len(gq):
            cen = gq[:, :, :2].mean(axis=1)
            tx = np.floor(cen[:, 0] / TILE).astype(int)
            ty = np.floor(cen[:, 1] / TILE).astype(int)
            for k in set(zip(tx.tolist(), ty.tolist())):
                self.marks_by_tile[k].append(gq[(tx == k[0]) & (ty == k[1])])
                self.marks_meta[k].append(("gore", np.nonzero((tx == k[0]) & (ty == k[1]))[0], n_gore))
                self.marks_wear[k].append(np.full(int(((tx == k[0]) & (ty == k[1])).sum()), 0.45, np.float32))
        print(f"  ramps: {sum(1 for f in self.ramps if f[3] == 'entry')} entries, "
              f"{sum(1 for f in self.ramps if f[3] == 'exit')} exits, "
              f"{sum(1 for r in R.roads if r.get('aux'))} main pieces with an added lane", flush=True)
        self.elev_by_tile = defaultdict(lambda: {"flat": [], "lit": [], "coll": []})
        self.kit_by_tile = defaultdict(list)      # infra kit part instances (tile section 11)
        self.texts_by_tile = defaultdict(list)    # sign text rows (tile section 12, furniture.Placer.label)
        self.cut_by_tile = defaultdict(list)     # ground cut away under ramps/troughs
        self.low_by_tile = defaultdict(list)     # (road, quad): ground parts of roads with structure parts, draped
        self.cover_clip = defaultdict(list)      # road -> tunnel footprints its ground surface stops at
        self.fit_by_tile = defaultdict(list)     # banks: (strip, P0, P1, z0, z1) the terrain is fitted to
        self._build_elevated()
        self._build_guardrails()
        self.props_by_tile = defaultdict(list)
        self._build_props()
        import port
        port.build(self)
        import furniture
        furniture.build(self)
        drivespace.report()
        if hasattr(self, "bgt_rows"):
            print(f"  BGT piers: {self.bgt_rows[0]:,} deck roads inside a BGT deck outline, {self.bgt_rows[1]:,} real "
                  f"pier rows used (others: no piers, single spans)", flush=True)
        if os.environ.get("NLMAP_DUMP_ROADS"):       # debug: roads + surfaces for offline probing
            # (tools/audit/probe_point.py; NLMAP_DUMP_TILES = "tx0,ty0,tx1,ty1;..." keeps only the roads in
            # those tiles: the whole map doesn't fit in memory next to the prepared region in the cloud)
            import pickle
            sel = list(range(len(R.roads)))
            tiles_ = None
            if os.environ.get("NLMAP_DUMP_TILES"):
                tiles_ = set()
                boxes = []
                for part in os.environ["NLMAP_DUMP_TILES"].split(";"):
                    x0, y0, x1, y1 = (int(v) for v in part.split(","))
                    boxes.append(box(x0 * TILE, y0 * TILE, (x1 + 1) * TILE, (y1 + 1) * TILE))
                    tiles_ |= {(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}
                sel = sorted(set(self.road_tree.query(np.array(boxes, dtype=object), predicate="intersects")[1].tolist()))
            keep_t = lambda d: {k: v for k, v in d.items() if tiles_ is None or k in tiles_}
            with open(os.environ["NLMAP_DUMP_ROADS"], "wb") as f:
                pickle.dump({"roads": [dict({k: R.roads[i][k] for k in ("c", "s", "h", "cls", "tags", "oneway", "pred",
                                                                        "succ", "H", "elev", "width", "lanes", "rel",
                                                                        "built", "g", "gd", "id") if k in R.roads[i]},
                                            idx=i) for i in sel],
                             "polys": [self.road_polys[i] for i in sel],
                             "fit": {k: [(Polygon(np.asarray(f[:8]).reshape(4, 2)), f[0:2], f[2:4], f[8], f[9])
                                         for f in v] for k, v in keep_t(self.fit_by_tile).items()},
                             "cut": keep_t(self.cut_by_tile), "low": keep_t(self.low_by_tile),
                             "clip": {i: self.cover_clip[i] for i in sel if i in self.cover_clip}}, f, protocol=5)
        del self.ds                    # (rebuilt by drivespace.get(B) when needed later)
        trim_memory("after prep")
        print(f"  done ({time.time() - t0:.0f}s)", flush=True)

    # ---- terrain -------------------------------------------------------------------
    def _water_levels(self):
        """Water surface height per water polygon: rivers/harbours near NAP (tidal, ~0.3 m),
        small water (ditches, polder lakes) somewhat below its banks."""
        t0 = time.time()
        geoms = np.array(self.water_geoms, dtype=object)
        area = shapely.area(geoms)
        bnd = shapely.segmentize(shapely.boundary(geoms), 10.0)
        pts, gi = shapely.get_coordinates(bnd, return_index=True)
        hb = self.T.raster(pts[:, 0], pts[:, 1])
        order = np.argsort(gi, kind="stable")
        gi, hb = gi[order], hb[order]
        starts = np.searchsorted(gi, np.arange(len(geoms)))
        ends = np.searchsorted(gi, np.arange(len(geoms)), side="right")
        lv = np.full(len(geoms), WATER_NAP)
        for k in range(len(geoms)):
            if area[k] > BIG_WATER or ends[k] == starts[k]:
                continue
            lv[k] = float(np.clip(np.percentile(hb[starts[k]:ends[k]], 10) - 0.8, -7.0, WATER_NAP))
        self.water_level = lv
        self.water_area = area
        print(f"  water levels: {len(geoms):,} water areas, {(area > BIG_WATER).sum()} big "
              f"({time.time() - t0:.0f}s)", flush=True)

    def _ground_profiles(self):
        """g: smoothed AHN ground height along each road's (smoothed) centreline. Where the DTM
        has no measurement (under bridges, at abutments) the gap is bridged along the road from
        its measured samples, not from the nearest measured cell (often the ditch beside an
        embankment). The ends are pinned to one value per OSM node so connected roads meet."""
        from scipy.ndimage import gaussian_filter1d
        t0 = time.time()
        from scipy.ndimage import median_filter, uniform_filter1d
        roads = self.R.roads
        nkey = lambda p: (round(p[0], 2), round(p[1], 2))
        node_vals = defaultdict(list)
        # bridges, to know where the surface model (DSM) sees a deck above a road
        br = [i for i, r in enumerate(roads) if r["tags"].get("bridge") not in (None, "no")]
        br_ends = {i: (roads[i]["line"].coords[0], roads[i]["line"].coords[-1]) for i in br}

        def connected(i, j):
            a = roads[i]["line"].coords
            return any(math.dist(p, q) < 1.0 for p in (a[0], a[-1]) for q in br_ends[j])
        br_tree = shapely.STRtree([roads[i]["line"].buffer(roads[i]["width"] / 2 + 2.5, quad_segs=2) for i in br])
        br_layer = np.array([eff_layer(roads[i]["tags"]) for i in br])
        for idx_r, r in enumerate(roads):
            c = r["c"]
            if len(c) < 2:
                r["g"] = self.T.raster(c[:, 0], c[:, 1]) if len(c) else np.zeros(0)
                continue
            s = r["s"]
            total = s[-1]
            raw = self.T.raster(c[:, 0], c[:, 1])
            ok = self.T.measured(c[:, 0], c[:, 1])
            d = self.T.dsm_at(c[:, 0], c[:, 1])
            fin = np.isfinite(d)
            # on a bridge the surface model sees the deck: its ground is the ground below
            is_bridge = r["tags"].get("bridge") not in (None, "no")
            if fin.sum() >= 5 and not is_bridge and not patches.no_dsm(self.P, r["id"]):
                # The surface model sees the road itself on structures and embankments AHN didn't
                # classify as ground. Use it where it is smooth along the road (trees, vehicles and
                # lamp posts are not) and either no ground was measured or it is well above it.
                di = np.interp(s, s[fin], d[fin])
                dm = median_filter(di, size=9, mode="nearest")
                # roughness = how much the slope changes (a steady ramp is smooth, a tree is not)
                curv = np.abs(np.r_[0.0, di[:-2] - 2.0 * di[1:-1] + di[2:], 0.0])
                rough = uniform_filter1d(curv, 7, mode="nearest")
                solid = fin & (rough < 0.25)
                if solid.any():
                    my_layer = eff_layer(r["tags"])
                    pi, gi = br_tree.query(shapely.points(c[solid]), predicate="within")
                    sidx = np.nonzero(solid)[0]
                    for p_idx, j in zip(pi, gi):
                        if br[j] != idx_r and br_layer[j] > my_layer and not connected(idx_r, br[j]):
                            solid[sidx[p_idx]] = False       # a higher bridge overhead
                use_d = solid & (~ok | (dm - raw > 2.0))
                if use_d.any():
                    raw = raw.copy()
                    raw[use_d] = dm[use_d]
                    ok = ok | use_d
            if ok.sum() >= 2 and not ok.all():
                raw = np.interp(s, s[ok], raw[ok])
            if len(raw) >= 5:
                raw = median_filter(raw, size=5, mode="nearest")
            if total > 8.0:
                u = np.linspace(0.0, total, max(3, int(total / 2.0) + 1))
                g = np.interp(s, u, gaussian_filter1d(np.interp(u, s, raw), 7.0 / (u[1] - u[0]), mode="nearest"))
            else:
                g = raw.copy()
            r["g"] = g
        self._smooth_chains()
        for r in roads:
            if len(r["c"]) < 2:
                continue
            t = r["tags"]
            g = r["g"]
            struct_ = t.get("bridge") not in (None, "no") or t.get("tunnel") not in (None, "no")
            rank = RANK.get(r["cls"], 0)
            node_vals[nkey(r["line"].coords[0])].append((struct_, rank, g[0]))
            node_vals[nkey(r["line"].coords[-1])].append((struct_, rank, g[-1]))
        # at a bridge/tunnel end the at-grade road's ground counts, not the ground under the deck;
        # where a main road meets smaller ones, the main road's (smoothed) profile wins
        self.node_ground = {}
        for k, v in node_vals.items():
            at_grade = [(rk, x) for st, rk, x in v if not st] or [(rk, x) for _, rk, x in v]
            top = max(rk for rk, _ in at_grade)
            self.node_ground[k] = float(np.mean([x for rk, x in at_grade if rk == top]))
        for r in roads:
            if len(r["c"]) < 2:
                continue
            s, g = r["s"], r["g"]
            total = s[-1]
            p0 = self.node_ground[nkey(r["line"].coords[0])]
            p1 = self.node_ground[nkey(r["line"].coords[-1])]
            L = min(30.0, total * 0.5)
            r["g"] = g + (p0 - g[0]) * smoothstep(1.0 - s / L) + (p1 - g[-1]) * smoothstep(1.0 - (total - s) / L)
        print(f"  road ground profiles ({time.time() - t0:.0f}s)", flush=True)

    def _smooth_chains(self):
        """Main roads (one-way carriageways linked straight on, see _link_roads) are smoothed as
        one long profile: AHN dips at culverts and short bridges must not become bumps, and a
        motorway has no 0.5 m dips over 20 m. Chains break at bridges and tunnels."""
        from scipy.ndimage import median_filter, gaussian_filter1d
        roads = self.R.roads

        def plain(i):
            r = roads[i]
            t = r["tags"]
            return (len(r["c"]) >= 2 and r["cls"] in RANK and t.get("bridge") in (None, "no")
                    and t.get("tunnel") in (None, "no", "building_passage", "culvert"))
        done = set()
        n_chains = 0
        for i in range(len(roads)):
            if i in done or not plain(i):
                continue
            j, seen = i, {i}
            while roads[j].get("pred") is not None and roads[j]["pred"] not in seen and plain(roads[j]["pred"]):
                j = roads[j]["pred"]
                seen.add(j)
            chain = [j]
            while (roads[chain[-1]].get("succ") is not None and roads[chain[-1]]["succ"] not in chain
                   and plain(roads[chain[-1]]["succ"])):
                chain.append(roads[chain[-1]]["succ"])
            done.update(chain)
            off, S, G = 0.0, [], []
            for k in chain:
                S.append(roads[k]["s"] + off)
                G.append(roads[k]["g"])
                off += roads[k]["s"][-1]
            if off < 80.0:
                continue
            S = np.concatenate(S)
            G = np.concatenate(G)
            o = np.argsort(S, kind="stable")
            S, G = S[o], G[o]
            u = np.arange(0.0, off + 2.0, 2.0)
            p = np.interp(u, S, G)
            m = median_filter(p, size=31, mode="nearest")            # 62 m
            bad = np.abs(p - m) > 0.15
            p[bad] = m[bad]
            p = gaussian_filter1d(p, 12.0 / 2.0, mode="nearest")
            off = 0.0
            for k in chain:
                roads[k]["g"] = np.interp(roads[k]["s"] + off, u, p)
                off += roads[k]["s"][-1]
            n_chains += 1
        print(f"  main-road profiles smoothed as {n_chains} chains", flush=True)

    def _smooth_bends(self, r, c0, c):
        """Road rulebook: bends on main roads and slip roads get at least the minimum radius for
        their speed (rules.min_radius_for). Kinks in the mapped line are smoothed out with a wider
        filter, but the road may move at most max_shift metres from where it was mapped; real
        tight bends that would need more stay as they are and are listed."""
        cls = r["cls"]
        if len(c) < 8 or r["tags"].get("junction") == "roundabout":
            return c
        need = rules.min_radius_for(cls, road_speed(r["tags"], cls))
        if not need:
            return c
        rad, at = bend_radius(c)
        if rad >= need * 0.9:
            return c
        cap = float(rules.attr(cls, "max_shift", 1.0))
        best, best_rad = c, rad
        for sigma in (10.0, 15.0, 22.0, 30.0, 40.0):
            c2 = smooth_line(c0, sigma, pin=max(12.0, sigma * 1.5))
            if float(np.max(np.hypot(*(c2 - c0).T))) > cap:
                break
            r2, at2 = bend_radius(c2)
            if r2 > best_rad:
                best, best_rad, at = c2, r2, at2
            if r2 >= need * 0.9:
                break
        ss = cumdist(best)
        where = (float(np.interp(at, ss, best[:, 0])), float(np.interp(at, ss, best[:, 1])))
        if best is not c and best_rad >= need * 0.9:
            rules.note(cls, "curve_radius", "smoothed")
        elif best_rad >= need * 0.5:
            # most are real: junction connectors, polder-road corners (the mapped line is right)
            rules.note(cls, "curve_radius", "tighter than the rule, kept")
        else:
            rules.note(cls, "curve_radius", "far too tight, listed", where,
                       f"bend radius {best_rad:.0f} m, under half the rulebook minimum {need:.0f} m "
                       f"(mapping error? smoothing may move the road {cap:.1f} m at most)", r["id"])
        return best

    # ---- road chains + lane profiles ------------------------------------------
    def _link_roads(self):
        """Find the straight-on predecessor/successor of each one-way major road, so
        lane-count changes can be tapered and continuations don't cut markings."""
        roads = self.R.roads
        key = lambda p: (round(p[0] * 2), round(p[1] * 2))
        starts, ends = defaultdict(list), defaultdict(list)
        for i, r in enumerate(roads):
            r["pred"] = r["succ"] = None
            c0 = densify(r["line"].coords, 4.0)
            c = smooth_line(c0, 6.0 if r["cls"] in RANK else 4.0)
            c = self._smooth_bends(r, c0, c)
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
        # road ends at a junction (a third road meets or passes there; not driveways / paths): a lane count
        # change there is lanes turning off / coming in, not a lane that ends - no taper, no closing lane
        use = defaultdict(int)
        for r in roads:
            if ROAD[r["cls"]][2] == "path" or r["cls"] in ("service",) or len(r["c"]) < 2:
                continue
            co = r["line"].coords
            for q, p_ in enumerate(co):
                use[key(p_)] += 1 if q in (0, len(co) - 1) else 2
        for r in roads:
            if len(r["c"]) >= 2:
                co = r["line"].coords
                r["jn"] = (use[key(co[0])] >= 3, use[key(co[-1])] >= 3)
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
                r["n"] = vertex_normals(r["c"])
                r["s"] = cumdist(r["c"])
        self._separate_carriageways()
        self._merge_tapers()
        # the real pavement (BGT) decides where a carriageway lies and how wide it is (bgtroads.py)
        bgtroads.fit(self, eff_layer, RANK, SLOW_CLS)
        # one lane model (lanes.py): lane boundaries that carry on across joins; markings, checks, graph read it
        lanes.build(self)

    def _opposite_pairs(self, idx, roads):
        """For each one-way main carriageway (index into idx): per vertex, the distance to the
        nearest opposite-direction carriageway on its LEFT, and that road's left paved width there."""
        lines = [LineString(roads[i]["c"]) for i in idx]
        tree = shapely.STRtree(lines)
        out = {}
        for a, i in enumerate(idx):
            r = roads[i]
            c, n = r["c"], r["n"]
            u = np.column_stack([n[:, 1], -n[:, 0]])          # forward tangent (n is left normal)
            pts = shapely.points(c)
            d_best = np.full(len(c), np.inf)
            w_best = np.zeros(len(c))
            j_best = np.full(len(c), -1)
            s_best = np.zeros(len(c))
            for b in tree.query(LineString(c).buffer(40.0, quad_segs=1)):
                j = idx[b]
                if j == i:
                    continue
                o = roads[j]
                d = shapely.distance(pts, lines[b])
                sj = shapely.line_locate_point(lines[b], pts)
                kj = np.clip(np.searchsorted(o["s"], sj), 1, len(o["c"]) - 1)
                tj = o["c"][kj] - o["c"][kj - 1]
                tj = tj / np.maximum(np.hypot(tj[:, 0], tj[:, 1]), 1e-6)[:, None]
                opposite = (u * tj).sum(axis=1) < -0.85
                pj = np.column_stack([np.interp(sj, o["s"], o["c"][:, 0]), np.interp(sj, o["s"], o["c"][:, 1])])
                on_left = ((pj - c) * n).sum(axis=1) > 0.0
                ok = opposite & on_left & (d < d_best)
                if ok.any():
                    wl = o["half"] + self._shoulders(o)[0]
                    d_best[ok] = d[ok]
                    w_best[ok] = np.interp(sj[ok], o["s"], wl)
                    j_best[ok] = j
                    s_best[ok] = sj[ok]
            out[i] = (d_best, w_best, j_best, s_best)
        return out

    def _separate_carriageways(self):
        """OSM often draws the two halves of a dual carriageway closer together than their lanes
        need, so the paved areas overlapped and the edge lines in between were lost. Each one-way
        main carriageway moves right by half the shortfall to the opposite one on its left
        (both sides do this), keeping MEDIAN_GAP between the paved edges. Near the ends where the
        halves come together into one road the shift fades out. Road graph shapes (AI traffic)
        come from the same centrelines, so traffic lanes move with the roads."""
        from scipy.ndimage import gaussian_filter1d, maximum_filter1d
        roads = self.R.roads
        idx = [i for i, r in enumerate(roads) if r["cls"] in RANK and r["oneway"] and len(r["c"]) >= 3
               and not r["cls"].endswith("_link")
               and r["tags"].get("junction") not in ("roundabout", "circular")]
        pairs = self._opposite_pairs(idx, roads)
        idx_set = set(idx)
        shifts = {}
        moved, worst = 0, []
        for i in idx:
            r = roads[i]
            d, wj = pairs[i][:2]
            if not np.isfinite(d).any():
                continue
            wl = r["half"] + self._shoulders(r)[0]
            need = wl + wj + MEDIAN_GAP
            deficit = np.where(np.isfinite(d) & (d > 0.5), np.maximum(0.0, need - d), 0.0)
            if deficit.max() < 0.3:
                continue
            sh = np.minimum(deficit / 2.0, 4.0)
            sh = maximum_filter1d(sh, 7)
            sh = gaussian_filter1d(sh, 4.0, mode="nearest")
            shifts[i] = sh
        # Continuity: where two pieces of the same carriageway meet (pred/succ) both blend to
        # the same shift; at any other end (junction, where the halves join into one road,
        # slip roads attached) the shift fades to zero, so nothing tears apart.
        # Where a dual carriageway begins / ends at a single two-way road (the road splits into two
        # halves), each half starts in its own half of the two-way road: right edges in line (Jessie's
        # reports 2026-11-22_21-26-42 / 21-28-48: both halves started on the two-way road's centre line,
        # overlapping each other with edge lines running diagonally across the lanes).
        ends_at = defaultdict(list)
        for k, r in enumerate(roads):
            if r["cls"] in RANK and len(r["c"]) >= 2:
                co = r["line"].coords
                ends_at[(round(co[0][0], 1), round(co[0][1], 1))].append(k)
                ends_at[(round(co[-1][0], 1), round(co[-1][1], 1))].append(k)

        def split_target(i, at_end):
            r = roads[i]
            co = r["line"].coords
            key = (round(co[-1 if at_end else 0][0], 1), round(co[-1 if at_end else 0][1], 1))
            others = [k for k in ends_at.get(key, []) if k != i]
            two = [k for k in others if not roads[k]["oneway"] and not roads[k]["cls"].endswith("_link")]
            ones = [k for k in others if roads[k]["oneway"]]
            if len(two) != 1 or len(ones) != 1 or len(others) != 2:
                return None
            h2 = float(np.min(roads[two[0]]["half"])) if np.ndim(roads[two[0]]["half"]) else float(roads[two[0]]["half"])
            h1 = float(np.max(r["half"])) if np.ndim(r["half"]) else float(r["half"])
            return float(np.clip(h2 - h1, 0.0, 4.0))

        # Forks (2026-11-28, report 2026-11-28_13-57-33 "kink in road"): where a carriageway splits into
        # two carriageways (A15 -> Botlek bridge / tunnel) or two merge into one, the pieces have no
        # pred / succ, so each piece's shift faded to zero at the node and back in over 60 m: an S-bend
        # in every lane line. At a fork the parent keeps its shift up to the node and both branches start
        # (end) with the parent's shift; afterwards _fork_apart keeps the branches side by side.
        fork_parent, fork_keep, fork_pairs = {}, set(), []
        for key, lst in ends_at.items():
            E, S_ = [], []
            for k in lst:
                if k not in idx_set or roads[k]["tags"].get("oneway") == "-1":
                    continue
                co = roads[k]["line"].coords
                if (round(co[-1][0], 1), round(co[-1][1], 1)) == key:
                    E.append(k)
                if (round(co[0][0], 1), round(co[0][1], 1)) == key:
                    S_.append(k)
            if len(E) == 1 and len(S_) == 2:
                for k in S_:
                    fork_parent[(k, False)] = (E[0], True)
                fork_keep.add((E[0], True))
                fork_pairs.append((S_[0], S_[1], False))
            elif len(E) == 2 and len(S_) == 1:
                for k in E:
                    fork_parent[(k, True)] = (S_[0], False)
                fork_keep.add((S_[0], False))
                fork_pairs.append((E[0], E[1], True))

        def end_target(i, at_end):
            r = roads[i]
            j = r["succ"] if at_end else r["pred"]
            mine = shifts[i][-1 if at_end else 0] if i in shifts else 0.0
            if j is None and (i, at_end) in fork_keep:
                return mine
            if j is None and (i, at_end) in fork_parent:
                p_, pe_ = fork_parent[(i, at_end)]
                return float(shifts[p_][-1 if pe_ else 0]) if p_ in shifts else 0.0
            if j is None:
                st = split_target(i, at_end)
                return 0.0 if st is None else st
            theirs = shifts[j][0 if at_end else -1] if j in shifts else 0.0
            return 0.5 * (mine + theirs)
        targets = {}
        splits = {i for i in idx for e in (False, True) if (roads[i]["succ"] if e else roads[i]["pred"]) is None
                  and split_target(i, e)}
        for i in set(shifts) | splits | {k for k, _ in fork_parent} | {roads[i]["pred"] for i in shifts if roads[i]["pred"] is not None} \
                | {roads[i]["succ"] for i in shifts if roads[i]["succ"] is not None}:
            if i in idx_set:
                targets[i] = (end_target(i, False), end_target(i, True))
        for i, (t0, t1) in targets.items():
            r = roads[i]
            sh = shifts.get(i, np.zeros(len(r["c"])))
            s_, total = r["s"], r["s"][-1]
            L = min(60.0, total * 0.5)
            w0 = 1.0 - smoothstep(np.clip(s_ / L, 0.0, 1.0))
            w1 = 1.0 - smoothstep(np.clip((total - s_) / L, 0.0, 1.0))
            sh = sh + (t0 - sh[0]) * w0
            sh = sh + (t1 - sh[-1]) * w1
            if np.abs(sh).max() > 0.05:
                shifts[i] = sh
            else:
                shifts.pop(i, None)
        for i, sh in shifts.items():
            r = roads[i]
            moved += 1
            k = int(np.argmax(sh))
            worst.append((round(float(sh[k]), 1), r["cls"], r["tags"].get("ref", r["tags"].get("name", "")),
                          [round(float(x)) for x in r["c"][k]]))
        for i, sh in shifts.items():
            r = roads[i]
            r["shift"] = sh
            r["c"] = r["c"] - r["n"] * sh[:, None]
            r["n"] = vertex_normals(r["c"])
            r["s"] = cumdist(r["c"])
        n_fork = self._fork_apart(fork_pairs)
        self._opp = self._opposite_pairs(idx, roads)       # after moving: for median guardrails
        print(f"  carriageways: {len(splits)} halves start beside a two-way road's centre line (splits)", flush=True)
        print(f"  carriageways: {len(fork_pairs)} forks (a carriageway splitting in two / two merging) keep the parent's "
              f"shift at the node; {n_fork} pushed apart", flush=True)
        print(f"  carriageways: {moved} of {len(idx)} one-way main roads moved apart from the opposite side "
              f"(max {max([w[0] for w in worst], default=0)} m)", flush=True)
        for w in sorted(worst, reverse=True)[:8]:
            print("     ", w, flush=True)

    def _fork_apart(self, pairs):
        """Branches of a fork (a carriageway splitting in two / two merging: (a, b, at_end)) stay side by
        side: while their centre lines are closer than their lanes need (half + half) each moves away from
        the other by its share of the shortfall, from the node outwards."""
        roads = self.R.roads
        n_fork = 0
        for a, b, at_end in pairs:
            ra, rb = roads[a], roads[b]
            req = self._drive_half(ra) + self._drive_half(rb)
            moves = []
            for x, y in ((a, b), (b, a)):
                rx, ry = roads[x], roads[y]
                cx, sx = rx["c"], rx["s"]
                dist_node = (sx[-1] - sx) if at_end else sx
                ly = LineString(ry["c"])
                px = shapely.points(cx)
                d = shapely.distance(px, ly)
                sj = shapely.line_locate_point(ly, px)
                inside = ((sj > 0.5) & (sj < ry["s"][-1] - 0.5)) | (dist_node < 1.0)
                run = inside & (dist_node < 200.0)     # (further on the branches are roads of their own)
                deficit = np.where(run, np.maximum(0.0, req - d), 0.0)
                apart = np.nonzero(run & (d > 0.5))[0]
                if deficit.max() < 0.3 or not len(apart):
                    continue
                if len(deficit) >= 5:
                    from scipy.ndimage import gaussian_filter1d
                    deficit = np.maximum(deficit, gaussian_filter1d(deficit, 2.0, mode="nearest"))
                q = apart[np.argmin(dist_node[apart])]
                pj = np.array(ly.interpolate(float(sj[q])).coords[0])
                left = float((pj - cx[q]) @ rx["n"][q]) > 0.0      # the other branch is on my left
                moves.append((x, np.minimum(deficit * (self._drive_half(ry) / req), 6.0) * (1.0 if left else -1.0)))
            for x, fsh in moves:
                rx = roads[x]
                rx["shift"] = rx.get("shift", np.zeros(len(fsh))) + fsh
                rx["c"] = rx["c"] - rx["n"] * fsh[:, None]
                rx["n"] = vertex_normals(rx["c"])
                rx["s"] = cumdist(rx["c"])
            n_fork += bool(moves)
        return n_fork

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
                L = min(rules.normal(r["cls"], "gore_taper", 60.0), total * 0.6)
                x = (total - s) / L if at_end else s / L
                r["fade"] = np.minimum(r["fade"], 0.15 + 0.85 * smoothstep(x))

    def _drive_half(self, r):
        return r["lanes"] * r.get("lane_w", ROAD[r["cls"]][1]) / 2

    def _drive_half_profile(self, r):
        c = r["c"]
        if len(c) < 2:
            return np.zeros(len(c))
        s, total = r["s"], r["s"][-1]
        h = np.full(len(c), self._drive_half(r) if (r["cls"] in RANK and r["oneway"]) else r["width"] / 2)
        if not (r["cls"] in RANK and r["oneway"]):
            return h
        T = min(rules.normal(r["cls"], "lane_drop_taper", TAPER), total * 0.5)
        roads = self.R.roads
        # Only the wider of two joined pieces tapers, so widths match at the joint.
        jn = r.get("jn", (False, False))
        if r["pred"] is not None and not jn[0]:
            hp = self._drive_half(roads[r["pred"]])
            if hp < h[0]:
                h = hp + (h - hp) * smoothstep(s / T)
        if r["succ"] is not None and not jn[1]:
            hn = self._drive_half(roads[r["succ"]])
            if hn < self._drive_half(r):
                h = np.minimum(h, hn + (self._drive_half(r) - hn) * smoothstep((total - s) / T))
        return h

    def _shoulders(self, r):
        extra = max(0.0, r["width"] - r["lanes"] * r.get("lane_w", ROAD[r["cls"]][1]))
        if r["cls"] == "motorway":
            return 0.8, max(0.0, extra - 0.8)       # narrow left verge, hard shoulder right
        return extra / 2, extra / 2

    def _bend_widening(self, r):
        """Bend widening (bochtverbreding) on main carriageways and slip roads: a semi's trailer runs
        inside the tractor's path by about (wheelbase^2 + kingpin-axle^2) / 2R, so the inner side of a
        bend gets that much extra pavement (rulebook "bend_widening"). Per vertex, + = left side
        (left-hand bend), - = right side; None when nothing to add. Cached in r["bendw"]."""
        if "bendw" in r:
            return r["bendw"]
        BW = rules.data().get("bend_widening", {})
        c = r["c"]
        out = None
        if BW and len(c) >= 5 and r["cls"] in RANK:
            s = r["s"]
            step = 12.0
            q0 = np.clip(s - step, 0, s[-1])
            q1 = np.clip(s + step, 0, s[-1])
            A = np.c_[np.interp(q0, s, c[:, 0]), np.interp(q0, s, c[:, 1])]
            C = np.c_[np.interp(q1, s, c[:, 0]), np.interp(q1, s, c[:, 1])]
            a = np.linalg.norm(c - A, axis=1)
            b = np.linalg.norm(C - c, axis=1)
            cc = np.linalg.norm(C - A, axis=1)
            cross = (c[:, 0] - A[:, 0]) * (C[:, 1] - A[:, 1]) - (c[:, 1] - A[:, 1]) * (C[:, 0] - A[:, 0])
            rad = a * b * cc / np.maximum(2 * np.abs(cross), 1e-9)
            k = float(BW.get("factor", 36.0))
            w = np.where(rad < float(BW.get("below_radius", 200.0)), np.clip(k / np.maximum(rad, 1.0), 0.0,
                         float(BW.get("max", 1.5))), 0.0)
            w = np.where(w < 0.15, 0.0, w)
            # real bends only: not the kinks of short junction connectors (R < 25 m) and not within
            # 15 m of the road's ends (junction areas, where the pavement would spill over side roads)
            w = np.where((rad < float(BW.get("min_radius", 25.0))) | (s < 15.0) | (s > s[-1] - 15.0), 0.0, w)
            if w.any():
                left = cross > 0          # A -> c -> C turns counter-clockwise (east/north grid): left bend
                out = np.where(left, w, -w)
                rules.log_counts[(r["cls"], "bend_widening", "widened")] += 1
        r["bendw"] = out
        return out

    def _shoulder_profile(self, r):
        """Per-vertex (left, right) shoulder widths, blended into the neighbours'."""
        sl, sr = self._shoulders(r)
        n = len(r["c"])
        L, Rr = np.full(n, sl), np.full(n, sr)
        s, total = r["s"], r["s"][-1]
        T = min(rules.normal(r["cls"], "lane_drop_taper", TAPER), total * 0.5)
        roads = self.R.roads
        if r["pred"] is not None:
            pl, pr = self._shoulders(roads[r["pred"]])
            w = smoothstep(s / T)
            L, Rr = pl + (L - pl) * w, pr + (Rr - pr) * w
        bw = self._bend_widening(r)
        if bw is not None:
            L, Rr = L + np.maximum(bw, 0.0), Rr + np.maximum(-bw, 0.0)
        if r.get("aux"):
            # added acceleration / exit lane: the paved right side is at least that lane + 0.3 m
            aw = junctions.aux_profile(r, r.get("lane_w", ROAD[r["cls"]][1]), rules.normal(r["cls"], "lane_drop_taper", TAPER))
            Rr = np.where(aw > 0.0, np.maximum(Rr, aw + 0.3), Rr)
        if "bgt_lr" in r and r["cls"] in RANK and r["oneway"]:
            # the real pavement edges (BGT): shoulder = edge - lanes, so (half + shoulder) x fade = edge
            f = np.maximum(r["fade"], 0.15)
            L = np.maximum(r["bgt_lr"][0] / f - r["half"], 0.0)
            Rr = np.maximum(r["bgt_lr"][1] / f - r["half"], 0.0)
        return L, Rr

    def _yoff(self, r):
        """Small render offset so overlapping elevated ribbons don't z-fight."""
        return GROUP_Y[ROAD[r["cls"]][2]] + 0.012 + 0.004 * RANK.get(r["cls"], 0)

    def _median_pave(self, i, r):
        """Extra left width that paves a narrow median of a structure (trough, viaduct, ramp)
        up to its middle when the opposite carriageway is a structure at the same height: two
        separate cuts left a 12 m high ground ridge between the halves of the Botlek tunnel
        approach, and moved-apart decks left a slot between them."""
        d, w, j, sj = self._opp[i]
        hh, sl = r["half"], self._shoulder_profile(r)[0]
        roads = self.R.roads
        out = np.zeros(len(r["c"]))
        for k in range(len(out)):
            if j[k] < 0 or not np.isfinite(d[k]):
                continue
            o = roads[j[k]]
            if not self._offgrade(o, 0.5):
                continue
            gap = d[k] - (hh[k] + sl[k]) - w[k]
            ho = float(np.interp(sj[k], o["s"], o["h"]))
            if 0.0 < gap < 14.0 and abs(ho - r["h"][k]) < 1.0:
                out[k] = gap / 2.0 + 0.1
        if out.any() and len(out) >= 3:
            from scipy.ndimage import maximum_filter1d, gaussian_filter1d
            out = gaussian_filter1d(maximum_filter1d(out, 5, mode="nearest"), 1.5, mode="nearest")
        return out

    def _edges(self, r):
        """Left/right road edges (E/N) and heights per vertex, with short straight
        extensions at joints so consecutive pieces meet without wedges."""
        c, n = r["c"], r["n"]
        if r["cls"] in RANK and r["oneway"]:
            sl, sr = self._shoulder_profile(r)
            hh, f = r["half"], r["fade"]
            if "pave" in r:
                sl = sl + r["pave"]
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
        if e1:
            left = np.vstack([left, left[-1:] + u1 * e1]); right = np.vstack([right, right[-1:] + u1 * e1])
        r["_ext"] = (bool(e0), bool(e1))
        return left, right, self._pad_ends(r, z)

    @staticmethod
    def _pad_ends(r, a):
        """Per-vertex values aligned with _edges() output (which may add a vertex at each end)."""
        e0, e1 = r.get("_ext", (False, False))
        if e0:
            a = np.r_[a[0], a]
        if e1:
            a = np.r_[a, a[-1]]
        return a

    def _road_polygon(self, r):
        c = r["c"]
        if len(c) < 2:
            return r["line"].buffer(r["width"] / 2, quad_segs=3)
        if not (r["cls"] in RANK and r["oneway"]) and not r["elev"]:
            # the smoothed centre line r["c"] (ends pinned to the OSM nodes), like the markings, the
            # heights and the road graph: the raw OSM line drifted up to 2 m from them in bends
            return LineString(c).buffer(r["width"] / 2, quad_segs=3, cap_style="round")
        left, right, _ = self._edges(r)
        return shapely.make_valid(Polygon(np.vstack([left, right[::-1]])))

    def _building_roofs(self):
        """Roof rectangle + ridge per building: R.buildings entries become (polygon, top y, colour,
        base y, style) with style = (kind, roof, levels, roof height, cx, cy, half length, half width,
        ridge angle in E/N). Pitched roofs need a footprint that is nearly its minimum rectangle;
        terraced houses (walls shared with neighbours) get the ridge across the shared walls."""
        blds = self.R.buildings
        if not blds:
            return
        polys = np.array([b[0] for b in blds], dtype=object)
        tree = shapely.STRtree(polys)
        shared = defaultdict(list)          # building -> unit directions of walls touching a neighbour
        ai, bj = tree.query(polys, predicate="dwithin", distance=0.4)
        pitched = {k for k, b in enumerate(blds) if b[4][1] != R_FLAT}
        group = list(range(len(blds)))      # terraces: houses sharing walls share one roof colour

        def find(x):
            while group[x] != x:
                group[x] = group[group[x]]
                x = group[x]
            return x
        for a, b in zip(ai, bj):
            if a == b or a not in pitched:
                continue
            x = polys[a].exterior.intersection(polys[b].buffer(0.4, quad_segs=1))
            for ln in getattr(x, "geoms", [x]):
                if ln.geom_type == "LineString" and ln.length > 2.0:
                    if b in pitched and blds[a][4][0] == blds[b][4][0]:
                        group[find(a)] = find(b)
                    c = np.asarray(ln.coords)
                    d = c[-1] - c[0]
                    nd = np.hypot(*d)
                    if nd > 1e-6:
                        shared[a].append((d / nd, ln.length))
        out, n_pitch = [], 0
        for k, (poly, top, col, base, st) in enumerate(blds):
            kind, roof, levels, rh = st[:4]
            bmeta = st[4] if len(st) > 4 and isinstance(st[4], dict) else {}
            lifted = "base_abs" in bmeta
            if lifted or "top_abs" in bmeta:
                roof = R_FLAT           # skybridges / decks: flat, with an underside (roof byte bit 0x80)
            rect = poly.minimum_rotated_rectangle
            rc = np.asarray(rect.exterior.coords)[:4]
            e1, e2 = rc[1] - rc[0], rc[2] - rc[1]
            l1, l2 = float(np.hypot(*e1)), float(np.hypot(*e2))
            cx, cy = rc.mean(axis=0)
            if l1 < 1e-3 or l2 < 1e-3:
                out.append((poly, top, col, base, (kind, R_FLAT, levels, 0.0, cx, cy, 0.0, 0.0, 0.0,
                                                   int(abs(cx) * 7 + abs(cy) * 13) & 255, bmeta.get("oid"))))
                continue
            # ridge along the long side, unless shared walls say otherwise (terraces)
            ax, hl, hw = (e1 / l1, l1 / 2, l2 / 2) if l1 >= l2 else (e2 / l2, l2 / 2, l1 / 2)
            if shared.get(k):
                acc = np.zeros(2)
                for d, w in shared[k]:
                    if d @ ax < 0:
                        d = -d
                    acc += d * w
                # shared walls run front to back: the ridge runs across them
                if abs(acc @ ax) > abs(acc[0] * -ax[1] + acc[1] * ax[0]):
                    ax, hl, hw = np.array([-ax[1], ax[0]]), hw, hl
            fill = poly.area / max(rect.area, 1e-6)
            limit = {B_HOUSE: 9.0, B_FARM: 16.0, B_CHURCH: 14.0}.get(kind, 9.0)
            if roof != R_FLAT and (fill < 0.82 or hw > limit or hw < 2.0):
                roof = R_FLAT
            if roof == R_GABLED and hl < hw * 1.05 and not shared.get(k):
                roof = R_PYRAMIDAL if kind != B_CHURCH else R_GABLED
            if roof != R_FLAT:
                if rh is None:
                    rh = hw * (1.25 if kind == B_CHURCH else (0.6 if kind == B_FARM else 0.85))
                rh = float(np.clip(rh, 1.2, 14.0))
                n_pitch += 1
            else:
                rh = 0.0
            ang = math.atan2(ax[1], ax[0])
            g = blds[find(k)][0].centroid
            gseed = (int(abs(g.x) * 7 + abs(g.y) * 13)) & 255
            out.append((poly, top, col, base, (kind, roof | (R_LIFTED if lifted else 0), levels, rh, cx, cy, hl, hw,
                                               ang, gseed, bmeta.get("oid"))))     # [10]: OSM id (map editor)
        self.R.buildings = out
        print(f"  building roofs: {n_pitch:,} pitched of {len(out):,}", flush=True)

    LAMP_REACH = 40.0       # m beside a carriageway searched for roads running alongside it
    LAMP_GAP = 12.0         # largest verge between two same-direction roads still counted as one cross-section

    def _lamp_offsets(self, i, r, edge, nrm, z, s, ss, off, lights_itself):
        """Offsets (m beyond road i's right edge) for motorway lamps at stations ss. Lamps stand outside the
        whole same-direction cross-section: where slip roads / parallel carriageways run alongside on the
        right (gap <= LAMP_GAP, same direction, one-way motor road, about the same height), the lamp moves
        beyond the outermost of them (it stood in the strip between them, or on the merged pavement:
        report 2026-12-12_16-39-54, A15 Rozenburg). NaN = leave it out (that outer road has lamps of its own)."""
        px = np.interp(ss, s, edge[:, 0])
        py = np.interp(ss, s, edge[:, 1])
        nx = np.interp(ss, s, nrm[:, 0])
        ny = np.interp(ss, s, nrm[:, 1])
        nl = np.maximum(np.hypot(nx, ny), 1e-6)
        nx, ny = nx / nl, ny / nl
        pz = np.interp(ss, s, z)
        tx, ty = -ny, nx                        # along road i (nrm points right: the tangent is nrm turned left)
        roads = self.R.roads
        out = np.full(len(ss), float(off))
        rays = shapely.linestrings(np.stack([np.column_stack([px, py]),
                                             np.column_stack([px + nx * self.LAMP_REACH,
                                                              py + ny * self.LAMP_REACH])], axis=1))
        ri, rj = self.road_tree.query(rays, predicate="intersects")
        hits = defaultdict(list)
        for a, j in zip(ri.tolist(), rj.tolist()):
            if j != i:
                hits[a].append(j)
        moved = dropped = 0
        for k, js in hits.items():
            spans = []
            for j in js:
                rj_ = roads[j]
                if not rj_["oneway"] or rj_["cls"] not in RANK and not rj_["cls"].endswith("_link"):
                    spans.append((self._ray_span(rays[k], j), False, j))
                    continue
                cj = np.asarray(rj_["c"])
                if len(cj) < 2:
                    continue
                d = np.hypot(cj[:, 0] - px[k], cj[:, 1] - py[k])
                m = int(np.argmin(d))
                a0, a1 = max(m - 1, 0), min(m + 1, len(cj) - 1)
                vx, vy = cj[a1, 0] - cj[a0, 0], cj[a1, 1] - cj[a0, 1]
                vl = math.hypot(vx, vy) or 1.0
                same = (vx * tx[k] + vy * ty[k]) / vl > 0.85
                hj = rj_.get("h")
                level = hj is None or abs(float(hj[m]) - float(pz[k])) < 2.0
                spans.append((self._ray_span(rays[k], j), same and level, j))
            outer, last = 0.0, None
            for (d0, d1), ok, j in sorted((sp for sp in spans if sp[0] is not None), key=lambda t: t[0][0]):
                if d0 > outer + self.LAMP_GAP:
                    break
                if not ok:
                    if d0 < outer + 0.5:        # another kind of road right at the edge: leave it to the clash tests
                        last = None
                    break
                if d1 > outer:
                    outer, last = d1, j
            if last is None:
                continue
            if lights_itself(last):
                out[k] = np.nan
                dropped += 1
            else:
                out[k] = outer + off
                moved += 1
        if moved or dropped:
            self._lamp_stats[0] += moved
            self._lamp_stats[1] += dropped
        return out

    def _ray_span(self, ray, j):
        """(start, end) distance along a ray where it lies on road j's surface, or None."""
        g = ray.intersection(self.road_polys[j])
        if g.is_empty:
            return None
        x0, y0 = ray.coords[0]
        pts = np.asarray(shapely.get_coordinates(g))
        if not len(pts):
            return None
        d = np.hypot(pts[:, 0] - x0, pts[:, 1] - y0)
        return float(d.min()), float(d.max())

    def _build_props(self):
        """Street furniture (tile section 10), entries (e, n, y, yaw, kind, value):
        lamp posts on the right of roads: where the official data (WKD verlichting, tag lit) says the
        road is lit every 32-36 m (lit=limited: 60 m), never where it says unlit; without data on urban
        tertiary-and-up/residential roads with 3+ buildings within 45 m. Hectometre posts: the real NWB
        hectopunten (R.hectopunten, value = hectometre number) on the right edge of the road they were
        matched to; without official data every 100 m on motorway carriageways. Never on structures,
        inside other roads or in buildings."""
        roads = self.R.roads
        bpolys = np.array([b[0] for b in self.R.buildings], dtype=object)
        btree = shapely.STRtree(bpolys) if len(bpolys) else None
        lamp_cls = {"primary", "secondary", "tertiary", "unclassified", "residential", "trunk",
                    "primary_link", "secondary_link", "tertiary_link", "living_street"}
        hecto = getattr(self.R, "hectopunten", None) or []
        hm_by_road = defaultdict(list)
        for e, n, v, side, ri in hecto:
            if ri >= 0:
                hm_by_road[ri].append((e, n, v, side))
        n_lamp = n_hm = 0
        self._lamp_stats = [0, 0]

        def lights_itself(j):
            """Road j gets lamp posts of its own (same rule as the loop below)."""
            rj = roads[j]
            lj = rj["tags"].get("lit")
            if rj["H"] != 0 or rj["tags"].get("junction") or lj in ("no", "disused"):
                return False
            return lj in ("yes", "limited") or rj["cls"] in lamp_cls

        def frame(r, side=-1):
            left, right, z = self._edges(r)
            e0, e1 = r.get("_ext", (False, False))
            nrm = r["n"]
            if e0:
                nrm = np.vstack([nrm[:1], nrm])
            if e1:
                nrm = np.vstack([nrm, nrm[-1:]])
            edge = right if side < 0 else left
            rel = self._pad_ends(r, r["rel"]) if self._offgrade(r) else np.zeros(len(z))
            seg = np.hypot(*np.diff(edge, axis=0).T)
            return edge, nrm * (1 if side > 0 else -1), z, rel, np.concatenate([[0.0], np.cumsum(seg)])

        def place(edge, nrm, z, rel, s, ss, off, kind, values=None, urban=False, struct=False):
            nonlocal n_lamp, n_hm
            px = np.interp(ss, s, edge[:, 0])
            py = np.interp(ss, s, edge[:, 1])
            nx = np.interp(ss, s, nrm[:, 0])
            ny = np.interp(ss, s, nrm[:, 1])
            nl = np.maximum(np.hypot(nx, ny), 1e-6)
            nx, ny = nx / nl, ny / nl
            pz = np.interp(ss, s, z)
            prel = np.interp(ss, s, rel)
            off = np.broadcast_to(np.asarray(off, dtype=float), px.shape)
            pos = np.column_stack([px + nx * off, py + ny * off])
            ok = np.abs(prel) < 0.3
            if struct:
                # on a viaduct / in a trough: on the parapet at the road edge, raised so the plate
                # shows above it (real hectometre plates are mounted on the barrier there)
                ok[:] = True
                pz = pz + 0.5
            pts = shapely.points(pos)
            pi, gi = self.road_tree.query(pts, predicate="within")
            ok[pi] = False
            if ok.any():
                # drive space: the post (+0.3 m) clear of other motor roads at its height
                kk = np.nonzero(ok)[0]
                hit = self.ds.clash_many(shapely.buffer(pts[kk], 0.3, quad_segs=2), pz[kk], pz[kk] + 3.0,
                                         owner=np.full(len(kk), i), kinds=(drivespace.MOTOR,))[0]
                if len(hit):
                    ok[kk[np.unique(hit)]] = False
                    drivespace.count("props", "dropped", int(len(np.unique(hit))))
            if btree is not None:
                bi, _ = btree.query(pts, predicate="dwithin", distance=0.6)
                ok[bi] = False
                if urban:
                    ci, _ = btree.query(pts, predicate="dwithin", distance=45.0)
                    ok &= np.bincount(ci, minlength=len(pts)) >= 3
            for k in np.nonzero(ok)[0]:
                yaw = math.atan2(-nx[k], ny[k])    # prop faces the road
                e, n = float(pos[k, 0]), float(pos[k, 1])
                v = float(values[k]) if values is not None else 0.0
                self.props_by_tile[tile_of(e, n)].append((e, n, float(pz[k]), yaw, kind, v))
                if kind == P_HM:
                    n_hm += 1
                else:
                    n_lamp += 1

        for i, r in enumerate(roads):
            cls = r["cls"]
            if len(r["c"]) < 2:
                continue
            if r["H"] != 0:
                # bridges / tunnels: hectometre posts on the parapet, no lamps (structures carry their own)
                if i in hm_by_road and r["H"] > 0:
                    for side in (-1, 1):
                        pts = [h for h in hm_by_road[i] if (h[3] or -1) == side or (r["oneway"] and side < 0)]
                        if not pts:
                            continue
                        edge, nrm, z, rel, s = frame(r, side)
                        if s[-1] < 2.0:
                            continue
                        el = LineString(edge)
                        ss = np.array([el.project(shapely.Point(h[0], h[1])) for h in pts])
                        place(edge, nrm, z, rel, s, ss, 0.2, P_HM, values=[h[2] for h in pts], struct=True)
                continue
            lit = r["tags"].get("lit")
            # hectometre posts
            if i in hm_by_road:
                for side in (-1, 1):
                    pts = [h for h in hm_by_road[i] if (h[3] or -1) == side or (r["oneway"] and side < 0)]
                    if not pts:
                        continue
                    edge, nrm, z, rel, s = frame(r, side)
                    if s[-1] < 2.0:
                        continue
                    el = LineString(edge)
                    ss = np.array([el.project(shapely.Point(h[0], h[1])) for h in pts])
                    vals = np.array([h[2] for h in pts])
                    on_built = np.abs(np.interp(ss, s, rel)) >= 0.3
                    if (~on_built).any():
                        place(edge, nrm, z, rel, s, ss[~on_built], 1.4, P_HM, values=list(vals[~on_built]))
                    if on_built.any():       # built ramp parts (walls / parapets): on the edge
                        place(edge, nrm, z, rel, s, ss[on_built], 0.2, P_HM, values=list(vals[on_built]),
                              struct=True)
            elif not hecto and cls == "motorway" and r["oneway"]:
                edge, nrm, z, rel, s = frame(r)
                if s[-1] >= 10.0:
                    ss = np.arange((r["id"] * 7.31) % 100.0, s[-1] - 2.0, 100.0)
                    place(edge, nrm, z, rel, s, ss, 1.4, P_HM)
            # lamp posts
            if r["tags"].get("junction") or lit in ("no", "disused"):
                continue
            if lit in ("yes", "limited") or cls in lamp_cls:
                edge, nrm, z, rel, s = frame(r)
                if s[-1] < 10.0:
                    continue
                step = 60.0 if lit == "limited" else (32.0 if cls not in ("residential", "living_street") else 36.0)
                if cls in ("motorway", "trunk"):
                    step = 45.0
                ss = np.arange((r["id"] * 7.31) % step, s[-1] - 2.0, step)
                if len(ss):
                    mw = cls in ("motorway", "trunk", "motorway_link", "trunk_link")
                    off = 1.4 if mw else 1.1
                    if mw and r["oneway"]:
                        off = self._lamp_offsets(i, r, edge, nrm, z, s, ss, off, lights_itself)
                        keep = ~np.isnan(off)
                        ss, off = ss[keep], off[keep]
                    if len(ss):
                        place(edge, nrm, z, rel, s, ss, off, P_LAMP_MW if mw else P_LAMP,
                              urban=lit not in ("yes", "limited"))
        print(f"  props: motorway lamps moved beyond a road alongside {self._lamp_stats[0]:,}, "
              f"left to that road's own lamps {self._lamp_stats[1]:,}", flush=True)
        print(f"  props: {n_lamp:,} lamp posts, {n_hm:,} hectometre posts"
              f"{' (official hectopunten)' if hecto else ''}", flush=True)

    def _fit_buildings_under_bridges(self):
        """Buildings stand on the terrain (base below the lowest corner). Buildings mapped
        under a viaduct are cut to fit below the deck (or dropped).
        R.buildings becomes (polygon, top y, colour, base y)."""
        roads = self.R.roads
        polys = np.array([b[0] for b in self.R.buildings], dtype=object)
        if not len(polys):
            return
        pts, gi = shapely.get_coordinates(shapely.get_exterior_ring(polys), return_index=True)
        hg = self.T.raster(pts[:, 0], pts[:, 1])
        n = len(polys)
        cnt = np.bincount(gi, minlength=n)
        mean = np.bincount(gi, weights=hg, minlength=n) / np.maximum(cnt, 1)
        mn = np.full(n, np.inf)
        np.minimum.at(mn, gi, hg)
        mn[~np.isfinite(mn)] = 0.0
        hits = defaultdict(list)
        bi, ri = self.road_tree.query(polys, predicate="intersects")
        for b_idx, r_idx in zip(bi, ri):
            if roads[r_idx]["elev"] and len(roads[r_idx]["rel"]) and roads[r_idx]["rel"].max() > 2.0:
                hits[b_idx].append(r_idx)
        kept, cut, dropped = [], 0, 0
        for k, (poly, h, col, style) in enumerate(self.R.buildings):
            base = float(mn[k]) - 0.3
            top = float(mean[k]) + h
            bm = style[4] if len(style) > 4 and isinstance(style[4], dict) else {}
            if "base_abs" in bm:          # lifted (buildings.resolve): over a road / min_height
                base = max(base, float(bm["base_abs"]))
                top = max(top, base + buildings.LIFT_MIN_H)
            if "top_abs" in bm:           # carries a road on its roof (buildings.resolve)
                top = min(top, float(bm["top_abs"]))
            if k in hits:
                c = poly.centroid
                deck = min(float(np.interp(self.road_lines[j].project(c), roads[j]["s"], roads[j]["h"]))
                           for j in hits[k])
                limit = deck - DECK_THICKNESS - 0.4
                if top > limit:
                    if limit - mean[k] < 2.5:
                        dropped += 1
                        continue
                    top = limit
                    cut += 1
                    style = (style[0], R_FLAT, style[2], None) + tuple(style[4:])
            kept.append((poly, top, col, base, style))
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
        if t.get("highway") in ("steps", "elevator"):
            # stairs climb between the levels they join (ramps at the steps' grade), never a flat deck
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
        for j, _on in self._stacked(i, line_tree):       # stacked along another road without crossing it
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
            # nothing mapped below (a viaduct over fields, or over the road it splits from),
            # but the surface model sees the deck well above the ground: still a structure
            c = r["c"]
            if len(c) >= 3:
                d = self.T.dsm_at(c[:, 0], c[:, 1])
                fin = np.isfinite(d)
                if fin.mean() > 0.5 and np.median(d[fin] - self.T.raster(c[fin, 0], c[fin, 1])) > 2.0:
                    return 5.8
            return 0.0
        if wlen > 30:
            return -14.0
        if r["cls"] in SLOW_CLS and r["cls"] != "track":
            # cycle / foot tunnel: free height + a light roof + cover below the ground (the clearance
            # rule then takes it deeper where the road above needs it), not a road tunnel's 8 m
            fn = rules.free_height(r["cls"])[0]
            dn = rules.deck_thickness(r["cls"])[0]
            cover = float(rules.data().get("clearance", {}).get("slow_tunnel_cover", 0.4))
            return -(fn + dn + cover) if (crosses_above or line.length > 60) else 0.0
        return -8.0 if (crosses_above or line.length > 60) else 0.0

    def _deck_profile(self, i, r, over_tree, over_geoms, over_layer):
        """Bridge deck height along the road from the AHN surface model (DSM), or None.
        Samples under a bridge on a higher layer are ignored (the DSM only sees the top deck).
        The deck is the lower envelope of what the DSM sees: trusses, arches, lift towers and
        raised spans stand above it. Its grade is limited like a road's."""
        c, g = r["c"], r["g"]
        if len(c) < 3:
            return None
        d = self.T.dsm_at(c[:, 0], c[:, 1])
        ok = np.isfinite(d) & (d > g - 2.0) & (d < g + 45.0)
        my_layer = eff_layer(r["tags"])
        pi, gi = over_tree.query(shapely.points(c), predicate="within")
        for p_idx, j in zip(pi, gi):
            if over_geoms[j] != i and over_layer[j] > my_layer:
                ok[p_idx] = False
        if ok.sum() < 3 or ok.mean() < 0.5:
            return None
        from scipy.ndimage import median_filter, gaussian_filter1d, percentile_filter
        s = r["s"]
        if r["tags"].get("bridge") == "movable":
            # lift / bascule spans may have been up when AHN was flown: a movable bridge is flat
            return np.full(len(s), float(np.percentile(d[ok], 10)))
        prof = np.interp(s, s[ok], d[ok])
        u = np.linspace(0.0, s[-1], max(3, int(s[-1] / 2.0) + 1))
        du = max(u[1] - u[0], 1e-3)
        pu = np.interp(u, s, prof)
        pu = percentile_filter(pu, 20, size=max(3, int(60.0 / du) | 1), mode="nearest")
        pu = median_filter(pu, size=max(3, int(20.0 / du) | 1), mode="nearest")
        pu = gaussian_filter1d(pu, 6.0 / du, mode="nearest")
        # grade limit (lower envelope: spikes come down, nothing is raised)
        gmax = max(grade_of(r["cls"]), 0.03) * 1.25 * du
        for k in range(1, len(pu)):
            pu[k] = min(pu[k], pu[k - 1] + gmax)
        for k in range(len(pu) - 2, -1, -1):
            pu[k] = min(pu[k], pu[k + 1] + gmax)
        out = np.interp(s, u, pu)
        # A deck doesn't sag below its lower end. On narrow decks (cycle bridges, one-lane
        # bridges) the 5 m DSM cells mostly see the road or water underneath, and the lower
        # envelope then follows that road down into its cutting (Aveling over the A15).
        # (Not the line between the ends: long ramps that only climb at one end are real.)
        ends = []
        for near in (s <= min(8.0, s[-1] * 0.2), s >= s[-1] - min(8.0, s[-1] * 0.2)):
            # the surface model at the end, trusted up to 1.5 m above the ground there (an
            # embankment), not higher (buildings and trees next to the bridge end)
            v = d[ok & near]
            ge = float(g[0] if near[0] else g[-1])
            e = float(np.median(v)) if len(v) else ge
            ends.append(max(ge, min(e, ge + 1.5)))
        floor = min(ends) - 0.5
        # Built after the AHN survey (A24 Blankenburgverbinding, new A16): the surface model
        # still sees the old ground, so the "deck" lies on the road it should cross. A deck
        # must clear every lower road it crosses; if it doesn't, fall back to the heuristic.
        line = r["line"]
        cl = LineString(c)
        # over water the surface model sees a deck that exists; a new bridge (Suurhoffbrug over
        # the Hartelkanaal) leaves only water (no returns) and banks there
        wi, wk = self.water_tree.query(shapely.points(c), predicate="within")
        wlen = sum(line.intersection(self.water_geoms[k]).length
                   for k in self.water_tree.query(line, predicate="intersects"))
        if wlen > 20.0 and len(wi) >= 3:
            dw = d[wi]
            seen = np.isfinite(dw) & (dw > np.asarray(self.water_level)[wk] + 1.0)
            if seen.mean() < 0.3:
                self._deck_unseen.append((r["tags"].get("ref") or r["tags"].get("name", ""), round(float(s[-1])),
                                          "water", round(float(wlen)), [round(float(x)) for x in c[wi[len(wi) // 2]]]))
                return None
        for j in self._line_tree.query(line, predicate="crosses"):
            r2 = self.R.roads[j]
            t2 = r2["tags"]
            if j == i or eff_layer(t2) >= my_layer or t2.get("tunnel") not in (None, "no"):
                continue
            # clearance a deck needs over that road: cycle/foot underpasses are low and are
            # often dug in a little (their own ground profile g is lower than the land beside)
            slow = t2.get("highway") in SLOW_CLS
            need = 2.0 if slow else 3.5
            x = line.intersection(r2["line"])
            l2 = LineString(r2["c"])
            for pt in getattr(x, "geoms", [x]):
                if pt.geom_type != "Point":
                    continue
                sk = cl.project(pt)
                dk = float(np.interp(sk, s, np.maximum(out, floor)))
                gk = float(np.interp(l2.project(pt), r2["s"], r2["g"]))
                # unseen = the surface model there sees the road below, not a deck over it
                # (a tight but real deck keeps its measured height)
                near = np.isfinite(d) & (np.abs(s - sk) < 6.0)
                dm = float(np.median(d[near])) if near.any() else gk
                if dk < gk + need and dm < gk + 1.5:
                    self._deck_unseen.append((r["tags"].get("ref") or r["tags"].get("name", ""), round(float(s[-1])),
                                              t2.get("highway"), round(dk - gk, 1), [round(pt.x), round(pt.y)]))
                    return None
        # the same for a road the deck runs above without crossing it (stacked, see _stacked)
        for j, on in self._stacked(i, self._line_tree):
            r2 = self.R.roads[j]
            if eff_layer(r2["tags"]) >= my_layer or r2["tags"].get("tunnel") not in (None, "no"):
                continue
            gk = np.interp(shapely.line_locate_point(LineString(r2["c"]), shapely.points(c[on])), r2["s"], r2["g"])
            dk = np.maximum(out, floor)[on]
            seen = d[on][np.isfinite(d[on])]
            if np.any(dk < gk + 3.5) and (not len(seen) or float(np.median(seen)) < float(np.mean(gk)) + 1.5):
                self._deck_unseen.append((r["tags"].get("ref") or r["tags"].get("name", ""), round(float(s[-1])),
                                          "stacked over " + str(r2["tags"].get("highway")), round(float((dk - gk).min()), 1),
                                          [round(float(x)) for x in c[on[len(on) // 2]]]))
                return None
        if np.any(out < floor - 0.5):
            self._deck_raised = getattr(self, "_deck_raised", [])
            k = int(np.argmin(out))
            self._deck_raised.append((r["tags"].get("highway", "?"), r["tags"].get("name", ""), round(float(s[-1])),
                                      round(float(floor - out[k]), 1), [round(float(x)) for x in c[k]]))
        return np.maximum(out, floor)

    SLOW = rules.SLOW

    def _stacked(self, i, line_tree):
        """Roads on another layer that structure i runs over / under without their centre lines crossing
        (audit finding 5: a busway under a viaduct alongside it, a service road below a deck, interchange
        stacks): [(road j, indices of i's centre-line vertices lying well inside j's carriageway)].
        Roads that meet i at a node are ramps of one junction, not a stack."""
        cache = self.__dict__.setdefault("_stack_cache", {})
        if i in cache:
            return cache[i]
        roads = self.R.roads
        r = roads[i]
        out = []
        t = r["tags"]
        if len(r.get("c", ())) >= 2 and (t.get("bridge") not in (None, "no") or t.get("tunnel") not in (None, "no")):
            li = eff_layer(t)
            ci = np.asarray(r["c"])
            ends_i = {(round(q[0], 1), round(q[1], 1)) for q in (r["line"].coords[0], r["line"].coords[-1])}
            for j in line_tree.query(r["line"], predicate="dwithin", distance=1.0):
                rj = roads[j]
                if j == i or len(rj.get("c", ())) < 2 or eff_layer(rj["tags"]) == li or r["line"].crosses(rj["line"]):
                    continue
                if ends_i & {(round(q[0], 1), round(q[1], 1)) for q in (rj["line"].coords[0], rj["line"].coords[-1])}:
                    continue
                d = shapely.distance(shapely.points(ci), LineString(rj["c"]))
                on = np.nonzero(d < max(rj["width"] / 2 - 1.0, 0.5))[0]
                if len(on) >= 2 and r["s"][on[-1]] - r["s"][on[0]] >= 8.0:
                    out.append((int(j), on))
        cache[i] = out
        return out

    def _tunnel_floors(self, H, gmembers, absval, deck, way_vids, way_s, G):
        """Tunnel floors from their portals. A tunnel used to lie flat at "lowest ground over it - 8 m"
        (- 14 m under water): a guess. What IS measured is the road at both mouths: the open approach in
        its trough (surface model), or the deck it runs on to. The A4 land tunnel (Ketheltunnel) comes out
        onto a viaduct at +5.5 m and into a trough at +2.6 m at the other end; the guess had it at -3.5 m,
        with a 9 m step over 20 m to the viaduct and a 300 m trough dug 5 m too deep.
        Per tunnel (connected tunnel ways): portal height P at every end where an open road carries on;
        inside, the floor runs between the portals (by distance along the tunnel), but stays TUNNEL_COVER
        under the land above and under the old depth where the tunnel lies under water, and never
        steeper than its class's grade. Returns {road: floor profile along its centre line} (like the
        measured decks; a tunnel without a portal in the map keeps the flat guess)."""
        roads = self.R.roads
        ends_of = defaultdict(list)
        for i, ids in enumerate(way_vids):
            if len(ids) >= 2 and len(roads[i].get("c", ())) >= 2:
                ends_of[ids[0]].append((i, 0))
                ends_of[ids[-1]].append((i, -1))
        toff = {}
        n_t = 0
        moved = []
        for members in gmembers:
            if H[members[0]] >= 0 or all(roads[m]["cls"] in SLOW_CLS for m in members):
                continue
            mset = set(members)
            nb = defaultdict(list)
            vs = set()
            for m in members:
                ids, sd = way_vids[m], way_s[m]
                gr = max(grade_of(roads[m]["cls"]), 0.03)
                vs.update(ids)
                for a_, b_, L in zip(ids[:-1], ids[1:], np.diff(sd)):
                    nb[a_].append((b_, float(L), gr))
                    nb[b_].append((a_, float(L), gr))
            portals = {}
            for v in vs:
                for j, e_ in ends_of.get(v, ()):
                    if j in mset or roads[j]["cls"] in SLOW_CLS or H[j] < 0:
                        continue
                    rj = roads[j]
                    if H[j] > 0:
                        pv = float(deck[j][e_]) if j in deck else float(absval.get(j, G[v]))
                    else:
                        dist = rj["s"] if e_ == 0 else rj["s"][-1] - rj["s"]
                        far = min(24.0, float(rj["s"][-1]))
                        sel = (dist >= min(4.0, far / 2)) & (dist <= far)
                        pv = float(np.min(rj["g"][sel])) if sel.any() else float(G[v])
                        if self.T.dsm is not None and sel.any():
                            d = self.T.dsm_at(rj["c"][sel, 0], rj["c"][sel, 1])
                            d = d[np.isfinite(d)]
                            if len(d) >= 2:
                                pv = min(pv, float(np.percentile(d, 20)))
                    portals[v] = min(portals.get(v, 1e9), pv)
            if not portals:
                continue                # (cut off by the edge of the map: the old flat guess)

            def spread(src):
                # {vertex: value} -> lowest of value + grade x distance over the tunnel's own graph
                best = dict(src)
                heap = [(x, v) for v, x in src.items()]
                heapq.heapify(heap)
                while heap:
                    x, v = heapq.heappop(heap)
                    if x != best.get(v):
                        continue
                    for u, L, gr in nb[v]:
                        nx_ = x + L * gr
                        if nx_ < best.get(u, 1e18):
                            best[u] = nx_
                            heapq.heappush(heap, (nx_, u))
                return best

            def dists(v0):
                best = {v0: 0.0}
                heap = [(0.0, v0)]
                while heap:
                    x, v = heapq.heappop(heap)
                    if x != best.get(v):
                        continue
                    for u, L, _ in nb[v]:
                        if x + L < best.get(u, 1e18):
                            best[u] = x + L
                            heapq.heappush(heap, (x + L, u))
                return best
            num = defaultdict(float)
            den = defaultdict(float)
            exact = {}
            for pv_, P in portals.items():
                for v, d in dists(pv_).items():
                    if d < 0.5:
                        exact[v] = min(exact.get(v, 1e9), P)
                    else:
                        num[v] += P / d
                        den[v] += 1.0 / d
            vl = sorted(vs)
            wet = set()
            if any(H[m] <= -14 for m in members) and self.water_tree is not None:
                pts = shapely.points(np.array([self._vxy[v] for v in vl]))
                wet = {vl[k] for k in self.water_tree.query(pts, predicate="within")[0].tolist()}
                if not wet:             # (water mapped differently: every vertex of the under-water ways)
                    wet = {v for m in members if H[m] <= -14 for v in way_vids[m]}
            base = absval[members[0]]
            # the land over each vertex: the lowest of the way's own ground profile half way to its
            # neighbours (OSM vertices are far apart in a tunnel; the land between them may dip)
            land = {}
            for m in members:
                rm = roads[m]
                if len(rm.get("g", ())) != len(rm["s"]) or len(rm["s"]) < 2:
                    continue
                f = rm["s"] / max(rm["s"][-1], 1e-6) * way_s[m][-1]
                ws = np.asarray(way_s[m], float)
                mid = np.r_[-1e9, (ws[1:] + ws[:-1]) / 2, 1e9]
                for k_, v in enumerate(way_vids[m]):
                    sel = (f >= mid[k_]) & (f <= mid[k_ + 1])
                    if sel.any():
                        land[v] = min(land.get(v, 1e9), float(rm["g"][sel].min()))
            cand = {}
            for v in vl:
                x = exact[v] if v in exact else (num[v] / den[v] if den[v] > 0 else base)
                if v not in exact:      # (a mouth is open: no land over it)
                    x = min(x, min(float(G[v]), land.get(v, 1e9)) - TUNNEL_COVER)
                if v in wet:
                    x = min(x, base)
                cand[v] = x
            fl = spread(cand)
            for m in members:
                rm = roads[m]
                if len(rm["c"]) < 2:
                    continue
                f = rm["s"] / max(rm["s"][-1], 1e-6) * way_s[m][-1]
                toff[m] = np.interp(f, way_s[m], [fl[v] for v in way_vids[m]])
            n_t += 1
            hi = max(fl[v] - base for v in vl)
            lo = min(fl[v] - base for v in vl)
            if max(hi, -lo) > 1.5:
                m0 = max(members, key=lambda m: roads[m]["line"].length)
                moved.append((roads[m0]["tags"].get("tunnel:name") or roads[m0]["tags"].get("name")
                              or roads[m0]["tags"].get("ref") or roads[m0]["cls"], round(lo, 1), round(hi, 1),
                              [round(float(x)) for x in roads[m0]["c"][len(roads[m0]["c"]) // 2]]))
        if n_t:
            print(f"  tunnels: {n_t} tunnel floors run between their portals (measured), {len(moved)} more than "
                  f"1.5 m off the old flat guess", flush=True)
            for x in sorted(moved, key=lambda x: -max(abs(x[1]), abs(x[2])))[:25]:
                print("     ", x, flush=True)
        return toff

    def _rail_height(self, rail, pt):
        """Height of a railway where a bridge crosses it. Under the deck the bare-earth model has a hole,
        filled from the cells around it - the bridge's own embankments, metres above the track (a tram
        line in an underpass "at" +3.6 pushed four A20 decks 4 m up). The track is level over such a
        distance: its height = the measured ground along the rail on both sides of the hole."""
        T = self.T
        s0 = float(rail.project(pt))
        ss = np.arange(max(0.0, s0 - 80.0), min(float(rail.length), s0 + 80.0) + 1e-6, 2.5)
        if len(ss) >= 2:
            P = shapely.get_coordinates(shapely.line_interpolate_point(rail, ss))
            m = T.measured(P[:, 0], P[:, 1])
            if int(m.sum()) >= 2:
                return float(np.interp(s0, ss[m], T.raster(P[m, 0], P[m, 1])))
        return float(T.raster(np.array([pt.x]), np.array([pt.y]))[0])

    def _level_crossings(self, line_tree, rail_tree):
        """Every point where two roads at different layers cross, or a road on a bridge crosses a
        railway: (upper road, lower road or -1 for rail, (e, n), s on upper, s on lower,
        minimum and normal clearance between the two surfaces in metres, by the road rulebook)."""
        roads = self.R.roads
        out = []
        self._rail_h = {}
        cls_ = [LineString(r["c"]) if len(r["c"]) >= 2 else r["line"] for r in roads]
        layer = [eff_layer(r["tags"]) for r in roads]
        crossed = set()
        n_stack = 0
        for i, r in enumerate(roads):
            if len(r["c"]) < 2:
                continue
            for j in line_tree.query(r["line"], predicate="crosses"):
                if j <= i or len(roads[j]["c"]) < 2 or layer[i] == layer[j]:
                    continue
                iu, jl = (i, j) if layer[i] > layer[j] else (j, i)
                x = roads[iu]["line"].intersection(roads[jl]["line"])
                for pt in getattr(x, "geoms", [x]):
                    if pt.geom_type != "Point":
                        continue
                    # free height for the road below (a signed maxheight wins) + deck thickness
                    mh = _metres(roads[jl]["tags"].get("maxheight"))
                    nn, nm = rules.clearance(roads[iu]["cls"], roads[jl]["cls"], mh)
                    out.append((iu, jl, (pt.x, pt.y), cls_[iu].project(pt), cls_[jl].project(pt), nm, nn))
            for j, on in self._stacked(i, line_tree):
                if (min(i, j), max(i, j)) in crossed:
                    continue
                crossed.add((min(i, j), max(i, j)))
                iu, jl = (i, j) if layer[i] > layer[j] else (j, i)
                mh = _metres(roads[jl]["tags"].get("maxheight"))
                nn, nm = rules.clearance(roads[iu]["cls"], roads[jl]["cls"], mh)
                ci = np.asarray(r["c"])
                for k in sorted({int(on[0]), int(on[len(on) // 2]), int(on[-1])}):
                    pt = shapely.Point(ci[k])
                    out.append((iu, jl, (pt.x, pt.y), cls_[iu].project(pt), cls_[jl].project(pt), nm, nn))
                    n_stack += 1
            if rail_tree is not None and layer[i] > 0:
                rlay = getattr(self.R, "rail_layers", None)
                for k in rail_tree.query(r["line"], predicate="crosses"):
                    if rlay and k < len(rlay) and rlay[k] >= layer[i]:
                        continue        # the track lies on this deck (a tram on the road's bridge)
                    x = r["line"].intersection(self.R.rails[k])
                    kinds = getattr(self.R, "rail_kinds", None)
                    rk = kinds[k] if kinds and k < len(kinds) else "rail"
                    for pt in getattr(x, "geoms", [x]):
                        if pt.geom_type == "Point":
                            nn, nm = rules.clearance(r["cls"], rk)
                            out.append((i, -1, (pt.x, pt.y), cls_[i].project(pt), 0.0, nm, nn))
                            self._rail_h[(pt.x, pt.y)] = self._rail_height(self.R.rails[k], pt)
        if n_stack:
            print(f"  clearance: {n_stack} extra points where a structure runs over / under another road "
                  f"without their centre lines crossing ({len(crossed)} pairs)", flush=True)
        return out

    def _compute_heights(self):
        """Absolute road heights (m NAP). At-grade roads follow the AHN ground profile g.
        Bridges get their deck from the DSM (or a heuristic clearance), tunnels a fixed depth;
        ramps spread from them along the road graph at a class-dependent gradient until they
        meet the real ground (multi-source Dijkstra), so real embankments are used as-is."""
        import heapq
        t0 = time.time()
        if self.T is not None:
            for r in self.R.roads:        # the bare-earth model under the centre line (for _built_mask)
                c_ = r.get("c", ())
                if len(c_) >= 1 and len(r.get("g", ())) == len(c_):
                    r["gd"] = self.T.raster(c_[:, 0], c_[:, 1])
            self._bridges_over_water()
        roads = self.R.roads
        vid = {}
        vxy = []
        adj = defaultdict(list)
        way_vids, way_s = [], []
        for r in roads:
            co = np.asarray(r["line"].coords)
            ids = []
            for p in co:
                k = (round(p[0], 2), round(p[1], 2))
                v = vid.get(k)
                if v is None:
                    v = vid[k] = len(vxy)
                    vxy.append(k)
                ids.append(v)
            sd = cumdist(co)
            way_vids.append(ids)
            way_s.append(sd)
            g = grade_of(r["cls"])
            for a_, b_, L in zip(ids[:-1], ids[1:], np.diff(sd)):
                adj[a_].append((b_, L * g))
                adj[b_].append((a_, L * g))
        vxy = np.asarray(vxy)
        self._vxy = vxy
        # ground at OSM vertices: the roads' own ground profiles (averaged where roads share a vertex)
        gsum = np.zeros(len(vxy))
        gcnt = np.zeros(len(vxy))
        for i, r in enumerate(roads):
            if len(r["c"]) >= 2:
                f = r["s"] / max(r["s"][-1], 1e-6) * way_s[i][-1]
                np.add.at(gsum, way_vids[i], np.interp(way_s[i], f, r["g"]))
                np.add.at(gcnt, way_vids[i], 1.0)
        G = self.T.raster(vxy[:, 0], vxy[:, 1])
        G[gcnt > 0] = gsum[gcnt > 0] / gcnt[gcnt > 0]
        line_tree = shapely.STRtree([r["line"] for r in roads])
        rail_tree = shapely.STRtree(self.R.rails) if self.R.rails else None
        H = [self._structure_height(i, r, line_tree, rail_tree) for i, r in enumerate(roads)]
        # a short tunnel-tagged piece with nothing mapped over it (a way split at a change of asphalt or
        # lighting, just inside the portal) is part of the tunnel it joins: it was drawn as an open pit
        tun_at = defaultdict(list)
        istun = lambda r: r["tags"].get("tunnel") not in (None, "no", "building_passage", "culvert")
        for i, r in enumerate(roads):
            if istun(r) and len(r["c"]) >= 2:
                co = r["line"].coords
                for p_ in (co[0], co[-1]):
                    tun_at[(round(p_[0], 1), round(p_[1], 1))].append(i)
        n_chain = 0
        for _ in range(4):
            more = False
            for lst in tun_at.values():
                hs = [H[j] for j in lst if H[j] < 0 and roads[j]["cls"] not in SLOW_CLS]
                if not hs:
                    continue
                for j in lst:
                    if H[j] == 0 and roads[j]["cls"] not in SLOW_CLS:
                        H[j] = max(hs)
                        n_chain += 1
                        more = True
            if not more:
                break
        if n_chain:
            print(f"  tunnels: {n_chain} short tunnel pieces are part of the tunnel they join "
                  f"(nothing mapped over them: they were open pits)", flush=True)

        def to_c(i, vals):
            """Values at a way's OSM vertices -> its densified centreline."""
            r = roads[i]
            if len(r["c"]) < 2:
                return np.full(len(r["c"]), vals[0] if len(vals) else 0.0)
            f = r["s"] / max(r["s"][-1], 1e-6) * way_s[i][-1]
            return np.interp(f, way_s[i], vals)

        def at_osm(i, prof):
            r = roads[i]
            f = r["s"] / max(r["s"][-1], 1e-6) * way_s[i][-1]
            return np.interp(way_s[i], f, prof)

        # bridges: DSM deck where measured
        deck = {}
        over_ids = [i for i, h in enumerate(H) if h > 0]
        over_tree = shapely.STRtree([roads[i]["line"].buffer(roads[i]["width"] / 2 + 2.5, quad_segs=2)
                                     for i in over_ids])
        over_layer = [eff_layer(roads[i]["tags"]) for i in over_ids]
        self._line_tree = line_tree
        self._deck_unseen = []
        for i, r in enumerate(roads):
            if H[i] > 0:
                p = self._deck_profile(i, r, over_tree, over_ids, over_layer)
                if p is not None:
                    deck[i] = p
        # decks measured separately meet at one height where they join (a 0.7 m step between
        # two pieces of the Beneluxplein viaduct caught trucks)
        # hand-set decks (data/map_patches.json) win, and the rules below leave them alone
        locked = set()
        for i, r in enumerate(roads):
            pd = patches.deck_of(self.P, r["id"], r["s"]) if len(r["c"]) >= 2 else None
            if pd is not None:
                if H[i] <= 0:
                    H[i] = 6.0
                deck[i] = np.asarray(pd, float)
                locked.add(i)

        lowered_ = set()           # (filled by the clearance rule below; join_decks treats these as fixed)

        def join_decks(how, others=None):
            # how = "mean" (first pass) or "max" (after raising one for clearance, its neighbours
            # follow); others: {vertex: height} of heuristic structures ending there
            ends_at = defaultdict(list)
            for i in deck:
                ends_at[way_vids[i][0]].append((i, 0))
                ends_at[way_vids[i][-1]].append((i, 1))
            shift_end = defaultdict(lambda: [0.0, 0.0])
            for v, lst in ends_at.items():
                vals = [deck[i][0] if e == 0 else deck[i][-1] for i, e in lst]
                extra = [others[v]] if others and v in others else []
                if len(vals) + len(extra) < 2:
                    continue
                tgt = float(np.mean(vals)) if how == "mean" else float(max(vals + extra))
                fixed_vals = [x for (i, e), x in zip(lst, vals) if i in locked or i in lowered_]
                if fixed_vals:
                    tgt = float(np.mean(fixed_vals))
                for (i, e), x in zip(lst, vals):
                    if i in locked or i in lowered_:
                        continue
                    if abs(tgt - x) > 0.01:
                        shift_end[i][e] = tgt - x
            for i, (d0, d1) in shift_end.items():
                s_ = roads[i]["s"]
                # blend length grows with the step (about 5 % grade), within the piece
                L0 = max(min(max(40.0, abs(d0) / 0.05), s_[-1]), 1.0)
                L1 = max(min(max(40.0, abs(d1) / 0.05), s_[-1]), 1.0)
                deck[i] = deck[i] + d0 * smoothstep(1.0 - s_ / L0) + d1 * smoothstep(1.0 - (s_[-1] - s_) / L1)
            return len(shift_end)

        join_decks("mean")
        if os.environ.get("NLMAP_HEIGHTS", "new") == "new":
            # ONE height calculation (tools/map/heights.py, plan step 3) instead of everything below and
            # _profile_pass: the inputs are the same (ground profiles, measured decks, crossings, rail heights)
            crossings = self._level_crossings(line_tree, rail_tree)
            self._crossings = crossings
            heights.solve(self, H, deck, locked, crossings, way_vids, way_s, G, SLOW_CLS, grade_of)
            dbg = os.environ.get("NLMAP_HEIGHTS_WAYS")
            if dbg:
                for r in roads:
                    if str(r.get("id")) in dbg.split(","):
                        print("  HWAY", r["id"], r["cls"], "H", r.get("H"), "h", np.round(r["h"], 2).tolist(),
                              "g", np.round(r["g"], 2).tolist(), flush=True)
            for r in roads:
                self._set_rel(r)
                if "built" not in r or len(r["built"]) != len(r["h"]):
                    r["rel"] = np.zeros(len(r["h"]))
                    r["built"] = np.zeros(len(r["h"]), bool)
                    r["elev"] = False
            self._clearance_fixed = 0
            self._measured, self._moved = set(deck) - locked, {}
            self._vxy = None
            nb = sum(1 for h in H if h > 0)
            print(f"  heights: {nb} bridge ways ({len(deck)} with measured deck), {sum(1 for h in H if h < 0)} tunnel "
                  f"ways, {sum(1 for r in roads if r.get('elev'))} elevated/sunken ways ({time.time() - t0:.0f}s)",
                  flush=True)
            return
        # the rest: connected structure pieces share one heuristic height
        parent = list(range(len(roads)))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        by_vertex = defaultdict(list)
        for i, h in enumerate(H):
            if h and i not in deck:
                for v in (way_vids[i][0], way_vids[i][-1]):
                    by_vertex[v].append(i)
        for ws in by_vertex.values():
            for a_ in ws[1:]:
                if (H[a_] > 0) == (H[ws[0]] > 0):
                    parent[find(a_)] = find(ws[0])
        group = defaultdict(list)
        for i, h in enumerate(H):
            if h and i not in deck:
                group[find(i)].append(i)
        absval = {}
        for members in group.values():
            gs = np.concatenate([G[way_vids[m]] for m in members])
            if H[members[0]] > 0:
                # clearance over what's under the deck; the ends sit on the approach
                # embankments and only set a minimum (Suurhoffbrug: 10 m dike, canal below)
                mid = np.concatenate([G[way_vids[m][1:-1]] for m in members])
                ends = np.concatenate([G[[way_vids[m][0], way_vids[m][-1]]] for m in members])
                if len(mid):
                    v = max(float(mid.max()) + max(H[m] for m in members), float(ends.max()))
                else:
                    v = float(gs.max()) + max(H[m] for m in members)
            else:
                v = min((min(float(gs.min()), 0.0) if H[m] <= -14 else float(gs.min())) + H[m] for m in members)
            for m in members:
                absval[m] = v

        # group of each heuristic structure (raised/lowered together)
        gid = {m: k for k, members in enumerate(group.values()) for m in members}
        gmembers = list(group.values())
        tun = self._tunnel_floors(H, gmembers, absval, deck, way_vids, way_s, G)

        def lower_tunnel(jl, sl, target):
            """A tunnel with its own floor profile dips under what needs room above it: down to target
            at sl along road jl, back up at the road's grade - along the whole tunnel (its other ways too)."""
            mem = gmembers[gid[jl]]
            nb_ = defaultdict(list)
            for m in mem:
                for a_, b_, L in zip(way_vids[m][:-1], way_vids[m][1:], np.diff(way_s[m])):
                    nb_[a_].append((b_, float(L)))
                    nb_[b_].append((a_, float(L)))
            Sl = sl / max(roads[jl]["s"][-1], 1e-6) * way_s[jl][-1]
            best = {v: abs(float(way_s[jl][k]) - Sl) for k, v in enumerate(way_vids[jl])}
            heap = [(d_, v) for v, d_ in best.items()]
            heapq.heapify(heap)
            while heap:
                d_, v = heapq.heappop(heap)
                if d_ != best.get(v):
                    continue
                for u, L in nb_[v]:
                    if d_ + L < best.get(u, 1e18):
                        best[u] = d_ + L
                        heapq.heappush(heap, (d_ + L, u))
            for m in mem:
                if m not in tun:
                    continue
                rm = roads[m]
                gr_ = max(grade_of(rm["cls"]), 0.03)
                if m == jl:
                    d = np.abs(rm["s"] - sl)
                else:
                    S_ = rm["s"] / max(rm["s"][-1], 1e-6) * way_s[m][-1]
                    d = np.min([best.get(v, 1e9) + np.abs(S_ - way_s[m][k]) for k, v in enumerate(way_vids[m])], axis=0)
                tun[m] = np.minimum(tun[m], target + gr_ * np.maximum(0.0, d - 12.0))

        def finish():
            fixed_up, fixed_dn = {}, {}
            for i, h in enumerate(H):
                # a cycle / foot tunnel doesn't fix the height where it meets a road (the road wins
                # there; a cycle tunnel ending on a primary road's node pulled it 5 m down)
                slow_i = roads[i]["cls"] in SLOW_CLS
                if h > 0:
                    vals = at_osm(i, deck[i]) if i in deck else np.full(len(way_vids[i]), absval[i])
                    for v, x in zip(way_vids[i], vals):
                        fixed_up[v] = max(fixed_up.get(v, -1e9), float(x))
                elif h < 0:
                    vals = at_osm(i, tun[i]) if i in tun else None
                    for k_, v in enumerate(way_vids[i]):
                        if slow_i and v in nonslow_v:
                            continue
                        fixed_dn[v] = min(fixed_dn.get(v, 1e9), float(vals[k_]) if vals is not None else absval[i])

            def propagate(fixed, sign, blocked=()):
                # sign +1: ramps down from decks; -1: ramps up from tunnels
                best = {}
                heap = []
                for v, h in fixed.items():
                    best[v] = h
                    heap.append((-sign * h, v))
                heapq.heapify(heap)
                while heap:
                    key, v = heapq.heappop(heap)
                    val = -sign * key
                    if val != best.get(v):
                        continue
                    for u, w in adj[v]:
                        nval = val - sign * w
                        if sign * (nval - G[u]) <= 0.05:
                            continue                       # reached the real ground
                        if u in blocked:
                            continue                       # (path structures: not onto roads)
                        if u in best and sign * (best[u] - nval) >= 0:
                            continue
                        best[u] = nval
                        heapq.heappush(heap, (-sign * nval, u))
                return best

            # ramps of footbridges / cycle tunnels stay on the paths: they don't lift (sink) the roads
            # those paths meet (a cycle tunnel's ramp pulled a primary road 3 m into the ground)
            def merged(fixed, sign):
                big = {v: x for v, x in fixed.items() if v not in slow_src_v or v in nonslow_v}
                small = {v: x for v, x in fixed.items() if v in slow_src_v and v not in nonslow_v}
                a, b = propagate(big, sign), propagate(small, sign, nonslow_v)
                for v, x in b.items():
                    if v not in a or sign * (x - a[v]) > 0:
                        a[v] = x
                return a
            up, dn = merged(fixed_up, 1), merged(fixed_dn, -1)

            # ceilings: a road passing under a structure stays `need` below it. Sources on the
            # lower road's vertices, spread along the network like a ramp (so connected pieces
            # agree) until they no longer cut into anything; footpaths that ramp up to one bridge
            # used to run straight into the deck of the next one above them.
            direct = defaultdict(list)
            csrc = {}
            csrc_dig = {}
            ceil_list = []
            for (iu, jl, pt, su, sl, need_min, need_norm) in crossings:
                if jl < 0 or H[jl] != 0 or H[iu] <= 0:
                    continue
                need = need_min if iu in measured else need_norm
                ru = roads[iu]
                hu = float(np.interp(su, ru["s"], deck[iu])) if iu in deck else absval[iu]
                # under a structure that can't move (seen by the surface model / set by hand) the road
                # or path below may be dug in a little (cycle underpasses usually are)
                ceil_list.append((jl, sl, hu - need, dig_of(jl) if (iu in measured or iu in locked) else 0.0))
            for (iu, jl, sl), c_ in ramp_ceil.items():
                ceil_list.append((jl, sl, c_, dig_of(jl)))
            for jl, sl, ceil_, dg in ceil_list:
                rl = roads[jl]
                direct[jl].append((sl, ceil_, dg))
                Sl = sl / max(rl["s"][-1], 1e-6) * way_s[jl][-1]
                gr = grade_of(rl["cls"])
                for k, v in enumerate(way_vids[jl]):
                    if v in fixed_up or v in fixed_dn:
                        continue
                    val = max(ceil_ + gr * max(0.0, abs(Sl - way_s[jl][k]) - 6.0), float(G[v]) - dg)
                    if val < csrc.get(v, 1e9):
                        csrc[v] = val
                        csrc_dig[v] = dg
            cprop = dict(csrc)
            heap = [(h_, v) for v, h_ in csrc.items()]
            heapq.heapify(heap)
            while heap:
                val, v = heapq.heappop(heap)
                if val != cprop.get(v):
                    continue
                for u, w in adj[v]:
                    if u in fixed_up or u in fixed_dn:
                        continue
                    nval = val + w
                    if nval >= max(float(G[u]), up.get(u, -1e9)) - 0.02:
                        continue                           # no longer below anything it would cap
                    if nval < cprop.get(u, 1e9):
                        cprop[u] = nval
                        csrc_dig[u] = csrc_dig.get(v, 0.0)  # connected pieces may be dug in as far
                        heapq.heappush(heap, (nval, u))
            elevated = 0
            dbg = os.environ.get("NLMAP_DEBUG_WAYS")
            if dbg:                  # debug: where each vertex height of these ways comes from
                for i, r in enumerate(roads):
                    if str(r["id"]) in dbg.split(","):
                        print("   DBG", r["id"], r["cls"], [(round(float(G[v]), 1),
                              "fu" if v in fixed_up else "fd" if v in fixed_dn else
                              f"dn{dn[v]:.1f}" if v in dn else f"up{up[v]:.1f}" if v in up else "-",
                              f"c{cprop[v]:.1f}" if v in cprop else "") for v in way_vids[i]],
                              "direct", direct.get(i), flush=True)
            for i, r in enumerate(roads):
                ids = way_vids[i]
                hv = np.empty(len(ids))
                for k, v in enumerate(ids):
                    if v in fixed_up:
                        hv[k] = fixed_up[v]
                    elif v in fixed_dn:
                        hv[k] = fixed_dn[v]
                    elif v in dn:
                        hv[k] = dn[v]
                    elif v in up:
                        hv[k] = up[v]
                    else:
                        hv[k] = G[v]
                r["H"] = H[i]
                if i in deck:
                    r["h"] = deck[i]
                elif i in tun:
                    r["h"] = tun[i].copy()
                elif H[i] != 0:
                    r["h"] = to_c(i, hv)
                elif len(r["c"]) >= 2:
                    # ramps: the road's own ground, raised (lowered) only where a ramp cone from a
                    # deck (tunnel) vertex is above (below) it; dips in the ground can't add to a ramp
                    S = r["s"] / max(r["s"][-1], 1e-6) * way_s[i][-1]
                    gr = grade_of(r["cls"])
                    h = r["g"].copy()
                    for k, v in enumerate(ids):
                        if v in fixed_up or v in up:
                            val = fixed_up.get(v, up.get(v))
                            h = np.maximum(h, val - gr * np.abs(S - way_s[i][k]))
                    for k, v in enumerate(ids):
                        if v in fixed_dn or v in dn:
                            val = fixed_dn.get(v, dn.get(v))
                            h = np.minimum(h, val + gr * np.abs(S - way_s[i][k]))
                    hc = np.full(len(h), np.inf)
                    for k, v in enumerate(ids):
                        if v in cprop:
                            hc = np.minimum(hc, cprop[v] + gr * np.abs(S - way_s[i][k]))
                    dg_i = max([d_ for _, _, d_ in direct.get(i, ())] + [csrc_dig.get(v, 0.0) for v in ids if v in cprop]
                               + [0.0])
                    dg_i = min(dg_i, dig_of(i))          # roads keep their ground (dig_road)
                    for sl, cv, _ in direct.get(i, ()):
                        hc = np.minimum(hc, cv + gr * np.maximum(0.0, np.abs(r["s"] - sl) - 6.0))
                    if np.isfinite(hc).any():
                        h = np.minimum(h, np.maximum(hc, r["g"] - dg_i))
                    # meet a bridge deck / tunnel floor exactly where this road joins it; a path also
                    # meets the road it ends on (a cycle tunnel's ramp doesn't move that road any more)
                    slow_r = r["cls"] in SLOW_CLS
                    for end, v in ((0, ids[0]), (1, ids[-1])):
                        tgt = fixed_up.get(v, fixed_dn.get(v))
                        if tgt is None and slow_r and v in nonslow_v:
                            tgt = dn[v] if v in dn else (up[v] if v in up else float(G[v]))
                        if tgt is None:
                            continue
                        delta = tgt - (h[0] if end == 0 else h[-1])
                        if 0.02 < abs(delta) < 12.0:
                            dist_end = r["s"] if end == 0 else r["s"][-1] - r["s"]
                            # within this road only, so its other end stays where its neighbour is;
                            # longer for bigger steps (a ceiling below a deck can leave one)
                            L = max(min(max(40.0, abs(delta) / 0.06), r["s"][-1]), 1.0)
                            h = h + delta * smoothstep(1.0 - dist_end / L)
                    if i in direct:
                        # the blend onto a deck must not lift the road into the structure it passes
                        # under first (a quay cycle path climbing to a bridge just past a road bridge):
                        # the ceiling wins, climbing at the class's steepest grade (any step left at
                        # the joint is listed by the checking pass)
                        gx = (rules.rule(r["cls"], "max_grade") or (gr, 0.0, gr))[2]
                        for sl, cv, dg in direct[i]:
                            h = np.minimum(h, np.maximum(cv + gx * np.maximum(0.0, np.abs(r["s"] - sl) - 6.0),
                                                         r["g"] - dg))
                    r["h"] = h
                else:
                    r["h"] = r["g"].copy()
                rel = r["h"] - r["g"] if len(r["h"]) else np.zeros(0)
                r["rel"] = rel
                r["built"] = self._built_mask(H[i], rel, r["h"] - r["gd"] if len(r.get("gd", ())) == len(rel) else rel)
                wd_ = self._water_deck(r)
                if wd_ is not None and H[i] >= 0:
                    r["built"] = r["built"] | wd_
                r["H"] = H[i]
                bd_ = self._bgt_deck(r, rel)
                if bd_ is not None:
                    r["built"] = r["built"] | bd_
                r["elev"] = bool(r["built"].any())
                elevated += r["elev"]
            return elevated

        # Rule: wherever two roads (or a road and a railway) cross at different levels, the upper
        # one keeps a clearance over the lower one (road rulebook: free height for the road below,
        # or its signed maxheight, + deck thickness of the bridge). Decks that come out lower are raised (with a 4 % ramp either side; the ramps
        # onto them then follow), tunnels below at-grade roads go deeper. Repeated until it holds,
        # because raising a deck can lift ramps that cross something else.
        measured = set(deck) - locked            # decks seen by the surface model
        crossings = self._level_crossings(line_tree, rail_tree)
        self._crossings = crossings
        if os.environ.get("NLMAP_NO_CLEARANCE"):          # debug: compare without the rule
            crossings = []
        adjusted = set()
        lowered = lowered_         # heuristic decks lowered under a measured one (join_decks keeps them)
        moved = defaultdict(float)
        CL = rules.data().get("clearance", {})

        def dig_of(j):
            # how far a road / path passing under a fixed structure may be dug in below its ground
            return float(CL.get("dig_slow", 2.0) if roads[j]["cls"] in SLOW_CLS else CL.get("dig_road", 0.5))
        ramp_ceil = {}             # (upper ramp, lower road, s on lower) -> ceiling (upper not a structure)
        # vertices of cycle/foot structures (their ramps stay on paths) and of every other road
        slow_src_v, nonslow_v = set(), set()
        for i, r in enumerate(roads):
            if r["cls"] in SLOW_CLS:
                if H[i] != 0:
                    slow_src_v.update(way_vids[i])
            else:
                nonslow_v.update(way_vids[i])

        for it in range(5):
            elevated = finish()
            n_fix = 0
            for (iu, jl, pt, su, sl, need_min, need_norm) in crossings:
                # measured decks are trusted down to the rulebook minimum; estimated ones get the
                # normal clearance
                need = need_min if iu in measured else need_norm
                ru = roads[iu]
                hu = float(np.interp(su, ru["s"], ru["h"]))
                if jl >= 0:
                    rl = roads[jl]
                    hl = float(np.interp(sl, rl["s"], rl["h"]))
                else:
                    hl = self._rail_h.get(pt)
                    if hl is None:
                        hl = float(self.T.raster(np.array([pt[0]]), np.array([pt[1]]))[0])
                    if iu in measured and need - (hu - hl) > 1.5:
                        continue              # the surface model saw this deck: the track height is the unknown
                short = need - (hu - hl)
                if short <= 0.05 or short > 12.0:
                    continue                  # fine, or nonsense data: left to the checking pass
                gl = float(np.interp(sl, roads[jl]["s"], roads[jl]["g"])) if jl >= 0 else hl
                if H[iu] == 0 and jl >= 0 and H[jl] == 0:
                    # an untagged way on a higher layer lifted off the ground (the ramp up to a footbridge
                    # crossing a path just before the bridge way starts): the way below gets a ceiling
                    if hu - float(np.interp(su, ru["s"], ru["g"])) > 0.5:
                        c_ = hu - need
                        old_c = ramp_ceil.get((iu, jl, sl))
                        if old_c is None or c_ < old_c - 0.05:
                            ramp_ceil[(iu, jl, sl)] = c_ if old_c is None else min(old_c, c_)
                            n_fix += 1
                    continue
                if H[iu] > 0 and jl >= 0 and H[jl] > 0 and jl not in measured and jl not in locked \
                        and (iu in measured or iu in locked) and moved[jl] < 8.0:
                    # a guessed (heuristic) structure under a measured / hand-set one: the guess goes down
                    # (footbridges at the Erasmusbrug's north end sat 6 m up, inside its deck), not below
                    # its own ground
                    dz = min(short + 0.05, hl - (gl + 0.3), 8.0 - moved[jl])
                    if dz > 0.05:
                        if jl in deck:
                            sj = roads[jl]["s"]
                            deck[jl] = np.minimum(deck[jl], hl - dz + 0.04 * np.maximum(0.0, np.abs(sj - sl) - 12.0))
                        else:
                            for m in gmembers[gid[jl]]:
                                absval[m] -= dz
                        lowered.add(jl)
                        adjusted.add(jl)
                        moved[jl] += dz
                        rules.note(roads[jl]["cls"], "clearance", "lowered", pt if dz > 1.0 else None,
                                   f"lowered {dz:.1f} m under {ru['tags'].get('ref') or ru['tags'].get('name') or ru['cls']} "
                                   f"(rulebook {need:.1f} m surface to surface)", roads[jl]["id"])
                        n_fix += 1
                        short -= dz
                        if short <= 0.05:
                            continue
                key = iu if H[iu] > 0 else jl
                if key in locked:
                    continue                  # set by hand in the patches file
                if moved[key] + short > 8.0:
                    continue                  # don't chase a ramp that keeps following (data problem)
                if H[iu] > 0:
                    if jl >= 0 and H[jl] == 0 and hl - gl > 0.5:
                        continue              # the road below is a ramp, raised there: its ceiling handles it
                    if iu not in deck:
                        # a heuristic piece gets its own profile, so only it is raised (raising the
                        # whole flat group made steps where the group meets measured decks)
                        deck[iu] = np.full(len(ru["s"]), float(absval[iu]))
                    if iu in deck:
                        tgt = hu + short + 0.05
                        cone = tgt - 0.04 * np.maximum(0.0, np.abs(ru["s"] - su) - 12.0)
                        deck[iu] = np.maximum(deck[iu], cone)
                    else:
                        for m in gmembers[gid[iu]]:
                            absval[m] += short + 0.05
                elif jl >= 0 and H[jl] < 0:
                    if H[iu] == 0 and abs(hu - float(np.interp(su, ru["s"], ru["g"]))) > 0.5 \
                            and roads[jl]["cls"] not in SLOW_CLS:
                        continue              # the road above dips with the tunnel: lowering won't help
                        # (a cycle / foot tunnel's ramps don't move roads, so it can always go deeper;
                        # a tunnel over a tunnel - stacked tubes - is a structure: the lower one dips)
                    if jl in tun:
                        lower_tunnel(jl, sl, hl - short - 0.05)
                    else:
                        for m in gmembers[gid[jl]]:
                            absval[m] -= short + 0.05
                else:
                    continue
                adjusted.add(key)
                moved[key] += short + 0.05
                below = roads[jl]["tags"].get("ref") or roads[jl]["tags"].get("name") or roads[jl]["cls"] if jl >= 0 else "railway"
                rk = roads[key]
                rules.note(rk["cls"], "clearance", "raised" if H[iu] > 0 and key == iu else "lowered",
                           pt if short > 1.0 else None,
                           f"{'raised' if key == iu else 'lowered'} {short:.1f} m to keep the rulebook clearance "
                           f"({need:.1f} m surface to surface) over/under {below}", rk["id"])
                n_fix += 1
            for key_ in list(ramp_ceil):
                iu_, jl_, sl_ = key_
                ru_ = roads[iu_]
                # (ceilings under ramps that came back down to the ground are dropped again)
                su_ = next((c_[3] for c_ in crossings if c_[0] == iu_ and c_[1] == jl_ and c_[4] == sl_), None)
                if su_ is not None and float(np.interp(su_, ru_["s"], ru_["h"] - ru_["g"])) <= 0.5:
                    del ramp_ceil[key_]
                    n_fix += 1
            if n_fix:
                hv = {}
                for i_, h_ in enumerate(H):
                    if h_ > 0 and i_ not in deck:
                        for v in (way_vids[i_][0], way_vids[i_][-1]):
                            hv[v] = max(hv.get(v, -1e9), absval[i_])
                join_decks("max", hv)
            if n_fix == 0:
                break
        else:
            elevated = finish()
        elevated = sum(1 for r in roads if r.get("elev"))
        self._clearance_fixed = len(adjusted)
        self._measured, self._moved = measured, moved          # (debug / offline probes)
        print(f"  clearance rule: {len(crossings)} level crossings, {len(adjusted)} structures raised/lowered "
              f"({it + 1} passes)", flush=True)
        nb = sum(1 for h in H if h > 0)
        nt = sum(1 for h in H if h < 0)
        print(f"  heights: {nb} bridge ways ({len(deck)} with measured deck), {nt} tunnel ways, "
              f"{elevated} elevated/sunken ways ({time.time() - t0:.0f}s)", flush=True)
        unseen = getattr(self, "_deck_unseen", [])
        print(f"  {len(unseen)} bridge decks the surface model doesn't see over the road below (newer than "
              f"AHN): heuristic height", flush=True)
        for x in unseen[:12]:
            print("     ", x, flush=True)
        raised = getattr(self, "_deck_raised", [])
        print(f"  {len(raised)} bridge decks raised to their lower end (narrow decks)", flush=True)
        for x in sorted(raised, key=lambda x: -x[3])[:40]:
            print("     ", x, flush=True)
        self._vxy = None            # (only for _tunnel_floors; not into the checkpoints)
        self._profile_pass()

    def _bridges_over_water(self):
        """Low bridges over water are decks too (Jessie's reports 2026-11-22_21-24-12 / 21-25-06: bridges
        without railings). The bare-earth model has no ground under water - the hole is filled from the
        banks - so a bridge 1-2 m above the water looked like a road on the ground and was drawn as a
        causeway. r["wl"] = water level under each vertex of a bridge-tagged way (inf = not over water),
        r["wdrop"] = how far above it the road must be to count as a deck: 0.7 m, or 0.5 m inside a real
        deck outline of the BGT. Water spans under 8 m (4 m with a BGT deck) stay causeways (culverts).
        Builder._water_deck(r) turns it into the per-vertex mask _set_rel adds to _built_mask."""
        wt = getattr(self, "water_tree", None)
        wl_all = getattr(self, "water_level", None)
        if wt is None or wl_all is None:
            return
        bg = getattr(self.R, "bgt", None)
        dt = shapely.STRtree(bg["decks"]) if bg and bg["decks"] else None
        n = n_bgt = 0
        for r in self.R.roads:
            if r["tags"].get("bridge") in (None, "no") or r["tags"].get("highway") in ("steps", "elevator") \
                    or len(r.get("c", ())) < 2:
                continue
            line = shapely.LineString(r["c"])
            hits = wt.query(line, predicate="intersects")
            if not len(hits):
                continue
            span = sum(line.intersection(self.water_geoms[k]).length for k in hits)
            dense = shapely.segmentize(line, 2.0)
            pts = shapely.points(shapely.get_coordinates(dense))
            in_bgt = dt is not None and len(dt.query(pts, predicate="within")[0]) >= 0.3 * len(pts)
            if span < (4.0 if in_bgt else 8.0):
                continue
            # per vertex: over water, or within one vertex of it (the abutments stand on the banks)
            vp = shapely.points(r["c"])
            near = np.zeros(len(r["c"]), bool)
            lv = np.full(len(r["c"]), np.inf)
            for k in hits:
                d = shapely.distance(vp, self.water_geoms[k])
                m = d < 4.0
                near |= m
                lv[m] = np.minimum(lv[m], wl_all[k])
            if not near.any():           # a long segment over the water with no vertex in it
                near[:] = True
                lv[:] = min(wl_all[k] for k in hits)
            r["wl"] = lv
            r["wdrop"] = 0.5 if in_bgt else 0.7
            n += 1
            n_bgt += int(in_bgt)
        print(f"  bridges over water: {n} bridge ways checked against the water level below "
              f"({n_bgt} inside a BGT deck outline)", flush=True)

    @staticmethod
    def _water_deck(r, h=None):
        wl = r.get("wl")
        h = r["h"] if h is None else h
        if wl is None or len(wl) != len(h):
            return None
        return np.isfinite(wl) & (np.asarray(h) - wl >= r.get("wdrop", 0.7))

    def _ground_at(self, p, skip=None, reach=25.0):
        """Height of the finished ground at p for things standing on it (pier footings): the terrain,
        fitted to the ground roads around it like the drawn terrain is (within the bank slope x distance
        of each road's height; on a road's surface: that road's height)."""
        g = float(self.T.raster(np.array([p[0]]), np.array([p[1]]))[0])
        pt = shapely.Point(float(p[0]), float(p[1]))
        S = float(rules.data().get("earthworks", {}).get("side_slope", 0.5))
        lo, hi = -np.inf, np.inf
        on = None
        roads = self.R.roads
        for j in self.road_tree.query(pt.buffer(reach, quad_segs=2), predicate="intersects"):
            if j == skip:
                continue
            r = roads[j]
            if len(r.get("c", ())) < 2 or r.get("H", 0) < 0:
                continue
            sj = self.road_lines[j].project(pt)
            k = int(np.clip(np.searchsorted(r["s"], sj), 0, len(r["s"]) - 1))
            b = r.get("built")
            if b is not None and (b[k] or b[max(0, k - 1)]):
                continue
            hj = float(np.interp(sj, r["s"], r["h"]))
            d = float(self.road_polys[j].distance(pt))
            if d <= 0.0:
                if on is None or self.road_prio[j] > on[0]:
                    on = (self.road_prio[j], hj)
                continue
            lo = max(lo, hj - S * d)
            hi = min(hi, hj + S * d)
        if on is not None:
            return on[1]
        if lo > hi:
            return (lo + hi) / 2.0
        return float(min(max(g, lo), hi))

    @staticmethod
    def _built_mask(H, rel, reld):
        """THE structure rule (one road-surface builder, 2026-11-22): per vertex, is the road surface a
        structure there - a tunnel (the whole tunnel way), or a deck with air below it (>= DEEP_BRIDGE
        above the bare earth, >= 2 m on a bridge)? Everything else is ground: drawn in the ground cover
        at the road's own height, with the terrain fitted to it (bank or retaining wall, _earthworks).
        rel = height above the road's own ground profile g, reld = above the bare-earth model: a road
        that follows its ground profile (g may be the surface model on a sand body the survey didn't
        class as ground) is never a deck, however far the bare-earth model lies below it."""
        rel = np.asarray(rel, dtype=float)
        reld = np.asarray(reld, dtype=float)
        if H < 0:
            return np.ones(len(rel), bool)
        if H > 0:
            return (reld >= DEEP_BRIDGE) | (reld >= 2.0)
        return (reld >= DEEP_BRIDGE) & (np.abs(rel) >= LOW_RAMP)

    @staticmethod
    def _bgt_deck(r, rel):
        """Per vertex: the real pavement there lies on a structure (BGT level > 0), so it is a deck - also
        near the abutments and over the edges of the road below, where the bare-earth model can't tell:
        under a bridge it has a hole, filled from the embankments around it, so "air below" came out
        under 2 m there and the deck was drawn as a solid embankment across the road underneath.
        Bridge-tagged roads: wherever the BGT has deck pavement (the terrain is kept under the slab,
        _under_decks); untagged ones only with BGT_DECK_AIR of air below. None = no BGT fit."""
        lv = r.get("bgt_lev")
        if lv is None or r.get("H", 0) < 0 or len(lv) != len(rel) or "bgt_valid" not in r:
            return None
        reld = np.asarray(r["h"]) - r["gd"] if len(r.get("gd", ())) == len(rel) else np.asarray(rel)
        on = (np.asarray(lv) > 0) & (np.asarray(lv) < 90) & np.asarray(r["bgt_valid"], bool)
        return on if r.get("H", 0) > 0 else on & (reld >= BGT_DECK_AIR)

    @staticmethod
    def _offgrade(r, tol=0.3):
        """True when the road leaves its ground profile somewhere (structure, ramp, trough)."""
        rel = r.get("rel", ())
        return bool(r.get("H", 0) != 0 or (len(rel) and (np.max(rel) > tol or np.min(rel) < -tol)))

    @staticmethod
    def _set_rel(r):
        """r["rel"] (height above its ground profile), r["built"] (per vertex: structure, see
        _built_mask) and r["elev"] (the road has structure parts) from the road's current heights.
        Call after anything that changes r["h"]."""
        if len(r.get("h", ())) and len(r.get("g", ())) == len(r["h"]):
            rel = np.asarray(r["h"]) - np.asarray(r["g"])
            r["rel"] = rel
            r["built"] = Builder._built_mask(r.get("H", 0), rel, np.asarray(r["h"]) - r["gd"]
                                             if len(r.get("gd", ())) == len(rel) else rel)
            wd_ = Builder._water_deck(r)
            if wd_ is not None and r.get("H", 0) >= 0:
                r["built"] = r["built"] | wd_
            bd_ = Builder._bgt_deck(r, rel)
            if bd_ is not None:
                r["built"] = r["built"] | bd_
            r["elev"] = bool(r["built"].any())

    def _grade_network(self, users, no_raise, margin):
        """Grade limit over the whole road network, not one piece at a time.

        The per-road pass below holds every shared OSM node at its height, so when two roads meet at
        a node with a height jump (a slip road pinned by a road at another level, a footway node pinning
        a viaduct to the street, a short piece between a raised deck and the at-grade road) one short
        piece took all of it: 22 % on the A20, 48-76 % on short viaduct pieces. Here the nodes (road
        ends + shared nodes) form a graph, edges = the road between consecutive nodes with the slope
        limit of that road's class; the node heights become the midpoint of their upper and lower
        slope-limited envelopes (min_j h_j + g d_ij and max_j h_j - g d_ij, multi-source Dijkstra), which
        spreads a jump over the neighbouring pieces both ways and leaves smooth parts unchanged. Decks
        over another road keep at least their height there (clearance), roads under a structure never
        rise there. Returns {road: (s of its nodes, height change)} for the roads that changed."""
        from scipy.sparse import csr_matrix
        from scipy.sparse.csgraph import dijkstra
        from junctions import _key
        roads = self.R.roads
        net_slack = float(rules.data().get("profile", {}).get("network_slack", 0.0))
        node_of = {}
        h_sum = defaultdict(float)
        h_cnt = defaultdict(int)
        lb = {}
        ub = {}
        per_road = {}
        own_h = {}                                    # road -> its own heights at its nodes
        guard_up = defaultdict(list)                  # upper road -> s of its crossings over something
        for c_ in getattr(self, "_crossings", []):
            guard_up[c_[0]].append(c_[3])
        ea, eb, ew = [], [], []
        for i, r in enumerate(roads):
            if len(r.get("c", ())) < 2 or r["tags"].get("highway") in self.SLOW or r["s"][-1] < 1.0:
                continue
            co = r["line"].coords
            ks = [0] + [k for k in range(1, len(co) - 1) if len(users.get(_key(co[k]), ())) > 1] + [len(co) - 1]
            ln = LineString(r["c"])
            sp = [0.0] + [ln.project(shapely.Point(co[k])) for k in ks[1:-1]] + [float(r["s"][-1])]
            keys = [_key(co[k]) for k in ks]
            # level crossings are private nodes of this road, so the change interpolated between two
            # nodes can't lower a deck or raise the road below right where they cross
            for sc in guard_up.get(i, ()):
                keys.append(("up", i, round(float(sc), 1)))
                sp.append(float(sc))
            for sc in no_raise.get(i, ()):
                keys.append(("lo", i, round(float(sc), 1)))
                sp.append(float(sc))
            order = np.argsort(sp, kind="stable")
            keys = [keys[o] for o in order]
            sp = [sp[o] for o in order]
            ids = []
            for key, sk in zip(keys, sp):
                v = node_of.get(key)
                if v is None:
                    v = node_of[key] = len(node_of)
                hv = float(np.interp(sk, r["s"], r["h"]))
                h_sum[v] += hv
                h_cnt[v] += 1
                ids.append(v)
                if any(abs(sk - sc) < 20.0 for sc in guard_up.get(i, ())):
                    lb[v] = max(lb.get(v, -1e9), hv)
                if any(abs(sk - sc) < 20.0 for sc in no_raise.get(i, ())) or r.get("H", 0) < 0:
                    ub[v] = min(ub.get(v, 1e9), hv)
                if r.get("H", 0) < 0:                 # tunnels keep their depth (cover, the water above)
                    lb[v] = max(lb.get(v, -1e9), hv)
            per_road[i] = (np.array(sp), ids)
            own_h[i] = np.interp(sp, r["s"], r["h"])
            # (a little above the limit: this pass spreads real jumps; ramps a bit over the limit are
            # the per-road pass's job and stay where they are)
            g = (rules.rule(r["cls"], "max_grade") or (0.07, 0.0, 0.08))[2] + net_slack
            for a, b, sa, sb in zip(ids[:-1], ids[1:], sp[:-1], sp[1:]):
                if a != b and sb - sa > 0.1:
                    ea.append(a)
                    eb.append(b)
                    ew.append(g * (sb - sa))
        n = len(node_of)
        if not n or not ea:
            return {}
        h0 = np.array([h_sum[v] / h_cnt[v] for v in range(n)])
        # super source n: edge to every node with its (shifted) potential
        def envelope(pot, src=None):
            src = np.arange(n) if src is None else np.asarray(src)
            base = pot[src].min()
            rows = np.r_[ea, eb, np.full(len(src), n)]
            cols = np.r_[eb, ea, src]
            data = np.r_[ew, ew, pot[src] - base + 1e-6]
            G = csr_matrix((data, (rows, cols)), shape=(n + 1, n + 1))
            d = dijkstra(G, directed=True, indices=n)
            return d[:n] + base - 1e-6
        upper = envelope(h0)                  # min_j h_j + g d_ij  (<= h0)
        lower = -envelope(-h0)                # max_j h_j - g d_ij  (>= h0)
        h1 = (upper + lower) / 2.0
        for v, x in lb.items():
            h1[v] = max(h1[v], x)
        for v, x in ub.items():
            h1[v] = min(h1[v], x)
        # the held nodes (decks over a road, roads under a structure) pull their neighbours along at
        # the slope limit, so holding one doesn't put the whole change into the pieces next to it
        fixed = np.array(sorted(set(lb) | set(ub)), dtype=int)
        if len(fixed):
            up2 = envelope(h1, fixed)
            lo2 = -envelope(-h1, fixed)
            hf = h1[fixed].copy()
            h1 = np.where(lo2 <= up2, np.clip(h1, lo2, up2), (lo2 + up2) / 2.0)
            h1[fixed] = hf                    # held nodes stay held where two of them disagree
        out = {}
        for i, (sp, ids) in per_road.items():
            d = h1[ids] - own_h[i]                    # every road meets the node at its new height
            if np.abs(d).max() > 0.05:
                out[i] = (sp, d)
        return out

    def _profile_pass(self):
        """Road profiles first (work order step 0): after the heights are known, every drivable road
        gets a smooth, slope-limited profile, and the terrain follows it (at-grade road surfaces are
        draped at the road's own height, the ground beside them blends to the AHN over the next grid
        triangle). Per road, on a 2 m grid:
          1. vertical-curve smoothing (Gaussian, rulebook profile.kink_sigma) - takes out the
             'height kinks' bumps of noisy ground profiles;
          2. grade limit at the rulebook max_grade.max of the class: a forward pass from the start
             and a backward pass from the end, blended along the road, so both ends keep their
             node heights.
        Structures (bridges, tunnels) only get step 1 and move at most 0.3 m. Roads passing under a
        structure are never raised there (clearance). Every OSM node shared with another road keeps
        its height (the correction is spread linearly between those nodes), so pieces still meet."""
        from scipy.ndimage import gaussian_filter1d
        t0 = time.time()
        roads = self.R.roads
        if os.environ.get("NLMAP_DUMP_PROFILE"):      # debug: the state this pass starts from (offline replay)
            import pickle
            with open(os.environ["NLMAP_DUMP_PROFILE"], "wb") as f:
                pickle.dump({"roads": [{k: r[k] for k in ("c", "s", "h", "g", "cls", "tags", "oneway", "elev", "H",
                                                          "id", "line", "width", "lanes", "pred", "succ") if k in r}
                                       for r in roads],
                             "crossings": getattr(self, "_crossings", [])}, f, protocol=5)
        P = rules.data().get("profile", {})
        sig = float(P.get("kink_sigma", 6.0))
        margin = float(P.get("grade_margin", 0.003))
        no_raise = defaultdict(list)                  # lower road -> s of crossings under structures
        for c_ in getattr(self, "_crossings", []):
            if c_[1] >= 0:
                no_raise[c_[1]].append(c_[4])
        guard_up = defaultdict(list)                  # upper road -> s of its crossings over something
        for c_ in getattr(self, "_crossings", []):
            guard_up[c_[0]].append(c_[3])
        # OSM nodes shared by several drivable roads (junctions, crossings): every road keeps its
        # height there, so pieces still meet at one height
        from junctions import _key
        users = defaultdict(set)
        for i, r in enumerate(roads):
            if len(r.get("c", ())) >= 2 and r["tags"].get("highway") not in self.SLOW:
                for p in r["line"].coords:
                    users[_key(p)].add(i)
        changed = {}
        n_grade = n_kink = n_cap = 0
        # 0. node heights: grade limit over the network (jumps at shared nodes spread over the pieces)
        tn = time.time()
        net = self._grade_network(users, no_raise, margin)
        for i, (sp_, d_) in net.items():
            r = roads[i]
            r["h"] = r["h"] + np.interp(r["s"], sp_, d_)
            changed[i] = r
        rules.log_counts[("profile", "network_nodes", "roads")] += len(net)
        print(f"  road profiles: network grade limit moved the nodes of {len(net)} roads "
              f"({time.time() - tn:.0f}s)", flush=True)
        for i, r in enumerate(roads):
            if len(r.get("c", ())) < 2 or r["s"][-1] < 4.0 or r["tags"].get("highway") in ("steps", "elevator"):
                continue
            slow = r["tags"].get("highway") in self.SLOW
            s = r["s"]
            L = float(s[-1])
            u = np.r_[np.arange(0.0, L, 2.0), L]
            if u[-1] - u[-2] < 0.5:
                u = np.r_[u[:-2], L]
            h0 = np.interp(u, s, r["h"])
            if not self._offgrade(r) and self.T is not None:
                # 0. a road laid on the ground can't float far above the bare-earth model: where the
                # surface model put it on a roof or a lamp post (no ground measured), drop it back
                pu = np.c_[np.interp(u, s, r["c"][:, 0]), np.interp(u, s, r["c"][:, 1])]
                # (an embankment the AHN didn't classify as ground keeps its height: the cap also
                # allows the line between the road's own end heights)
                ends = h0[0] + (h0[-1] - h0[0]) * (u / L)
                cap = np.maximum(self.T.raster(pu[:, 0], pu[:, 1]), ends) + float(P.get("max_above_ground", 2.5))
                if (h0 > cap).any():
                    w0 = np.clip(np.minimum(u, L - u) / 10.0, 0.0, 1.0)     # ends stay (node heights)
                    h0 = h0 - np.maximum(h0 - cap, 0.0) * w0
                    n_cap += 1
            if slow:
                # cycle and foot paths: only the drop back to the ground (their own shape is kept)
                if np.abs(h0 - np.interp(u, s, r["h"])).max() > 0.02:
                    r["h"] = np.interp(s, u, h0)
                    changed[i] = r
                continue
            # 1. vertical curves: smooth, with the ends held (weights grow over the first/last 12 m)
            hs = gaussian_filter1d(h0, max(sig / 2.0, 0.5), mode="nearest")
            w = np.clip(np.minimum(u, L - u) / 12.0, 0.0, 1.0)
            h1 = h0 + (hs - h0) * w
            structure = r.get("H", 0) != 0
            if structure:
                h1 = np.clip(h1, h0 - 0.3, h0 + 0.3)
                for sc in guard_up.get(i, ()):           # never lower a deck where it crosses something
                    near = np.abs(u - sc) < 20.0
                    h1[near] = np.maximum(h1[near], h0[near])
                h2 = h1
            else:
                # 2. grade limit, forward from the start and backward from the end
                gmax = (rules.rule(r["cls"], "max_grade") or (0.07, 0.0, 0.08))[2] - margin
                du = np.diff(u)
                f = h1.copy()
                for k in range(1, len(u)):
                    f[k] = min(max(f[k], f[k - 1] - gmax * du[k - 1]), f[k - 1] + gmax * du[k - 1])
                b = h1.copy()
                for k in range(len(u) - 2, -1, -1):
                    b[k] = min(max(b[k], b[k + 1] - gmax * du[k]), b[k + 1] + gmax * du[k])
                wl = u / L
                h2 = f * (1.0 - wl) + b * wl
                if np.abs(h2 - h1).max() > 0.02:
                    n_grade += 1
            # hold the shared nodes: spread the correction linearly between them
            co = r["line"].coords
            pins = [k for k in range(1, len(co) - 1) if len(users.get(_key(co[k]), ())) > 1]
            if pins:
                ln = LineString(r["c"])
                sp = np.array([0.0] + [ln.project(shapely.Point(co[k])) for k in pins] + [L])
                order = np.argsort(sp)
                sp = sp[order]
                dp = np.interp(sp, u, h0) - np.interp(sp, u, h2)
                h2 = h2 + np.interp(u, sp, dp)
            if i in no_raise:
                # under a structure: never above the height the clearance rule left (h0) within 15 m of
                # the crossing, and the approach comes down to it at the slope limit (a plain clamp made
                # a step where the 15 m zone began)
                ub = np.full(len(u), np.inf)
                for sc in no_raise[i]:
                    near = np.abs(u - sc) < 15.0
                    ub[near] = np.minimum(ub[near], h0[near])
                if np.isfinite(ub).any():
                    gl = ((rules.rule(r["cls"], "max_grade") or (0.07, 0.0, 0.08))[2] - margin) if not structure else 0.08
                    du = np.diff(u)
                    he = np.minimum(h2, ub)
                    for k in range(1, len(u)):
                        he[k] = min(he[k], he[k - 1] + gl * du[k - 1])
                    for k in range(len(u) - 2, -1, -1):
                        he[k] = min(he[k], he[k + 1] + gl * du[k])
                    # the ends stay where the neighbouring pieces meet them (fade in over 8 m)
                    wend = np.clip(np.minimum(u, L - u) / 8.0, 0.0, 1.0)
                    wend = np.where(np.isfinite(ub), 1.0, wend)
                    h2 = h2 + (he - h2) * wend
            h_orig = np.interp(u, s, r["h"])
            if np.abs(h2 - h_orig).max() < 0.02:
                continue
            if not structure and np.abs(h1 - h0).max() > 0.05:
                n_kink += 1
            r["h"] = np.interp(s, u, h2)
            changed[i] = r
        rules.log_counts[("profile", "grade_limit", "roads")] += n_grade
        rules.log_counts[("profile", "smoothed", "roads")] += n_kink
        rules.log_counts[("profile", "dropped_to_ground", "roads")] += n_cap
        # the profiles moved heights after finish() set rel / elev: refresh them (audit 2026-11-21:
        # 4.4 km of ramp was draped and 1.2 km built on stale values)
        n_flip = 0
        for r in changed.values():
            was = r.get("elev")
            self._set_rel(r)
            n_flip += was != r.get("elev")
        rules.log_counts[("profile", "built_draped_flipped", "roads")] += n_flip
        print(f"  road profiles: {len(changed)} roads reshaped ({n_grade} grade-limited, {n_kink} smoothed, "
              f"{n_cap} dropped back to the ground), "
              f"shared nodes held ({time.time() - t0:.0f}s)", flush=True)

    def _blend_merges(self):
        """Slip roads (and other one-way pieces) that split off / merge into a bigger one-way road
        share its pavement up to the gore, but had their own height profile there: up to ~0.9 m
        apart, so the terrain (which takes the bigger road's height) creased, the lane sweep found
        steps and the slip road's edge line floated or sank. Where a vertex of the smaller road lies
        on the bigger road's surface it takes that road's height; past the gore the difference fades
        out over 40 m (never touching the far end). Differences over 2 m are real levels: left alone."""
        roads = self.R.roads
        n_roads = n_vert = 0
        for j, r in enumerate(roads):
            if r["cls"] not in RANK or not r["oneway"] or len(r.get("c", ())) < 3:
                continue
            partners = set(r.get("nbrs", ())) - {r.get("pred"), r.get("succ"), j}
            c, s = r["c"], r["s"]
            h = r["h"].copy()
            touched = False
            for i in partners:
                o = roads[i]
                if o["cls"] not in RANK or len(o.get("s", ())) < 2 or RANK[o["cls"]] < RANK[r["cls"]]:
                    continue
                if RANK[o["cls"]] == RANK[r["cls"]] and o["lanes"] <= r["lanes"]:
                    continue                      # equal roads: the one with more lanes leads
                poly = self.road_polys[i]
                if poly is None or poly.is_empty:
                    continue
                inside = shapely.contains_xy(poly, c[:, 0], c[:, 1])
                if not inside.any():
                    continue
                # which end of r touches o: blend from that end
                at_start = bool(inside[0]) or (not inside[-1] and np.argmax(inside) < len(inside) / 2)
                order = np.arange(len(c)) if at_start else np.arange(len(c))[::-1]
                run = []
                for k in order:
                    if not inside[k]:
                        break
                    run.append(k)
                if not run:
                    continue
                run = np.array(run)
                proj = shapely.line_locate_point(self.road_lines[i], shapely.points(c[run]))
                tgt = np.interp(proj, o["s"], o["h"])
                delta = tgt - h[run]
                if np.abs(delta).max() < 0.02 or np.abs(delta).max() > 2.0:
                    continue
                h[run] = tgt
                # fade the last difference out beyond the overlap
                k_last = run[-1]
                d_last = float(delta[-1])
                dist = np.abs(s - s[k_last])
                beyond = (s > s[k_last]) if at_start else (s < s[k_last])
                room = (s[-1] - s[k_last]) if at_start else s[k_last]
                L = min(40.0, max(room - 1.0, 1.0))
                w = np.where(beyond, smoothstep(1.0 - np.clip(dist / L, 0.0, 1.0)), 0.0)
                h = h + d_last * w
                touched = True
                n_vert += len(run)
            if touched:
                r["h"] = h
                self._set_rel(r)
                n_roads += 1
        rules.log_counts[("profile", "merge_blend", "roads")] += n_roads
        print(f"  merges: {n_roads} slip roads blended into the road they split from / join "
              f"({n_vert} vertices on its surface)", flush=True)

    # ---- 3D structures --------------------------------------------------------------
    def _drawn_by_other(self, i, r, left, right, z):
        """Segments of a built (elevated) cycle / foot path that lie on another road's or path's surface at
        nearly the same height (within 0.8 m): True = leave it out, the other one is drawn there. The
        other must rank higher (any road over a path; then the wider, then the lower index), so two paths
        never both drop the same stretch. None when nothing overlaps."""
        if r["cls"] not in SLOW_CLS or len(left) < 2:
            return None
        roads = self.R.roads
        mid = (left[:-1] + left[1:] + right[:-1] + right[1:]) / 4
        zm = (z[:-1] + z[1:]) / 2
        pi, ri = self.road_tree.query(shapely.points(mid), predicate="within")
        if not len(pi):
            return None
        out = np.zeros(len(mid), bool)
        my = (0, r["width"], -i)
        for k, j in zip(pi, ri):
            if j == i or out[k]:
                continue
            o = roads[j]
            if len(o["c"]) < 2 or o["tags"].get("tunnel") not in (None, "no"):
                continue
            if (int(o["cls"] not in SLOW_CLS), o["width"], -j) <= my:
                continue
            ho = float(np.interp(self.road_lines[j].project(shapely.Point(mid[k])), o["s"], o["h"]))
            if abs(ho - zm[k]) < 0.8:
                out[k] = True
        if out.any():
            self._n_drawn_once = getattr(self, "_n_drawn_once", 0) + int(out.sum())
            return out
        return None

    def _build_elevated(self):
        roads = self.R.roads
        T = self.T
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
        edge_c = []                # ground segments off the terrain: (i, k, side, P0, P1, o0, o1, z0, z1, g0, g1)
        E = rules.data().get("earthworks", {})
        MIN_H = float(E.get("min_height", 0.5))
        DECK_M = float(E.get("deck_margin", 0.5))
        for i, r in enumerate(roads):
            if len(r["c"]) < 2 or not (self._offgrade(r) or r["elev"]):
                continue
            left, right, z = self._edges(r)
            bl = self._pad_ends(r, r["built"])
            nv = r["n"]
            if r.get("_ext", (False, False))[0]:
                nv = np.vstack([nv[:1], nv])
            if r.get("_ext", (False, False))[1]:
                nv = np.vstack([nv, nv[-1:]])
            side_c = {1: [], -1: []}
            gl = T.raster(left[:, 0], left[:, 1])
            gr = T.raster(right[:, 0], right[:, 1])
            if r["H"] >= 0:
                gl = self._ground_beside(left, z, gl)
                gr = self._ground_beside(right, z, gr)
            cen = (left + right) / 2
            gc = T.raster(cen[:, 0], cen[:, 1])
            rl = self._pad_ends(r, r["rel"])
            colour = ROAD[r["cls"]][3]
            yoff = self._yoff(r)
            is_tunnel = r["H"] < 0
            is_bridge = r["H"] > 0
            dist = 0.0
            next_pillar = PILLAR_SPACING * 0.5
            rail_d = {1: 0.0, -1: 0.0}
            width = float(np.hypot(*(left[len(left) // 2] - right[len(right) // 2])))
            prev_deep = None
            seg_info = []          # (dist, seglen, cm0, d, z0, z1, deep): piers may slide along deep spans
            piers = []             # requested piers (dist along, offset across, width share)
            dup = self._drawn_by_other(i, r, left, right, z)
            # real pavement (BGT) shared with a parallel road on that side: one deck / one tube, so no
            # parapet or tunnel wall between the two roads; and real deck edges need no extra kerb strip
            op = r.get("bgt_open")
            open_ = {1: self._pad_ends(r, op[0]), -1: self._pad_ends(r, op[1])} if op is not None else None
            # (real deck edges: the parapet stands DECK_M beyond the LANES, not beyond the real edge - a kerb
            # strip of at least 0.15 m; lanes that fill the real pavement still get their 0.5 m)
            mgl = mgr = np.full(len(left), DECK_M)
            if "bgt_lr" in r and r["cls"] in RANK and r["oneway"]:
                sl_, sr_ = self._shoulder_profile(r)
                mgl = self._pad_ends(r, np.maximum(0.15, DECK_M - sl_ * r["fade"]))
                mgr = self._pad_ends(r, np.maximum(0.15, DECK_M - sr_ * r["fade"]))
            for k in range(len(left) - 1):
                L0, L1, R0, R1 = left[k], left[k + 1], right[k], right[k + 1]
                z0, z1 = z[k], z[k + 1]
                cm0, cm1 = (L0 + R0) / 2, (L1 + R1) / 2
                d = cm1 - cm0
                seglen = float(np.hypot(*d))
                if seglen < 1e-3:
                    continue
                if dup is not None and dup[k]:
                    # a path mapped on top of another road / path at the same height (shared
                    # cycle + foot path, sidewalk on a bridge): drawn once, by the other
                    prev_deep = None
                    dist += seglen
                    continue
                u = d / seglen
                nl = np.array([-u[1], u[0]])
                tile = tile_of(*((cm0 + cm1) / 2))
                # one rule (_built_mask): a deck with air below it or a tunnel is a structure, built
                # here; everything else lies on the ground (drawn in the ground cover at the road's
                # height) and only its sides are treated below (bank or retaining wall)
                deep = (not is_tunnel) and bool(bl[k] and bl[k + 1])
                ground = not deep and not is_tunnel
                if deep and DECK_M > 0:      # a deck carries a kerb strip between the lane edge and the parapet
                    L0, L1 = L0 + nv[k] * mgl[k], L1 + nv[k + 1] * mgl[k + 1]
                    R0, R1 = R0 - nv[k] * mgr[k], R1 - nv[k + 1] * mgr[k + 1]
                bin_ = self.elev_by_tile[tile]
                if ground:
                    if r["elev"]:
                        # a road with structure parts keeps the polygon of its ribbon: the ground
                        # parts go into the ground cover per segment
                        q = Polygon([L0, L1, R1, R0])
                        for t_ in tiles_of(q):
                            self.low_by_tile[t_].append((i, q))
                    for side, P0, P1, ga in ((1, L0, L1, gl), (-1, R0, R1, gr)):
                        if max(abs(z0 - ga[k]), abs(z1 - ga[k + 1])) >= MIN_H:
                            side_c[side].append((i, k, side, *P0, *P1, *(nv[k] * side), *(nv[k + 1] * side),
                                                 z0, z1, ga[k], ga[k + 1]))
                else:
                    segs += 1
                    surf = np.array([[*L0, z0 + yoff], [*L1, z1 + yoff], [*R1, z1 + yoff], [*R0, z0 + yoff]])
                    bin_["flat"].append((surf, colour))
                    bin_["coll"].append(np.array([[*L0, z0], [*L1, z1], [*R1, z1]]))
                    bin_["coll"].append(np.array([[*L0, z0], [*R1, z1], [*R0, z0]]))
                if prev_deep is not None and deep != prev_deep and not is_tunnel \
                        and min(gl[k], gr[k]) - 0.3 < z0 - 0.3:
                    # abutment where an open span meets a solid ramp (only below the road,
                    # never across it where the ground is higher than the deck)
                    zt = z0
                    bot = min(gl[k], gr[k]) - 0.3
                    face = u if deep else -u           # faces the open span
                    ab = np.array([[*L0, zt], [*R0, zt], [*R0, bot], [*L0, bot]])
                    # kit abutment (spill-through slope + cones) unless the slope would land on
                    # another road or the drop is small; else seat + wings in front of the old wall
                    W = width + 1.6
                    Hab = zt - (bot + 0.3)
                    joint = np.array([*cm0, zt])
                    full = Hab >= 3.0 and not self._blocks_road(i, infra.abutment_footprint(joint, face, W, Hab), zt)
                    if Hab >= 3.0 and not full:
                        drivespace.count("abutments", "slope left out")
                    ab_inst = []
                    if Hab >= 1.0:
                        infra.abutment(ab_inst, joint, face, W, Hab, full)
                    self._cands.append(dict(i=i, P0=L0, P1=R0, zlo=bot, zhi=zt, bin=bin_, what="abutments",
                                            lit=[] if full else [(ab, (face[0], 0.0, face[1]), C_CONCRETE)],
                                            cq=[ab], inst=ab_inst))
                prev_deep = deep
                if deep:
                    b0, b1 = z0 - DECK_THICKNESS, z1 - DECK_THICKNESS
                    t0_, t1_ = z0 + PARAPET, z1 + PARAPET
                    prof = "cycle_bridge_edge" if r["cls"] in SLOW_CLS else "viaduct_edge"
                    for side, P0, P1, out in ((1, L0, L1, nl), (-1, R0, R1, -nl)):
                        if open_ is not None and open_[side][k] and open_[side][k + 1]:
                            continue
                        inner = np.array([[*P0, z0], [*P1, z1], [*P1, t1_], [*P0, t0_]])
                        EP = np.array([P0, P1])
                        EZ = np.array([z0 + yoff, z1 + yoff])
                        EO = np.array([out, out])
                        inst = []
                        rail_d[side] = infra.repeats(inst, prof, EP, EZ, EO, rail_d[side])
                        self._cands.append(dict(i=i, P0=P0, P1=P1, zlo=min(z0, z1) - 0.3, zhi=max(t0_, t1_), bin=bin_,
                                                what="bridge edges", lit=infra.sweep(prof, EP, EZ, EO),
                                                cq=[inner], inst=inst))
                    under = np.array([[*L0, b0], [*L1, b1], [*R1, b1], [*R0, b0]])
                    bin_["lit"].append((under, (0.0, -1.0, 0.0), C_CONCRETE_DARK))
                    if next_pillar < dist:      # first open span after a solid stretch
                        next_pillar = dist + PILLAR_SPACING * 0.5
                    while next_pillar < dist + seglen:
                        offs = [0.0] if width < 14 else [-width * 0.3, width * 0.3]
                        for o in offs:
                            piers.append((next_pillar, o, width / len(offs)))
                        next_pillar += PILLAR_SPACING
                elif is_tunnel:
                    for side, P0, P1, inward, ga in ((1, L0, L1, -nl, gl), (-1, R0, R1, nl, gr)):
                        if open_ is not None and open_[side][k] and open_[side][k + 1]:
                            continue
                        top0 = max(min(z0 + TUNNEL_CLEARANCE, ga[k] - 0.1), z0 + TUNNEL_MIN_HEAD)
                        top1 = max(min(z1 + TUNNEL_CLEARANCE, ga[k + 1] - 0.1), z1 + TUNNEL_MIN_HEAD)
                        wall = np.array([[*P0, z0 - 0.05], [*P1, z1 - 0.05], [*P1, top1], [*P0, top0]])
                        self._cands.append(dict(i=i, P0=P0, P1=P1, zlo=min(z0, z1), zhi=max(top0, top1), bin=bin_,
                                                what="tunnel walls", lit=[(wall, (inward[0], 0.0, inward[1]), C_TUNNEL)],
                                                cq=[wall], inst=[]))
                    r0 = max(min(z0 + TUNNEL_CLEARANCE, gc[k] - 0.1), z0 + TUNNEL_MIN_HEAD)
                    r1 = max(min(z1 + TUNNEL_CLEARANCE, gc[k + 1] - 0.1), z1 + TUNNEL_MIN_HEAD)
                    roof = np.array([[*L0, r0], [*L1, r1], [*R1, r1], [*R0, r0]])
                    bin_["lit"].append((roof, (0.0, -1.0, 0.0), C_CONCRETE_DARK))
                seg_info.append((dist, seglen, cm0, d, z0, z1, deep))
                dist += seglen
            for sd in (1, -1):
                if side_c[sd]:
                    edge_c.append(np.array(side_c[sd], dtype=np.float64))
            real = self._bgt_pier_rows(i) if piers else None
            if real is not None:
                # the real pier rows of this bridge (BGT): placed where they stand, never slid along
                piers = [(at, 0.0, width, True) for at in real]
            for req in piers:
                self._place_pier(i, req, seg_info)
            if is_tunnel:
                # roads lying on the ground at the tunnel's level (the approach in its trough) end at
                # the mouth in the ground cover: inside the tube the ground belongs to the land above
                e0_, e1_ = r.get("_ext", (False, False))
                lu, ru = left[1 if e0_ else 0:len(left) - (1 if e1_ else 0)], right[1 if e0_ else 0:len(right) - (1 if e1_ else 0)]
                if len(lu) >= 2:
                    fp = shapely.make_valid(Polygon(np.vstack([lu, ru[::-1]])))
                    for j in self.road_tree.query(fp, predicate="intersects").tolist():
                        o = roads[j]
                        if j == i or o.get("H", 0) < 0 or len(o.get("s", ())) < 2:
                            continue
                        cen = self.road_polys[j].intersection(fp).representative_point() \
                            if not self.road_polys[j].intersection(fp).is_empty else None
                        if cen is None:
                            continue
                        hj = float(np.interp(self.road_lines[j].project(cen), o["s"], o["h"]))
                        hi = float(np.interp(self.road_lines[i].project(cen), r["s"], r["h"]))
                        if hj < hi + 2.5:
                            self.cover_clip[j].append(fp)
                for at_end in (False, True):
                    if tunnel_continues(i, at_end):
                        continue
                    k = len(left) - 1 if at_end else 0
                    kk = k - 1 if at_end else 1
                    dvec = ((left[k] + right[k]) - (left[kk] + right[kk])) / 2
                    dvec = dvec / max(np.hypot(*dvec), 1e-6)
                    roof = max(min(z[k] + TUNNEL_CLEARANCE, gc[k] - 0.1), z[k] + TUNNEL_MIN_HEAD)
                    # the mouth: a thin strip of ground is cut out across the road just inside the
                    # portal, so the land over the tunnel isn't joined to the approach road lying on
                    # the ground at road level (it closed the mouth like a curtain)
                    sidev = right[k] - left[k]
                    sidev = sidev / max(float(np.hypot(*sidev)), 1e-6) * 0.3
                    # (the edges are padded past the joint: back to the way's real end)
                    back = dvec * max(0.0, float(((left[k] + right[k]) / 2 - r["c"][-1 if at_end else 0]) @ dvec))
                    jl, jr = left[k] - back, right[k] - back
                    mouth = Polygon([jl - sidev + dvec * 0.02, jr + sidev + dvec * 0.02,
                                     jr + sidev - dvec * 0.5, jl - sidev - dvec * 0.5])
                    for t_ in tiles_of(mouth):
                        self.cut_by_tile[t_].append(mouth)
                    top = max(gl[k], gr[k]) + 0.4
                    lo = roof
                    if top - z[k] > 5.0:
                        # kit portal (frame, name band, light liner); the old face only above it
                        mid = (left[k] + right[k]) / 2
                        ktop = infra.portal(self.kit_by_tile[tile_of(*mid)], np.array([*mid, z[k] + yoff]), dvec, width)
                        lo = max(roof, z[k] + ktop)
                    if top > lo + 0.05:
                        portal = np.array([[*left[k], lo], [*right[k], lo], [*right[k], top], [*left[k], top]])
                        self._cands.append(dict(i=i, P0=left[k], P1=right[k], zlo=lo, zhi=top,
                                                bin=self.elev_by_tile[tile_of(*left[k])], what="portal faces",
                                                lit=[(portal, (dvec[0], 0.0, dvec[1]), C_CONCRETE)], cq=[], inst=[]))
        self._earthworks(edge_c)
        del edge_c
        trim_memory("after earthworks")
        # phase 2 (drive space): walls, bridge edges, abutment faces and portal faces are cut where
        # another road's drive space passes through them (0.5 m clearance), visuals + collision
        n_cut, n_gone = self._cut_cands(self._cands)
        print(f"  structures: {segs:,} elevated/sunken road segments; walls/edges: {n_cut:,} cut, {n_gone:,} of "
              f"{len(self._cands):,} left out where roads pass through; "
              f"{getattr(self, '_n_drawn_once', 0):,} path segments drawn once (on another road at that height)",
              flush=True)
        self._cands = []

    def _decks_over_roads(self, min_dh=2.0):
        """Two roads can't share the ground at different heights. Where a ground road lies min_dh or
        more above another ground road's surface (a street carried over a trough whose bridge way is
        mapped too short, a ramp over a sunken road without a bridge tag), there is air below it: those
        vertices are a deck (r["built"]), like _built_mask's "deck with air below". Without this the
        surface rule gave the spot to the more important road and the other got a pit or a tower."""
        roads = self.R.roads
        idx = np.array([i for i, r in enumerate(roads) if len(r.get("c", ())) >= 2 and "built" in r
                        and len(r["built"]) == len(r["c"]) and r.get("H", 0) >= 0
                        and self.road_polys[i] is not None and not self.road_polys[i].is_empty], dtype=np.int64)
        if not len(idx):
            return
        polys = np.array([self.road_polys[i] for i in idx], dtype=object)
        tree = shapely.STRtree(polys)
        a, b = tree.query(polys, predicate="intersects")
        hmin = np.array([float(np.min(roads[i]["h"])) for i in idx])
        hmax = np.array([float(np.max(roads[i]["h"])) for i in idx])
        keep = (a != b) & (hmax[a] - hmin[b] >= min_dh)          # a = the upper candidate
        n_v = n_r = 0
        a, b = a[keep], b[keep]
        order = np.argsort(a, kind="stable")
        a, b = a[order], b[order]
        starts = np.r_[0, np.nonzero(np.diff(a))[0] + 1, len(a)] if len(a) else np.zeros(1, np.int64)
        for g0, g1 in zip(starts[:-1], starts[1:]):
            ka = a[g0]
            i = int(idx[ka])
            r = roads[i]
            c = r["c"]
            el, er, _ = self._edges(r)                     # centre + both edges of the surface (0.2 m in)
            x0_, x1_ = r.get("_ext", (False, False))
            el, er = el[1 if x0_ else 0:len(el) - (1 if x1_ else 0)], er[1 if x0_ else 0:len(er) - (1 if x1_ else 0)]
            tests = [shapely.points(c), shapely.points(el + (c - el) * 0.05), shapely.points(er + (c - er) * 0.05)]
            built = r["built"].copy()
            linked = {r.get("pred"), r.get("succ"), *r.get("nbrs", ())}
            for kb in b[g0:g1]:
                j = int(idx[kb])
                o = roads[j]
                if j in linked:        # a road it joins (slip road and main road at a gore): one surface
                    continue
                for pts in tests:
                    inside = shapely.contains(polys[kb], pts) & ~built
                    if not inside.any():
                        continue
                    m = np.nonzero(inside)[0]
                    so = shapely.line_locate_point(self.road_lines[j], pts[m])
                    ho = np.interp(so, o["s"], o["h"])
                    bo = np.interp(so, o["s"], o["built"].astype(float)) > 0.5
                    built[m[(r["h"][m] - ho >= min_dh) & ~bo]] = True
            new = built & ~r["built"]
            if new.any():
                # at least one whole segment: the neighbours of a lone vertex join it
                grow = new.copy()
                grow[1:] |= new[:-1]
                grow[:-1] |= new[1:]
                r["built"] = r["built"] | grow
                r["elev"] = True
                n_v += int(new.sum())
                n_r += 1
        rules.log_counts[("earthworks", "deck_over_road", "roads")] += n_r
        print(f"  decks over lower roads: {n_v} vertices of {n_r} ground roads lie {min_dh:.0f} m or more above "
              f"another ground road: built as decks there", flush=True)

    def _earthworks(self, edge_c):
        """Sides of the ground roads that lie above / below the terrain (one road-surface builder,
        rulebook "earthworks"). edge_c = arrays with a row (road, segment, side, P0, P1, out0, out1,
        z0, z1, g0, g1) per road side segment whose edge is min_height off the ground beside it. Per segment:
        - bank (soft): the terrain beside it is fitted to the road at side_slope (fit_by_tile, used by
          _heights; the strip also becomes a grass verge in the ground cover so the toe has vertices);
        - retaining wall (hard): only where a neighbour - another road's ground surface, a building,
          a rail - is so close that the bank between them would be steeper than wall_slope. The wall
          stands in a thin strip cut out of the ground at the road edge (candidates: _cut_cands);
        - nothing: the side runs straight onto another road's surface at about the same height."""
        if not edge_c:
            print("  earthworks: none", flush=True)
            return
        t0 = time.time()
        E = rules.data().get("earthworks", {})
        S = float(E.get("side_slope", 0.5))
        WS = float(E.get("wall_slope", 1.0))
        WT = float(E.get("wall_thickness", 0.3))
        MAX_TOE = float(E.get("max_toe", 24.0))
        roads = self.R.roads
        EC = np.concatenate(edge_c)
        I = EC[:, 0].astype(np.int64)
        K = EC[:, 1].astype(np.int64)
        SD = EC[:, 2].astype(np.int64)
        P0, P1, O0, O1 = EC[:, 3:5], EC[:, 5:7], EC[:, 7:9], EC[:, 9:11]
        Z0, Z1, G0, G1 = EC[:, 11], EC[:, 12], EC[:, 13], EC[:, 14]
        N = len(I)
        M = (P0 + P1) / 2
        OM = O0 + O1
        OM = OM / np.maximum(np.hypot(OM[:, 0], OM[:, 1]), 1e-9)[:, None]
        ZM = (Z0 + Z1) / 2
        D0, D1 = Z0 - G0, Z1 - G1
        DM = np.maximum(np.abs(D0), np.abs(D1))
        toe = np.minimum(DM / S + 0.5, MAX_TOE)
        offs = np.stack([np.full(N, 0.35), toe / 3, toe * 2 / 3, toe], axis=1)            # (N, 4)
        pts = (M[:, None, :] + OM[:, None, :] * offs[:, :, None]).reshape(-1, 2)
        zz = np.repeat(ZM, 4)
        oo = offs.ravel()
        ii = np.repeat(I, 4)
        # 1. other roads' ground surfaces (the surface rule gives their height there)
        gidx = np.array([j for j, r in enumerate(roads) if len(r.get("c", ())) >= 2 and not r.get("elev")
                         and self.road_polys[j] is not None and not self.road_polys[j].is_empty], dtype=np.int64)
        gpolys = np.array([self.road_polys[j] for j in gidx], dtype=object)
        gtree = shapely.STRtree(gpolys)
        fixed = [b[0] for b in self.R.buildings] + list(getattr(self, "rail_polys", []))
        ftree = shapely.STRtree(np.array(fixed, dtype=object)) if fixed else None
        tun = [j for j, r in enumerate(roads) if r.get("elev") and r.get("H", 0) < 0 and len(r.get("s", ())) >= 2]
        ttree = shapely.STRtree(np.array([self.road_polys[j].buffer(2.0, quad_segs=2) for j in tun], dtype=object)) \
            if tun else None
        hr = np.full(len(pts), np.nan)
        own = np.full(len(pts), -1, dtype=np.int64)
        steep = np.zeros(len(pts), bool)
        CH = 100000                                  # in chunks: the point objects are big
        for a in range(0, len(pts), CH):
            sl_ = slice(a, a + CH)
            pc, zc, oc, ic = pts[sl_], zz[sl_], oo[sl_], ii[sl_]
            hr[sl_], own[sl_] = surface.resolve(roads, self.road_lines, self.road_prio, gidx, gpolys, pc, tree=gtree)
            oth = (own[sl_] >= 0) & (own[sl_] != ic)
            st = oth & (np.abs(zc - np.where(oth, hr[sl_], zc)) > WS * oc + 0.3)
            pp_ = shapely.points(pc)
            # 2. buildings and rails: fixed at the natural ground; an obstacle where the bank would move it
            if ftree is not None:
                pi, _ = ftree.query(pp_, predicate="within")
                pi = np.unique(pi)
                # (not where the probe lies on a road's ground surface: the road decides the height there,
                # no bank reaches the building / rail - a rail under the new A16 put retaining walls
                # between the two branches of a fork, reports "wall through road")
                pi = pi[own[sl_][pi] < 0]
                if len(pi):
                    g = self.T.raster(pc[pi, 0], pc[pi, 1])
                    moved = np.abs(np.clip(g, zc[pi] - S * oc[pi], zc[pi] + S * oc[pi]) - g) > 0.3
                    st[pi[moved]] = True
            # 3. tunnels: a bank that would dig into the ground over a tube -> wall
            if ttree is not None:
                pi, ti = ttree.query(pp_, predicate="within")
                for jj in np.unique(ti):
                    j = tun[jj]
                    m = pi[ti == jj]
                    m = m[ic[m] != j]
                    if not len(m):
                        continue
                    sl = shapely.line_locate_point(self.road_lines[j], pp_[m])
                    roof = np.interp(sl, roads[j]["s"], roads[j]["h"]) + TUNNEL_MIN_HEAD + 0.3
                    st[m[zc[m] + S * oc[m] < roof]] = True
            steep[sl_] = st
            del pp_
        other = (own >= 0) & (own != ii)
        steep = steep.reshape(N, 4)
        other = other.reshape(N, 4)
        own4 = own.reshape(N, 4)
        hr4 = hr.reshape(N, 4)
        hard = steep.any(axis=1)
        # deep below the ground = a trough with walls (tunnel approaches, underpasses), not a wide cutting
        hard |= np.minimum(D0, D1) < -float(E.get("wall_below", 99.0))
        # tunnel approaches are concrete troughs: roads within reach of a tunnel (along the network)
        TR = E.get("trough", {})
        import heapq
        fam = lambda c_: c_[:-5] if c_.endswith("_link") else c_
        dist_t = {j: 0.0 for j, r in enumerate(roads) if r.get("H", 0) < 0 and len(r.get("s", ())) >= 2
                  and r["cls"] in RANK and float(r["s"][-1]) >= float(TR.get("min_tunnel", 25.0))}
        # (main-road tunnels: cycle / foot underpasses and building passages keep their banks)
        heap = [(0.0, j) for j in dist_t]
        heapq.heapify(heap)
        reach = float(TR.get("reach", 250.0))
        ends_ = defaultdict(list)                    # roads by end node (ways are split where the tunnel tag starts)
        ekey = lambda r, at_end: tuple(np.round(r["line"].coords[-1 if at_end else 0][:2], 1))
        for j, r in enumerate(roads):
            if len(r.get("s", ())) >= 2:
                ends_[ekey(r, False)].append(j)
                ends_[ekey(r, True)].append(j)
        while heap:
            d_, j = heapq.heappop(heap)
            if d_ > dist_t.get(j, np.inf):
                continue
            rj = roads[j]
            for k_ in set(ends_[ekey(rj, False)]) | set(ends_[ekey(rj, True)]):
                if k_ == j or roads[k_].get("H", 0) < 0 or fam(roads[k_]["cls"]) != fam(rj["cls"]):
                    continue
                nd = d_ + float(roads[k_]["s"][-1])
                if nd - float(roads[k_]["s"][-1]) <= reach and nd < dist_t.get(k_, np.inf):
                    dist_t[k_] = nd
                    heapq.heappush(heap, (nd, k_))
        appr = np.array(sorted(j for j in dist_t if roads[j].get("H", 0) == 0), dtype=np.int64)
        trough = np.isin(I, appr) & (np.minimum(D0, D1) < -float(TR.get("depth", 1.0)))
        # (not between the carriageways of one trough, or where another road's surface begins right there)
        trough &= ~other[:, 0] & ~other[:, 1]
        margin = np.where(trough & ~hard, float(TR.get("margin", 0.6)), 0.0)   # room for it: nothing is close
        hard |= trough
        # the side runs onto another road's surface at about the same height (junction, merge, the next
        # piece of the same road): neither bank nor wall
        onto = (own4[:, 0] >= 0) & ~steep[:, 0] & (np.abs(ZM - np.where(own4[:, 0] >= 0, hr4[:, 0], ZM)) <= 0.65)
        kind = np.where(hard, 2, np.where(onto, 0, 1))
        # short banks between two walls become wall too (no one-segment gaps in a retaining wall)
        grp = I * 2 + (SD > 0)
        for j in np.nonzero(kind == 1)[0]:
            before = any(j - m >= 0 and grp[j - m] == grp[j] and K[j] - K[j - m] <= 2 and kind[j - m] == 2 for m in (1, 2))
            after = any(j + m < N and grp[j + m] == grp[j] and K[j + m] - K[j] <= 2 and kind[j + m] == 2 for m in (1, 2))
            if before and after:
                kind[j] = 3
        kind[kind == 3] = 2
        dbg = os.environ.get("NLMAP_EARTH_DEBUG")          # "e,n,r": why each side segment there got what it got
        if dbg:
            de, dn, dr = [float(v) for v in dbg.split(",")]
            for j in np.nonzero(np.hypot(M[:, 0] - de, M[:, 1] - dn) < dr)[0]:
                print(f"  earth {int(I[j])} {roads[int(I[j])]['cls']} seg {int(K[j])} side {int(SD[j])} at {M[j][0]:.1f},{M[j][1]:.1f} "
                      f"z {ZM[j]:.2f} d {D0[j]:.2f}/{D1[j]:.2f} toe {toe[j]:.1f} kind {['none', 'bank', 'wall'][int(kind[j])]} "
                      f"own {own4[j].tolist()} h {np.round(hr4[j], 2).tolist()} steep {steep[j].astype(int).tolist()} "
                      f"trough {bool(trough[j])} onto {bool(onto[j])}", flush=True)
        seglen = np.hypot(*(P1 - P0).T)
        # banks
        for j in np.nonzero(kind == 1)[0]:
            w = toe[j] + 0.5
            strip = Polygon([P0[j], P1[j], P1[j] + O1[j] * w, P0[j] + O0[j] * w])
            if not strip.is_valid or strip.area < 0.01:
                continue
            # compact: 4 corners + the two road heights (corners 0, 1 = the road edge)
            rec = np.array([*P0[j], *P1[j], *(P1[j] + O1[j] * w), *(P0[j] + O0[j] * w), Z0[j], Z1[j]], np.float64)
            for t_ in tiles_of(strip):
                self.fit_by_tile[t_].append(rec)
        # retaining walls
        for j in np.nonzero(kind == 2)[0]:
            i = int(I[j])
            mg = float(margin[j])
            E0_, E1_ = P0[j] - O0[j] * 0.05, P1[j] - O1[j] * 0.05         # just inside the road edge
            A0, A1 = (P0[j] + O0[j] * mg, P1[j] + O1[j] * mg) if mg > 0 else (E0_, E1_)   # inner face
            Q0, Q1 = A0 + O0[j] * WT, A1 + O1[j] * WT                     # outer face
            z0, z1, g0, g1 = float(Z0[j]), float(Z1[j]), float(G0[j]), float(G1[j])
            d0, d1 = z0 - g0, z1 - g1
            p0 = PARAPET * float(smoothstep((d0 - 0.5) / 0.8))
            p1 = PARAPET * float(smoothstep((d1 - 0.5) / 0.8))
            top0, top1 = max(z0 + p0, g0), max(z1 + p1, g1)
            bot0, bot1 = min(z0, g0) - 0.3, min(z1, g1) - 0.3
            out = OM[j]
            lit = []
            outer = np.array([[*Q0, top0], [*Q1, top1], [*Q1, bot1], [*Q0, bot0]])
            inner = np.array([[*A0, z0 - 0.05], [*A1, z1 - 0.05], [*A1, top1], [*A0, top0]])
            cap = np.array([[*A0, top0], [*A1, top1], [*Q1, top1], [*Q0, top0]])
            if d0 > 0.08 or d1 > 0.08:
                lit.append((outer, (out[0], 0.0, out[1]), C_CONCRETE))
            if top0 > z0 + 0.03 or top1 > z1 + 0.03:
                lit.append((inner, (-out[0], 0.0, -out[1]), C_PARAPET if (d0 > 0 or d1 > 0) else C_TUNNEL))
            lit.append((cap, (0.0, 1.0, 0.0), C_CONCRETE))
            cq_ = [inner] if (top0 > z0 + 0.1 or top1 > z1 + 0.1) else []
            if mg > 0:      # trough: a concrete margin at road level between the road edge and the wall
                shelf = np.array([[*E0_, z0], [*E1_, z1], [*A1, z1], [*A0, z0]])
                lit.append((shelf, (0.0, 1.0, 0.0), C_CONCRETE))
                cq_.append(shelf)
            cut = np.array([[*E0_, 0.0], [*E1_, 0.0], [*Q1, 0.0], [*Q0, 0.0]])
            self._cands.append(dict(i=i, P0=P0[j], P1=P1[j], zlo=min(bot0, bot1), zhi=max(top0, top1),
                                    bin=self.elev_by_tile[tile_of(*M[j])], what="ramp walls", lit=lit,
                                    cq=cq_, inst=[], cut=cut,
                                    # a retaining wall only gives way to a road that really passes through
                                    # it (reaches 1 m inside the edge), not to one overlapping the edge
                                    T0=P0[j] - O0[j] * 1.0, T1=P1[j] - O1[j] * 1.0))
        km = lambda m: float(seglen[m].sum()) / 1000.0
        rules.log_counts[("earthworks", "bank", "m")] += int(seglen[kind == 1].sum())
        rules.log_counts[("earthworks", "wall", "m")] += int(seglen[kind == 2].sum())
        self.earth_stats = {"bank_km": km(kind == 1), "wall_km": km(kind == 2), "onto_km": km(kind == 0),
                            "trough_km": km((kind == 2) & trough)}
        print(f"  earthworks: {N:,} road-side segments off the ground: bank {km(kind == 1):.1f} km, retaining wall "
              f"{km(kind == 2):.1f} km (tunnel-approach troughs {km((kind == 2) & trough):.1f} km), onto another road "
              f"{km(kind == 0):.1f} km ({time.time() - t0:.0f}s)", flush=True)

    def _cut_cands(self, cands, clearance=0.5):
        """Cut wall-like candidates (dicts: i, P0, P1, zlo, zhi, bin, what, lit [(quad, n, col)],
        cq [collision quads], inst [kit instances]) out of other roads' drive space and add the rest.
        Quads have vertices 0, 3 at P0 and 1, 2 at P1. Footways don't cut walls (sidewalks are mapped
        alongside the kerb, i.e. where the wall stands)."""
        if not cands:
            return 0, 0
        ds = self.ds
        free = ds.free_intervals(np.array([c.get("T0", c["P0"]) for c in cands]),
                                 np.array([c.get("T1", c["P1"]) for c in cands]),
                                 np.array([c["zlo"] for c in cands]), np.array([c["zhi"] for c in cands]),
                                 np.array([c["i"] for c in cands]), clearance=clearance,
                                 kinds=(drivespace.MOTOR, drivespace.SLOW))
        rm, _ = patches.circles(getattr(self, "P", None), "wall")
        if rm:
            # walls removed in the map editor (data/map_patches.json)
            free = [patches.subtract(iv, patches.cut_intervals(rm, c["P0"], c["P1"])) for c, iv in zip(cands, free)]
        n_cut = n_gone = 0
        for c, iv in zip(cands, free):
            what = c["what"]
            whole = len(iv) == 1 and iv[0][0] <= 1e-6 and iv[0][1] >= 1.0 - 1e-6
            if not whole:
                L = float(np.hypot(*(np.asarray(c["P1"]) - np.asarray(c["P0"]))))
                kept = sum(b - a for a, b in iv)
                drivespace.count(what, "m cut", L * (1.0 - kept))
                mid = (np.asarray(c["P0"]) + np.asarray(c["P1"])) / 2
                if iv:
                    n_cut += 1
                    drivespace.count(what, "cut", at=mid)
                else:
                    n_gone += 1
                    drivespace.count(what, "dropped", at=mid)
            bin_ = c["bin"]
            for a, b in iv:
                if "cut" in c:       # retaining wall: the strip of ground it stands in is cut out
                    cq_ = c["cut"] if whole else drivespace.cut_quad(c["cut"], a, b)
                    cpoly = Polygon(cq_[:, :2])
                    if cpoly.area > 1e-4:
                        for t_ in tiles_of(cpoly):
                            self.cut_by_tile[t_].append(cpoly)
                for q, nrm, col in c["lit"]:
                    bin_["lit"].append((q if whole else drivespace.cut_quad(q, a, b), nrm, col))
                for q in c["cq"]:
                    qq = q if whole else drivespace.cut_quad(q, a, b)
                    bin_["coll"].extend([qq[[0, 1, 2]], qq[[0, 2, 3]]])
            P0 = np.asarray(c["P0"], float)
            dd = np.asarray(c["P1"], float) - P0
            L2 = max(float(dd @ dd), 1e-9)
            for inst in c["inst"]:
                t = float((np.array([inst[1], inst[2]]) - P0) @ dd / L2)
                t = min(max(t, 0.0), 1.0)
                if whole or any(a - 1e-6 <= t <= b + 1e-6 for a, b in iv):
                    self.kit_by_tile[tile_of(inst[1], inst[2])].append(inst)
        return n_cut, n_gone

    def _build_guardrails(self):
        """Steel guardrails: along the median side of motorway/trunk carriageways (an opposite
        carriageway within 40 m on the left, only where the median has room for the beam), and along
        any main road edge where the ground drops more than 1.5 m (embankments) or the official data
        maps a rail. Never on parts built as structures (they have parapets/walls). Every run is cut
        out of other roads' drive space at its height (drivespace.py: 1 m clear of other roads -
        slip roads, median crossings, junctions -, the opposite carriageway and cycle paths only
        never touched), runs < 12 m are dropped, cut ends get the kit terminals (lowered ends).
        Beam (swept w_beam) + posts + collision wall."""
        roads = self.R.roads
        T = self.T
        ds = self.ds
        K = infra.kit()["parts"]["guardrail"]
        beam = float(K["dims"]["depth"])            # beam + post depth behind the traffic face
        t_len = float(K["nodes"]["TerminalIn"].get("unit", 4.0))
        MIN_GAP = beam + 0.6                         # median width the rail needs (0.3 m each side)
        rails = 0
        n_term = 0
        for i, r in enumerate(roads):
            if r["cls"] not in RANK or len(r["c"]) < 3 or r["H"] != 0:
                continue
            if r["tags"].get("junction") in ("roundabout", "circular"):
                continue
            left, right, z = self._edges(r)
            rel = self._pad_ends(r, r["rel"])
            built = self._pad_ends(r, r["built"]) if r["elev"] else np.zeros(len(z), bool)
            for side, P in ((1, left), (-1, right)):
                # outward normal per vertex
                e0, e1 = r.get("_ext", (False, False))
                nrm = r["n"]
                if e0:
                    nrm = np.vstack([nrm[:1], nrm])
                if e1:
                    nrm = np.vstack([nrm, nrm[-1:]])
                nrm = nrm * side
                want = np.zeros(len(P), bool)
                opp = getattr(self, "_opp", {}).get(i)
                median = np.zeros(len(P), bool)
                narrow = np.zeros(len(P), bool)
                off = np.full(len(P), 0.6)
                if side == 1 and r["oneway"] and r["cls"] in ("motorway", "trunk") and opp is not None:
                    d = self._pad_ends(r, opp[0])
                    median = np.isfinite(d) & (d < 40.0)
                    # in the middle of a narrow median, else 0.45 m off the edge; no rail where the
                    # median is too narrow for it (or the carriageways overlap)
                    gap = d - self._pad_ends(r, r["half"] + self._shoulders(r)[0]) - self._pad_ends(r, opp[1])
                    if "pave" in r:
                        gap = gap - 2.0 * self._pad_ends(r, r["pave"])
                    narrow = median & ~(np.isfinite(gap) & (gap >= MIN_GAP))
                    median &= ~narrow
                    off = np.where(np.isfinite(gap), np.clip((gap - beam) / 2.0, 0.3, 0.45), 0.45)
                probe = P + nrm * 4.0
                g = T.raster(probe[:, 0], probe[:, 1])
                want |= (z - g) > 1.5
                # official guardrails (WKD geleiderails, official.py): runs along the OSM line as fractions
                orails = [(f0, f1) for f0, f1, sd in r.get("official_rails", ()) if sd == side]
                if orails:
                    seg = np.hypot(*np.diff(P, axis=0).T)
                    frac = np.concatenate([[0.0], np.cumsum(seg)]) / max(float(seg.sum()), 1e-6)
                    for f0, f1 in orails:
                        want |= (frac >= f0) & (frac <= f1)
                want &= ~built
                if narrow.any():
                    drivespace.count("guardrails", "median too narrow (vertices)", int((want & narrow).sum()))
                    want &= ~narrow
                want |= median & (rel < 2.0)          # median barrier also along troughs and ramps
                if not want.any():
                    continue
                pos = P + nrm * off[:, None]
                # pieces of <= 2 m along every wanted segment
                pa, pb, za_, zb_, na_, nb_, ks = [], [], [], [], [], [], []
                for k in range(len(pos) - 1):
                    if not (want[k] and want[k + 1]):
                        continue
                    seg = float(np.hypot(*(pos[k + 1] - pos[k])))
                    if seg < 0.05 or seg > 20.0:
                        continue
                    m = max(1, int(np.ceil(seg / 2.0)))
                    t = np.linspace(0.0, 1.0, m + 1)
                    A = pos[k] + (pos[k + 1] - pos[k]) * t[:, None]
                    Z = z[k] + (z[k + 1] - z[k]) * t
                    N = nrm[k] + (nrm[k + 1] - nrm[k]) * t[:, None]
                    N = N / np.maximum(np.hypot(N[:, 0], N[:, 1]), 1e-9)[:, None]
                    pa.append(A[:-1]); pb.append(A[1:]); za_.append(Z[:-1]); zb_.append(Z[1:])
                    na_.append(N[:-1]); nb_.append(N[1:]); ks.append(np.full(m, k))
                if not pa:
                    continue
                pa, pb = np.concatenate(pa), np.concatenate(pb)
                za_, zb_ = np.concatenate(za_), np.concatenate(zb_)
                na_, nb_ = np.concatenate(na_), np.concatenate(nb_)
                ks = np.concatenate(ks)
                # drive space: the beam (traffic face .. back) must stay 1 m clear of other roads at its
                # height; the opposite carriageway (anti-parallel one-way road) and non-motor roads
                # only must not be touched
                ca = pa + na_ * (beam / 2)
                cb = pb + nb_ * (beam / 2)
                lines = shapely.linestrings(np.stack([ca, cb], axis=1))
                geoms = shapely.buffer(lines, beam / 2 + 1.0, quad_segs=1)
                gi, rj, _, _, _ = ds.clash_many(geoms, np.minimum(za_, zb_) - 0.2, np.maximum(za_, zb_) + 0.85,
                                                owner=np.full(len(geoms), i))
                blocked = np.zeros(len(pa), bool)
                if len(gi):
                    pk = np.array([ds.pos[int(j)] for j in rj], dtype=np.int64)
                    dist = shapely.distance(lines[gi], ds.polys[pk])
                    u = cb[gi] - ca[gi]
                    u = u / np.maximum(np.hypot(u[:, 0], u[:, 1]), 1e-9)[:, None]
                    mid = (ca[gi] + cb[gi]) / 2
                    sj = shapely.line_locate_point(ds.lines[pk], shapely.points(mid))
                    clr = np.full(len(gi), 1.0)
                    for q in range(len(gi)):
                        o = roads[int(rj[q])]
                        if ds.kind[pk[q]] != drivespace.MOTOR:
                            clr[q] = 0.05
                            continue
                        if not o["oneway"] or o["cls"].endswith("_link"):
                            continue
                        kk = int(np.clip(np.searchsorted(o["s"], sj[q]), 1, len(o["c"]) - 1))
                        tj = o["c"][kk] - o["c"][kk - 1]
                        tj = tj / max(float(np.hypot(*tj)), 1e-9)
                        if float(u[q] @ tj) < -0.7:
                            clr[q] = 0.05
                    hit = dist < beam / 2 + clr
                    blocked[gi[hit]] = True
                    for q in np.unique(gi[hit]):
                        if q == 0 or not blocked[q - 1]:
                            drivespace.count("guardrails", "cut", at=(pa[q] + pb[q]) / 2)
                rm_w = patches.circles(getattr(self, "P", None), "wall")[0]
                if rm_w:              # guardrails removed in the map editor
                    for q in range(len(pa)):
                        if patches.cut_intervals(rm_w, pa[q], pb[q]):
                            blocked[q] = True
                # runs of consecutive free pieces
                runs = []
                cur = []
                for q in range(len(pa)):
                    cont = cur and ks[q] - ks[cur[-1]] <= 1 and np.hypot(*(pa[q] - pb[cur[-1]])) < 0.01
                    if blocked[q] or not cont:
                        if cur:
                            runs.append(cur)
                        cur = []
                    if not blocked[q]:
                        cur.append(q)
                if cur:
                    runs.append(cur)
                cut_m = float(np.hypot(*(pb[blocked] - pa[blocked]).T).sum()) if blocked.any() else 0.0
                if cut_m:
                    drivespace.count("guardrails", "m cut", cut_m)
                for run in runs:
                    q0, q1 = run[0], run[-1]
                    # keep original vertices (+ the run ends): pieces of one segment are collinear
                    sel = [q for q in run if q == q0 or ks[q] != ks[q - 1]]
                    EP = np.vstack([pa[sel], pb[q1:q1 + 1]])
                    EZ = np.r_[za_[sel], zb_[q1]]
                    EO = np.vstack([na_[sel], nb_[q1:q1 + 1]])
                    sl = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(EP, axis=0).T))])
                    L = float(sl[-1])
                    if L < 12.0:
                        drivespace.count("guardrails", "short runs dropped")
                        continue
                    # terminals (lowered ends) where the run stops short of a structure it would meet
                    k0, k1 = int(ks[q0]), int(ks[q1]) + 1
                    term0 = not (k0 > 0 and built[k0 - 1])
                    term1 = not (k1 + 1 < len(built) and built[k1 + 1])
                    if median[k0] and off[k0] < 0.45:
                        term0 = False                 # narrow median: the flare would reach the other side
                    if median[min(k1, len(median) - 1)] and off[min(k1, len(off) - 1)] < 0.45:
                        term1 = False
                    a = t_len if term0 else 0.0
                    b = L - (t_len if term1 else 0.0)

                    def at(sv):
                        p = np.array([np.interp(sv, sl, EP[:, 0]), np.interp(sv, sl, EP[:, 1])])
                        o = np.array([np.interp(sv, sl, EO[:, 0]), np.interp(sv, sl, EO[:, 1])])
                        return p, float(np.interp(sv, sl, EZ)), o / max(np.hypot(*o), 1e-9)
                    inner = (sl > a) & (sl < b)
                    pts = [at(a)] + [(EP[k], float(EZ[k]), EO[k]) for k in np.nonzero(inner)[0]] + [at(b)]
                    BP = np.array([p for p, _, _ in pts])
                    BZ = np.array([zz for _, zz, _ in pts])
                    BO = np.array([o for _, _, o in pts])
                    tile = tile_of(*BP[len(BP) // 2])
                    bin_ = self.elev_by_tile[tile]
                    for q in run:
                        report.seg("guardrail", i, side, int(ks[q]), float(np.hypot(*(pb[q] - pa[q]))))
                    bin_["lit"].extend(infra.sweep("w_beam", BP, BZ, BO))
                    infra.repeats(self.kit_by_tile[tile], "w_beam", BP, BZ, BO, 0.0)
                    for k in range(len(EP) - 1):
                        A, Bq = EP[k], EP[k + 1]
                        wall = np.array([[*A, EZ[k] - 0.2], [*Bq, EZ[k + 1] - 0.2], [*Bq, EZ[k + 1] + 0.85],
                                         [*A, EZ[k] + 0.85]])
                        self.elev_by_tile[tile_of(*((A + Bq) / 2))]["coll"].extend([wall[[0, 1, 2]], wall[[0, 2, 3]]])
                        rails += 1
                    fwd = None
                    for end, want_t in ((0, term0), (1, term1)):
                        if not want_t:
                            continue
                        sv = 0.0 if end == 0 else L
                        p, zz, o = at(sv)
                        alongz = np.array([o[1], -o[0]])
                        v = EP[min(1, len(EP) - 1)] - EP[0] if end == 0 else EP[-1] - EP[-2]
                        fwd = float(alongz @ v) > 0
                        if end == 0:
                            name, so = ("TerminalIn", 0.0) if fwd else ("TerminalOut", t_len)
                        else:
                            name, so = ("TerminalOut", L - t_len) if fwd else ("TerminalIn", L)
                        p, zz, o = at(so)
                        alongz = np.array([o[1], -o[0]])
                        self.kit_by_tile[tile_of(*p)].append((f"guardrail/{name}", float(p[0]), float(p[1]), zz,
                                                              infra.yaw_of(alongz), 1.0, 1.0, 1.0))
                        n_term += 1
        drivespace.count("guardrails", "terminals", n_term)
        print(f"  guardrails: {rails:,} segments, {n_term:,} terminals", flush=True)

    def _ground_beside(self, P, z, g):
        """Ground at road edges P: AHN, or where AHN measured none (embankments it didn't classify
        as ground) the smooth surface-model height when it is close to the road height z."""
        meas = self.T.measured(P[:, 0], P[:, 1])
        d = self.T.dsm_at(P[:, 0], P[:, 1])
        rng_ = self.T.dsm_range(P[:, 0], P[:, 1])
        use = ~meas & np.isfinite(d) & (rng_ < 1.0) & (np.abs(d - z) < 1.5)
        out = g.copy()
        out[use] = d[use]
        return out

    def _bgt_pier_rows(self, i):
        """Distances along road i where the BGT has pier rows under its deck, or None when the BGT doesn't
        know this bridge (no extract, or no deck outline here): then the piers are spaced by rule."""
        bg = getattr(self.R, "bgt", None)
        if not bg or not bg["decks"]:
            return None
        if not hasattr(self, "_bgt_trees"):
            self._bgt_trees = (shapely.STRtree(bg["decks"]),
                               shapely.STRtree(bg["piers"]) if bg["piers"] else None)
            self.bgt_rows = [0, 0]
        dtree, ptree = self._bgt_trees
        rib = self.road_polys[i]
        line = self.road_lines[i]
        on_deck = len(dtree.query(line, predicate="intersects")) > 0
        if not on_deck:
            return None
        self.bgt_rows[0] += 1
        if ptree is None:
            return []
        ss = sorted(float(line.project(bg["piers"][k].centroid))
                    for k in ptree.query(rib, predicate="intersects")
                    if rib.contains(bg["piers"][k].centroid))
        rows, cur = [], []
        for v in ss:
            if cur and v - cur[-1] > 6.0:
                rows.append(float(np.mean(cur)))
                cur = []
            cur.append(v)
        if cur:
            rows.append(float(np.mean(cur)))
        self.bgt_rows[1] += len(rows)
        return rows

    def _place_pier(self, i, req, seg_info):
        """Pier requested at distance `at` along road i's deep span (offset o across): placed where its
        footprint (+0.5 m) is clear of every other road's drive space, sliding along the span up to
        0.45 x PILLAR_SPACING either way; left out (the span gets longer) when no spot is free."""
        at, o, wshare = req[:3]
        step = 2.0
        deltas = [0.0]
        k = 1
        while k * step <= PILLAR_SPACING * 0.45 and len(req) < 4:
            deltas += [k * step, -k * step]
            k += 1
        pos0 = None
        for dlt in deltas:
            s_ = at + dlt
            seg = next((x for x in seg_info if x[0] <= s_ < x[0] + x[1]), None)
            if seg is None or not seg[6]:
                continue
            d0, L, cm0, d, z0, z1, _ = seg
            t = (s_ - d0) / L
            u = d / L
            nl = np.array([-u[1], u[0]])
            pc = cm0 + d * t + nl * o
            if pos0 is None:
                pos0 = pc
            ztop = z0 + (z1 - z0) * t - DECK_THICKNESS
            # footing on the finished ground (fitted to the roads around it: a pier beside a sunken
            # road stood on the natural ground level, floating above the cutting - report 2026-11-28_13-59-55)
            ground = self._ground_at(pc, skip=i) - 0.15
            base = min(ground, WATER_NAP) - 3.0
            if self._pillar(i, pc, u, nl, ztop, base, ground, wshare):
                if dlt:
                    drivespace.count("piers", "moved", at=pc)
                drivespace.count("piers", "placed")
                report.pier(i, True, pc)
                return True
        drivespace.count("piers", "dropped", at=pos0)
        report.pier(i, False, pos0)
        return False

    def _pillar(self, i, pc, u, nl, ztop, base, ground=None, width=8.0):
        """Pier under a deep span: a kit pier picked by road class, deck width and water
        (infra.pier_kind; the old concrete box only where no kit pier fits) + collision boxes around its
        columns. Returns False (nothing placed) when its footprint meets another road's drive space."""
        lit, coll, inst = [], [], []
        r = self.R.roads[i]
        if patches.in_circles(patches.circles(getattr(self, "P", None), "pillar")[0], pc[0], pc[1]):
            return False                     # removed in the map editor
        kind = None
        foot = ground if ground is not None else base
        if ground is not None:
            in_water = len(self.water_tree.query(shapely.Point(pc), predicate="within")) > 0
            foot = max(ground, WATER_NAP - 0.4) if in_water else ground
            kind = infra.pier_kind(r["cls"], width, in_water, r["cls"] in SLOW_CLS)
            if not infra.pier(inst, kind, pc, foot, ztop, u, width):
                kind = None
        parts, boxes = drivespace.pier_footprint(kind, pc, u, width, ztop, foot)
        geoms = [g.buffer(0.5 if k < len(parts) - 1 or kind is None else 0.3, quad_segs=1)
                 for k, (g, _, _) in enumerate(parts)]
        hit = self.ds.clash_many(geoms, [p[1] for p in parts], [p[2] for p in parts], owner=[i] * len(parts))[0]
        if len(hit):
            return False
        for c, hx, hz in boxes:
            corners = [c + u * hz + nl * hx, c - u * hz + nl * hx, c - u * hz - nl * hx, c + u * hz - nl * hx]
            for a_, b_ in zip(corners, corners[1:] + corners[:1]):
                mid = (a_ + b_) / 2 - c
                nrm = mid / max(np.hypot(*mid), 1e-6)
                q = np.array([[*a_, ztop], [*b_, ztop], [*b_, base], [*a_, base]])
                if not inst:
                    lit.append((q, (nrm[0], 0.0, nrm[1]), C_CONCRETE))
                coll.extend([q[[0, 1, 2]], q[[0, 2, 3]]])
        bin_ = self.elev_by_tile[tile_of(*pc)]
        bin_["lit"].extend(lit)
        bin_["coll"].extend(coll)
        for x in inst:
            self.kit_by_tile[tile_of(x[1], x[2])].append(x)
        return True

    def _blocks_road(self, i, corners, z):
        """True when the ground area `corners` (up to height z) meets another road's drive space
        (not i itself or its straight-on continuations)."""
        poly = Polygon(corners)
        g = float(self.T.raster(np.array([poly.centroid.x]), np.array([poly.centroid.y]))[0])
        return len(self.ds.clash_many([poly], min(g, z) - 1.0, z - 0.3, owner=[i])[0]) > 0

    # ---- markings ----------------------------------------------------------------
    def _crosses_at(self, i, j, pt):
        """True where road o meets road r at a real angle (a junction box), not a shallow merge:
        lane lines of crossing roads used to run straight through each other's junction."""
        def tangent(rr, line, p):
            sk = line.project(shapely.Point(p))
            k = int(np.clip(np.searchsorted(rr["s"], sk), 1, len(rr["c"]) - 1))
            t = rr["c"][k] - rr["c"][k - 1]
            return t / max(np.hypot(*t), 1e-6)
        roads = self.R.roads
        a = tangent(roads[i], self.road_lines[i], pt)
        b = tangent(roads[j], self.road_lines[j], pt)
        return abs(float(a @ b)) < 0.85          # more than ~32 degrees apart

    def _build_markings(self):
        roads = self.R.roads
        ranked = [i for i, r in enumerate(roads) if r["cls"] in RANK]
        inner = [self.road_polys[i].buffer(-0.6) for i in ranked]
        inner_tree = shapely.STRtree(inner)
        # any drivable road: edge lines stop where a side road joins
        drive = [i for i, r in enumerate(roads) if ROAD[r["cls"]][2] != "path" and len(r["c"]) >= 2]
        drive_tree = shapely.STRtree(shapely.buffer(np.array([self.road_polys[i] for i in drive], dtype=object), -0.6))
        # junction boxes (junctions.areas): no lane / centre lines inside, inner connectors no lines at all
        jboxes = [c["poly"].buffer(-0.3) for c in getattr(self, "jareas", [])]
        jbox_tree = shapely.STRtree(jboxes) if jboxes else None
        inner_of = defaultdict(set)
        for ci, c in enumerate(getattr(self, "jareas", [])):
            for i in c["internal"]:
                inner_of[i].add(ci)
        dropped = kept = in_box = 0
        cx = self._corner_ctx(drive)
        n_stop = n_mouth = 0
        for i, r in enumerate(roads):
            kind = ROAD[r["cls"]][4]
            if kind is None or len(r["c"]) < 2:
                continue
            c, n, h = r["c"], r["n"], r["half"]
            if "fade" in r:
                h = h * r["fade"]
            z = r["h"] + (self._yoff(r) if r["elev"] else GROUND_MARK)
            quads = []
            edges = []          # edge lines (stop at side roads), the rest are lane/centre lines
            real = bool(r.get("bgt_surf")) and not r["elev"]
            lb = r.get("lb")
            if lb is None or lb.shape[0] != len(c):
                continue
            nl = lb.shape[1] - 1
            lane_wd = lb[:, :-1] - lb[:, 1:]                    # width of each lane per vertex
            there = lane_wd > lanes.MIN_LANE_SHOWN

            mouths = []         # edge lines dashed across a side road's mouth (no gap at that side road)
            corner_cache = {}

            def edge(off, w, dash=0.0, gap=0.0, trim=0.0, valid=None):
                """An edge line at per-vertex offset `off` (+ left). Where the kerb turns away into a rounded
                junction corner it stops (Builder._corner_runs); across the mouth of a side road on the priority
                road it becomes a dashed line."""
                nonlocal n_stop, n_mouth
                off = np.broadcast_to(np.asarray(off, float), (len(c),))
                sg = 1.0 if float(np.median(off)) >= 0 else -1.0
                key = (sg, round(float(np.median(np.abs(off))), 1))
                if key not in corner_cache:
                    corner_cache[key] = self._corner_runs(i, np.abs(off), sg, cx)
                cr = corner_cache[key]
                if cr is None:
                    edges.append(stripe_var(c, n, off, w, dash, gap, trim=trim, valid=valid, hgt=z))
                    return
                sd, cd, nd, stop, mouth = cr
                od = np.interp(sd, r["s"], off)
                zd = np.interp(sd, r["s"], z)
                vd = np.ones(len(sd), bool) if valid is None else np.interp(sd, r["s"], np.asarray(valid, float)) > 0.5
                edges.append(stripe_var(cd, nd, od, w, dash, gap, trim=trim, valid=vd & ~stop & ~mouth, hgt=zd))
                if mouth.any():
                    mouths.append(stripe_var(cd, nd, od, w, *MOUTH_DASH, valid=vd & mouth, hgt=zd))
                n_stop += int(stop.any())
                n_mouth += int(mouth.any())

            def divider(k):
                """Per-vertex validity of the divider between lanes k - 1 and k: both lanes are there."""
                return there[:, k - 1] & there[:, k]
            solid = lanemarks.solid_mask(self, r, i, getattr(self, "_approaches", {}))

            def lane_line(k, w):
                """Lane line k: dashed, solid before a stop line / give-way mark (doorgetrokken streep)."""
                v = divider(k)
                quads.append(stripe_var(c, n, lb[:, k], w, 3.0, 9.0, valid=v & ~solid[:, k], hgt=z))
                if solid[:, k].any():
                    quads.append(stripe_var(c, n, lb[:, k], w, valid=v & solid[:, k], hgt=z))
            if r["oneway"] and r["cls"] in RANK:
                lane_w = r.get("lane_w", ROAD[r["cls"]][1])
                hl, hr_ = lb[:, 0], -lb[:, -1]                  # the lane block's edges (lanes.py)
                if real:                        # (edge lines on the real pavement, never outward)
                    room = self._edge_room(i, hl, hr_)
                    hl = self._edge_in(hl, room[0])
                    hr_ = self._edge_in(hr_, room[1])
                edge(hl, 0.10 if kind == "motorway" else 0.08)
                ew = 0.10 if kind == "motorway" else 0.08
                if r.get("aux"):
                    # added acceleration / exit lane: block marks (1 m on, 3 m off) where the right
                    # edge line was, a solid edge line outside the extra lane, tapering at its end
                    aw = junctions.aux_profile(r, lane_w, rules.normal(r["cls"], "lane_drop_taper", TAPER))
                    on = aw > 0.3
                    edge(-hr_, ew, valid=~on)
                    quads.append(stripe_var(c, n, -hr_, 0.15, 1.0, 3.0, hgt=z, valid=aw > lane_w * 0.5))
                    edge(-(hr_ + aw), ew, valid=on)
                else:
                    edge(-hr_, ew)
                aux = aux_lane_dividers(r["tags"], r["lanes"])
                if r.get("aux_block") and r["lanes"] >= 2:
                    aux.add(r["lanes"] - 1)       # OSM lane gain/drop at a slip road, no turn:lanes
                for k in range(1, nl):
                    if k in aux:     # acceleration / exit lane: short wide block marks
                        quads.append(stripe_var(c, n, lb[:, k], 0.15, 1.0, 3.0, valid=divider(k), hgt=z))
                    else:
                        lane_line(k, 0.075)
            else:
                w = r["width"]
                nb = r.get("lane_nb", nl // 2)
                if kind == "major" or (kind == "rural" and w >= 5.0):
                    el, er = lb[:, 0] - 0.3, -lb[:, -1] - 0.3
                    if real:
                        room = self._edge_room(i, el, er)
                        el, er = self._edge_in(el, room[0]), self._edge_in(er, room[1])
                    edge(el, 0.06, 1.0, 1.0, trim=8.0)
                    edge(-er, 0.06, 1.0, 1.0, trim=8.0)
                if not r["oneway"] and kind != "rural" and 0 < nb < nl:
                    # the centre line lies on the centre divider; more lanes per direction: lane lines too
                    quads.append(stripe_var(c, n, lb[:, nb], 0.06, 3.0, 9.0, trim=8.0, hgt=z))
                    if kind == "major":
                        for k in range(1, nl):
                            if k != nb:
                                lane_line(k, 0.06)
            quads = [q for q in quads if len(q)]
            edges = [q for q in edges if len(q)]
            mouths = [q for q in mouths if len(q)]
            if not quads and not edges and not mouths:
                continue
            q = np.concatenate(quads + edges + mouths)
            is_edge = np.zeros(len(q), bool)
            is_edge[sum(len(x) for x in quads):] = True
            is_mouth = np.zeros(len(q), bool)
            is_mouth[len(q) - sum(len(x) for x in mouths):] = True
            centres = q[:, :, :2].mean(axis=1)
            zc = q[:, :, 2].mean(axis=1) - (self._yoff(r) if r["elev"] else GROUND_MARK)
            # drop markings that lie inside another road of equal or higher rank
            # (junction boxes, slip roads merging, carriageway splits)
            my_rank = RANK.get(r["cls"], 0)
            keep = np.ones(len(q), bool)
            pi, gi = inner_tree.query(shapely.points(centres), predicate="within")
            for p_idx, g_idx in zip(pi, gi):
                j = ranked[g_idx]
                if j == i or j == r["pred"] or j == r["succ"]:
                    continue
                if j in r.get("nbrs", ()) and not self._crosses_at(i, j, centres[p_idx]):
                    continue                    # slip road merging / splitting: keep its lines
                # T junctions (2026-11-28, report 2026-11-22_21-28-58): the road that ends there gives way
                # in the markings too, whatever the classes - its lines stop at the through road, the
                # through road's lines carry on (a bigger road ending at a smaller one ran its lines across)
                tj = self._t_side(i, j, centres[p_idx])
                if tj == "ends":
                    keep[p_idx] = False
                    continue
                if tj == "through":
                    continue
                if RANK[roads[j]["cls"]] >= my_rank:
                    o = roads[j]
                    if r["elev"] or o["elev"]:          # different levels: flyover, not a junction
                        oh = float(np.interp(self.road_lines[j].project(shapely.Point(centres[p_idx])), o["s"], o["h"]))
                        if abs(oh - zc[p_idx]) > 1.5:
                            continue
                    keep[p_idx] = False
            if jbox_tree is not None and not r["elev"] and not r.get("H", 0):
                # (bridges / tunnels crossing over or under a box keep their lines: boxes are at grade)
                pi, gi = jbox_tree.query(shapely.points(centres), predicate="within")
                for p_idx, g_idx in zip(pi, gi):
                    if keep[p_idx] and (not is_edge[p_idx] or g_idx in inner_of.get(i, ())):
                        keep[p_idx] = False
                        in_box += 1
            # edge lines: gap wherever any other road (also minor ones) joins at this level
            ei = np.nonzero(is_edge & keep & ~is_mouth)[0]
            if len(ei):
                friends = {i, r["pred"], r["succ"]} | set(r.get("nbrs", ()))
                pi, gi = drive_tree.query(shapely.points(centres[ei]), predicate="within")
                for p_idx, g_idx in zip(pi, gi):
                    j = drive[g_idx]
                    if j in friends:
                        continue
                    o = roads[j]
                    if r["elev"] or o["elev"]:
                        oh = float(np.interp(self.road_lines[j].project(shapely.Point(centres[ei[p_idx]])), o["s"], o["h"]))
                        if abs(oh - zc[ei[p_idx]]) > 1.5:
                            continue
                    keep[ei[p_idx]] = False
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
                # (is_edge: 1 edge line, 2 edge line dashed across a side road's mouth, 0 lane / centre line)
                self.marks_meta[k].append(("line", i, (is_edge[keep][sel].astype(np.int8)
                                                       + is_mouth[keep][sel].astype(np.int8))))
                self.marks_wear[k].append(np.full(int(sel.sum()), lanemarks.wear_of(r), np.float32))
        print(f"  markings: {kept:,} kept, {dropped:,} dropped inside other roads ({in_box:,} inside junction boxes)", flush=True)
        print(f"  markings: edge lines stop at a rounded corner on {n_stop:,}, dashed across a side road's mouth on "
              f"{n_mouth:,} road sides", flush=True)

    def _corner_ctx(self, drive):
        """What _corner_runs needs, built once per _build_markings."""
        roads = self.R.roads
        J = getattr(self, "junctions", []) or []
        pts = shapely.points(np.array([j["p"] for j in J], float)) if J else None
        on_ends = set()                 # road ends that carry on into another piece (straight on, fork, merge)
        partners = defaultdict(set)     # road -> the pieces it carries on into
        for jn in getattr(self, "lane_joins", []) or []:
            on_ends.add(tuple(jn["a"]))
            on_ends.add(tuple(jn["b"]))
            partners[jn["a"][0]].add(jn["b"][0])
            partners[jn["b"][0]].add(jn["a"][0])
        legs_of = defaultdict(list)     # road -> junctions it is a leg of
        for k, j in enumerate(J):
            for g in j["legs"]:
                legs_of[g["road"]].append(k)
        polys = np.array([self.road_polys[i] for i in drive], dtype=object)
        return {"J": J, "jtree": shapely.STRtree(pts) if J else None, "drive": drive,
                "tree": shapely.STRtree(polys), "polys": polys, "on_ends": on_ends, "legs_of": legs_of,
                "partners": partners}

    def _corner_runs(self, i, off, sg, cx, step=1.0):
        """Where an edge line at offset `off` (>= 0, side sg: +1 left, -1 right) of road i runs past the start of a
        rounded junction corner: the road's own surface reaches more than CORNER_WIDEN beyond its usual edge there
        (a fillet unioned into this road), or another road's surface crossing at an angle starts just beyond it (a
        fillet in that road / its carriageway). Returns None when nothing opens, else the road resampled every
        `step` m (s, c, n) with two masks: stop = the line ends (the side road's own corners, a junction where this
        road has no priority), mouth = dashed across a side road's mouth (this road is the priority road there)."""
        r = self.R.roads[i]
        if (cx["jtree"] is None or r["elev"] or r.get("H", 0)
                or r["tags"].get("junction") in ("roundabout", "circular")):
            return None
        s = r["s"]
        if s[-1] < 4.0:
            return None
        sd = np.unique(np.r_[np.arange(0.0, s[-1], step), s[-1]])
        cd = np.c_[np.interp(sd, s, r["c"][:, 0]), np.interp(sd, s, r["c"][:, 1])]
        pd = shapely.points(cd)
        ai, ji = cx["jtree"].query(pd, predicate="dwithin", distance=CORNER_NEAR)
        if not len(ai):
            return None
        near = np.zeros(len(sd), bool)
        near[ai] = True
        nd = np.c_[np.interp(sd, s, r["n"][:, 0]), np.interp(sd, s, r["n"][:, 1])]
        nd /= np.maximum(np.hypot(nd[:, 0], nd[:, 1]), 1e-9)[:, None]
        od = np.interp(sd, s, off)
        poly = self.road_polys[i]
        if poly is None or poly.is_empty:
            return None
        shapely.prepare(poly)
        # the road's usual surface beyond the edge line: tested on points away from junctions
        far = ~near
        if far.sum() < 3:
            far = np.ones(len(sd), bool)
        pad = 0.0
        for cand in (0.2, 0.4, 0.7, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0):
            q = cd[far] + nd[far] * (sg * (od[far] + cand))[:, None]
            if shapely.contains_xy(poly, q[:, 0], q[:, 1]).mean() >= 0.7:
                pad = cand
            else:
                break
        idx = np.nonzero(near)[0]
        qw = cd[idx] + nd[idx] * (sg * (od[idx] + pad + CORNER_WIDEN))[:, None]
        widen = shapely.contains_xy(poly, qw[:, 0], qw[:, 1])
        # another road's surface just beyond our own edge, crossing at an angle (not a parallel neighbour)
        qp = cd[idx] + nd[idx] * (sg * (od[idx] + pad + CORNER_PROBE))[:, None]
        hit = np.zeros(len(idx), bool)
        friends = {i, r.get("pred"), r.get("succ")} | set(r.get("nbrs", ()))
        pi, gi = cx["tree"].query(shapely.points(qp), predicate="within")
        if len(pi):
            roads = self.R.roads
            td = np.c_[nd[idx, 1], -nd[idx, 0]]            # travel direction (drawing direction)
            hd = np.interp(sd[idx], s, r["h"])
            for p_, g_ in zip(pi, gi):
                j = cx["drive"][g_]
                if j in friends or hit[p_]:
                    continue
                o = roads[j]
                lj = self.road_lines[j]
                sj = lj.project(shapely.Point(qp[p_]))
                if o["elev"] and abs(float(np.interp(sj, o["s"], o["h"])) - hd[p_]) > 1.5:
                    continue
                k = int(np.clip(np.searchsorted(o["s"], sj), 1, len(o["s"]) - 1))
                tj = o["c"][k] - o["c"][k - 1]
                tl = float(np.hypot(*tj))
                if tl > 1e-6 and abs(float(td[p_] @ tj) / tl) < 0.8:
                    hit[p_] = True
        open_ = np.zeros(len(sd), bool)
        open_[idx] = widen | hit
        if not open_.any():
            return None
        # tidy: join close stretches, drop slivers
        runs = []
        k = 0
        while k < len(sd):
            if open_[k]:
                e = k
                while e + 1 < len(sd) and open_[e + 1]:
                    e += 1
                if runs and sd[k] - sd[runs[-1][1]] <= CORNER_FILL:
                    runs[-1][1] = e
                else:
                    runs.append([k, e])
                k = e + 1
            else:
                k += 1
        stop = np.zeros(len(sd), bool)
        mouth = np.zeros(len(sd), bool)
        J = cx["J"]
        g = int(round(CORNER_GROW / step))
        for a, b in runs:
            if sd[b] - sd[a] < CORNER_MIN and not (a == 0 or b == len(sd) - 1):
                continue
            a, b = max(0, a - g), min(len(sd) - 1, b + g)   # (the kerb started curving before it was 0.8 m out)
            at_start, at_end = sd[a] <= step * 1.5, sd[b] >= sd[-1] - step * 1.5
            ends_here = (at_start and (i, False) not in cx["on_ends"]) or (at_end and (i, True) not in cx["on_ends"])
            # the junction this corner belongs to: the nearest one this road is a leg of (a road only passing near
            # a junction on another road keeps its lines), and a road leaving it on THIS side of ours
            mid = cd[(a + b) // 2]
            cand = [k for k in cx["legs_of"].get(i, ())
                    if math.hypot(J[k]["p"][0] - mid[0], J[k]["p"][1] - mid[1]) <= CORNER_NEAR]
            if not cand:
                continue
            Jn = J[min(cand, key=lambda k: math.hypot(J[k]["p"][0] - mid[0], J[k]["p"][1] - mid[1]))]
            kn = int(np.argmin(np.hypot(cd[:, 0] - Jn["p"][0], cd[:, 1] - Jn["p"][1])))
            tm = np.array([nd[kn][1], -nd[kn][0]])          # our direction where we pass / reach the junction
            others = [gg for gg in Jn["legs"] if gg["road"] != i]
            side_roads = [gg for gg in others if gg["road"] not in cx["partners"].get(i, ())]
            if not ends_here and not any((tm[0] * gg["dir"][1] - tm[1] * gg["dir"][0]) * sg > 0.35
                                         for gg in side_roads):
                continue
            prio = False
            if not ends_here:
                mine = [gg for gg in Jn["legs"] if gg["road"] == i]
                prio = (Jn.get("type") != "signals" and all(gg.get("major") for gg in mine)
                        and any(not gg.get("major") for gg in others))
            (mouth if prio else stop)[a:b + 1] = True
        if not stop.any() and not mouth.any():
            return None
        return sd, cd, nd, stop, mouth

    def _edge_room(self, i, nl, nr, probe=EDGE_ROOM_PROBE):
        """Per vertex of road i: (left, right) distance from the centre line to the edge of its own drawn
        surface (road_polys) along the vertex normal, for roads whose surface is the real pavement
        (BGT). inf where the edge is beyond `probe` m (nothing to pull in) or the centre line itself
        lies off the surface. Only vertices whose nominal edge point (nl / nr, per vertex) lies within
        0.2 m of the surface's edge or off it are measured."""
        r = self.R.roads[i]
        c, n = r["c"], r["n"]
        poly = self.road_polys[i]
        out = [np.full(len(c), np.inf), np.full(len(c), np.inf)]
        if poly.is_empty:
            return out
        shapely.prepare(poly)
        for side, sg, nom in ((0, 1.0, nl), (1, -1.0, nr)):
            nom = np.broadcast_to(np.asarray(nom, float), (len(c),))
            pe = c + n * (sg * (nom + 0.2))[:, None]
            need = ~shapely.contains_xy(poly, pe[:, 0], pe[:, 1])
            for k in np.nonzero(need)[0]:
                seg = LineString([c[k], c[k] + n[k] * sg * probe])
                try:
                    hit = poly.intersection(seg)
                except shapely.errors.GEOSException:
                    continue
                if hit.is_empty:
                    continue
                d0 = None
                for g in shapely.get_parts(hit):
                    if g.geom_type != "LineString" or g.is_empty:
                        continue
                    co = np.asarray(g.coords)
                    t = np.hypot(co[:, 0] - c[k][0], co[:, 1] - c[k][1])
                    if t.min() < 0.05:              # the piece that starts at the centre line
                        d0 = float(t.max())
                if d0 is not None:
                    out[side][k] = d0
        if len(c) >= 3:                              # (a single-vertex notch is not a narrowing)
            from scipy.ndimage import median_filter
            out = [np.where(np.isfinite(a), median_filter(np.where(np.isfinite(a), a, 1e3), 3, mode="nearest"), np.inf)
                   for a in out]
            out = [np.where(a > 999, np.inf, a) for a in out]
        return out

    @staticmethod
    def _edge_in(nominal, room, margin=EDGE_LINE_MARGIN):
        """An edge line offset pulled in to `margin` inside the measured edge, never outward, never below
        half the nominal offset; smoothed so the line bends in over a few metres."""
        nominal = np.asarray(nominal, float)
        tgt = np.minimum(nominal, room - margin)
        tgt = np.maximum(tgt, 0.5 * nominal)
        if len(tgt) >= 3 and (tgt < nominal - 1e-6).any():
            from scipy.ndimage import gaussian_filter1d, minimum_filter1d
            tgt = np.minimum(nominal, gaussian_filter1d(minimum_filter1d(tgt, 3, mode="nearest"), 1.0, mode="nearest"))
        return tgt

    def _t_side(self, i, j, pt, reach=30.0):
        """At a junction near pt between roads i and j: "ends" when i ends there on a node j runs
        through (j carries on past it), "through" when it is the other way round, else None."""
        roads = self.R.roads
        if not hasattr(self, "_node_cache"):
            self._node_cache = {}

        def info(k):
            v = self._node_cache.get(k)
            if v is None:
                r = roads[k]
                co = np.asarray(r["line"].coords)
                inner = {(round(x, 2), round(y, 2)) for x, y in co[1:-1]}
                ends = [((round(co[0][0], 2), round(co[0][1], 2)), r["pred"]),
                        ((round(co[-1][0], 2), round(co[-1][1], 2)), r["succ"])]
                v = (inner, ends, co[0], co[-1])
                self._node_cache[k] = v
            return v

        def ends_on(a, b):
            ia, ea, a0, a1 = info(a)
            ib, eb, _, _ = info(b)
            for (key, nxt), p in zip(ea, (a0, a1)):
                if nxt is not None or np.hypot(p[0] - pt[0], p[1] - pt[1]) > reach:
                    continue
                if key in ib or any(key == kb and nb is not None for kb, nb in eb):
                    return True
            return False
        if ends_on(i, j):
            return "ends"
        if ends_on(j, i):
            return "through"
        return None

    def _query(self, tree, geoms, area):
        if tree is None:
            return []
        return [geoms[i] for i in tree.query(area, predicate="intersects")]

    def make_job(self, tx, ty):
        """Everything build_tile needs for one tile, clipped to it, so a worker process can
        build the tile without the whole region in memory."""
        e0, n0 = tx * TILE, ty * TILE
        tb = box(e0, n0, e0 + TILE, n0 + TILE)
        tbb = box(e0 - 2, n0 - 2, e0 + TILE + 2, n0 + TILE + 2)
        clip = lambda gs: [g.intersection(tbb) for g in gs]
        J = TileJob.__new__(TileJob)
        J.tx, J.ty = tx, ty
        J.rm_trees = patches.circles(getattr(self, "P", None), "tree")[0]
        J.T = self.T.crop(e0 - 60, n0 - 60, e0 + TILE + 60, n0 + TILE + 60)
        widx = self.water_tree.query(tb, predicate="intersects")
        J.water_geoms = clip([self.water_geoms[k] for k in widx])
        J.water_level = np.asarray(self.water_level)[widx]
        J.water_area = np.asarray(self.water_area)[widx]
        low = self.low_by_tile.get((tx, ty), [])
        ids = sorted(set(self.road_tree.query(tb, predicate="intersects").tolist()) | {i for i, _ in low})
        remap = {g: k for k, g in enumerate(ids)}
        J.R = Region.__new__(Region)
        J.R.roads = [{k: self.R.roads[i].get(k) for k in ("c", "cls", "elev", "h", "s", "H", "width", "built")} for i in ids]
        J.road_polys = [self.road_polys[i] for i in ids]
        J.road_lines = self.road_lines[ids] if ids else np.array([], dtype=object)
        J.road_prio = self.road_prio[ids] if ids else np.zeros(0, dtype=np.int64)
        J.rail_polys = clip(self._query(self.rail_tree, self.rail_polys, tb))
        J.R.land_extra = clip(self._query(self.extra_tree, self.R.land_extra, tb))
        J.R.trees_src = clip(self._query(self.trees_tree, self.R.trees_src, tb))
        J.R.tree_nodes = [t_ for t_ in getattr(self.R, "tree_nodes", []) if e0 <= t_[0] < e0 + TILE and n0 <= t_[1] < n0 + TILE]
        J.R.tree_rows = [ln for ln in getattr(self.R, "tree_rows", []) if ln.intersects(tb)]
        J.lu = {}
        for cls, (geoms, tree) in self.lu_trees.items():
            hits = self._query(tree, geoms, tb)
            if hits:
                J.lu[cls] = clip(hits)
        key = (tx, ty)
        J.bld_by_tile = {key: self.bld_by_tile.get(key, [])}
        J.turb_by_tile = {key: self.turb_by_tile.get(key, [])}
        J.props_by_tile = {key: getattr(self, "props_by_tile", {}).get(key, [])}
        J.kit_by_tile = {key: getattr(self, "kit_by_tile", {}).get(key, [])}
        J.texts_by_tile = {key: getattr(self, "texts_by_tile", {}).get(key, [])}
        J.marks_by_tile = {key: self.marks_by_tile.get(key, [])}
        J.marks_wear = {key: getattr(self, "marks_wear", {}).get(key, [])}
        J.cut_by_tile = {key: self.cut_by_tile.get(key, [])}
        J.low_by_tile = {key: [(remap[i], q) for i, q in low]}
        J.fit_by_tile = {key: getattr(self, "fit_by_tile", {}).get(key, [])}
        cc = getattr(self, "cover_clip", {})
        J.cover_clip = {remap[i]: cc[i] for i in ids if i in cc}
        eb = self.elev_by_tile.get(key) if isinstance(self.elev_by_tile, dict) else None
        J.elev_by_tile = {key: eb} if eb else {}
        J.yards = [y for y in getattr(self, "yards", []) if y["poly"].distance(tb) < 30.0]
        return J

    def _drape(self, g, grid):
        """Cut geometry g along the terrain grid triangles -> (k,3,2) triangles."""
        tris, tree = grid
        ps = [p for p in polys_of(g) if p.area > 0.01]
        if not ps:
            return np.zeros((0, 3, 2))
        g = MultiPolygon(ps) if len(ps) > 1 else ps[0]
        idx = tree.query(g, predicate="intersects")
        if not len(idx):
            return np.zeros((0, 3, 2))
        cand = tris[idx]
        shapely.prepare(g)
        full = shapely.contains(g, cand)
        out = [tri_coords(cand[full])]
        part = cand[~full]
        if len(part):
            inter = shapely.intersection(part, g, grid_size=SNAP)
            parts = shapely.get_parts(shapely.get_parts(inter))
            keep = (shapely.get_type_id(parts) == 3) & (shapely.area(parts) > 1e-3)
            polys = parts[keep]
            if len(polys):
                try:
                    cdt = shapely.constrained_delaunay_triangles(polys)
                except shapely.errors.GEOSException:
                    cdt = np.array([shapely.constrained_delaunay_triangles(shapely.make_valid(p)) for p in polys])
                out.append(tri_coords(shapely.get_parts(cdt)))
        return np.concatenate(out)

    def _cliffs(self, ground_idx, cand_polys, tb):
        """Two ground-road surfaces that lie edge to edge on different levels (a slip road in a cutting
        beside one on an embankment, real pavements with only a wall between them): roads of one colour
        are drawn as ONE polygon, so the triangles ran from deep inside the lower road up to the higher
        one - a slope across the lower road's lanes ("terrain through the road"). A thin strip (CLIFF_W)
        along the contact is taken out of the HIGHER road's surface and drawn on its own: its vertices on
        the lower road's edge take that road's height, those on the other edge the higher road's, so the
        step becomes a near-vertical face at the edge and both roads keep their own height right up to it.
        Only where the surfaces adjoin (not where they overlap widely: the surface rule owns that) and
        differ by more than earthworks.cliff. cand_polys is changed in place; returns the strips' union."""
        self._cliff = None
        if len(ground_idx) < 2:
            return None
        CL = float(rules.data().get("earthworks", {}).get("cliff", 0.8))
        roads = self.R.roads
        try:
            polys = shapely.make_valid(np.array(cand_polys, dtype=object))
        except shapely.errors.GEOSException:
            return None
        hlo = np.array([float(np.min(roads[i]["h"])) for i in ground_idx])
        hhi = np.array([float(np.max(roads[i]["h"])) for i in ground_idx])
        tree = shapely.STRtree(polys)
        ai, bi = tree.query(polys, predicate="dwithin", distance=0.1)
        m = (ai < bi) & ((np.maximum(hhi[ai], hhi[bi]) - np.minimum(hlo[ai], hlo[bi])) > CL)
        strips = []
        bufs = {}
        take = defaultdict(list)
        for a, b in zip(ai[m].tolist(), bi[m].tolist()):
            ia, ib = int(ground_idx[a]), int(ground_idx[b])
            if ia == ib:
                continue
            try:
                for q in (a, b):
                    if q not in bufs:
                        bufs[q] = polys[q].buffer(CLIFF_W, quad_segs=1)
                band = shapely.intersection(shapely.intersection(bufs[a], bufs[b]), tb)
                if band.is_empty or band.area < 0.05:
                    continue
                if shapely.intersection(band, shapely.intersection(polys[a], polys[b])).area > 0.8 * band.area + 1.0:
                    continue                    # they overlap widely: the surface rule decides inside the overlap
                # (a thin overlap - the 0.6 m margins of two fitted pavements - goes to the lower road)
            except shapely.errors.GEOSException:
                continue
            x0, y0, x1, y1 = band.bounds
            gx = np.arange(np.floor(x0 / 4.0), np.ceil(x1 / 4.0)) * 4.0
            gy = np.arange(np.floor(y0 / 4.0), np.ceil(y1 / 4.0)) * 4.0
            GX, GY = np.meshgrid(gx, gy)
            boxes = shapely.box(GX.ravel(), GY.ravel(), GX.ravel() + 4.0, GY.ravel() + 4.0)
            boxes = boxes[shapely.intersects(boxes, band)]
            try:
                cells = shapely.get_parts(shapely.intersection(boxes, band))
            except shapely.errors.GEOSException:
                continue
            cells = cells[(shapely.get_type_id(cells) == 3) & (shapely.area(cells) > 0.01)]
            if not len(cells):
                continue
            reps = shapely.point_on_surface(cells)
            ha = np.interp(shapely.line_locate_point(self.road_lines[ia], reps), roads[ia]["s"], roads[ia]["h"])
            hb = np.interp(shapely.line_locate_point(self.road_lines[ib], reps), roads[ib]["s"], roads[ib]["h"])
            for hi, lo, sel in ((a, b, (ha - hb) > CL), (b, a, (hb - ha) > CL)):
                if not sel.any():
                    continue
                try:
                    Z = shapely.union_all(cells[sel])
                    # the higher road keeps its own lanes (a thin overlap can reach them): there the LOWER
                    # road's surface gives way, and the strip lies just outside the lanes
                    ih = int(ground_idx[hi])
                    hw = float(np.max(np.atleast_1d(roads[ih].get("half", roads[ih]["width"] / 2)))) + 0.05
                    lanes = self.road_lines[ih].buffer(hw, quad_segs=1, cap_style="flat")
                    lanes_w = self.road_lines[ih].buffer(hw + CLIFF_W, quad_segs=1, cap_style="flat")
                    off_hi = shapely.difference(shapely.intersection(Z, polys[hi]), lanes)
                    off_lo = shapely.intersection(shapely.intersection(Z, polys[lo]), lanes_w)
                except shapely.errors.GEOSException:
                    continue
                if not off_hi.is_empty and off_hi.area > 0.02:
                    take[hi].append(off_hi)
                    strips.append(off_hi)
                if not off_lo.is_empty and off_lo.area > 0.02:
                    take[lo].append(off_lo)
        if not strips:
            return None
        for q, sts in take.items():
            try:
                cand_polys[q] = shapely.difference(polys[q], shapely.union_all(sts), grid_size=SNAP)
            except shapely.errors.GEOSException:
                continue
        if not strips:
            return None
        u = shapely.union_all(strips)
        self._cliff = u
        return u

    def _heights(self, pts, ground_idx, road_u, cand_polys=None):
        """Terrain surface height at points: the AHN ground, or the road surface on roads.
        A point on several roads takes the most important one (motorway over cycle path),
        then the one with the nearest centreline."""
        h = self.T.raster(pts[:, 0], pts[:, 1])
        nat = h.copy()
        yards = getattr(self, "yards", [])
        if not len(ground_idx) or road_u is None or road_u.is_empty or not len(pts):
            if len(pts):
                pp = shapely.points(pts)
                self._fit_terrain(pts, pp, h, np.ones(len(pts), bool))
                self._over_tunnels(pp, h, nat, np.ones(len(pts), bool))
                self._under_decks(pp, h, np.ones(len(pts), bool))
            yard_heights(yards, pts, h, np.zeros(len(pts), bool))
            return h
        pp = shapely.points(pts)
        polys = cand_polys if cand_polys is not None else [self.road_polys[i] for i in ground_idx]
        # the one surface rule (tools/map/surface.py): most important road, then the nearest centre line
        hr, owner = surface.resolve(self.R.roads, self.road_lines, self.road_prio, ground_idx, polys, pts)
        cl = getattr(self, "_cliff", None)
        if cl is not None and (owner < 0).any():
            # points inside a cliff strip that touch neither road: the height of the nearer one (never the
            # natural ground: it can lie anywhere between or beyond the two levels)
            fi_ = np.nonzero(owner < 0)[0]
            fi_ = fi_[shapely.dwithin(pp[fi_], cl, 0.02)]
            if len(fi_):
                h2, o2 = surface.resolve(self.R.roads, self.road_lines, self.road_prio, ground_idx, polys, pts[fi_],
                                         tol=CLIFF_W + 0.05)
                hr[fi_], owner[fi_] = h2, o2
        on_road = owner >= 0
        if not on_road.any():
            self._fit_terrain(pts, pp, h, ~on_road)
            self._over_tunnels(pp, h, nat, ~on_road)
            self._under_decks(pp, h, ~on_road)
            yard_heights(yards, pts, h, on_road)
            return h
        h[on_road] = hr[on_road]
        self._embankments(pts, pp, h, on_road)
        self._fit_terrain(pts, pp, h, ~on_road)
        yard_heights(yards, pts, h, on_road)
        self._over_tunnels(pp, h, nat, ~on_road)
        self._under_decks(pp, h, ~on_road)
        return h

    def _fit_terrain(self, pts, pp, h, free):
        """The terrain is fitted to the roads (rulebook "earthworks"): beside a road edge that lies
        above / below the ground (the bank strips of _earthworks, self._fit for this tile) the terrain
        stays within side_slope x distance of the road's height - a bank down from an embankment, a
        slope up out of a cutting. Points on a road keep the road's height (free = not on a road)."""
        F = getattr(self, "_fit", None)
        if F is None or not len(pts):
            return
        tree, P0, P1, z0, z1, S = F
        ci = np.nonzero(free)[0]
        if not len(ci):
            return
        pi, si = tree.query(pp[ci], predicate="dwithin", distance=0.02)
        if not len(pi):
            return
        p = pts[ci[pi]]
        dv = P1[si] - P0[si]
        t = np.clip(((p - P0[si]) * dv).sum(axis=1) / np.maximum((dv * dv).sum(axis=1), 1e-9), 0.0, 1.0)
        q = P0[si] + dv * t[:, None]
        d = np.hypot(p[:, 0] - q[:, 0], p[:, 1] - q[:, 1])
        hr = z0[si] + (z1[si] - z0[si]) * t
        lo = np.full(len(ci), -np.inf)
        hi = np.full(len(ci), np.inf)
        np.maximum.at(lo, pi, hr - S * d)
        np.minimum.at(hi, pi, hr + S * d)
        hh = h[ci]
        out = np.minimum(np.maximum(hh, lo), hi)
        bad = lo > hi                      # two roads at different heights closer than the slope allows
        out[bad] = (lo[bad] + hi[bad]) / 2.0
        h[ci] = out

    def _tunnel_lids(self, tb):
        """Footprints (+ walls) of the road tunnels in this tile, or None."""
        idx = [k for k, r in enumerate(self.R.roads) if r.get("elev") and r.get("H", 0) < 0
               and r.get("cls") not in SLOW_CLS and len(r.get("s", ())) >= 2
               and self.road_polys[k] is not None and not self.road_polys[k].is_empty
               and self.road_polys[k].intersects(tb)]
        if not idx:
            return None
        try:
            u = shapely.union_all(shapely.buffer(shapely.make_valid(
                np.array([self.road_polys[k] for k in idx], dtype=object)), 0.6, quad_segs=1), grid_size=SNAP)
            u = shapely.intersection(u, tb, grid_size=SNAP)
        except shapely.errors.GEOSException:
            return None
        return None if u.is_empty else u

    def _over_tunnels(self, pp, h, nat, free):
        """The terrain over a tunnel stays above its roof (road + TUNNEL_MIN_HEAD + 0.3 m): where the
        land above dips (ditches, low polder) the ground mesh otherwise ran through the tunnel (the
        lane sweep found a 3.7 m 'ceiling' in the A4 tunnel)."""
        if not hasattr(self, "_tun"):
            idx = [k for k, r in enumerate(self.R.roads) if r.get("elev") and r.get("H", 0) < 0
                   and len(r.get("s", ())) >= 2]
            # 15 m margin: terrain triangles (20 m grid) straddling the tunnel edge dip into it too
            self._tun = (idx, shapely.STRtree([self.road_polys[k].buffer(15.0, quad_segs=2) for k in idx])
                         if idx else None)
        idx, tree = self._tun
        if tree is None or not len(pp):
            return
        pi, ti = tree.query(pp, predicate="within")
        if not len(pi):
            return
        for j in np.unique(ti):
            k = idx[j]
            r = self.R.roads[k]
            m = pi[ti == j]
            m = m[free[m]]             # a road keeps its own height (the clearance rule deepens the tunnel)
            if not len(m):
                continue
            sl = shapely.line_locate_point(self.road_lines[k], pp[m])
            inside = (sl > 0.3) & (sl < self.road_lines[k].length - 0.3)   # not past the portals
            m, sl = m[inside], sl[inside]
            base = np.interp(sl, r["s"], r["h"])
            # only what lies above the tube (by the natural ground, before any bank was fitted): ground
            # at the tunnel's own level (the trough of the next carriageway) is beside it, not over it
            # - but whatever lies in the tube's own footprint (+ its walls) IS over it
            over = (nat[m] > base + 2.5) | (shapely.distance(self.road_polys[k], pp[m]) <= 0.65)
            h[m] = np.where(over, np.maximum(h[m], base + TUNNEL_MIN_HEAD + 0.3), h[m])

    def _under_decks(self, pp, h, free):
        """The terrain under a deck stays below its slab. Under a bridge the bare-earth model has a hole
        that was filled from the embankments around it, so near the abutments the "ground" came out at
        deck level and showed through the deck (decks start at the real bridge joint now, where the BGT
        has deck pavement, not where the filled ground happens to lie 2 m lower)."""
        if not hasattr(self, "_dk"):
            idx = [k for k, r in enumerate(self.R.roads) if r.get("elev") and r.get("H", 0) >= 0
                   and len(r.get("s", ())) >= 2 and r.get("built") is not None
                   and self.road_polys[k] is not None and not self.road_polys[k].is_empty]
            self._dk = (idx, shapely.STRtree([self.road_polys[k] for k in idx]) if idx else None)
        idx, tree = self._dk
        if tree is None or not len(pp):
            return
        pi, ti = tree.query(pp, predicate="within")
        if not len(pi):
            return
        for j in np.unique(ti):
            k = idx[j]
            r = self.R.roads[k]
            m = pi[ti == j]
            m = m[free[m]]
            if not len(m):
                continue
            sl = shapely.line_locate_point(self.road_lines[k], pp[m])
            on = np.interp(sl, r["s"], np.asarray(r["built"], float)) > 0.99
            base = np.interp(sl, r["s"], r["h"]) - DECK_THICKNESS - 0.1
            h[m] = np.where(on, np.minimum(h[m], base), h[m])

    def _embankments(self, pts, pp, h, on_road):
        """Next to at-grade roads, where AHN measured no ground (sand bodies, embankments it
        didn't classify as ground), the terrain takes the surface model's height when that is
        smooth and close to the road's own height - not the low land the gap was filled from."""
        if self.T.dsm is None or not len(pts):
            return
        cand = ~on_road & ~self.T.measured(pts[:, 0], pts[:, 1])
        if not cand.any():
            return
        ci = np.nonzero(cand)[0]
        d = self.T.dsm_at(pts[ci, 0], pts[ci, 1])
        rng_ = self.T.dsm_range(pts[ci, 0], pts[ci, 1])
        ok = np.isfinite(d) & (rng_ < 1.0)
        ci, d = ci[ok], d[ok]
        if not len(ci):
            return
        roads = self.R.roads
        grade = [i for i, r in enumerate(roads) if r.get("H", 0) == 0 and len(r["s"]) >= 2]
        if not grade:
            return
        # never under a bridge (the surface model sees the deck there)
        brg = [i for i, r in enumerate(roads) if r.get("H", 0) > 0]
        if brg:
            bt = shapely.STRtree([self.road_polys[i].buffer(8.0) for i in brg])
            under = np.zeros(len(ci), bool)
            under[bt.query(pp[ci], predicate="within")[0]] = True
            ci, d = ci[~under], d[~under]
            if not len(ci):
                return
        lines = self.road_lines[grade]
        tree = shapely.STRtree(lines)
        qi, ti = tree.query_nearest(pp[ci], max_distance=30.0, all_matches=False)
        if not len(qi):
            return
        s = shapely.line_locate_point(lines[ti], pp[ci[qi]])
        hr = np.empty(len(qi))
        for j in np.unique(ti):
            r = roads[grade[j]]
            mm = ti == j
            hr[mm] = np.interp(s[mm], r["s"], r["h"])
        use = np.abs(d[qi] - hr) < 1.5
        h[ci[qi[use]]] = d[qi[use]]

    @staticmethod
    def _robust_intersection(g, remaining):
        """Intersection that survives GEOS topology errors: snap both sides, else clean them with
        a tiny buffer, else intersect piece by piece and skip only the pieces that still fail."""
        def polys_only(x):
            ps = [p for p in polys_of(shapely.make_valid(x)) if p.area > 0.0]
            return MultiPolygon(ps) if ps else Polygon()
        # usually "mixed-dimension" input: a difference left slivers as lines; keep the polygons
        for fix in (lambda x: shapely.set_precision(polys_only(x), SNAP),
                    lambda x: polys_only(x).buffer(0.002, quad_segs=1, join_style="mitre")
                    .buffer(-0.002, quad_segs=1, join_style="mitre")):
            try:
                return shapely.intersection(fix(g), fix(remaining), grid_size=SNAP)
            except shapely.errors.GEOSException:
                pass
        out = []
        rem = shapely.make_valid(remaining).buffer(0)
        for p in polys_of(shapely.make_valid(g)):
            try:
                out.append(shapely.intersection(p.buffer(0), rem, grid_size=SNAP))
            except shapely.errors.GEOSException:
                try:
                    out.append(p.buffer(0).intersection(rem))
                except shapely.errors.GEOSException:
                    pass
        return unary_union(out) if out else None

    def build_tile(self, tx, ty):
        e0, n0 = tx * TILE, ty * TILE
        tb = box(e0, n0, e0 + TILE, n0 + TILE)
        rng = np.random.default_rng(tx * 100003 + ty)
        roads = self.R.roads
        grid = self.T.grid_triangles(e0, n0, TILE)
        grid = (np.asarray(grid[0]), grid[1])

        widx = self.water_tree.query(tb, predicate="intersects")
        wpieces = sorted(((self.water_geoms[k].intersection(tb), float(self.water_level[k]), float(self.water_area[k]))
                          for k in widx), key=lambda w: -w[2])
        wpieces = [w for w in wpieces if not w[0].is_empty]
        water_u = unary_union([w[0] for w in wpieces]) if wpieces else Polygon()
        road_idx = self.road_tree.query(tb, predicate="intersects")
        ground_idx = [i for i in road_idx if not roads[i]["elev"] and len(roads[i]["c"]) >= 2]
        cand_polys = [self.road_polys[i] for i in ground_idx]
        # near-grade parts of ramps are draped like at-grade roads
        low = defaultdict(list)
        for i, q in self.low_by_tile.get((tx, ty), []):
            low[i].append(q)
        for i, qs in low.items():
            g = shapely.union_all(shapely.make_valid(np.array(qs, dtype=object)), grid_size=SNAP)
            ground_idx.append(i)
            cand_polys.append(g)
        cclip = getattr(self, "cover_clip", {})
        if cclip:
            for n_, i in enumerate(ground_idx):
                if i in cclip:
                    try:
                        cand_polys[n_] = shapely.difference(shapely.make_valid(cand_polys[n_]),
                                                            shapely.union_all(np.array(cclip[i], dtype=object)),
                                                            grid_size=SNAP)
                    except shapely.errors.GEOSException:
                        pass
        ground_idx = np.array(ground_idx, dtype=np.int64)
        try:
            cliff_u = self._cliffs(ground_idx, cand_polys, tb)
        except Exception as ex:          # (never lose a tile to this: the old behaviour is a slope, not a hole)
            print(f"  tile {tx},{ty}: faces between road levels left out ({type(ex).__name__}: {ex})", flush=True)
            cliff_u = self._cliff = None
        if getattr(self, "keep_cover", False):          # (minimaps look at the cover's road surfaces)
            self._last_cover = (ground_idx, list(cand_polys))
        # banks: the terrain beside these road edges is fitted to the road (_fit_terrain)
        fits = getattr(self, "fit_by_tile", {}).get((tx, ty), [])
        self._fit = None
        fit_polys = None
        if len(fits):
            fa = np.asarray(fits, dtype=np.float64).reshape(-1, 10)
            fit_polys = shapely.polygons(fa[:, :8].reshape(-1, 4, 2))
            self._fit = (shapely.STRtree(fit_polys), fa[:, 0:2], fa[:, 2:4], fa[:, 8], fa[:, 9],
                         float(rules.data().get("earthworks", {}).get("side_slope", 0.5)))
        rails_here = self._query(self.rail_tree, self.rail_polys, tb)
        extra = self._query(self.extra_tree, self.R.land_extra, tb)
        # at-grade roads make land (causeways over ditches)
        landish = list(cand_polys)
        always_land = unary_union([g.intersection(tb) for g in landish + rails_here + extra]) \
            if (landish or rails_here or extra) else Polygon()
        land = tb.difference(water_u).union(always_land) if not water_u.is_empty else tb
        cuts = self.cut_by_tile.get((tx, ty))
        cut_u = Polygon()
        if cuts:
            cv = shapely.make_valid(np.array(cuts, dtype=object))
            cv = np.array([MultiPolygon(polys_of(c)) if polys_of(c) else Polygon() for c in cv], dtype=object)
            try:
                cut_u = shapely.union_all(cv, grid_size=SNAP)
            except shapely.errors.GEOSException:
                cut_u = shapely.union_all(shapely.buffer(cv, 0.01), grid_size=SNAP)
            cut_u = shapely.intersection(cut_u, tb, grid_size=SNAP)
        if not cut_u.is_empty:
            land = land.difference(cut_u)
        land = shapely.make_valid(land.intersection(tb))
        land = unary_union(polys_of(land)).buffer(0)
        land_polys = [p for p in polys_of(land) if p.area > 0.5]
        land = shapely.set_precision(MultiPolygon(land_polys), SNAP) if land_polys else Polygon()
        land_polys = polys_of(land)

        flat = MeshBuf()
        # ---- ground: one non-overlapping cover of the land, draped on the terrain grid
        layers = []
        if "yard" in self.lu_trees:          # company yards cover whatever paths ran there
            geoms, tree = self.lu_trees["yard"]
            hits = self._query(tree, geoms, tb)
            if hits:
                layers.append((C_YARD, unary_union([h.intersection(tb) for h in hits])))
        by_key = defaultdict(list)
        for i, poly in zip(ground_idx, cand_polys):
            _, _, group, colour, _ = ROAD[roads[i]["cls"]]
            by_key[(group, colour)].append(poly.intersection(tb))
        road_u = unary_union([g for v in by_key.values() for g in v]) if by_key else None
        for (group, colour), geoms in sorted(by_key.items(), key=lambda kv: -GROUP_Y[kv[0][0]]):
            layers.append((colour, unary_union(geoms)))
        if rails_here:
            layers.append((C_RAIL, unary_union([p.intersection(tb) for p in rails_here])))
        if cliff_u is not None:              # the face between two road surfaces on different levels
            layers.append((C_PARAPET, cliff_u))
        if fit_polys is not None:            # grass verge on the banks (gives the toe its vertices)
            try:
                layers.append((C_LAND, shapely.intersection(shapely.union_all(
                    shapely.make_valid(fit_polys), grid_size=SNAP), tb)))
            except shapely.errors.GEOSException:
                try:
                    layers.append((C_LAND, unary_union(list(shapely.buffer(fit_polys, 0.0))).intersection(tb)))
                except shapely.errors.GEOSException:
                    print(f"  tile {tx},{ty}: bank verge left out (topology error)", flush=True)
        for cls, (colour, y) in sorted(LANDUSE.items(), key=lambda kv: -kv[1][1]):
            if cls in self.lu_trees:
                geoms, tree = self.lu_trees[cls]
                hits = self._query(tree, geoms, tb)
                if hits:
                    layers.append((colour, unary_union([h.intersection(tb) for h in hits])))
        tri_sets = []
        remaining = land
        # break lines along the tunnels: the ground over a tube is triangulated on its own, so the land
        # above keeps clear of it right up to its walls (_over_tunnels sets the heights). Without them one
        # big triangle ran from the land over a shallow tunnel down to the open carriageway beside it -
        # straight through the tube (A4 Ketheltunnel, where one carriageway is covered and the other not)
        lid_u = self._tunnel_lids(tb)
        if lid_u is not None and road_u is not None and not road_u.is_empty:
            # (0.3 m clear of the open roads beside / over the tube: their edge keeps the road's height, the
            # lid's edge the land's - the strip between is the face of the tunnel wall)
            try:
                lid_u = shapely.difference(lid_u, road_u.buffer(0.3, quad_segs=1), grid_size=SNAP)
                if lid_u.is_empty:
                    lid_u = None
            except shapely.errors.GEOSException:
                lid_u = None

        def drape_split(g_):
            if lid_u is None or not g_.intersects(lid_u):
                return self._drape(g_, grid)
            try:
                a_ = shapely.intersection(g_, lid_u, grid_size=SNAP)
                b_ = shapely.difference(g_, lid_u, grid_size=SNAP)
            except shapely.errors.GEOSException:
                return self._drape(g_, grid)
            out_ = []
            for q_ in (a_, b_):
                ps_ = [p_ for p_ in polys_of(q_) if p_.area > 0.01]
                if ps_:
                    t_ = self._drape(MultiPolygon(ps_), grid)
                    if len(t_):
                        out_.append(t_)
            return np.concatenate(out_) if out_ else np.zeros((0, 3, 2))
        if land_polys:
            for colour, g in layers:
                if remaining.is_empty:
                    break
                try:
                    g = shapely.intersection(shapely.make_valid(g), remaining, grid_size=SNAP)
                except shapely.errors.GEOSException:
                    # a topology error used to drop the whole layer: every road of one kind in
                    # the tile vanished while its markings stayed (Industrieweg, Rotterdamseweg)
                    g = self._robust_intersection(g, remaining)
                    if g is None:
                        print(f"  tile {tx},{ty}: cover layer {colour} lost (topology error)", flush=True)
                        continue
                g = MultiPolygon([p for p in polys_of(g) if p.area > 0.01]) if polys_of(g) else Polygon()
                if g.is_empty:
                    continue
                tri_sets.append((colour, drape_split(g)))
                try:
                    remaining = shapely.difference(remaining, g, grid_size=SNAP)
                    if remaining.geom_type == "GeometryCollection":     # drop line/point slivers
                        rp = [p for p in polys_of(remaining) if p.area > 0.0]
                        remaining = MultiPolygon(rp) if rp else Polygon()
                except shapely.errors.GEOSException:
                    pass
            if not remaining.is_empty:
                tri_sets.append((C_LAND, drape_split(remaining)))
        allt = [t for _, t in tri_sets if len(t)]
        if allt:
            cat = np.concatenate(allt).reshape(-1, 2)
            key = np.round(cat * 100).astype(np.int64)
            uk, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
            hz = self._heights(cat[first], ground_idx, road_u, cand_polys)[inv.ravel()].reshape(-1, 3)
            k0 = 0
            for colour, t in tri_sets:
                if not len(t):
                    continue
                flat.add_tris3(np.concatenate([t, hz[k0:k0 + len(t), :, None]], axis=2), colour)
                k0 += len(t)
        flat.mark_collision()

        # ---- water surfaces at their own level; banks / quay walls
        acc = land if land_polys else Polygon()
        if not cut_u.is_empty:
            acc = acc.union(cut_u)
        for wg, lvl, _ in wpieces:
            vis = wg.difference(acc) if not acc.is_empty else wg
            for p in polys_of(vis):
                flat.add_polygon(p, e0, n0, lvl, C_WATER)
            acc = acc.union(wg)
        walls = []
        if wpieces and land_polys:
            segs = []
            for p in land_polys:
                op = shapely.orient_polygons(p)
                for ring in [op.exterior] + list(op.interiors):
                    c = np.asarray(ring.coords)
                    segs.append(np.stack([c[:-1], c[1:]], axis=1))
            segs = np.concatenate(segs) if segs else np.zeros((0, 2, 2))
            dv = segs[:, 1] - segs[:, 0]
            ln = np.hypot(dv[:, 0], dv[:, 1])
            segs, dv, ln = segs[ln > 0.05], dv[ln > 0.05], ln[ln > 0.05]
            if len(segs):
                right = np.column_stack([dv[:, 1], -dv[:, 0]]) / ln[:, None]
                probe = (segs[:, 0] + segs[:, 1]) / 2 + right * 0.4
                wtree = shapely.STRtree([w[0] for w in wpieces])
                pi, wi = wtree.query(shapely.points(probe), predicate="within")
                lvl = np.full(len(segs), np.nan)
                lvl[pi] = [wpieces[k][1] for k in wi]
                ok = np.isfinite(lvl)
                segs, lvl = segs[ok], lvl[ok]
                if len(segs):
                    ends_ = segs.reshape(-1, 2)
                    ht = self._heights(ends_, ground_idx, road_u, cand_polys).reshape(-1, 2)
                    for (a, b), (ha, hb_), lv in zip(segs, ht, lvl):
                        if max(ha, hb_) < lv + 0.02:
                            continue
                        kind = 0.0 if (ha + hb_) / 2 - lv > 1.2 else 1.0
                        walls.extend((a[0] - e0, -(a[1] - n0), ha, b[0] - e0, -(b[1] - n0), hb_, lv - 1.5, kind))

        # ---- elevated / sunken road surfaces, structures and their collision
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

        # ---- markings
        # paint by wear level, repair patches by shade (lanemarks.py; older checkpoints: plain new paint)
        wears = getattr(self, "marks_wear", {}).get((tx, ty), [])
        for ci, q in enumerate(self.marks_by_tile.get((tx, ty), [])):
            w = wears[ci] if ci < len(wears) and len(wears[ci]) == len(q) else None
            if w is None:
                flat.add_quads(q, e0, n0, MARK_Y, C_MARK)
                continue
            w = np.asarray(w)
            for code in np.unique(w[w < 0]):
                flat.add_quads(q[w == code], e0, n0, MARK_Y, rgb(lanemarks.PATCH_SHADES[int(-code) - 1]))
            paint = w >= 0
            if paint.any():
                lv = lanemarks.paint_level(q[paint], w[paint])
                for L_ in np.unique(lv):
                    flat.add_quads(q[paint][lv == L_], e0, n0, MARK_Y,
                                   lanemarks.paint_colour(int(L_), C_MARK, C_ASPHALT))

        # ---- buildings
        blds = self.bld_by_tile.get((tx, ty), [])
        tops, bases, cols, offs, pts = [], [], [], [0], []
        bstyle = bytearray()
        for b in blds:
            poly, top, col, base = b[:4]
            c = np.asarray(poly.exterior.coords)[:-1]
            if len(c) < 3:
                continue
            st = b[4] if len(b) > 4 and len(b[4]) >= 9 else (B_INDUSTRIAL, R_FLAT, 2, 0.0, 0, 0, 0, 0, 0.0)
            kind, roof, levels, rh, cx, cy, hl, hw, ang = st[:9]
            seed = st[9] if len(st) > 9 else (int(abs(cx) * 7 + abs(cy) * 13)) & 255
            # E/N -> tile x/z: z = -(N - n0), so an angle a in E/N becomes -a
            bstyle += struct.pack("<BBBBffffff", kind, roof, min(int(levels), 255), seed, float(rh or 0.0),
                                  float(cx - e0), float(-(cy - n0)), float(hl), float(hw), float(-ang))
            tops.append(top)
            bases.append(base)
            cols.extend(col)
            for e, n in c:
                pts.extend((e - e0, -(n - n0)))
            offs.append(offs[-1] + len(c))

        # ---- trees (tools/map/trees.py, 2026-11-28): forests, street trees, avenues, ditch willows, farmyards,
        # parks, gardens, orchards, mapped trees; species per row, encoded in the scale (10 * (species + 1) + s)
        import trees as trees_mod
        self._tile_water = wpieces

        def _lu(cls):
            if cls not in self.lu_trees:
                return []
            geoms, tree_ = self.lu_trees[cls]
            return self._query(tree_, geoms, tb)
        tnodes = [t_ for t_ in getattr(self.R, "tree_nodes", []) if e0 <= t_[0] < e0 + TILE and n0 <= t_[1] < n0 + TILE]
        trows = [ln for ln in getattr(self.R, "tree_rows", []) if ln.intersects(tb)]
        tr_ = trees_mod.tile_trees(self, tb, land, rng, road_idx, water_u, [b[0] for b in blds], None, _lu,
                                   tnodes, trows)
        trees = []
        rm_t = getattr(self, "rm_trees", None)
        if rm_t is None:
            rm_t = patches.circles(getattr(self, "P", None), "tree")[0]
        if len(tr_) and rm_t:            # trees removed in the map editor
            keep = np.ones(len(tr_), bool)
            for a, b, rr in rm_t:
                keep &= (tr_[:, 0] - a) ** 2 + (tr_[:, 1] - b) ** 2 > rr * rr
            tr_ = tr_[keep]
        if len(tr_):
            tp = tr_[:, :2].copy()
            ty_ = self.T.raster(tp[:, 0], tp[:, 1])
            self._fit_terrain(tp, shapely.points(tp), ty_, np.ones(len(tp), bool))    # trees on a bank stand on it
            enc = 10.0 * (tr_[:, 2] + 1.0) + tr_[:, 3]
            trees = np.column_stack([tp[:, 0] - e0, -(tp[:, 1] - n0), ty_, enc]).ravel().tolist()

        props = []
        prl = getattr(self, "props_by_tile", {}).get((tx, ty), [])
        if prl:
            # lamps and posts stand on the finished ground beside the road (on a bank they floated at
            # the road's height - report 2026-11-28_14-13-55); parapet-mounted ones (> 2 m off) stay
            pp_ = np.array([[pr[0], pr[1]] for pr in prl], dtype=float)
            ph = self.T.raster(pp_[:, 0], pp_[:, 1])
            self._fit_terrain(pp_, shapely.points(pp_), ph, np.ones(len(pp_), bool))
        for k_, pr in enumerate(prl):
            e, n, y, yaw, kind = pr[:5]
            dy_ = float(ph[k_]) - y
            if 0.4 < abs(dy_) < 2.5:
                y = float(ph[k_])
            y -= 0.08
            props.extend((e - e0, -(n - n0), y, yaw, kind, pr[5] if len(pr) > 5 else 0.0))

        turbines = []
        for e, n, h in self.turb_by_tile.get((tx, ty), []):
            turbines.extend((e - e0, -(n - n0), float(self.T.raster(np.array([e]), np.array([n]))[0]), h))

        # ---- serialise
        flat_bytes, n_coll = flat.pack(e0, n0)
        sections = [(1, flat_bytes)]
        if n_coll:
            sections.append((2, struct.pack("<I", n_coll)))
        if walls:
            sections.append((3, struct.pack("<I", len(walls) // 8) + np.asarray(walls, np.float32).tobytes()))
        if tops:
            sections.append((4, struct.pack("<I", len(tops)) + np.asarray(tops, np.float32).tobytes()
                             + np.asarray(bases, np.float32).tobytes()
                             + np.asarray(cols, np.float32).tobytes() + np.asarray(offs, np.uint32).tobytes()
                             + np.asarray(pts, np.float32).tobytes()))
        if tops:
            sections.append((9, struct.pack("<I", len(tops)) + bytes(bstyle)))
        if props:
            sections.append((10, struct.pack("<I", len(props) // 6) + np.asarray(props, np.float32).tobytes()))
        kit_inst = getattr(self, "kit_by_tile", {}).get((tx, ty), [])
        if kit_inst:
            names = sorted({k[0] for k in kit_inst})
            nidx = {nm: j for j, nm in enumerate(names)}
            head = struct.pack("<I", len(names)) + b"".join(
                struct.pack("<B", len(nm.encode())) + nm.encode() for nm in names)
            vals = []
            for inst in kit_inst:
                nm, e, n, y, yaw, sx, sy, sz = inst[:8]
                vals.extend((nidx[nm], e - e0, -(n - n0), y, yaw, sx, sy, sz, inst[8] if len(inst) > 8 else -1.0))
            sections.append((11, head + struct.pack("<II", len(kit_inst), 9) + np.asarray(vals, np.float32).tobytes()))
        txt = getattr(self, "texts_by_tile", {}).get((tx, ty), [])
        if txt:
            strs = sorted({t[0] for t in txt})
            sidx = {st_: j for j, st_ in enumerate(strs)}
            head = struct.pack("<I", len(strs))
            for st_ in strs:
                b_ = st_.encode()[:65000]
                head += struct.pack("<H", len(b_)) + b_
            vals = []
            for t in txt:
                st_, e, n, y, yaw, cap, maxw, col, align, flags = t[:10]
                vals.extend((sidx[st_], e - e0, -(n - n0), y, yaw, cap, maxw, col, align, flags))
            sections.append((12, head + struct.pack("<II", len(txt), 10) + np.asarray(vals, np.float32).tobytes()))
        if trees:
            sections.append((5, struct.pack("<I", len(trees) // 4) + np.asarray(trees, np.float32).tobytes()))
        if turbines:
            sections.append((6, struct.pack("<I", len(turbines) // 4) + np.asarray(turbines, np.float32).tobytes()))
        if not lit.empty():
            sections.append((7, lit.pack()))
        if coll:
            sections.append((8, struct.pack("<I", len(coll) // 3) + np.asarray(coll, np.float32).tobytes()))
        blob = b"NLT2" + struct.pack("<I", len(sections))
        for typ, payload in sections:
            blob += struct.pack("<II", typ, len(payload)) + payload
        stats = {"tris": flat.n // 3, "ground_tris": n_coll // 3, "buildings": len(tops),
                 "trees": len(trees) // 4, "walls": len(walls) // 8}
        return blob, stats


def find_spawn(R, prefer_lon=4.14):
    """Eastbound A15 carriageway near the given longitude, on the ground, right-hand lane."""
    return _find_spawn(R, prefer_lon)


def _find_spawn(R, prefer_lon):
    """Eastbound A15 carriageway near the given longitude: right-hand lane."""
    target_e = proj([[prefer_lon, 51.89]])[0][0]
    best = None
    # stay clear of slip roads and parallel carriageways: no other drivable road within 12 m
    others = [(i, r) for i, r in enumerate(R.roads) if r["cls"] in ROAD and ROAD[r["cls"]][2] != "path"]
    tree = shapely.STRtree([r["line"] for _, r in others])

    def clear(p, me):
        for k in tree.query(shapely.Point(p).buffer(12.0), predicate="intersects"):
            if others[k][1] is not me:
                return False
        return True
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
            if L < 150 or d[0] / L < 0.85:     # long straight segment heading roughly east
                continue
            mid = (a + b) / 2
            score = abs(mid[0] - target_e)
            if best is None or score < best[0]:
                u = d / L
                right = np.array([u[1], -u[0]])
                lane_w = ROAD["motorway"][1]
                off = r["lanes"] * lane_w / 2 - lane_w / 2
                p = a + u * min(30.0, L / 3) + right * off
                if not clear(a + u * min(30.0, L / 3), r):
                    continue
                best = (score, p, math.degrees(math.atan2(u[0], u[1])), t.get("ref"))
    if best is None:
        raise SystemExit("No A15 spawn found")
    _, p, heading, ref = best
    return {"e": round(float(p[0]), 2), "n": round(float(p[1]), 2), "heading_deg": round(heading, 2), "road": ref}


class TileJob(Builder):
    """One tile's share of the Builder (see Builder.make_job); build_tile runs on it unchanged."""

    def prepare(self):
        tree = lambda gs: shapely.STRtree(gs) if gs else None
        self.water_tree = shapely.STRtree(self.water_geoms)
        self.road_tree = shapely.STRtree(self.road_polys)
        self.rail_tree = tree(self.rail_polys)
        self.extra_tree = tree(self.R.land_extra)
        self.trees_tree = tree(self.R.trees_src)
        self.lu_trees = {k: (v, shapely.STRtree(v)) for k, v in self.lu.items()}


def _build_job(J):
    J.prepare()
    blob, stats = J.build_tile(J.tx, J.ty)
    return (J.tx, J.ty), zlib.compress(blob, 6), len(blob), stats


def _auto_jobs():
    """Worker count: all cores but two, limited by the memory still free once the region is
    prepared (a worker needs well under 1 GB)."""
    n = max(1, (os.cpu_count() or 2) - 2)
    free_gb = None
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            free_gb = m.ullAvailPhys / 1e9
        else:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemAvailable"):
                        free_gb = int(line.split()[1]) / 1e6
    except Exception:
        pass
    if free_gb is not None:
        n = max(1, min(n, int((free_gb - 1.5) / 0.8)))
    return n


_B = None


def _build_one(t):
    # --jobs 1 goes through the same tile job as the workers: building straight from the whole Builder
    # gave slightly different triangles (the job clips its shapes to the tile first), so the pack
    # depended on the worker count (found 2026-11-28; heights were the same)
    return _build_job(_B.make_job(*t))


def road_height_at(B, e, n, hint=None, prev=None):
    """Height of the road surface nearest to (e, n). hint: preferred height above the ground;
    prev: preferred absolute height (continuity along a route)."""
    p = shapely.Point(e, n)
    idx = B.road_tree.query(p.buffer(4.0), predicate="intersects")
    best = None
    for i in idx:
        r = B.R.roads[i]
        if len(r["c"]) < 2:
            continue
        line = B.road_lines[i]
        dist = line.distance(p)
        h = float(np.interp(line.project(p), r["s"], r["h"]))
        rel = float(np.interp(line.project(p), r["s"], r["rel"]))
        if prev is not None:
            score = dist + abs(h - prev) * 3.0
        else:
            score = dist + (abs(rel - hint) * 3.0 if hint is not None else 0.0)
        if best is None or score < best[0]:
            best = (score, h)
    return best[1] if best else float(B.T.raster(np.array([e]), np.array([n]))[0])


def _parallel(B, tiles, jobs):
    """Yield built tiles in order. The main process cuts out each tile's data (make_job) and
    keeps only a few jobs in flight, so workers stay small (spawned processes, works on Windows)."""
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor
    window = jobs * 3
    with ProcessPoolExecutor(max_workers=jobs, mp_context=mp.get_context("spawn")) as ex:
        pending = {}
        nxt = 0
        for k in range(len(tiles)):
            while nxt < len(tiles) and nxt < k + window:
                pending[nxt] = ex.submit(_build_job, B.make_job(*tiles[nxt]))
                nxt += 1
            yield pending.pop(k).result()


def clip_region(R, area, margin=1500.0):
    """Small-area build (--area e0,n0,e1,n1): keep only what lies within the box + margin. Whole objects
    are kept (a road crossing the edge stays whole), so heights / junctions inside the box come out as in
    a full build; only tiles inside the box itself are built and checked."""
    e0, n0, e1, n1 = area
    clip = box(e0 - margin, n0 - margin, e1 + margin, n1 + margin)

    def keep(gs, get=lambda x: x):
        if not gs:
            return gs
        geoms = np.array([get(x) for x in gs], dtype=object)
        ok = shapely.intersects(geoms, clip)
        return [x for x, k in zip(gs, ok) if k]

    def keep_xy(items, ex=lambda x: (x[0], x[1])):
        return [x for x in items if clip.bounds[0] <= ex(x)[0] <= clip.bounds[2]
                and clip.bounds[1] <= ex(x)[1] <= clip.bounds[3]]
    n_before = len(R.roads)
    R.roads = keep(R.roads, lambda r: r["line"])
    if R.rails:
        lay = getattr(R, "rail_layers", None) or [0] * len(R.rails)
        pairs = keep(list(zip(R.rails, R.rail_kinds, lay)), lambda x: x[0])
        R.rails = [x[0] for x in pairs]
        R.rail_kinds = [x[1] for x in pairs]
        R.rail_layers = [x[2] for x in pairs]
    R.water = keep(R.water)
    R.waterlines = keep(R.waterlines, lambda x: x[0])
    R.land_extra = keep(R.land_extra)
    R.buildings = keep(R.buildings, lambda b: b[0])
    R.trees_src = keep(R.trees_src)
    for k in list(R.landuse):
        R.landuse[k] = keep(R.landuse[k])
    R.features = keep(R.features, lambda f: f["geom"])
    R.furniture = keep(R.furniture, lambda f: f["geom"])
    R.tree_rows = keep(R.tree_rows)
    R.turbines = keep_xy(R.turbines)
    R.signals = keep_xy(R.signals)
    R.exits = keep_xy(R.exits)
    R.tree_nodes = keep_xy(R.tree_nodes)
    R.power_nodes = {k: v for k, v in R.power_nodes.items() if clip.bounds[0] <= k[0] <= clip.bounds[2]
                     and clip.bounds[1] <= k[1] <= clip.bounds[3]}
    print(f"  area {e0:.0f},{n0:.0f} - {e1:.0f},{n1:.0f} (+ {margin:.0f} m): {len(R.roads):,} of {n_before:,} roads, "
          f"{len(R.buildings):,} buildings", flush=True)


def _parse_area(s):
    """--area: "e0,n0,e1,n1" (grid metres), "e,n" (+- 1 km around a point), or "tiles:tx0,ty0,tx1,ty1"."""
    if s.startswith("tiles:"):
        x0, y0, x1, y1 = (int(v) for v in s[6:].split(","))
        return (x0 * TILE, y0 * TILE, (x1 + 1) * TILE - 1e-3, (y1 + 1) * TILE - 1e-3)
    v = [float(x) for x in s.split(",")]
    if len(v) == 2:
        return (v[0] - 1000.0, v[1] - 1000.0, v[0] + 1000.0, v[1] + 1000.0)
    if len(v) != 4:
        raise SystemExit("--area takes e0,n0,e1,n1 or e,n or tiles:tx0,ty0,tx1,ty1")
    return (min(v[0], v[2]), min(v[1], v[3]), max(v[0], v[2]), max(v[1], v[3]))


def _file_sha(p):
    import hashlib
    try:
        with open(p, "rb") as f:
            return hashlib.sha1(f.read()).hexdigest()[:12]
    except OSError:
        return None


def main():
    global _B
    import stages
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out_dir")
    ap.add_argument("--name", help="output name (default rotterdam_a15; rotterdam_a15_area with --area, so a "
                                   "small-area build never replaces the full map)")
    ap.add_argument("--ahn", required=True, help="folder with AHN dtm_*/dsm_* GeoTIFFs")
    ap.add_argument("--only", help="tx0,ty0,tx1,ty1 inclusive tile range (debug); several ranges separated by ';'")
    ap.add_argument("--area", help="small-area build: e0,n0,e1,n1 | e,n (2 x 2 km) | tiles:tx0,ty0,tx1,ty1 - "
                                   "prepares only that area (+ 1.5 km) and builds / checks its tiles")
    ap.add_argument("--from", dest="start", choices=stages.ORDER, default="region",
                    help="start at this stage, from the checkpoint the previous build left (see stages.py)")
    ap.add_argument("--stages", help="checkpoint folder (default <game root>/data/build_cache/<name>[_area])")
    ap.add_argument("--no-checkpoints", action="store_true", help="don't save stage checkpoints")
    ap.add_argument("--jobs", type=int, default=0, help="worker processes (0 = automatic)")
    ap.add_argument("--companies", help="companies.json (default: data/companies.json in the repo)")
    ap.add_argument("--patches", help="hand fixes (default data/map_patches.json in the repo)")
    ap.add_argument("--routes", help="tests/data/routes.json to re-height (old heights were relative)")
    ap.add_argument("--bgt", help="folder with the BGT extract (default <game root>/data/bgt; 'none' = don't use)")
    ap.add_argument("--bgt-roads", dest="bgt_roads", action="store_true", default=True,
                    help="road surfaces from the BGT pavement (bgtroads.py); on by default since 2026-12-02")
    ap.add_argument("--heights", choices=("old", "new"), default=os.environ.get("NLMAP_HEIGHTS", "new"),
                    help="new = one height calculation (tools/map/heights.py, a trial); old = the chain of passes")
    ap.add_argument("--no-bgt-roads", dest="bgt_roads", action="store_false",
                    help="old road surfaces from OSM + the rulebook only (the comparison baseline)")
    ap.add_argument("--official", help="official road data extract (default <game root>/data/official_rotterdam.ndjson.gz,"
                                       " from tools/map/extract_official.bat); 'none' = OSM only")
    args = ap.parse_args()
    os.environ["NLMAP_HEIGHTS"] = args.heights
    if not args.name:
        args.name = "rotterdam_a15" + ("_area" if args.area else "")

    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    repo = os.path.dirname(os.path.dirname(here))
    game_root = os.path.dirname(os.path.dirname(repo))
    os.makedirs(args.out_dir, exist_ok=True)
    log_path = os.path.join(args.out_dir, args.name + ".build.log")
    stages.tee(log_path, " ".join(sys.argv[1:]))
    timer = stages.Timer()
    area = _parse_area(args.area) if args.area else None
    tag = args.name
    stage_dir = args.stages or os.path.join(game_root, "data", "build_cache", tag)
    patches_path = args.patches or os.path.join(repo, "data", "map_patches.json")
    off = args.official or os.path.join(game_root, "data", "official_rotterdam.ndjson.gz")
    bdir = args.bgt or os.path.join(game_root, "data", "bgt")
    args_key = {"src": os.path.basename(args.src), "area": args.area, "official": off != "none" and os.path.exists(off),
                "bgt": bdir != "none" and os.path.isdir(bdir), "bgt_roads": args.bgt_roads, "patches": _file_sha(patches_path)}
    save_cp = not args.no_checkpoints

    from terrain import Terrain
    terrain = Terrain(args.ahn)
    patches.apply_terrain(terrain, patches.load(patches_path))     # map editor ground fixes
    R = B = None
    cp = {"region": None, "roads": "region", "place": "roads", "tiles": "place", "export": "place"}[args.start]
    if cp:
        data = stages.load(stage_dir, cp, args_key)
        stages.restore_state(data["state"], data.get("B"))
        if "B" in data:
            B = data["B"]
            B.T = terrain
            R = B.R
        else:
            R = data["R"]
        del data
        trim_memory("after loading the checkpoint")
    if args.start == "region":
        timer.start("region")
        R = load_region(args.src)
        if area:
            clip_region(R, area)
        if off != "none" and os.path.exists(off):
            import official
            official.apply(R, off, rules)
        else:
            print("  official road data: not used (run tools/map/extract_official.bat)", flush=True)
        if area and getattr(R, "hectopunten", None):
            R.hectopunten = [h for h in R.hectopunten if area[0] - 1500 <= h[0] <= area[2] + 1500
                             and area[1] - 1500 <= h[1] <= area[3] + 1500]
        R.bgt = None
        if bdir != "none" and os.path.isdir(bdir):
            import bgt
            R.bgt = bgt.load(bdir, roads=args.bgt_roads, bounds=(
                (area[0] - 1500, area[1] - 1500, area[2] + 1500, area[3] + 1500) if area else None))
        if R.bgt is None:
            print("  BGT: not used (run tools/map/extract_bgt.bat)", flush=True)
        R.patches = patches.load(patches_path)
        patches.apply_ways(R, R.patches, road_geometry)
        timer.stop()
        if save_cp:
            stages.save(stage_dir, "region", {"R": R}, args_key)
    if ORDER_LE(args.start, "roads"):
        timer.start("roads")
        B = Builder.__new__(Builder)
        B.stage_roads(R, terrain)
        timer.stop()
        if save_cp:
            B.T = None
            stages.save(stage_dir, "roads", {"B": B}, args_key)
            B.T = terrain
    B.P = patches.load(patches_path)           # "ignore" entries may change between runs
    import yards as yards_mod
    if ORDER_LE(args.start, "place"):
        timer.start("place")
        B.stage_place()
        from road_graph import DRIVABLE, truck_allowed
        comp_path = args.companies or os.path.join(repo, "data", "companies.json")
        B.yard_list = []
        if os.path.exists(comp_path):
            with open(comp_path, encoding="utf-8") as f:
                companies = json.load(f)
            print("Placing company yards...", flush=True)
            net = yards_mod.main_network(B, DRIVABLE, truck_allowed)
            B.yard_list = yards_mod.place_yards(B, companies, net, lambda cls: ROAD[cls][2])
            yards_mod.apply_yards(B, B.yard_list, tile_of)
        timer.stop()
        if save_cp:
            need = 2.5          # GB free the pickle needs on top of the builder (measured in the cloud: ~1-2 GB)
            free = stages.mem_available_gb()
            if free is not None and free < need:
                print(f"  checkpoint place: not saved ({free:.1f} GB memory free, needs ~{need} GB)", flush=True)
            else:
                B.T = None
                B.elev_by_tile = dict(B.elev_by_tile)      # (a defaultdict with a lambda doesn't pickle)
                stages.save(stage_dir, "place", {"B": B}, args_key)
                B.T = terrain
    yards = getattr(B, "yard_list", [])
    _B = B
    # tile range = extent of roads (the extract bbox); --area: the tiles inside the area; --only: those
    allb = shapely.total_bounds(B.road_polys)
    tx0, ty0 = tile_of(allb[0], allb[1])
    tx1, ty1 = tile_of(allb[2], allb[3])
    if area:
        tx0, ty0 = tile_of(area[0], area[1])
        tx1, ty1 = tile_of(area[2], area[3])
    tiles = [(x, y) for y in range(ty0, ty1 + 1) for x in range(tx0, tx1 + 1)]
    if args.only:
        # "tx0,ty0,tx1,ty1" or several ranges separated by ";"
        tiles = []
        for part in args.only.split(";"):
            a0, b0, a1, b1 = map(int, part.split(","))
            tiles += [(x, y) for y in range(b0, b1 + 1) for x in range(a0, a1 + 1) if (x, y) not in tiles]
        tx0, ty0 = min(t[0] for t in tiles), min(t[1] for t in tiles)
        tx1, ty1 = max(t[0] for t in tiles), max(t[1] for t in tiles)
    print(f"Tiles {tx0}..{tx1} x {ty0}..{ty1}", flush=True)

    pack_path = os.path.join(args.out_dir, args.name + ".nlmap")
    man_path = os.path.join(args.out_dir, args.name + ".json")
    totals = defaultdict(int)
    if args.start == "export":
        # the pack of the previous build is kept; its tile range + stats come from its manifest
        with open(man_path) as f:
            old_man = json.load(f)
        tt = old_man["tiles"]
        tx0, ty0, tx1, ty1 = tt["x0"], tt["y0"], tt["x1"], tt["y1"]
        tiles = [None] * tt["count"]
        totals.update(old_man.get("stats", {}))
        print(f"  --from export: keeping {pack_path} ({tt['count']} tiles)", flush=True)
    else:
        timer.start("tiles", f"{len(tiles)} tiles")
        index = []
        t0 = time.time()
        if args.jobs <= 0:
            args.jobs = _auto_jobs()
        print(f"Building {len(tiles)} tiles with {args.jobs} worker(s)", flush=True)
        if args.jobs > 1:
            results = _parallel(B, tiles, args.jobs)
        else:
            results = map(_build_one, tiles)
        with open(pack_path + ".tmp", "wb") as f:
            header_size = 4 + 4 + 4 + len(tiles) * (4 + 4 + 8 + 4 + 4)
            f.write(b"\0" * header_size)
            for i, ((tx, ty), comp, rlen, stats) in enumerate(results):
                index.append((tx, ty, f.tell(), len(comp), rlen))
                f.write(comp)
                for k, v in stats.items():
                    totals[k] += v
                if (i + 1) % 20 == 0 or i + 1 == len(tiles):
                    el = time.time() - t0
                    print(f"  {i + 1}/{len(tiles)} tiles  {el:.0f}s  (eta {el / (i + 1) * (len(tiles) - i - 1):.0f}s)  "
                          f"{f.tell() / 1e6:.0f} MB", flush=True)
            f.seek(0)
            f.write(b"NLMP" + struct.pack("<II", 2, len(tiles)))
            for tx, ty, off_, clen, rlen in index:
                f.write(struct.pack("<iiQII", tx, ty, off_, clen, rlen))
        os.replace(pack_path + ".tmp", pack_path)       # the game never sees half a pack
        timer.stop()

    timer.start("export")
    import checks
    from road_graph import export as export_roads
    export_roads(B, os.path.join(args.out_dir, args.name + ".roads"), tx0 * TILE, ty0 * TILE)
    try:                     # the map screen's zoomed-out layer (water, towns, industry, green)
        import overview
        overview.export(B, os.path.join(args.out_dir, args.name + ".overview"), tx0 * TILE, ty0 * TILE)
    except Exception as ex:  # noqa: BLE001 - never lose a build over the overview
        print(f"  overview: FAILED ({type(ex).__name__}: {ex})", flush=True)
    try:                     # the in-game map editor's roads + buildings
        import editdata
        editdata.export(B, os.path.join(args.out_dir, args.name + ".edit"), tx0 * TILE, ty0 * TILE)
    except Exception as ex:  # noqa: BLE001
        print(f"  editor data: FAILED ({type(ex).__name__}: {ex})", flush=True)

    if area:
        spawn = _area_spawn(B, area)
        if spawn is None:
            raise SystemExit("No main road in the area for the spawn")
    else:
        spawn = find_spawn(R)
    spawn["h"] = round(road_height_at(B, spawn["e"], spawn["n"], 0.0), 2)
    manifest = {
        "name": args.name, "version": 2, "tile_size": TILE, "crs": GRID_CRS, "heights": "m NAP (AHN)",
        "pack": args.name + ".nlmap",
        "roads": args.name + ".roads",
        "tiles": {"x0": tx0, "y0": ty0, "x1": tx1, "y1": ty1, "count": len(tiles)},
        "spawn": spawn,
        "yards": yards_mod.manifest_entries(yards),
        "built": time.strftime("%Y-%m-%d %H:%M"),
        "area": args.area,
        "stats": dict(totals),
        "attribution": "Map data (c) OpenStreetMap contributors, ODbL; heights AHN (CC0)",
    }
    with open(man_path, "w") as f:
        json.dump(manifest, f, indent=2)
    if args.routes:
        with open(args.routes) as f:
            routes = json.load(f)
        for name, pts in routes.items():
            prev = None
            for p in pts:
                hint = p[3] if len(p) >= 4 else p[2]     # [3]: height above the ground (search hint)
                p[2] = round(road_height_at(B, p[0], p[1], hint, prev), 2)
                prev = p[2]
                if len(p) < 4:
                    p.append(hint)
        with open(args.routes, "w") as f:
            json.dump(routes, f)
        print(f"Re-heighted routes in {args.routes}")
    # the checking pass comes after the tiles (2026-11-22): the tile-only bins are dropped first, so
    # the prepared region + the checks fit in memory (the 7 GB cloud box was killed in the checks)
    for k_ in ("elev_by_tile", "kit_by_tile", "cut_by_tile", "low_by_tile", "fit_by_tile", "texts_by_tile"):
        setattr(B, k_, {})
    trim_memory("after tiles")
    print("Checking the map...", flush=True)
    B.check_area = area
    prob_path = os.path.join(args.out_dir, args.name + ".problems.json")
    checks.run(B, prob_path)
    trim_memory("after checks")
    import scoreboard          # one score per build, compared with the previous build into this folder
    scoreboard.after_checks(args.out_dir, args.name, prob_path, args.only or (("area " + args.area) if area else None))
    import signals
    signals.export(B, os.path.join(args.out_dir, args.name + ".signals.json"))
    import signage
    signage.export(os.path.join(args.out_dir, args.name + ".matrix.json"))
    size = os.path.getsize(pack_path) / 1e6
    print(f"Done: {pack_path} ({size:.1f} MB), {dict(totals)}, spawn {spawn}")
    timer.summary(os.path.join(args.out_dir, args.name + ".timings.json"),
                  {"built": time.strftime("%Y-%m-%d %H:%M"), "from": args.start, "area": args.area,
                   "only": args.only, "tiles": len(tiles)})
    print(f"Build log: {log_path}", flush=True)


def ORDER_LE(start, stage):
    """True when a build starting at `start` runs `stage`."""
    import stages
    return stages.ORDER.index(start) <= stages.ORDER.index(stage)


def _area_spawn(B, area):
    """Spawn for a small-area build: the middle of the longest main road inside the area."""
    clip = box(*area)
    best = None
    for i, r in enumerate(B.R.roads):
        if r["cls"] not in RANK or len(r["c"]) < 2 or r.get("elev"):
            continue
        seg = B.road_lines[i].intersection(clip)
        if seg.is_empty or seg.length < 60.0:
            continue
        if best is None or (RANK[r["cls"]], seg.length) > best[0]:
            p = seg.interpolate(0.5, normalized=True) if seg.geom_type == "LineString" else \
                max(seg.geoms, key=lambda g: g.length).interpolate(0.5, normalized=True)
            line = B.road_lines[i]
            d = line.project(p)
            q = line.interpolate(min(d + 5.0, line.length))
            best = ((RANK[r["cls"]], seg.length), p, q)
    if best is None:
        return None
    _, p, q = best
    hd = math.degrees(math.atan2(q.x - p.x, q.y - p.y)) % 360.0
    return {"e": round(p.x, 2), "n": round(p.y, 2), "heading_deg": round(hd, 1)}


if __name__ == "__main__":
    # run as the module "build_map", not "__main__": checkpoints then pickle build_map.Builder, which
    # offline scripts (and stages.load anywhere) can unpickle
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import build_map
    build_map.main()
