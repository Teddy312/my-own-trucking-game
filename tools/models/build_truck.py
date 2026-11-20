"""
Builds the player truck as flat-shaded, vertex-coloured .glb files (our own parody brands, no real
badges). Shapes come from tools/models/kit.py.

  assets/models/cab_<brand>.glb       cab + front end per brand (nodes Paint / Fixed / Glass)
  assets/models/chassis_<axles>.glb   chassis per axle configuration (4x2, 6x2, 6x4)
  assets/models/wheel.glb             truck wheel (radius 0.52)
  data/trucks.json                    brands (name, default colour) and axle configurations, read by
                                      the game (scripts/vehicle/truck.gd)

Conventions (match Godot VehicleBody3D): +Y up, +Z forward, +X = left (driver side in NL).
Origin = ground level, midway between the front axle (z +1.9) and the 4x2 rear axle (z -1.9).
Every cab keeps the envelope the game expects: x +-1.25, rear z 0.85 (2.1 m ahead of the kingpin at
z -1.25), windscreen at least z 3.06 at dash height (y 2.44), roof <= 4.0 m.

"Paint" parts are modelled white and tinted in the game with the truck colour; "Glass" is drawn
transparent so the interior shows from outside; the window openings in the cab shell are open.

Needs trimesh, shapely and manifold3d (mesh booleans for the hollow cab).
Run:  python tools/models/build_truck.py
"""
import json
import math
import os
import sys

import numpy as np
import shapely
import trimesh
from shapely.geometry import Polygon

sys.path.insert(0, os.path.dirname(__file__))
import kit  # noqa: E402
from kit import bbox, box, cyl, hull, prism  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
OUT = os.path.join(ROOT, "assets", "models")

PAINT = (1.0, 1.0, 1.0)            # tinted in the game
PAINT2 = (0.80, 0.80, 0.80)        # slightly darker paint (mirror housings) - tinted too
TRIM = (0.16, 0.16, 0.17)
DENT_EDGE = 0.30                    # dentable panels are split to this edge length (truck_damage.gd)

FA = 1.9                            # front axle z
CZ0 = 0.85                          # cab rear
WC = 0.56                           # visual wheel centre height at rest
SWZ0 = 2.25                         # side windows start here (rear edge)
WALL = 0.06                         # cab shell thickness (hollow, the interior shows)

BRANDS = {
    "valk": {
        "name": "Valk", "colour": [0.80, 0.13, 0.10],
        "fz": 3.12, "wb": (3.12, 2.20), "wt": (2.93, 3.08), "roof": 3.30, "bevel": 0.11,
        "cap": [(CZ0, 3.28), (2.76, 3.28), (2.55, 3.70), (2.25, 3.84), (CZ0, 3.86)],
        "grille": "slats", "lights": "bumper", "visor": True,
    },
    "nordtrek": {
        "name": "Nordtrek", "colour": [0.92, 0.92, 0.90],
        "fz": 3.15, "wb": (3.16, 2.15), "wt": (2.86, 3.10), "roof": 3.32, "bevel": 0.15,
        "cap": [(CZ0, 3.30), (2.80, 3.30), (2.62, 3.62), (2.35, 3.93), (1.40, 3.99), (CZ0, 3.98)],
        "grille": "diagonal", "lights": "pillar", "visor": False,
    },
    "kraus": {
        "name": "Kraus", "colour": [0.60, 0.62, 0.65],
        "fz": 3.10, "wb": (3.11, 2.25), "wt": (2.95, 3.05), "roof": 3.28, "bevel": 0.19,
        "cap": [(CZ0, 3.26), (2.80, 3.26), (2.62, 3.48), (2.30, 3.70), (CZ0, 3.74)],
        "grille": "bars", "lights": "wide", "visor": False,
    },
    "lionne": {
        "name": "Lionne", "colour": [0.12, 0.30, 0.62],
        "fz": 3.13, "wb": (3.14, 2.10), "wt": (3.00, 3.12), "roof": 3.34, "bevel": 0.07,
        "cap": [(CZ0, 3.32), (2.92, 3.32), (2.86, 3.80), (CZ0, 3.80)],
        "grille": "chevron", "lights": "round", "visor": True,
    },
}

# axle configurations: rear axles (z, dual tyres, driven) and where the chassis ends.
AXLES = {
    "4x2": {"name": "4x2", "rear": [{"z": -1.9, "dual": True, "drive": True}], "end": -3.15},
    "6x2": {"name": "6x2 (tag axle)", "rear": [{"z": -1.9, "dual": True, "drive": True},
                                               {"z": -3.25, "dual": False, "drive": False}], "end": -3.95},
    "6x4": {"name": "6x4", "rear": [{"z": -1.55, "dual": True, "drive": True},
                                    {"z": -2.90, "dual": True, "drive": True}], "end": -3.65},
}


def P(m):
    """Paint panel, dentable."""
    return ("paint", kit.subdivide(m, DENT_EDGE))


def F(m):
    return ("fixed", m)


def G(m):
    return ("glass", m)


def side_pts(x, pts):
    return [(x, y, z) for z, y in pts]


def disc(radius, depth, centre, colour, sections=12):
    """Flat round part facing forward (+z): lamps, badges."""
    m = kit.lathe_x([(radius, 0.0), (radius, depth)], (0, 0, 0), colour, sections)
    m.apply_transform(trimesh.transformations.rotation_matrix(-math.pi / 2, (0, 1, 0)))
    m.apply_translation(centre)
    return m


# --------------------------------------------------------------------- cab
def cab(B):
    out = []
    fz, (wbz, wby), (wtz, wty), roof, bv = B["fz"], B["wb"], B["wt"], B["roof"], B["bevel"]
    # lower body up to the window line
    lower = [(CZ0, 1.30), (fz - 0.02, 1.30), (fz + 0.03, 1.95), (wbz, wby), (CZ0, wby)]
    sleeper = [(CZ0, wby - 0.02), (SWZ0, wby - 0.02), (SWZ0, roof), (CZ0, roof)]
    slab = [(SWZ0, wty), (wtz, wty), (wtz - 0.12, roof), (SWZ0, roof)]
    # the shell is hollow (WALL thick) so the interior shows through the glass
    sil = shapely.union_all([Polygon(lower), Polygon(sleeper), Polygon(slab),
                             Polygon([(SWZ0, wby), (wbz, wby), (wtz, wty), (SWZ0, wty)])])
    cav = sil.buffer(-WALL, join_style="mitre")
    cavity = trimesh.creation.extrude_polygon(cav, 2.0 * (1.25 - WALL))
    cavity.apply_transform(np.array([[0, 0, 1, -(1.25 - WALL)], [0, 1, 0, 0], [1, 0, 0, 0], [0, 0, 0, 1]], float))
    cavity.fix_normals()
    for prof in (lower, sleeper, slab):
        solid = prism(prof, -1.25, 1.25, PAINT, bevel=bv).convex_hull
        out.append(P(kit.paint(solid.difference(cavity), PAINT)))
    # roof cap
    out.append(P(prism(B["cap"], -1.20, 1.20, PAINT, bevel=min(0.14, bv + 0.03))))
    # A-pillars along the windscreen edge
    for s in (1, -1):
        xo, xi = s * (1.25 - bv * 0.3), s * (1.25 - bv - 0.08)
        pts = []
        for (z, y) in ((wbz, wby), (wtz, wty)):
            pts += [(xo, y, z - 0.16), (xi, y, z + 0.005), (xo, y, z - 0.02), (xi, y, z - 0.10)]
        out.append(P(hull(pts, PAINT)))
    # windscreen: glass on the slanted plane between wb and wt, black frame strips
    t = np.array([wtz - wbz, wty - wby])
    t = t / np.linalg.norm(t)
    n = np.array([t[1], -t[0]])                      # outward normal in (z, y)
    hw = 1.25 - bv - 0.04
    L = float(np.hypot(wtz - wbz, wty - wby))

    def on_screen(u, x, o=0.0):
        z, y = np.array([wbz, wby]) + t * u + n * o
        return (x, y, z)
    out.append(G(hull([on_screen(u, x, o) for u in (0.03, L - 0.03) for x in (-hw, hw) for o in (0.0, 0.01)], "glass")))
    for (u0, u1) in ((0.0, 0.05), (L - 0.05, L)):
        out.append(F(hull([on_screen(u, x, o) for u in (u0, u1) for x in (-hw - 0.02, hw + 0.02) for o in (0.0, 0.02)], "black")))
    for s in (1, -1):
        out.append(F(hull([on_screen(u, x, o) for u in (0.0, L) for x in (s * hw, s * (hw + 0.05)) for o in (0.0, 0.02)], "black")))
    # wipers resting at the bottom of the windscreen
    for x0 in (0.55, -0.35):
        out.append(F(hull([on_screen(u, x, o) for u in (0.07, 0.09) for x in (x0 - 0.55, x0 + 0.25) for o in (0.02, 0.04)], "black")))
    # side windows (open in the shell), frames, door details
    for s in (1, -1):
        x = s * 1.25
        zf_b, zf_t = wbz - 0.18, wtz - 0.18
        y0, y1 = wby + 0.02, wty - 0.03
        win = [(SWZ0 + 0.02, y0), (zf_b, y0), (zf_t, y1), (SWZ0 + 0.02, y1)]
        out.append(G(hull(side_pts(x - s * 0.012, win) + side_pts(x - s * 0.002, win), "glass")))
        xa, xb = sorted((x - s * 0.03, x + s * 0.005))
        out.append(F(box(xa, xb, wby - 0.02, wby + 0.03, SWZ0, zf_b + 0.02, "black")))       # sill
        out.append(F(box(xa, xb, wty - 0.04, wty + 0.01, SWZ0, zf_t + 0.02, "black")))       # top
        out.append(F(box(xa, xb, wby - 0.02, wty + 0.01, SWZ0 - 0.02, SWZ0 + 0.04, "black")))  # rear post
        xg = sorted((x - s * 0.002, x + s * 0.006))
        out.append(F(box(*xg, 1.40, wby, 2.16, 2.18, TRIM)))                                  # door gap
        out.append(F(box(*xg, 1.40, 1.42, 2.16, zf_b, TRIM)))
        out.append(F(bbox(*sorted((x, x + s * 0.035)), 2.02, 2.06, 2.26, 2.46, "chrome", r=0.008)))  # handle
        out.append(F(bbox(*sorted((x, x + s * 0.05)), 1.50, 2.00, 2.12, 2.15, "chrome", r=0.01)))    # grab handle
        out.append(F(bbox(*sorted((x, x + s * 0.02)), 1.36, 1.42, 1.10, 1.28, "amber", r=0.01)))     # side marker
        out.append(F(box(*sorted((x, x + s * 0.01)), 1.30, 1.50, 1.30, 2.45, TRIM)))                 # lower trim
    if B["visor"]:
        vz = wtz - 0.10
        out.append(F(hull([(x, y, z) for x in (-1.18, 1.18) for (z, y) in
                           ((vz, roof - 0.10), (vz + 0.24, roof - 0.14), (vz + 0.24, roof - 0.20), (vz, roof - 0.18))], "black")))
    return out + front(B) + lower_cab(B) + mirrors(B) + roof_details(B)


def front(B):
    out = []
    fz, g = B["fz"], B["grille"]
    gy0, gy1 = 1.36, B["wb"][1] - 0.10
    if g == "slats":
        out.append(F(bbox(-0.92, 0.92, gy0, gy1, fz - 0.02, fz + 0.06, TRIM, r=0.03)))
        for y in np.linspace(gy0 + 0.12, gy1 - 0.12, 6):
            out.append(F(bbox(-0.86, 0.86, y - 0.025, y + 0.025, fz + 0.05, fz + 0.09, "chrome", r=0.01)))
        out.append(F(bbox(-0.16, 0.16, gy1 - 0.08, gy1, fz + 0.06, fz + 0.10, "chrome", r=0.015)))
    elif g == "diagonal":
        out.append(F(bbox(-0.95, 0.95, gy0, gy1, fz - 0.02, fz + 0.06, "black", r=0.04)))
        for y in np.linspace(gy0 + 0.10, gy1 - 0.10, 4):
            out.append(F(bbox(-0.88, 0.88, y - 0.02, y + 0.02, fz + 0.05, fz + 0.08, TRIM, r=0.01)))
        out.append(F(hull([(x, y, z) for (x, y) in ((-0.95, gy0 + 0.10), (-0.85, gy0 + 0.02), (0.95, gy1 - 0.12), (0.85, gy1 - 0.04))
                           for z in (fz + 0.06, fz + 0.10)], "chrome")))
        out.append(F(disc(0.12, 0.04, (0, (gy0 + gy1) / 2, fz + 0.10), "chrome")))
    elif g == "bars":
        out.append(F(bbox(-0.80, 0.80, gy0 + 0.05, gy1, fz - 0.02, fz + 0.05, "black", r=0.06)))
        for y in np.linspace(gy0 + 0.20, gy1 - 0.16, 3):
            out.append(F(bbox(-0.78, 0.78, y - 0.05, y + 0.05, fz + 0.03, fz + 0.09, "chrome", r=0.03)))
        out.append(F(disc(0.16, 0.06, (0, (gy0 + gy1) / 2, fz + 0.08), "chrome", 14)))
    elif g == "chevron":
        out.append(F(bbox(-1.0, 1.0, gy0, gy1, fz - 0.02, fz + 0.05, TRIM, r=0.03)))
        for k in range(7):
            y = gy0 + 0.08 + k * (gy1 - gy0 - 0.16) / 6
            out.append(F(box(-0.94, 0.94, y - 0.012, y + 0.012, fz + 0.05, fz + 0.065, "black")))
        mid = (gy0 + gy1) / 2 + 0.05
        for s in (1, -1):
            out.append(F(hull([(x, y, z) for (x, y) in ((0.0, mid - 0.12), (0.0, mid - 0.02), (s * 0.60, mid + 0.18), (s * 0.60, mid + 0.28))
                               for z in (fz + 0.06, fz + 0.10)], "chrome")))
    # bumper with the lights
    out.append(P(bbox(-1.25, 1.25, 0.46, 1.34, fz - 0.20, fz + 0.20, PAINT, r=0.09)))
    out.append(F(bbox(-1.22, 1.22, 0.44, 0.66, fz - 0.15, fz + 0.21, TRIM, r=0.06)))
    lt = B["lights"]
    for s in (1, -1):
        def sx(a, b):
            return sorted((s * a, s * b))
        if lt in ("bumper", "round"):
            out.append(F(bbox(*sx(0.62, 1.12), 0.98, 1.24, fz + 0.15, fz + 0.22, "black", r=0.02)))
            if lt == "bumper":
                out.append(F(bbox(*sx(0.64, 0.95), 1.02, 1.20, fz + 0.19, fz + 0.235, "light", r=0.015)))
            else:
                for xc in (0.73, 0.88):
                    out.append(F(disc(0.075, 0.03, (s * xc, 1.11, fz + 0.205), "light", 10)))
            out.append(F(bbox(*sx(0.97, 1.09), 1.02, 1.20, fz + 0.19, fz + 0.235, "amber", r=0.015)))
        elif lt == "wide":
            out.append(F(hull([(s * x, y, z) for (x, y) in ((0.55, 1.22), (1.20, 1.22), (1.20, 1.36), (0.70, 1.33))
                               for z in (fz + 0.12, fz + 0.21)], "black")))
            out.append(F(hull([(s * x, y, z) for (x, y) in ((0.60, 1.245), (1.05, 1.245), (1.05, 1.32), (0.72, 1.31))
                               for z in (fz + 0.205, fz + 0.225)], "light")))
            out.append(F(bbox(*sx(1.07, 1.17), 1.245, 1.32, fz + 0.16, fz + 0.225, "amber", r=0.01)))
        elif lt == "pillar":
            out.append(F(hull([(s * x, y, z) for (x, y, z) in
                               ((0.96, 1.42, fz + 0.06), (1.20, 1.42, fz - 0.08), (0.98, 1.95, fz + 0.06), (1.18, 1.95, fz - 0.10),
                                (0.96, 1.42, fz + 0.09), (0.98, 1.95, fz + 0.09))], "black")))
            out.append(F(hull([(s * x, y, z) for (x, y, z) in
                               ((0.99, 1.48, fz + 0.09), (1.14, 1.48, fz + 0.0), (1.0, 1.88, fz + 0.09), (1.13, 1.88, fz - 0.01),
                                (0.99, 1.48, fz + 0.10), (1.0, 1.88, fz + 0.10))], "light")))
            out.append(F(bbox(*sx(0.95, 1.10), 1.02, 1.16, fz + 0.18, fz + 0.225, "amber", r=0.015)))
        out.append(F(bbox(*sx(0.80, 1.02), 0.68, 0.79, fz + 0.18, fz + 0.215, "light", r=0.015)))   # fog light
        out.append(F(box(*sx(0.30, 0.42), 0.50, 0.56, fz + 0.21, fz + 0.26, "chassis")))            # tow eye
    out.append(F(bbox(-0.45, 0.45, 0.70, 0.94, fz + 0.18, fz + 0.21, "black", r=0.01)))              # intake
    out.append(F(box(-0.30, 0.30, 0.74, 0.86, fz + 0.21, fz + 0.215, (0.95, 0.85, 0.15))))           # NL plate
    out.append(F(box(-0.29, -0.24, 0.745, 0.855, fz + 0.212, fz + 0.217, (0.15, 0.30, 0.65))))
    out.append(F(bbox(-1.15, 1.15, 0.38, 0.47, fz - 0.17, fz + 0.16, "black", r=0.03)))             # spoiler
    return out


def wheel_arch(zc, yc, r_in, r_out, x0, x1, colour, a0=10, a1=170, n=7):
    parts = []
    angs = np.radians(np.linspace(a0, a1, n + 1))
    for i in range(n):
        pts = []
        for a in (angs[i], angs[i + 1]):
            for r in (r_in, r_out):
                z, y = zc + math.cos(a) * r, yc + math.sin(a) * r
                pts += [(x0, y, z), (x1, y, z)]
        parts.append(hull(pts, colour))
    return parts


def lower_cab(B):
    out = []
    fz = B["fz"]
    for s in (1, -1):
        x0, x1 = sorted((s * 1.25, s * 1.02))
        out += [F(m) for m in wheel_arch(FA, WC, 0.60, 0.68, x0, x1, TRIM, a0=0, a1=180)]
        out.append(P(bbox(x0, x1, 0.58, 1.34, 2.48, fz - 0.18, PAINT, r=0.05)))
        out.append(P(bbox(x0, x1, 0.50, 1.34, CZ0, 1.32, PAINT, r=0.05)))
        for y in (0.62, 0.98):
            out.append(F(bbox(*sorted((s * 1.08, s * 1.27)), y, y + 0.05, CZ0 + 0.05, 1.27, "alu", r=0.01)))
        out.append(F(bbox(*sorted((s * 1.20, s * 1.26)), 1.05, 1.80, 1.30, 1.34, "chrome", r=0.01)))
        out.append(F(box(*sorted((s * 1.02, s * 1.26)), 0.46, 0.50, CZ0, 1.32, "black")))
    return out


def mirrors(B):
    out = []
    zm = B["wb"][0] - 0.18
    for s in (1, -1):
        def sx(a, b):
            return sorted((s * a, s * b))
        out.append(F(bbox(*sx(1.20, 1.46), 2.92, 2.98, zm - 0.03, zm + 0.03, "black", r=0.01)))
        out.append(F(bbox(*sx(1.20, 1.44), 2.20, 2.25, zm - 0.03, zm + 0.03, "black", r=0.01)))
        out.append(P(bbox(*sx(1.37, 1.51), 2.30, 2.96, zm - 0.06, zm + 0.06, PAINT2, r=0.03)))
        out.append(F(box(*sx(1.385, 1.495), 2.34, 2.92, zm - 0.065, zm - 0.058, "glass")))
        out.append(P(bbox(*sx(1.37, 1.51), 1.98, 2.24, zm - 0.05, zm + 0.05, PAINT2, r=0.03)))
        out.append(F(box(*sx(1.385, 1.495), 2.01, 2.21, zm - 0.055, zm - 0.048, "glass")))
    out.append(F(bbox(-1.05, -0.78, B["roof"] - 0.16, B["roof"] - 0.02, B["wt"][0] + 0.02, B["wt"][0] + 0.12, "black", r=0.02)))
    return out


def roof_details(B):
    out = []
    top = max(y for _, y in B["cap"])
    for x in (-0.66, -0.22, 0.22, 0.66):
        out.append(F(bbox(x - 0.07, x + 0.07, top - 0.03, top + 0.02, 1.95, 2.05, "amber", r=0.015)))
    out.append(F(cyl(0.012, 0.30, "y", (0.30, top + 0.13, CZ0 + 0.4), "black", 6)))           # antenna
    out.append(F(bbox(-0.6, 0.6, top - 0.03, top + 0.02, CZ0 + 0.3, CZ0 + 0.8, "plastic", r=0.02)))
    return out


# --------------------------------------------------------------------- chassis
def chassis(cfg):
    out = []
    end = cfg["end"]
    for s in (1, -1):
        out.append(F(box(*sorted((s * 0.38, s * 0.50)), 0.72, 1.02, end + 0.1, 2.90, "chassis")))
    for z in np.arange(2.6, end, -1.5):
        out.append(F(box(-0.38, 0.38, 0.80, 0.95, z - 0.06, z + 0.06, "chassis")))
    # fifth wheel (kingpin z -1.25) + mounting
    out.append(F(bbox(-0.62, 0.62, 1.02, 1.14, -1.85, -0.65, "chassis", r=0.04)))
    out.append(F(box(-0.12, 0.12, 1.12, 1.15, -1.85, -1.30, "black")))
    out.append(F(box(-0.55, 0.55, 0.95, 1.02, -1.75, -0.75, "plastic")))
    out.append(F(box(0.62, 0.66, 1.06, 1.10, -1.40, -0.95, "amber")))
    # catwalk behind the cab + air / electric coils
    out.append(F(box(-0.55, 0.55, 1.04, 1.07, 0.15, 0.80, "alu")))
    for x, c in ((0.18, (0.85, 0.10, 0.08)), (0.30, (0.15, 0.30, 0.70)), (-0.20, (0.95, 0.80, 0.10))):
        for k in range(6):
            out.append(F(cyl(0.07, 0.025, "z", (x, 1.25 + k * 0.035, 0.50 + 0.02 * k), c, 8)))
    # fuel tank (left) with straps, AdBlue + battery box (right)
    tank = kit.lathe_x([(0.30, -0.62), (0.33, -0.58), (0.33, 0.58), (0.30, 0.62)], (0, 0, 0), "alu", 12)
    tank.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, (0, 1, 0)))
    tank.apply_translation((0.86, 0.80, -0.25))
    out.append(F(tank))
    for z in (-0.65, 0.15):
        out.append(F(cyl(0.345, 0.05, "z", (0.86, 0.80, z), "black", 12)))
    out.append(F(bbox(-1.12, -0.58, 0.55, 1.02, -0.95, -0.30, "plastic", r=0.04)))
    out.append(F(bbox(-1.12, -0.58, 0.55, 1.02, -0.25, 0.45, (0.85, 0.86, 0.88), r=0.05)))
    out.append(F(box(-0.95, -0.70, 1.02, 1.04, -0.15, 0.05, (0.15, 0.30, 0.65))))
    out.append(F(cyl(0.06, 0.25, "y", (-0.72, 0.45, 0.70), "chrome", 8)))
    for x in (0.25, -0.25):
        out.append(F(cyl(0.12, 0.8, "z", (x, 0.68, -0.25), "chassis", 8)))
    # rear fenders + mud flaps per axle; air bellows on the tag axle
    for ax in cfg["rear"]:
        z = ax["z"]
        for s in (1, -1):
            xs = sorted((s * 0.70, s * 1.18))
            out += [F(m) for m in wheel_arch(z, WC, 0.58, 0.64, *xs, "black", a0=20, a1=160, n=5)]
            out.append(F(box(*xs, 0.25, 0.80, z - 0.72, z - 0.70, "black")))
        if not ax["drive"]:
            out.append(F(cyl(0.14, 0.18, "y", (0.0, 0.95, z), "black", 10)))
    # rear light bar + lights, reflectors
    out.append(F(bbox(-1.18, 1.18, 0.78, 0.98, end - 0.01, end + 0.13, "black", r=0.02)))
    for s in (1, -1):
        for x, c in ((0.78, "amber"), (0.93, "tail"), (1.06, "light")):
            out.append(F(bbox(*sorted((s * (x - 0.065), s * (x + 0.065))), 0.82, 0.94, end - 0.03, end, c, r=0.01)))
        out.append(F(box(*sorted((s * 0.40, s * 0.55)), 0.83, 0.92, end - 0.025, end - 0.01, "reflector")))
    return out


# --------------------------------------------------------------------- export
def export(path, parts):
    groups = {"paint": [], "fixed": [], "glass": []}
    for g, m in parts:
        if m is not None:
            groups[g].append(m)
    scene = trimesh.Scene()
    tris = 0
    for g, name in (("paint", "Paint"), ("fixed", "Fixed"), ("glass", "Glass")):
        if groups[g]:
            m = trimesh.util.concatenate(groups[g])
            tris += len(m.faces)
            scene.add_geometry(m, node_name=name, geom_name=name)
    scene.export(path)
    print(f"wrote {os.path.normpath(path)}  ({tris} tris)")


def main():
    os.makedirs(OUT, exist_ok=True)
    for key, B in BRANDS.items():
        export(os.path.join(OUT, f"cab_{key}.glb"), cab(B))
    for key, cfg in AXLES.items():
        export(os.path.join(OUT, f"chassis_{key}.glb"), chassis(cfg))
    w = kit.wheel(0.52, 0.34)
    w.export(os.path.join(OUT, "wheel.glb"))
    print(f"wrote wheel.glb ({len(w.faces)} tris)")
    for p in ("tractor.glb", "tractor.glb.import"):
        if os.path.exists(os.path.join(OUT, p)):
            os.remove(os.path.join(OUT, p))
    data = {"about": "Written by tools/models/build_truck.py: player truck brands (cab_<id>.glb) and axle "
                     "configurations (chassis_<id>.glb). Rear axle z in the truck frame (front axle z 1.9).",
            "brands": {k: {"name": v["name"], "colour": v["colour"], "front": v["fz"]} for k, v in BRANDS.items()},
            "axles": {k: {"name": v["name"], "rear": v["rear"], "end": v["end"]} for k, v in AXLES.items()}}
    with open(os.path.join(ROOT, "data", "trucks.json"), "w") as f:
        json.dump(data, f, indent=1)
    print("wrote data/trucks.json")


if __name__ == "__main__":
    main()
