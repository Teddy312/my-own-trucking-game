"""
Builds the Dutch road-infrastructure kit: bridge piers, abutments with embankment cones, railing /
lamp / drain pieces, an immersed-tunnel portal, guardrail (vangrail) and concrete step-barrier
segments, sign gantries (portaal + cantilever) and a grass embankment slope piece.

Writes assets/models/infra/*.glb (flat-shaded, vertex-coloured, flat normals; shapes from
tools/models/kit.py) and data/infra_kit.json, which tells the map generator for every part: file,
nodes, dimensions, which nodes stretch along which axis, attachment points, how to assemble it and
where to use it, plus the 2D cross-section profiles that are swept along curves (deck edges,
barriers, trough wall caps) and the small pieces repeated along those sweeps (with their spacing).

Frames (all metres, +Y up):
  * Point parts (piers, abutments, gantries, portal): +Z = along the road / bridge axis, +X = across.
  * Linear pieces (guardrail, barrier, railing posts, slopes) and sweep profiles use the edge frame
    X = out (away from the traffic), Y = up, Z = X x Y (right-handed). On a road edge with outward
    unit vector o (horizontal) the basis is Basis(o, UP, o.cross(UP)); left and right edges then
    need no mirrored models (on the right edge of a road running +Z the pieces run backwards).
  * Stretchable nodes are modelled at unit size (1 m) along their stretch axis; the json says how
    to scale and place them. Nodes in the glb all have identity transforms.

Run:  python tools/models/build_infra.py
"""
import json
import math
import os
import sys

import numpy as np
import shapely.geometry as sg
import trimesh

sys.path.insert(0, os.path.dirname(__file__))
import kit  # noqa: E402
from kit import bbox, box, cyl, hull  # noqa: E402

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT = os.path.join(ROOT, "assets", "models", "infra")
RES = "res://assets/models/infra/"

# --- palette (matches tools/map/build_map.py C_CONCRETE / C_PARAPET / C_RAIL / C_POST) ------------
CONCRETE = (0.655, 0.647, 0.624)      # #a7a59f
CONCRETE_LT = (0.776, 0.773, 0.749)   # #c6c5bf parapets / edge beams
CONCRETE_DK = (0.435, 0.427, 0.408)   # #6f6d68 undersides
CONCRETE_NEW = (0.72, 0.71, 0.68)
TUNNEL_GREY = (0.553, 0.545, 0.522)   # #8d8b85
GALV = (0.706, 0.725, 0.741)          # #b4b9bd galvanised beam
GALV_DK = (0.424, 0.447, 0.463)       # #6c7276 posts
ANTHRACITE = (0.22, 0.23, 0.24)
STEEL_WHITE = (0.84, 0.85, 0.84)      # painted cycle-bridge steel
RUBBER = (0.08, 0.08, 0.08)
ASPHALT = (0.24, 0.24, 0.25)
GRASS = (0.42, 0.55, 0.30)
GRASS2 = (0.38, 0.51, 0.27)
GRASS3 = (0.45, 0.58, 0.33)
STONE = (0.53, 0.51, 0.48)            # concrete block / basalt revetment
STONE2 = (0.47, 0.46, 0.44)
STONE_DK = (0.36, 0.35, 0.34)
TILE = (0.90, 0.90, 0.86)             # tunnel wall panels
SIGN_BLUE = (0.04, 0.25, 0.58)        # Dutch motorway sign blue
SIGN_WHITE = (0.95, 0.95, 0.94)
MATRIX = (0.05, 0.05, 0.06)
LAMP = (1.00, 0.97, 0.86)
RED = (0.80, 0.08, 0.06)

KIT = {"about": "", "frames": {}, "palette": {}, "parts": {}, "profiles": {}}
TRIS = {}


# --- helpers --------------------------------------------------------------------------------------

def rod(p0, p1, r, colour, sections=6):
    """Round bar from p0 to p1."""
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    d = p1 - p0
    L = float(np.linalg.norm(d))
    m = trimesh.creation.cylinder(radius=r, height=L, sections=sections)
    m.apply_transform(trimesh.geometry.align_vectors((0, 0, 1), d / L))
    m.apply_translation((p0 + p1) / 2)
    return kit.paint(m, colour)


def sq(p0, p1, r, colour):
    """Square bar (4 sides) from p0 to p1: cheaper than a round rod."""
    return rod(p0, p1, r * 1.41, colour, sections=4)


def ext_z(points_xy, z0, z1, colour):
    """Extrude a (possibly concave) polygon in the (x, y) plane along z from z0 to z1."""
    poly = sg.Polygon(points_xy)
    if not poly.is_valid:
        poly = poly.buffer(0)
    m = trimesh.creation.extrude_polygon(poly, z1 - z0)
    m.apply_translation((0, 0, z0))
    return kit.paint(m, colour)


def ext_z_line(points_xy, half_t, z0, z1, colour):
    """Extrude a thin sheet whose centre line is a polyline in (x, y) (e.g. a W-beam)."""
    poly = sg.LineString(points_xy).buffer(half_t, cap_style=2, join_style=2, mitre_limit=4.0)
    m = trimesh.creation.extrude_polygon(poly, z1 - z0)
    m.apply_translation((0, 0, z0))
    return kit.paint(m, colour)


def ext_y(points_xz, y0, y1, colour):
    """Extrude a polygon in the (x, z) top view upwards from y0 to y1."""
    poly = sg.Polygon([(x, -z) for x, z in points_xz])     # extrude_polygon works in x/y, then rotate
    if not poly.is_valid:
        poly = poly.buffer(0)
    m = trimesh.creation.extrude_polygon(poly, y1 - y0)
    m.apply_transform(trimesh.transformations.rotation_matrix(-math.pi / 2, (1, 0, 0)))   # z -> y, y -> -z
    m.apply_translation((0, y0, 0))
    return kit.paint(m, colour)


def stadium(hx, hz, n=5):
    """Top-view outline of a blade with semicircular noses at +-z... (long axis x, half sizes hx, hz)."""
    pts = []
    cx = hx - hz
    for k in range(n + 1):                       # +x nose
        a = -math.pi / 2 + math.pi * k / n
        pts.append((cx + hz * math.cos(a), hz * math.sin(a)))
    for k in range(n + 1):                       # -x nose
        a = math.pi / 2 + math.pi * k / n
        pts.append((-cx + hz * math.cos(a), hz * math.sin(a)))
    return pts


def mirror_x(m):
    c = m.copy()
    c.apply_transform(np.diag([-1.0, 1.0, 1.0, 1.0]))
    c.invert()
    return c


def tris_of(parts):
    return int(sum(len(p.faces) for p in parts if p is not None))


def write(name, nodes):
    """nodes = [(node_name, [meshes])]. Writes the glb and returns {node: tris}."""
    sc = trimesh.Scene()
    counts = {}
    for node, parts in nodes:
        m = trimesh.util.concatenate([q for q in parts if q is not None])
        sc.add_geometry(m, node_name=node, geom_name=f"{name}_{node}")
        counts[node] = len(m.faces)
    path = os.path.join(OUT, f"{name}.glb")
    sc.export(path, include_normals=True)    # flat normals (Godot would smooth shallow angles)
    total = sum(counts.values())
    TRIS[name] = (total, counts)
    print(f"wrote {os.path.relpath(path, ROOT)}  ({total} tris: "
          + ", ".join(f"{k} {v}" for k, v in counts.items()) + ")")
    return counts


def bounds(parts):
    m = trimesh.util.concatenate([q for q in parts if q is not None])
    return [[round(float(v), 3) for v in m.bounds[0]], [round(float(v), 3) for v in m.bounds[1]]]


def part(name, kind, nodes, **info):
    """Write a glb and register it in the kit json."""
    counts = write(name, nodes)
    entry = {"file": RES + name + ".glb", "kind": kind, "tris": sum(counts.values()), "nodes": {}}
    node_info = info.pop("node_info", {})
    for node, parts in nodes:
        e = {"tris": counts[node], "bounds": bounds(parts)}
        e.update(node_info.get(node, {}))
        entry["nodes"][node] = e
    entry.update(info)
    KIT["parts"][name] = entry


def bearings(xs, y, z=0.0, colour=RUBBER):
    """Elastomeric bearings + steel plates on a pier cap top at height y."""
    out = []
    for x in xs:
        out.append(box(x - 0.32, x + 0.32, y, y + 0.06, z - 0.32, z + 0.32, CONCRETE_NEW))      # plinth
        out.append(box(x - 0.25, x + 0.25, y + 0.06, y + 0.13, z - 0.25, z + 0.25, colour))
        out.append(box(x - 0.27, x + 0.27, y + 0.13, y + 0.15, z - 0.27, z + 0.27, GALV_DK))
    return out


# --- piers ----------------------------------------------------------------------------------------
BEARING_H = 0.15


def pier_hammerhead():
    """Motorway viaduct: one round column (d 1.6 m) with a tapered hammerhead cap."""
    footing = [bbox(-1.6, 1.6, -1.0, 0.15, -1.6, 1.6, CONCRETE_DK, r=0.12)]
    shaft = [cyl(0.8, 1.0, "y", (0, 0.5, 0), CONCRETE, 16)]
    cap_h = 2.0
    cap = [hull([(x, y, z) for z in (-0.9, 0.9) for x, y in
                 ((-1.0, 0.0), (1.0, 0.0), (4.6, 1.25), (4.6, cap_h), (-4.6, cap_h), (-4.6, 1.25))], CONCRETE)]
    cap.append(box(-4.62, 4.62, cap_h - 0.12, cap_h, -0.92, 0.92, CONCRETE_LT))                  # top band
    cap.append(box(-0.82, 0.82, -0.02, 0.06, -0.82, 0.82, CONCRETE_DK))                         # joint ring
    cap += bearings((-3.4, -1.15, 1.15, 3.4), cap_h)
    top = cap_h + BEARING_H
    part("pier_hammerhead", "pier",
         [("Footing", footing), ("Shaft", shaft), ("Cap", cap)],
         about="Single round column (d 1.6 m) with a tapered hammerhead cap beam: the standard Dutch motorway "
               "viaduct pier (over/along A-roads, e.g. A15/A16 viaducts).",
         frame="origin on the ground at the column axis; +Z along the bridge axis, +X across the deck",
         dims={"column_diameter": 1.6, "cap_width_x": 9.2, "cap_depth_z": 1.8, "cap_height": cap_h,
               "deck_seat_above_cap_origin": top, "footing": [3.2, 3.2], "min_height": top + 0.5},
         node_info={
             "Footing": {"stretch": None, "place": "position (0, 0, 0); top at y 0.15, buried to y -1.0"},
             "Shaft": {"stretch": "y", "unit": 1.0,
                       "place": "position (0, 0, 0), scale y = H - deck_seat_above_cap_origin"},
             "Cap": {"stretch": "x (optional)",
                     "place": "position (0, H - deck_seat_above_cap_origin, 0); optional scale x = "
                              "clamp((deck_width - 2.8) / 9.2, 0.75, 1.35)"}},
         assembly={"H": "ground to deck underside (= road surface - deck thickness)",
                   "Footing": {"position": [0, 0, 0]},
                   "Shaft": {"position": [0, 0, 0], "scale": [1, "H - %.2f" % top, 1]},
                   "Cap": {"position": [0, "H - %.2f" % top, 0], "scale": ["s_x", 1, 1]}},
         attach={"deck_underside_y": "H", "bearings_x": [-3.4, -1.15, 1.15, 3.4]},
         use={"classes": ["motorway", "trunk", "motorway_link", "trunk_link", "primary"],
              "deck_width": [7.0, 15.0], "height_H": [3.0, 25.0], "span": [20.0, 45.0],
              "note": "one per carriageway deck; two side by side (0.3 x deck width off the axis) for decks "
                      "wider than 15 m; the current generator uses PILLAR_SPACING 35 m"})


def pier_bent():
    """Two-column bent with a cross beam (urban viaducts, wide link roads)."""
    cx = 3.6
    footing = []
    shaft = []
    for s in (1, -1):
        footing.append(bbox(s * cx - 1.1, s * cx + 1.1, -1.0, 0.15, -1.1, 1.1, CONCRETE_DK, r=0.1))
        shaft.append(cyl(0.6, 1.0, "y", (s * cx, 0.5, 0), CONCRETE, 14))
    cap_h = 1.5
    cap = [hull([(x, y, z) for z in (-0.8, 0.8) for x, y in
                 ((-5.0, 0.0), (5.0, 0.0), (5.4, 0.5), (5.4, cap_h), (-5.4, cap_h), (-5.4, 0.5))], CONCRETE)]
    cap.append(box(-5.42, 5.42, cap_h - 0.1, cap_h, -0.82, 0.82, CONCRETE_LT))
    cap += bearings((-4.2, -1.4, 1.4, 4.2), cap_h)
    top = cap_h + BEARING_H
    part("pier_bent", "pier",
         [("Footing", footing), ("Shaft", shaft), ("Cap", cap)],
         about="Two round columns (d 1.2 m, 7.2 m apart) under a cross beam: urban viaducts, wide slip-road "
               "decks, decks over local roads where one column would stand in the road below.",
         frame="origin on the ground at the bent's centre; +Z along the bridge axis, +X across",
         dims={"column_diameter": 1.2, "column_x": [-cx, cx], "cap_width_x": 10.8, "cap_depth_z": 1.6,
               "cap_height": cap_h, "deck_seat_above_cap_origin": top, "min_height": top + 0.5},
         node_info={
             "Footing": {"stretch": None, "place": "position (0, 0, 0)"},
             "Shaft": {"stretch": "y", "unit": 1.0, "place": "both columns; scale y = H - deck_seat_above_cap_origin"},
             "Cap": {"stretch": None, "place": "position (0, H - deck_seat_above_cap_origin, 0)"}},
         assembly={"H": "ground to deck underside",
                   "Footing": {"position": [0, 0, 0]},
                   "Shaft": {"position": [0, 0, 0], "scale": [1, "H - %.2f" % top, 1]},
                   "Cap": {"position": [0, "H - %.2f" % top, 0]}},
         attach={"deck_underside_y": "H", "bearings_x": [-4.2, -1.4, 1.4, 4.2]},
         use={"classes": ["motorway_link", "trunk_link", "primary", "secondary", "tertiary"],
              "deck_width": [8.0, 13.0], "height_H": [3.0, 15.0], "span": [15.0, 35.0]})


def pier_wall():
    """Wall pier (thin wide blade with round noses) for river / canal bridges."""
    hx, hz = 4.0, 0.7
    footing = [hull([(x, y, z) for x, z in ((-4.8, -1.5), (4.8, -1.5), (4.8, 1.5), (-4.8, 1.5)) for y in (-2.5,)]
                    + [(x, y, z) for x, z in ((-4.6, -1.3), (4.6, -1.3), (4.6, 1.3), (-4.6, 1.3)) for y in (0.3,)]
                    + [(x, y, z) for x, z in ((-4.8, -1.5), (4.8, -1.5), (4.8, 1.5), (-4.8, 1.5)) for y in (0.1,)],
                    CONCRETE_DK)]
    shaft = [ext_y(stadium(hx, hz), 0.0, 1.0, CONCRETE)]
    cap_h = 0.8
    cap = [ext_y(stadium(hx + 0.2, hz + 0.2), 0.0, cap_h, CONCRETE_LT)]
    cap.append(ext_y(stadium(hx + 0.02, hz + 0.02), -0.05, 0.0, CONCRETE_DK))       # shadow joint
    cap += bearings((-3.0, -1.0, 1.0, 3.0), cap_h)
    top = cap_h + BEARING_H
    part("pier_wall", "pier",
         [("Footing", footing), ("Shaft", shaft), ("Cap", cap)],
         about="Wall pier: a 1.4 m thick, 8 m wide concrete blade with round noses, on a pile cap. Bridges over "
               "rivers, harbours and canals (the noses point along the water flow, i.e. along X).",
         frame="origin at the top of the pile cap / bed level at the pier centre; +Z along the bridge axis, "
               "+X across the deck (the blade's long axis)",
         dims={"blade_width_x": 8.0, "blade_thickness_z": 1.4, "cap_height": cap_h,
               "deck_seat_above_cap_origin": top, "pile_cap": [9.6, 3.0], "min_height": top + 0.5},
         node_info={
             "Footing": {"stretch": None, "place": "position (0, 0, 0); over water put y 0 at water level - 0.5 "
                                                    "(the pile cap then just shows), on land at the ground"},
             "Shaft": {"stretch": "y (and optional x)", "unit": 1.0,
                       "place": "scale (s_x, H - deck_seat_above_cap_origin, 1)"},
             "Cap": {"stretch": "x (optional)", "place": "position (0, H - deck_seat_above_cap_origin, 0), scale x s_x"}},
         assembly={"H": "footing origin to deck underside", "s_x": "clamp(deck_width / 10.0, 0.75, 1.6)",
                   "Footing": {"position": [0, 0, 0], "scale": ["s_x", 1, 1]},
                   "Shaft": {"position": [0, 0, 0], "scale": ["s_x", "H - %.2f" % top, 1]},
                   "Cap": {"position": [0, "H - %.2f" % top, 0], "scale": ["s_x", 1, 1]}},
         attach={"deck_underside_y": "H", "bearings_x": [-3.0, -1.0, 1.0, 3.0]},
         use={"classes": ["motorway", "trunk", "primary", "secondary", "tertiary", "unclassified"],
              "where": "pier standing in water (water polygon below the pier point) or big river bridges",
              "deck_width": [7.0, 16.0], "height_H": [2.0, 30.0], "span": [25.0, 80.0]})


def pier_slender():
    """Slender steel column for cycle / foot bridges and light decks."""
    footing = [bbox(-0.6, 0.6, -0.6, 0.15, -0.6, 0.6, CONCRETE_DK, r=0.06),
               box(-0.35, 0.35, 0.15, 0.19, -0.35, 0.35, GALV_DK)]
    shaft = [cyl(0.22, 1.0, "y", (0, 0.5, 0), STEEL_WHITE, 10)]
    cap_h = 0.35
    cap = [cyl(0.26, 0.08, "y", (0, 0.04, 0), STEEL_WHITE, 10),                                   # collar
           hull([(x, y, z) for z in (-0.18, 0.18) for x, y in
                 ((-0.25, 0.08), (0.25, 0.08), (0.9, 0.25), (0.9, cap_h), (-0.9, cap_h), (-0.9, 0.25))], STEEL_WHITE)]
    cap += [box(x - 0.14, x + 0.14, cap_h, cap_h + 0.06, -0.14, 0.14, RUBBER) for x in (-0.6, 0.6)]
    top = cap_h + 0.06
    part("pier_slender", "pier",
         [("Footing", footing), ("Shaft", shaft), ("Cap", cap)],
         about="Slender painted steel column (d 0.44 m) with a small fork head: cycle and foot bridges, light decks.",
         frame="origin on the ground at the column axis; +Z along the bridge axis",
         dims={"column_diameter": 0.44, "cap_width_x": 1.8, "deck_seat_above_cap_origin": top, "min_height": top + 0.5},
         node_info={
             "Footing": {"stretch": None, "place": "position (0, 0, 0)"},
             "Shaft": {"stretch": "y", "unit": 1.0, "place": "scale y = H - deck_seat_above_cap_origin"},
             "Cap": {"stretch": None, "place": "position (0, H - deck_seat_above_cap_origin, 0)"}},
         assembly={"H": "ground to deck underside",
                   "Footing": {"position": [0, 0, 0]},
                   "Shaft": {"position": [0, 0, 0], "scale": [1, "H - %.2f" % top, 1]},
                   "Cap": {"position": [0, "H - %.2f" % top, 0]}},
         attach={"deck_underside_y": "H"},
         use={"classes": ["cycleway", "footway", "path", "pedestrian", "bridleway"],
              "deck_kind": "light (rulebook deck_thickness.light 0.5 m)",
              "deck_width": [2.5, 6.0], "height_H": [2.0, 12.0], "span": [12.0, 30.0]})


# --- small repeat pieces for sweeps ----------------------------------------------------------------

def railing_post():
    """Viaduct railing post (leuning) on the edge beam, edge frame: X out, Y up, Z along."""
    p = [box(-0.04, 0.04, 0.0, 1.02, -0.03, 0.03, GALV),
         box(-0.09, 0.09, 0.0, 0.015, -0.08, 0.08, GALV_DK),                         # base plate
         box(-0.045, 0.045, 1.02, 1.04, -0.035, 0.035, GALV_DK)]
    part("railing_post", "repeat",
         [("Post", p)],
         about="Galvanised railing post of the viaduct edge railing (the rails are swept: profile viaduct_edge).",
         frame="edge frame (X out, Y up, Z along); origin at the post foot",
         dims={"height": 1.04},
         place={"profile": "viaduct_edge", "at": [0.42, 0.25], "spacing": 2.0},
         use={"profiles": ["viaduct_edge", "trough_wall_cap"]})


def cycle_railing_bay():
    """Cycle-bridge railing bay: post + vertical balusters for one 1.5 m bay."""
    p = [box(-0.03, 0.03, 0.0, 1.30, -0.04, 0.04, STEEL_WHITE),
         box(-0.07, 0.07, 0.0, 0.012, -0.07, 0.07, GALV_DK)]
    for k in range(1, 7):
        z = 1.5 * k / 7
        p.append(box(-0.012, 0.012, 0.12, 1.20, z - 0.012, z + 0.012, STEEL_WHITE))
    part("cycle_railing_bay", "repeat",
         [("Bay", p)],
         about="One 1.5 m bay of a cycle/foot bridge railing (1.30 m, Dutch minimum for cycle bridges): post at z 0 "
               "and six balusters; top, middle and kick rails are swept (profile cycle_bridge_edge).",
         frame="edge frame; origin at the post foot on the deck edge",
         dims={"height": 1.30, "bay": 1.5},
         place={"profile": "cycle_bridge_edge", "at": [0.08, 0.05], "spacing": 1.5,
                "note": "the bay fills z 0..1.5 m; add one extra Bay (or just a post) at the end of the run"},
         use={"classes": ["cycleway", "footway", "path"]})


def lamp_bracket():
    """Lamp post on the viaduct edge beam with an outreach arm over the road (arm towards -X = road side)."""
    p = [box(-0.18, 0.18, 0.0, 0.03, -0.18, 0.18, GALV_DK)]
    sec = 8
    pts = []
    for y, r in ((0.03, 0.12), (10.0, 0.065)):
        for k in range(sec):
            a = 2 * math.pi * (k + 0.5) / sec
            pts.append((r * math.cos(a), y, r * math.sin(a)))
    p.append(hull(pts, GALV))
    p.append(rod((0, 9.7, 0), (-1.2, 10.2, 0), 0.05, GALV))
    p.append(rod((-1.2, 10.2, 0), (-2.0, 10.25, 0), 0.045, GALV))
    p.append(bbox(-2.65, -1.85, 10.12, 10.32, -0.18, 0.18, GALV_DK, r=0.04))      # luminaire
    p.append(box(-2.58, -1.92, 10.10, 10.12, -0.13, 0.13, LAMP))                   # lens
    part("lamp_bracket", "repeat",
         [("Lamp", p)],
         about="10 m motorway lamp mast with a 2 m outreach arm, standing on the edge beam of a viaduct (or behind "
               "the guardrail on an embankment). The arm reaches over the road (towards -X in the edge frame).",
         frame="edge frame; origin at the mast foot",
         dims={"height": 10.32, "outreach": 2.6},
         attach={"light_at": [-2.25, 10.1, 0.0]},
         place={"profile": "viaduct_edge", "at": [0.42, 0.25], "spacing": 40.0,
                "note": "Dutch motorways are mostly unlit outside junctions: use near junctions, on urban "
                        "viaducts and in tunnel approaches; skip it elsewhere"},
         use={"classes": ["motorway", "trunk", "primary", "motorway_link", "trunk_link"]})


def drain_spout():
    p = [rod((0, 0, 0), (0.35, -0.10, 0), 0.06, GALV_DK, 6),
         box(-0.02, 0.02, -0.09, 0.09, -0.09, 0.09, GALV_DK)]
    part("drain_spout", "repeat",
         [("Spout", p)],
         about="Drain spout sticking out of the edge beam's outer face below the deck (water stains are left to "
               "the material).",
         frame="edge frame; origin on the outer face of the edge beam",
         dims={"length": 0.37},
         place={"profile": "viaduct_edge", "at": [0.80, -0.55], "spacing": 10.0},
         use={"profiles": ["viaduct_edge"]})


def guardrail_post():
    p = [box(0.19, 0.29, -0.4, 0.72, -0.025, 0.025, GALV_DK),
         box(0.085, 0.19, 0.48, 0.72, -0.035, 0.035, GALV_DK)]
    part("guardrail_post", "repeat",
         [("Post", p)],
         about="Guardrail post + spacer for runs swept with profile w_beam (curved runs).",
         frame="edge frame; origin on the ground below the beam's traffic face",
         dims={"height": 0.72},
         place={"profile": "w_beam", "at": [0.0, 0.0], "spacing": 4.0,
                "note": "2.0 m spacing for higher containment (bridge approaches, gore noses)"},
         use={"classes": ["motorway", "trunk", "motorway_link", "trunk_link", "primary"]})


# --- profiles (2D sections for sweeping) ------------------------------------------------------------

def normals_of(pts, closed=True):
    """Outward unit normal of every edge of a polygon (counter-clockwise in (x, y))."""
    P = np.asarray(pts, float)
    n = len(P)
    out = []
    for i in range(n if closed else n - 1):
        a, b = P[i], P[(i + 1) % n]
        d = b - a
        L = float(np.hypot(*d))
        out.append([round(float(d[1] / L), 4), round(float(-d[0] / L), 4)])
    return out


def ccw(pts):
    P = np.asarray(pts, float)
    area = 0.5 * float(np.sum(P[:, 0] * np.roll(P[:, 1], -1) - np.roll(P[:, 0], -1) * P[:, 1]))
    return pts if area > 0 else pts[::-1]


def prof_part(name, colour, pts, closed=True):
    pts = ccw(pts) if closed else pts
    return {"name": name, "colour": [round(c, 3) for c in colour], "closed": closed,
            "points": [[round(x, 4), round(y, 4)] for x, y in pts], "normals": normals_of(pts, closed)}


def rect(x0, x1, y0, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def octo(cx, cy, r, n=6):
    return [(cx + r * math.cos(2 * math.pi * k / n + math.pi / n), cy + r * math.sin(2 * math.pi * k / n + math.pi / n))
            for k in range(n)]


W_BEAM = [(0.012, 0.445), (0.085, 0.475), (0.085, 0.555), (0.020, 0.600), (0.085, 0.645), (0.085, 0.725),
          (0.012, 0.755)]


def w_beam_section():
    """Closed polygon of the W-beam sheet (centre line W_BEAM, thickness ~1 cm), traffic face at x = 0."""
    poly = sg.LineString(W_BEAM).buffer(0.006, cap_style=2, join_style=2, mitre_limit=4.0)
    return [(float(x), float(y)) for x, y in list(poly.exterior.coords)[:-1]]


def step_half(x_base=0.30):
    """Right half of the Dutch step barrier (centre at x 0), from the base out and up to the top."""
    return [(x_base, 0.0), (x_base, 0.075), (x_base - 0.045, 0.095), (0.12, 0.80)]


def profiles():
    P = KIT["profiles"]
    P["about"] = ("2D cross-sections to sweep along a polyline. Point (x, y) is placed at edge + out * x + UP * y, "
                  "where 'edge' is the reference line named in 'reference' and 'out' the horizontal unit vector away "
                  "from the traffic. Polygons are counter-clockwise in (x, y); 'normals' holds the outward 2D normal "
                  "of edge i (points[i] -> points[i+1]), mapped to 3D as out * nx + UP * ny: orient each swept quad "
                  "by it (left and right edges then need no special winding). Closed polygons also need end caps "
                  "where a sweep ends. 'repeat' lists glb pieces placed along the sweep: at = (x, y) in the same "
                  "frame, spacing in metres along the reference line (start half a spacing in).")
    P["viaduct_edge"] = {
        "reference": "paved edge of the deck at road-surface height (where the generator's parapet starts today)",
        "about": "Dutch concrete edge beam (randbalk with schampkant): 0.25 m raised kerb 0.8 m wide, outer face down "
                 "to 1.25 m below the road (covers a 1.2 m deck slab), drip notch; galvanised railing (leuning) on "
                 "top: posts every 2 m (railing_post) + swept top and middle rails. Inside it, motorways get a "
                 "guardrail (w_beam) or step barrier (step_barrier_edge) on the deck.",
        "parts": [
            prof_part("edge_beam", CONCRETE_LT, [(0.0, -0.05), (0.0, 0.20), (0.05, 0.25), (0.72, 0.25), (0.80, 0.18),
                                                 (0.80, -1.10), (0.74, -1.10), (0.74, -1.25), (0.20, -1.25),
                                                 (0.0, -1.05)]),
            prof_part("top_rail", GALV, octo(0.42, 1.25, 0.045)),
            prof_part("mid_rail", GALV, rect(0.40, 0.44, 0.70, 0.76)),
        ],
        "height_above_road": 1.30, "depth_below_road": 1.25, "width": 0.80,
        "repeat": [{"part": "railing_post", "at": [0.42, 0.25], "spacing": 2.0},
                   {"part": "drain_spout", "at": [0.80, -0.55], "spacing": 10.0},
                   {"part": "lamp_bracket", "at": [0.42, 0.25], "spacing": 40.0, "optional": True}],
        "use": {"structures": "viaduct decks (rulebook deck_thickness.viaduct), all car roads"},
    }
    P["cycle_bridge_edge"] = {
        "reference": "deck edge at deck-surface height",
        "about": "Light cycle/foot bridge edge: steel edge plate down 0.5 m (light deck), kick plate, 1.30 m railing "
                 "with handrail and middle rail (balusters + posts from cycle_railing_bay every 1.5 m).",
        "parts": [
            prof_part("edge_plate", STEEL_WHITE, [(0.0, -0.50), (0.16, -0.50), (0.16, 0.05), (0.0, 0.05)]),
            prof_part("kick_plate", STEEL_WHITE, rect(0.06, 0.10, 0.05, 0.17)),
            prof_part("mid_rail", STEEL_WHITE, rect(0.06, 0.10, 0.62, 0.66)),
            prof_part("hand_rail", STEEL_WHITE, octo(0.08, 1.30, 0.04)),
        ],
        "height_above_road": 1.34, "depth_below_road": 0.50, "width": 0.16,
        "repeat": [{"part": "cycle_railing_bay", "at": [0.08, 0.05], "spacing": 1.5}],
        "use": {"classes": ["cycleway", "footway", "path", "pedestrian"]},
    }
    half = step_half()
    full = [(-x, y) for x, y in half[::-1]] + half          # left half mirrored + right half
    P["step_barrier_median"] = {
        "reference": "barrier centre line (middle of the median) at road height",
        "about": "Dutch concrete step barrier (stepbarrier), double-sided, 0.80 m high, 0.60 m base: medians of "
                 "motorways where the gap is < 4 m, and on viaducts between carriageways. Also as a glb "
                 "(concrete_barrier, 4 m) for straight runs.",
        "parts": [prof_part("barrier", CONCRETE_LT, full)],
        "height_above_road": 0.80, "width": 0.60,
        "use": {"classes": ["motorway", "trunk"], "median_width": [0.8, 4.0]},
    }
    # traffic face on x 0: base 0..0.075 vertical, step, then the 0.80 m sloped face; back vertical at x 0.6
    single = [(0.0, 0.0), (0.45, 0.0), (0.45, 0.80), (0.18, 0.80), (0.045, 0.095), (0.0, 0.075)]
    P["step_barrier_edge"] = {
        "reference": "traffic face foot at road height (paved edge or 0.5 m inside it)",
        "about": "Single-sided step barrier: deck edges of motorway viaducts behind the edge beam's kerb, tunnel "
                 "approach troughs, narrow medians against a wall.",
        "parts": [prof_part("barrier", CONCRETE_LT, single)],
        "height_above_road": 0.80, "width": 0.45,
        "use": {"classes": ["motorway", "trunk", "motorway_link", "trunk_link"]},
    }
    P["w_beam"] = {
        "reference": "ground / road surface below the beam's traffic face (as the generator's _build_guardrails)",
        "about": "Steel W-beam guardrail (vangrail) for curved runs: beam centre 0.60 m, top 0.755 m; posts + spacers "
                 "from guardrail_post every 4 m (2 m for higher containment). Straight runs can use the "
                 "guardrail glb (4 m segments) instead.",
        "parts": [prof_part("beam", GALV, w_beam_section())],
        "height_above_road": 0.755, "width": 0.29,
        "repeat": [{"part": "guardrail_post", "at": [0.0, 0.0], "spacing": 4.0}],
        "use": {"classes": ["motorway", "trunk", "motorway_link", "trunk_link", "primary"]},
    }
    P["trough_wall_cap"] = {
        "reference": "top of the trough wall's inner (road-side) face: the wall (0.6 m thick, x 0..0.6) is built by "
                     "the generator from the road up to this line (ground + 1.0 m)",
        "about": "Coping on the walls of a tunnel approach trough (U-bak) and on retaining walls: 0.7 m wide concrete "
                 "cap with a drip edge, a 1.1 m fence rail on top (posts: railing_post every 2.5 m).",
        "parts": [
            prof_part("coping", CONCRETE_LT, [(-0.06, -0.12), (0.0, -0.12), (0.0, -0.05), (0.66, -0.05), (0.66, 0.22),
                                              (-0.06, 0.25)]),
            prof_part("fence_rail", GALV, octo(0.40, 1.30, 0.04)),
        ],
        "wall": {"thickness": 0.6, "inner_face_x": 0.0, "above_ground": 1.0, "colour": list(TUNNEL_GREY)},
        "height_above_ref": 1.34, "width": 0.72,
        "repeat": [{"part": "railing_post", "at": [0.40, 0.25], "spacing": 2.5}],
        "use": {"structures": "tunnel approach troughs (sunken ramps), retaining walls of cuttings"},
    }


# --- abutment -------------------------------------------------------------------------------------
SEAT_Y = -1.35        # bearing shelf top (deck underside 1.2 below the road - bearing 0.15)
SHELF_BOT = -2.35
SHELF_FRONT = 1.0
FRONT_RATIO = 1.5     # front revetment 1:1.5
SIDE_RATIO = 2.0      # embankment side slopes 1:2
ZC = SHELF_FRONT - FRONT_RATIO * (-SHELF_BOT)      # where the front slope line meets road level (-2.525)


def abutment():
    # Seat: unit width (x -0.5..0.5): backwall + bearing shelf
    seat = [box(-0.5, 0.5, SEAT_Y, 0.0, -0.5, -0.05, CONCRETE),                                    # backwall
            hull([(x, y, z) for x in (-0.5, 0.5) for y, z in
                  ((SEAT_Y, -0.5), (SEAT_Y, SHELF_FRONT - 0.08), (SEAT_Y - 0.08, SHELF_FRONT), (SHELF_BOT, SHELF_FRONT),
                   (SHELF_BOT, -0.5))], CONCRETE),
            box(-0.5, 0.5, SHELF_BOT - 0.02, SHELF_BOT + 0.08, SHELF_FRONT - 0.02, SHELF_FRONT + 0.01, CONCRETE_DK)]
    bearing = bearings((0.0,), SEAT_Y - BEARING_H, 0.45)[1:]                 # pad + plate (shelf is the plinth)
    # Wing walls: fixed size, beside the seat, top 0.25 above the road (edge beam continues), bottom on the slope
    wing = []
    for s in (1, -1):
        prof = [(SHELF_FRONT, 0.25), (SHELF_FRONT, SHELF_BOT - 0.25), (ZC - 0.6, -0.25), (ZC - 0.6, 0.25)]
        pts = [(x, y, z) for z, y in prof for x in (0.0, s * 0.45)]
        wing.append(hull(pts, CONCRETE))
        wing.append(hull([(x, y, z) for z, y in ((SHELF_FRONT + 0.05, 0.25), (ZC - 0.6, 0.25), (ZC - 0.6, 0.32),
                                                 (SHELF_FRONT + 0.05, 0.32)) for x in (-s * 0.02, s * 0.5)], CONCRETE_LT))
    wing_l, wing_r = [wing[0], wing[1]], [wing[2], wing[3]]
    # Slope: front revetment, modelled for H = 1 (top edge at y 0, z 0; toe at y -1, z 1.5), unit width
    slope = []
    bands = [(0.0, 0.35, STONE), (0.35, 0.7, STONE2), (0.7, 1.0, STONE)]
    for t0, t1, c in bands:
        pts = [(x, -t, FRONT_RATIO * t) for x in (-0.5, 0.5) for t in (t0, t1)]
        pts += [(x, -t1, 0.0) for x in (-0.5, 0.5)]
        slope.append(hull(pts + [(x, -t0, 0.0) for x in (-0.5, 0.5)], c))
    # Cones: quarter cone from the side direction (+x, 1:2) round to the front (+z, 1:1.5), apex at the origin
    def cone(side):
        n = 7
        verts = [(0.0, 0.0, 0.0)]
        for k in range(n + 1):
            a = (math.pi / 2) * k / n
            verts.append((side * SIDE_RATIO * math.cos(a), -1.0, FRONT_RATIO * math.sin(a)))
        verts.append((0.0, -1.0, 0.0))
        parts = []
        for k in range(n):
            c = (GRASS, GRASS2, GRASS3, GRASS, GRASS2, STONE2, STONE)[k]
            tri = trimesh.Trimesh([verts[0], verts[k + 1], verts[k + 2]], [[0, 1, 2]], process=False)
            if tri.face_normals[0][1] < 0:
                tri.invert()
            parts.append(kit.paint(tri, c))
        # hidden back faces (towards -z and towards the road) so the cone is closed
        for a, b in ((verts[1], verts[-1]), (verts[n + 1], verts[-1])):
            t = trimesh.Trimesh([verts[0], a, b], [[0, 1, 2]], process=False)
            parts.append(kit.paint(t, GRASS2))
        return parts
    toe = [box(-0.5, 0.5, -0.05, 0.25, -0.3, 0.6, STONE_DK)]
    part("abutment", "abutment",
         [("Seat", seat), ("Bearing", bearing), ("WingL", wing_l), ("WingR", wing_r), ("Slope", slope),
          ("ConeL", cone(1)), ("ConeR", cone(-1)), ("Toe", toe)],
         about="Spill-through bridge end (landhoofd) as used on most Dutch viaducts: backwall + bearing shelf at the "
               "top of the embankment, short wing walls, a 1:1.5 stone/concrete revetment slope under the deck end "
               "down to the road below, and quarter cones that turn it into the 1:2 grass side slopes of the "
               "approach embankment (no vertical walls where the road meets the bridge).",
         frame="origin on the bridge axis at road-surface height on the expansion joint (deck end); +Z points over the "
               "span (towards the bridge), -Z back along the approach embankment, +X across (left)",
         dims={"deck_thickness": 1.2, "bearing_shelf_y": SEAT_Y, "shelf_bottom_y": SHELF_BOT, "shelf_front_z": SHELF_FRONT,
               "front_slope": "1:%.1f" % FRONT_RATIO, "side_slope": "1:%.1f" % SIDE_RATIO, "slope_origin_z": round(ZC, 3),
               "wing_thickness": 0.45, "wing_length": round(SHELF_FRONT - ZC + 0.6, 3), "min_H": 3.0},
         node_info={
             "Seat": {"stretch": "x", "unit": 1.0, "place": "position (0, 0, 0), scale x = W"},
             "Bearing": {"stretch": None, "place": "one every ~2.5 m across: position (x_i, 0, 0), |x_i| <= W/2 - 0.6"},
             "WingL": {"stretch": None, "place": "position (W/2, 0, 0)"},
             "WingR": {"stretch": None, "place": "position (-W/2, 0, 0)"},
             "Slope": {"stretch": "x, y, z", "unit": 1.0,
                       "place": "position (0, 0, slope_origin_z), scale (W + 0.9, H, H)"},
             "ConeL": {"stretch": "uniform", "unit": 1.0, "place": "position (W/2 + 0.45, 0, slope_origin_z), scale H"},
             "ConeR": {"stretch": "uniform", "unit": 1.0, "place": "position (-W/2 - 0.45, 0, slope_origin_z), scale H"},
             "Toe": {"stretch": "x", "unit": 1.0,
                     "place": "position (0, -H, slope_origin_z + 1.5 H), scale x = W + 0.9"}},
         assembly={"W": "deck width between the outer faces of the edge beams",
                   "H": "road surface at the joint above the ground in front of the abutment",
                   "Seat": {"position": [0, 0, 0], "scale": ["W", 1, 1]},
                   "Bearing": {"position": ["x_i", 0, 0], "every": 2.5},
                   "WingL": {"position": ["W/2", 0, 0]},
                   "WingR": {"position": ["-W/2", 0, 0]},
                   "Slope": {"position": [0, 0, round(ZC, 3)], "scale": ["W + 0.9", "H", "H"]},
                   "ConeL": {"position": ["W/2 + 0.45", 0, round(ZC, 3)], "scale": ["H", "H", "H"]},
                   "ConeR": {"position": ["-W/2 - 0.45", 0, round(ZC, 3)], "scale": ["H", "H", "H"]},
                   "Toe": {"position": [0, "-H", "%.3f + 1.5 H" % ZC], "scale": ["W + 0.9", 1, 1]}},
         attach={"deck_end_z": 0.0, "deck_underside_y": -1.2,
                 "approach_side_slopes": "embankment_slope pieces at x = +-(W/2 + 0.45) from z = slope_origin_z "
                                         "backwards (1:2, same as the cones)",
                 "first_pier_min_z": "slope_origin_z + 1.5 H + 2 (keep the first pier off the slope toe)"},
         use={"where": "every end of a deep span (generator: an open span meeting a solid ramp, or a bridge end), "
                       "instead of the vertical abutment quad", "H": [3.0, 15.0],
              "note": "for H < 3 m use only Seat + wings and let the embankment_slope pieces take the rest; over "
                      "water use the Seat + wings with the quay wall below"})


# --- embankment slope -----------------------------------------------------------------------------

def embankment_slope():
    slope = []
    for t0, t1, c in ((0.0, 0.3, GRASS), (0.3, 0.65, GRASS2), (0.65, 1.0, GRASS3)):
        pts = [(SIDE_RATIO * t, -t, z) for t in (t0, t1) for z in (0.0, 1.0)]
        pts += [(0.0, -t, z) for t in (t0, t1) for z in (0.0, 1.0)]
        slope.append(hull(pts, c))
    toe = [hull([(x, y, z) for z in (0.0, 1.0) for x, y in ((-0.25, 0.0), (0.0, 0.18), (0.30, 0.18), (0.55, 0.0),
                                                            (-0.25, -0.1), (0.55, -0.1))], STONE)]
    shoulder = [box(-0.0, 0.5, -0.06, 0.0, 0.0, 1.0, GRASS3)]
    part("embankment_slope", "linear",
         [("Slope", slope), ("Toe", toe), ("Verge", shoulder)],
         about="Generic grass embankment slope (talud 1:2) for ramps and embankments so low built road parts get a "
               "slope instead of a vertical wall; optional stone toe (riprap / bank protection where the slope "
               "meets water or a ditch).",
         frame="edge frame (X out, Y up, Z along); origin at the top edge of the slope (road shoulder edge)",
         dims={"slope": "1:2", "modelled_drop": 1.0, "modelled_length": 1.0},
         node_info={
             "Slope": {"stretch": "x, y, z", "unit": 1.0,
                       "place": "scale (D, D, L): D = drop to the ground, L = piece length (<= 4 m on curves); "
                                "the piece is solid (closed back face towards -X under the road)"},
             "Toe": {"stretch": "z", "unit": 1.0, "optional": True, "place": "position (2 D, -D, 0), scale z L"},
             "Verge": {"stretch": "z", "unit": 1.0, "optional": True,
                       "place": "position (0, 0, 0), scale z L: 0.5 m grass strip before the slope edge"}},
         assembly={"D": "road edge height above the ground beside it", "L": "length along the edge",
                   "Slope": {"position": [0, 0, 0], "scale": ["D", "D", "L"]},
                   "Toe": {"position": ["2 D", "-D", 0], "scale": [1, 1, "L"]},
                   "Verge": {"position": [0, 0, 0], "scale": [1, 1, "L"]}},
         use={"where": "built ramps / embankments with |h - g| < ~5 m (instead of walls), behind abutments; "
                       "D > 5 m or no room (2 D wider than the free space) -> keep the retaining wall",
              "D": [0.3, 6.0]})


# --- tunnel portal --------------------------------------------------------------------------------
T_HW = 5.2          # half width of the opening (2 lanes 3.5 + edges / walkways)
T_H = 5.6           # road to ceiling (generator TUNNEL_CLEARANCE)
T_LINTEL = 7.6
T_TOP = 7.9
T_SIDE = 1.0


def tunnel_portal():
    fr = []
    # side walls of the frame (protrude 0.3 m in front of the trough walls), lintel, top coping
    for s in (1, -1):
        fr.append(bbox(*sorted((s * T_HW, s * (T_HW + T_SIDE))), -0.3, T_TOP, -1.2, 0.3, CONCRETE_NEW, r=0.04))
        fr.append(box(*sorted((s * (T_HW + T_SIDE), s * (T_HW + T_SIDE + 2.0))), -0.3, T_TOP - 0.3, -1.2, -0.2,
                      CONCRETE))                                                      # head wall wings
        fr.append(box(*sorted((s * (T_HW - 0.02), s * (T_HW + 0.2))), 0.0, T_H, 0.2, 0.32, CONCRETE_DK))   # reveal
    fr.append(bbox(-T_HW - T_SIDE, T_HW + T_SIDE, T_H, T_LINTEL, -1.2, 0.3, CONCRETE_NEW, r=0.04))
    fr.append(box(-T_HW - T_SIDE - 2.0, T_HW + T_SIDE + 2.0, T_LINTEL, T_TOP, -1.25, 0.38, CONCRETE_LT))
    fr.append(box(-T_HW - 0.1, T_HW + 0.1, T_H - 0.25, T_H, -1.2, 0.33, CONCRETE_DK))     # soffit shadow
    # roof slab of the tube behind the face (ground goes over it)
    fr.append(box(-T_HW - T_SIDE, T_HW + T_SIDE, T_H, T_TOP, -6.0, -1.2, CONCRETE))
    band = [box(-4.8, 4.8, 6.15, 7.15, 0.30, 0.34, ANTHRACITE),
            box(-4.7, 4.7, 6.25, 7.05, 0.34, 0.345, (0.30, 0.31, 0.33))]
    # liner: first 20 m inside, light wall panels, dark ceiling, walkways, light strips, a pair of jet fans
    ln = []
    L = 20.0
    for s in (1, -1):
        x_in = s * T_HW
        ln.append(box(*sorted((x_in, x_in + s * 0.05)), 0.30, 4.4, -L, 0.2, TILE))           # tiled panels
        ln.append(box(*sorted((x_in, x_in + s * 0.04)), 4.4, T_H, -L, 0.2, TUNNEL_GREY))
        ln.append(box(*sorted((x_in, x_in - s * 0.75)), 0.0, 0.25, -L, 0.25, CONCRETE_LT))    # walkway kerb
        ln.append(box(*sorted((x_in - s * 0.75, x_in - s * 0.78)), 0.05, 0.25, -L, 0.25, (0.90, 0.78, 0.10)))
        for z in np.arange(-2.0, -L, -6.0):                                                  # emergency niches
            ln.append(box(*sorted((x_in - s * 0.01, x_in + s * 0.06)), 1.0, 1.25, z - 0.25, z + 0.25, (0.10, 0.45, 0.20)))
    ln.append(box(-T_HW, T_HW, T_H - 0.05, T_H, -L, 0.2, CONCRETE_DK))                        # ceiling
    for x in (-1.9, 1.9):
        ln.append(box(x - 0.12, x + 0.12, T_H - 0.10, T_H - 0.05, -L, -0.3, LAMP))
    for x in (-2.6, 2.6):
        ln.append(cyl(0.55, 4.0, "z", (x, T_H - 0.75, -14.0), GALV, 10))
        ln.append(cyl(0.45, 0.02, "z", (x, T_H - 0.75, -11.99), RUBBER, 10))
        ln.append(cyl(0.45, 0.02, "z", (x, T_H - 0.75, -16.01), RUBBER, 10))
        ln.append(box(x - 0.05, x + 0.05, T_H - 0.25, T_H, -14.1, -13.9, GALV_DK))
    part("tunnel_portal", "portal",
         [("Frame", fr), ("SignBand", band), ("Liner", ln)],
         about="Portal of one 2-lane tube of a Dutch immersed tunnel (Botlek-/Beneluxtunnel style): heavy concrete "
               "frame, lintel with a dark band for the tunnel name, head-wall wings, the roof slab running back "
               "under the dyke, and the first 20 m of the tube: light wall panels, dark ceiling, walkway kerbs, "
               "light strips, emergency niches and a pair of jet fans.",
         frame="origin at road-surface height on the tube's centre line, in the portal face plane; +Z out of the "
               "tunnel (towards the approach trough), -Z into the tube; traffic entering drives along -Z",
         dims={"opening_width": 2 * T_HW, "opening_height": T_H, "lintel_top": T_LINTEL, "top": T_TOP,
               "outer_width": 2 * (T_HW + T_SIDE + 2.0), "frame_width": 2 * (T_HW + T_SIDE), "liner_length": L,
               "roof_slab_back_to_z": -6.0},
         node_info={
             "Frame": {"stretch": None, "place": "position (0, 0, 0) at the portal face"},
             "SignBand": {"stretch": None, "place": "position (0, 0, 0); put a Label3D/name sign on it"},
             "Liner": {"stretch": None, "place": "position (0, 0, 0); the generator's tunnel walls (C_TUNNEL) continue "
                                                 "from z -20 inwards"}},
         assembly={"Frame": {"position": [0, 0, 0]}, "SignBand": {"position": [0, 0, 0]},
                   "Liner": {"position": [0, 0, 0]}},
         attach={"name_sign": {"centre": [0.0, 6.65, 0.35], "size": [9.4, 0.8], "facing": "+Z"},
                 "trough_wall_inner_x": [-T_HW, T_HW],
                 "trough_starts_z": 0.3,
                 "twin_tubes": "the other direction's tube: a second portal beside this one, centre lines %.1f m apart "
                               "(shared 1.0 m middle wall; the inner head-wall wings overlap, which is fine)"
                               % (2 * T_HW + 1.0),
                 "ground_over_portal_y": T_TOP + 0.1},
         use={"where": "both ends of every tunnel=yes way with H < 0 (generator draws a single portal quad today)",
              "lanes": [1, 3], "note": "3-lane tubes: scale x by (lanes * 3.5 + 3.4) / 10.4"})


# --- guardrail + concrete barrier -----------------------------------------------------------------

def guardrail():
    beam = [ext_z(w_beam_section(), 0.0, 4.0, GALV)]
    post = [box(0.19, 0.29, -0.4, 0.72, 1.975, 2.025, GALV_DK),
            box(0.085, 0.19, 0.48, 0.72, 1.965, 2.035, GALV_DK)]
    # terminals: beam lowered into the ground over 4 m and flared 0.3 m away from the traffic
    def terminal(rising):
        m = ext_z(w_beam_section(), 0.0, 4.0, GALV)
        v = m.vertices.copy()
        t = v[:, 2] / 4.0 if rising else 1.0 - v[:, 2] / 4.0          # 0 = buried end, 1 = full height
        v[:, 1] -= 0.80 * (1.0 - t)
        v[:, 0] += 0.30 * (1.0 - t)
        m.vertices = v
        zp = 2.6 if rising else 1.4
        tt = zp / 4.0 if rising else 1.0 - zp / 4.0
        p = [m, box(0.19 + 0.3 * (1 - tt), 0.29 + 0.3 * (1 - tt), -0.4, 0.72 - 0.8 * (1 - tt), zp - 0.025, zp + 0.025,
                    GALV_DK)]
        return p
    part("guardrail", "linear",
         [("Beam", beam), ("Post", post), ("TerminalIn", terminal(True)), ("TerminalOut", terminal(False))],
         about="Steel W-beam guardrail (vangrail) segment 4 m: beam centre 0.60 m (top 0.755), Sigma post + spacer "
               "in the middle of the segment (posts every 4 m), plus terminals that lower the beam into the ground "
               "over 4 m and flare it 0.3 m away from the traffic (Dutch 'afschuining').",
         frame="edge frame (X out = away from the traffic, Y up, Z along); origin on the ground below the beam's "
               "traffic face at the segment start; the segment fills z 0..4",
         dims={"length": 4.0, "beam_top": 0.755, "beam_centre": 0.60, "depth": 0.29},
         node_info={
             "Beam": {"stretch": "z (0.5..1.05 to fit a run exactly)", "unit": 4.0, "place": "one per 4 m"},
             "Post": {"stretch": None, "place": "same transform as the Beam (post at z 2)"},
             "TerminalIn": {"stretch": "z (1..3 for 4-12 m lowered ends)", "unit": 4.0,
                            "place": "before the first segment: z 0..4 rises from the buried end to full height "
                                     "(its z 4 meets the first segment's z 0)"},
             "TerminalOut": {"stretch": "z", "unit": 4.0,
                             "place": "after the last segment: z 0 full height, z 4 buried"}},
         assembly={"segment": "for k in n: Beam + Post at start + k * 4 m along the edge (straight chords on curves "
                              "with R > 150 m; tighter curves use the w_beam profile + guardrail_post)",
                   "ends": "TerminalIn before the first, TerminalOut after the last segment (not where the rail "
                           "runs into a bridge parapet or wall: there it simply ends at the wall)"},
         use={"classes": ["motorway", "trunk", "motorway_link", "trunk_link", "primary"],
              "where": "the generator's _build_guardrails runs (median side, embankment edges)"})


def concrete_barrier():
    half = step_half()
    full = [(-x, y) for x, y in half[::-1]] + half
    body = [ext_z(full, 0.015, 3.985, CONCRETE_LT)]
    joint = [ext_z([(x * 0.97, y * 0.995) for x, y in full], 0.0, 0.015, CONCRETE_DK),
             ext_z([(x * 0.97, y * 0.995) for x, y in full], 3.985, 4.0, CONCRETE_DK)]
    part("concrete_barrier", "linear",
         [("Barrier", body + joint)],
         about="Dutch concrete step barrier (stepbarrier) segment 4 m, double-sided, 0.80 m high, 0.60 m base, with "
               "dark joints at both ends.",
         frame="origin at road height on the barrier centre line at the segment start; X across, Z along (z 0..4)",
         dims={"length": 4.0, "height": 0.80, "base": 0.60, "top": 0.24},
         node_info={"Barrier": {"stretch": "z (0.5..1.05 to fit a run)", "unit": 4.0, "place": "one per 4 m"}},
         use={"classes": ["motorway", "trunk"], "where": "medians narrower than ~4 m, on viaducts between "
                                                         "carriageways, tunnel approach troughs (profile "
                                                         "step_barrier_median for curves)"})


# --- gantries -------------------------------------------------------------------------------------
G_BOT = 7.2           # truss bottom chord (sign undersides ~6.0 m above the road)
G_DEPTH = 1.4
G_W = 0.55            # half width of the truss (along the road)
G_SPAN = 20.0
G_BAYS = 10


def leg(height, braces=6):
    p = []
    for z in (-G_W, G_W):
        p.append(cyl(0.14, height - 0.8, "y", (0, 0.8 + (height - 0.8) / 2, z), GALV, 8))
        p.append(box(-0.25, 0.25, 0.8, 0.84, z - 0.25, z + 0.25, GALV_DK))
    p.append(bbox(-0.6, 0.6, -0.5, 0.8, -G_W - 0.6, G_W + 0.6, CONCRETE_DK, r=0.08))       # foundation block
    ys = np.linspace(1.3, height - 0.3, braces)
    for k, y in enumerate(ys):
        p.append(sq((0, y, -G_W), (0, y, G_W), 0.04, GALV))
        if k + 1 < len(ys):
            p.append(sq((0, y, -G_W if k % 2 else G_W), (0, ys[k + 1], G_W if k % 2 else -G_W), 0.035, GALV))
    p.append(box(-0.30, 0.30, height - 0.05, height + 0.05, -G_W - 0.2, G_W + 0.2, GALV_DK))   # head plate
    return p


def truss(x0, x1, bays):
    p = []
    yb, yt = G_BOT, G_BOT + G_DEPTH
    for y in (yb, yt):
        for z in (-G_W, G_W):
            p.append(rod((x0, y, z), (x1, y, z), 0.075, GALV, 6))
    xs = np.linspace(x0, x1, bays + 1)
    for k, x in enumerate(xs):
        for z in (-G_W, G_W):
            p.append(sq((x, yb, z), (x, yt, z), 0.03, GALV))                          # verticals
        p.append(sq((x, yb, -G_W), (x, yb, G_W), 0.03, GALV))
        p.append(sq((x, yt, -G_W), (x, yt, G_W), 0.03, GALV))
        if k + 1 < len(xs):
            xn = xs[k + 1]
            for z in (-G_W, G_W):
                a, b = ((x, yb), (xn, yt)) if k % 2 == 0 else ((x, yt), (xn, yb))
                p.append(sq((a[0], a[1], z), (b[0], b[1], z), 0.028, GALV))
            p.append(sq((x, yt, -G_W), (xn, yt, G_W), 0.025, GALV))                   # top bracing
    # walkway grating along the front (maintenance)
    p.append(box(x0, x1, yb - 0.04, yb, -G_W - 0.7, -G_W, (0.50, 0.52, 0.53)))
    p.append(box(x0, x1, yb + 1.0, yb + 1.04, -G_W - 0.72, -G_W - 0.66, GALV))
    return p


def matrix_sign():
    """Dutch MSI lane signal (matrix sign) hung under the truss front, facing -Z (towards the traffic)."""
    p = [bbox(-0.7, 0.7, 0.0, 1.35, -0.2, 0.2, MATRIX, r=0.03),
         box(-0.6, 0.6, 0.12, 1.23, -0.205, -0.2, (0.12, 0.12, 0.13)),
         box(-0.75, 0.75, 1.33, 1.40, -0.26, 0.24, MATRIX)]                                  # hood
    for x in (-0.4, 0.4):
        p.append(box(x - 0.03, x + 0.03, 1.35, 1.55, -0.03, 0.03, GALV_DK))
    # a dim "red ring" so the sign reads as an MSI even when blank
    for k in range(8):
        a0, a1 = 2 * math.pi * k / 8, 2 * math.pi * (k + 1) / 8
        c, r0, r1 = (0.0, 0.67), 0.42, 0.48
        pts = []
        for a in (a0, a1):
            for r in (r0, r1):
                pts += [(c[0] + r * math.cos(a), c[1] + r * math.sin(a), -0.206), (c[0] + r * math.cos(a),
                                                                                  c[1] + r * math.sin(a), -0.212)]
        p.append(hull(pts, (0.35, 0.05, 0.04)))
    return p


def panel():
    """Unit route sign: 1 x 1 m blue board with a white border, back and two clamp rails, facing -Z."""
    return [box(-0.5, 0.5, 0.0, 1.0, -0.03, 0.0, SIGN_BLUE),
            box(-0.5, 0.5, 0.0, 1.0, 0.0, 0.05, GALV_DK),
            box(-0.47, 0.47, 0.93, 0.95, -0.035, -0.03, SIGN_WHITE),
            box(-0.47, 0.47, 0.05, 0.07, -0.035, -0.03, SIGN_WHITE),
            box(-0.47, -0.45, 0.05, 0.95, -0.035, -0.03, SIGN_WHITE),
            box(0.45, 0.47, 0.05, 0.95, -0.035, -0.03, SIGN_WHITE)]


def gantries():
    H = G_BOT + G_DEPTH
    sign_y = G_BOT - 1.4 + 0.15
    common_info = {
        "Matrix": {"stretch": None, "place": "one per lane: position (lane centre x, %.2f, %.2f) - hangs under the "
                                             "truss front, display facing -Z" % (sign_y, -G_W - 0.25)},
        "Panel": {"stretch": "x, y", "unit": 1.0,
                  "place": "route sign on the truss front, above the matrix signs: position (x, %.2f, %.2f), scale (w, h) "
                           "(typ. 4-8 x 2-3 m)" % (G_BOT + 0.2, -G_W - 0.75)}}
    part("gantry", "gantry",
         [("LegL", leg(H)), ("LegR", leg(H)), ("Truss", truss(-G_SPAN / 2, G_SPAN / 2, G_BAYS)),
          ("Matrix", matrix_sign()), ("Panel", panel())],
         about="Dutch sign gantry (portaal): two braced twin-tube legs on concrete blocks, a box truss with a "
               "maintenance walkway, MSI matrix lane signals and blue route sign panels.",
         frame="origin at road height in the middle of the span; X across the road, Z along it; traffic drives "
               "along +Z and sees the signs (they face -Z)",
         dims={"truss_bottom": G_BOT, "truss_depth": G_DEPTH, "truss_width_z": 2 * G_W, "leg_height": H,
               "modelled_span": G_SPAN, "bays": G_BAYS},
         node_info={
             "LegL": {"stretch": None, "place": "position (+S/2, 0, 0)"},
             "LegR": {"stretch": None, "place": "position (-S/2, 0, 0)"},
             "Truss": {"stretch": "x", "unit": G_SPAN, "place": "position (0, 0, 0), scale x = S / %.0f "
                                                                "(0.5..2.0: bays 1-4 m)" % G_SPAN},
             **common_info},
         assembly={"S": "leg spacing = paved width + 2 x 1.5 m (legs stand behind the guardrail)",
                   "LegL": {"position": ["S/2", 0, 0]}, "LegR": {"position": ["-S/2", 0, 0]},
                   "Truss": {"position": [0, 0, 0], "scale": ["S/%.0f" % G_SPAN, 1, 1]},
                   "Matrix": {"position": ["lane_x", round(sign_y, 3), -G_W - 0.25], "per": "lane"},
                   "Panel": {"position": ["x", G_BOT + 0.2, -G_W - 0.75], "scale": ["w", "h", 1]}},
         attach={"sign_front_z": -G_W - 0.75, "matrix_bottom_y": round(sign_y, 3), "clearance": round(sign_y, 3)},
         use={"classes": ["motorway", "trunk"], "span": [10.0, 40.0],
              "where": "before motorway exits (300-600 m and at the gore), at merges, every ~1 km on busy motorways "
                       "(MSI)"})
    reach = 10.0
    part("gantry_cantilever", "gantry",
         [("Leg", leg(H, 6)), ("Arm", truss(0.0, reach, 5)), ("Matrix", matrix_sign()), ("Panel", panel())],
         about="Cantilever sign gantry (uithouder / halfportaal): one braced leg on the right road edge and a truss "
               "arm over the lanes; for slip roads, single carriageways and where the median has no room for a leg.",
         frame="origin at road height at the leg; the arm reaches along +X over the road (traffic drives along +Z, "
               "the leg stands on its right: +X is the traffic's left)",
         dims={"reach_modelled": reach, "truss_bottom": G_BOT, "truss_depth": G_DEPTH, "leg_height": H},
         node_info={
             "Leg": {"stretch": None, "place": "position (0, 0, 0)"},
             "Arm": {"stretch": "x", "unit": reach, "place": "position (0, 0, 0), scale x = R / %.0f (0.5..1.4)" % reach},
             **common_info},
         assembly={"R": "reach = distance from the leg to the far edge of the last lane signed",
                   "Leg": {"position": [0, 0, 0]}, "Arm": {"position": [0, 0, 0], "scale": ["R/%.0f" % reach, 1, 1]},
                   "Matrix": {"position": ["lane_x", round(sign_y, 3), -G_W - 0.25], "per": "lane"},
                   "Panel": {"position": ["x", G_BOT + 0.2, -G_W - 0.75], "scale": ["w", "h", 1]}},
         attach={"sign_front_z": -G_W - 0.75, "matrix_bottom_y": round(sign_y, 3)},
         use={"classes": ["motorway_link", "trunk_link", "motorway", "trunk", "primary"], "reach": [5.0, 14.0]})


# --- main -----------------------------------------------------------------------------------------

def main():
    os.makedirs(OUT, exist_ok=True)
    KIT["about"] = ("Written by tools/models/build_infra.py: Dutch road-infrastructure kit for the map generator. "
                    "parts = glb models (nodes with identity transforms; 'assembly' says where each node goes and "
                    "how it scales; expressions use the variables named in the part's assembly), profiles = 2D "
                    "cross-sections to sweep along road edges. Do not hand-edit: change the script and re-run it.")
    KIT["frames"] = {
        "point": "piers, abutments, gantries, portal: +Y up, +Z along the road / bridge axis, +X across "
                 "(= the left side when facing +Z, as in the vehicles)",
        "edge": "linear pieces, repeat pieces and profiles: X = out (horizontal, away from the traffic), Y = up, "
                "Z = X x Y; Godot: Basis(out, Vector3.UP, out.cross(Vector3.UP)). Same model on both road sides.",
        "units": "metres; 'unit' on a node = the modelled length along its stretch axis",
    }
    KIT["palette"] = {k.lower(): [round(c, 3) for c in v] for k, v in (
        ("CONCRETE", CONCRETE), ("CONCRETE_LT", CONCRETE_LT), ("CONCRETE_DK", CONCRETE_DK), ("GALV", GALV),
        ("GALV_DK", GALV_DK), ("TUNNEL_GREY", TUNNEL_GREY), ("TILE", TILE), ("GRASS", GRASS), ("STONE", STONE),
        ("ASPHALT", ASPHALT))}
    pier_hammerhead()
    pier_bent()
    pier_wall()
    pier_slender()
    railing_post()
    cycle_railing_bay()
    lamp_bracket()
    drain_spout()
    guardrail_post()
    abutment()
    embankment_slope()
    tunnel_portal()
    guardrail()
    concrete_barrier()
    gantries()
    profiles()
    path = os.path.join(ROOT, "data", "infra_kit.json")
    with open(path, "w") as f:
        json.dump(KIT, f, indent=1)
    print("wrote data/infra_kit.json")
    print("total tris per part:", ", ".join(f"{k} {v[0]}" for k, v in TRIS.items()))


if __name__ == "__main__":
    main()
