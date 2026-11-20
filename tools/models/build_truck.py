"""
Builds the low-poly tractor unit and its wheel as flat-shaded, vertex-coloured .glb files
(our own parody brand: no real badges). Shapes come from tools/models/kit.py.

Conventions (match Godot VehicleBody3D):
  +Y up, +Z forward, +X = left side of the truck (driver side in NL).
  Origin = ground level, midway between the axles (front axle z +1.9, rear -1.9, wheel radius 0.52).
The cab keeps the envelope the game expects: x +-1.25, z 0.85 (rear, 2.1 m ahead of the kingpin)
to ~3.15 (front), roof ~3.85 m; the interior and cab camera are built inside it in truck.gd.

Run:  python tools/models/build_truck.py
"""
import math
import os
import sys

import numpy as np
import trimesh

sys.path.insert(0, os.path.dirname(__file__))
import kit  # noqa: E402
from kit import bbox, box, both, cyl, hull, prism  # noqa: E402

OUT = os.path.join(os.path.dirname(__file__), "..", "..", "assets", "models")

CAB = (0.80, 0.13, 0.10)          # signal red
CAB_DARK = (0.55, 0.08, 0.06)
TRIM = (0.16, 0.16, 0.17)          # bumper / trim plastic

# Body panels that can be dented are split into small triangles (max edge DENT_EDGE m), so the game
# can push vertices in on a collision. Flat shading hides the extra triangles until then.
DENT_EDGE = 0.30

FA, RA = 1.9, -1.9                 # axle z
CZ0, CZ1 = 0.85, 3.12              # cab rear / front face


def dent(m):
    return kit.subdivide(m, DENT_EDGE)


def cab():
    p = []
    # main cab: side profile (z, y), chamfered vertical corners
    prof = [(CZ0, 1.30), (CZ1, 1.30), (CZ1 + 0.03, 2.12), (CZ1, 2.20), (2.93, 3.08), (2.78, 3.30), (CZ0, 3.30)]
    p.append(dent(prism(prof, -1.25, 1.25, CAB, bevel=0.11)))
    # high roof with an aero cap
    roof = [(CZ0 + 0.02, 3.28), (2.76, 3.28), (2.55, 3.70), (2.25, 3.84), (CZ0 + 0.02, 3.86)]
    p.append(dent(prism(roof, -1.20, 1.20, CAB, bevel=0.10)))
    # sun visor over the windscreen
    p.append(hull([(x, y, z) for x in (-1.16, 1.16) for (z, y) in
                   ((2.80, 3.20), (3.02, 3.16), (3.02, 3.10), (2.80, 3.12))], CAB_DARK))
    # windscreen (slanted), black frame band around it
    def slant(z0, y0, z1, y1, x, out, colour):
        n = np.array([y1 - y0, -(z1 - z0)])
        n = n / np.linalg.norm(n) * out
        pts = []
        for (z, y) in ((z0, y0), (z1, y1)):
            for xx in (-x, x):
                pts += [(xx, y, z), (xx, y + n[1], z + n[0])]
        return hull(pts, colour)
    p.append(slant(CZ1 + 0.005, 2.18, 2.935, 3.07, 1.18, 0.012, "black"))
    p.append(slant(CZ1 + 0.01, 2.24, 2.945, 3.02, 1.10, 0.018, "glass"))
    # side windows (front edge follows the windscreen slant) + door outline
    def side(s):
        x = s * 1.25
        out = []
        out.append(hull([(x, 2.18, 2.25), (x, 2.18, 3.05), (x, 3.04, 2.90), (x, 3.04, 2.25),
                         (x + s * 0.012, 2.18, 2.25), (x + s * 0.012, 2.18, 3.05), (x + s * 0.012, 3.04, 2.90),
                         (x + s * 0.012, 3.04, 2.25)], "black"))
        out.append(hull([(x + s * 0.004, 2.24, 2.30), (x + s * 0.004, 2.24, 3.00), (x + s * 0.004, 2.98, 2.87),
                         (x + s * 0.004, 2.98, 2.30), (x + s * 0.018, 2.24, 2.30), (x + s * 0.018, 2.24, 3.00),
                         (x + s * 0.018, 2.98, 2.87), (x + s * 0.018, 2.98, 2.30)], "glass"))
        # door gaps and handle
        out.append(box(x - s * 0.002, x + s * 0.008, 1.42, 3.0, 2.18, 2.20, CAB_DARK) if s > 0 else
                   box(x - s * 0.008, x + s * 0.002, 1.42, 3.0, 2.18, 2.20, CAB_DARK))
        xa, xb = sorted((x - s * 0.002, x + s * 0.008))
        out.append(box(xa, xb, 1.42, 3.0, 3.06, 3.08, CAB_DARK))
        out.append(box(xa, xb, 1.42, 1.44, 2.18, 3.08, CAB_DARK))
        out.append(box(min(x, x + s * 0.03), max(x, x + s * 0.03), 2.02, 2.06, 2.28, 2.46, "chrome"))
        # dark lower door panel / step surround
        out.append(box(min(x, x + s * 0.01), max(x, x + s * 0.01), 1.32, 1.50, 1.32, 2.48, TRIM))
        return out
    p += both(side)
    return p


def front():
    p = []
    # grille panel with slats + badge
    p.append(bbox(-0.92, 0.92, 1.36, 2.10, CZ1 - 0.02, CZ1 + 0.06, TRIM, r=0.03))
    for y in np.linspace(1.48, 1.98, 6):
        p.append(bbox(-0.86, 0.86, y - 0.025, y + 0.025, CZ1 + 0.05, CZ1 + 0.09, "chrome", r=0.01))
    p.append(bbox(-0.16, 0.16, 2.02, 2.10, CZ1 + 0.06, CZ1 + 0.10, "chrome", r=0.015))    # parody badge
    # bumper: big chamfered block with lights set into it
    p.append(dent(bbox(-1.25, 1.25, 0.46, 1.34, 2.92, 3.32, TRIM, r=0.09)))
    for s in (1, -1):
        x0, x1 = sorted((s * 0.62, s * 1.12))
        p.append(bbox(x0, x1, 1.00, 1.22, 3.27, 3.34, "black", r=0.02))                 # light housing
        a0, a1 = sorted((s * 0.64, s * 0.95))
        p.append(bbox(a0, a1, 1.02, 1.20, 3.31, 3.355, "light", r=0.015))                # headlight
        b0, b1 = sorted((s * 0.96, s * 1.09))
        p.append(bbox(b0, b1, 1.03, 1.19, 3.31, 3.355, "amber", r=0.015))                # indicator
        c0, c1 = sorted((s * 0.80, s * 1.02))
        p.append(bbox(c0, c1, 0.66, 0.78, 3.29, 3.335, "light", r=0.015))                # fog light
    p.append(bbox(-0.45, 0.45, 0.62, 0.90, 3.30, 3.33, "black", r=0.01))               # air intake
    p.append(box(-0.30, 0.30, 0.68, 0.82, 3.33, 3.335, (0.92, 0.92, 0.90)))           # number plate
    # step + spoiler under the bumper
    p.append(bbox(-1.15, 1.15, 0.38, 0.47, 2.95, 3.28, "black", r=0.03))
    return p


def wheel_arch(zc, yc, r_in, r_out, x0, x1, colour, a0=10, a1=170, n=7):
    """Fender as chamfered segments along an arc around (zc, yc) in the side view."""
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


def lower():
    p = []
    wc = 0.56                                   # visual wheel centre height at rest
    for s in (1, -1):
        xo, xi = s * 1.25, s * 1.02
        x0, x1 = sorted((xo, xi))
        # front fender around the steered wheel, steps behind it
        p += wheel_arch(FA, wc, 0.60, 0.68, x0, x1, TRIM, a0=0, a1=180)
        p.append(dent(bbox(x0, x1, 0.58, 1.34, 2.48, 2.95, CAB, r=0.05)))          # panel ahead of the wheel
        p.append(dent(bbox(x0, x1, 0.50, 1.34, CZ0, 1.32, CAB, r=0.05)))           # step box behind the wheel
        for y in (0.62, 0.98):
            a, b = sorted((s * 1.08, s * 1.27))
            p.append(bbox(a, b, y, y + 0.05, CZ0 + 0.05, 1.27, "alu", r=0.01))     # step treads
        # rear quarter fenders + mud flaps over the drive axle
        p += wheel_arch(RA, wc, 0.58, 0.64, *sorted((s * 0.70, s * 1.18)), "black", a0=20, a1=160, n=5)
        a, b = sorted((s * 0.70, s * 1.18))
        p.append(box(a, b, 0.25, 0.80, RA - 0.72, RA - 0.70, "black"))
    # chassis rails + cross members
    for s in (1, -1):
        a, b = sorted((s * 0.38, s * 0.50))
        p.append(box(a, b, 0.72, 1.02, -3.05, 2.90, "chassis"))
    for z in (-2.9, -1.2, 0.6, 2.6):
        p.append(box(-0.38, 0.38, 0.80, 0.95, z - 0.06, z + 0.06, "chassis"))
    # fifth wheel (coupling plate, kingpin at z -1.25) + mounting
    p.append(bbox(-0.62, 0.62, 1.02, 1.14, -1.85, -0.65, "chassis", r=0.04))
    p.append(box(-0.12, 0.12, 1.12, 1.15, -1.85, -1.30, "black"))                   # slot
    p.append(box(-0.55, 0.55, 0.95, 1.02, -1.75, -0.75, "plastic"))
    # fuel tank (left) with straps, AdBlue tank + battery box (right)
    tank = kit.lathe_x([(0.0, -0.62), (0.30, -0.62), (0.33, -0.58), (0.33, 0.58), (0.30, 0.62), (0.0, 0.62)],
                       (0, 0, 0), "alu", 12)
    tank.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, (0, 1, 0)))
    tank.apply_translation((0.86, 0.80, -0.25))
    p.append(tank)
    for z in (-0.65, 0.15):
        p.append(cyl(0.345, 0.05, "z", (0.86, 0.80, z), "black", 12))
    p.append(bbox(-1.12, -0.58, 0.55, 1.02, -0.95, -0.30, "plastic", r=0.04))       # battery box
    p.append(bbox(-1.12, -0.58, 0.55, 1.02, -0.25, 0.45, (0.85, 0.86, 0.88), r=0.05))  # AdBlue
    p.append(box(-0.95, -0.70, 1.02, 1.04, -0.15, 0.05, (0.15, 0.30, 0.65)))           # blue cap
    # exhaust: silencer box under the right step, tail pipe pointing down
    p.append(cyl(0.06, 0.25, "y", (-0.72, 0.45, 0.70), "chrome", 8))
    # rear light bar: lights (red / amber / white) + reflectors, plate holder
    p.append(bbox(-1.18, 1.18, 0.78, 0.98, -3.16, -3.02, "black", r=0.02))
    for s in (1, -1):
        for x, c in ((0.78, "amber"), (0.93, "tail"), (1.06, "light")):
            a, b = sorted((s * (x - 0.065), s * (x + 0.065)))
            p.append(bbox(a, b, 0.82, 0.94, -3.18, -3.15, c, r=0.01))
        a, b = sorted((s * 0.40, s * 0.55))
        p.append(box(a, b, 0.83, 0.92, -3.175, -3.16, "reflector"))
    return p


def mirrors():
    p = []
    for s in (1, -1):
        # arm from the cab corner, main mirror + wide-angle mirror
        a, b = sorted((s * 1.20, s * 1.46))
        p.append(bbox(a, b, 2.92, 2.98, 2.92, 2.98, "black", r=0.01))
        a, b = sorted((s * 1.37, s * 1.50))
        p.append(bbox(a, b, 2.30, 2.96, 2.93, 3.05, "black", r=0.03))
        p.append(box(*sorted((s * 1.385, s * 1.485)), 2.34, 2.92, 2.925, 2.93, "glass"))
        p.append(bbox(a, b, 1.98, 2.24, 2.94, 3.04, "black", r=0.03))
        # kerb mirror on the right, above the windscreen corner
    p.append(bbox(-1.05, -0.78, 3.16, 3.30, 3.02, 3.12, "black", r=0.02))
    return p


def roof_details():
    p = []
    for x in (-0.66, -0.22, 0.22, 0.66):                         # amber roof lights
        p.append(bbox(x - 0.07, x + 0.07, 3.82, 3.88, 2.38, 2.48, "amber", r=0.015))
    for s in (1, -1):                                          # air horns
        a, b = sorted((s * 0.35, s * 0.60))
        p.append(cyl(0.035, 0.45, "z", ((a + b) / 2, 3.88, 1.6), "chrome", 8))
    p.append(bbox(-0.6, 0.6, 3.84, 3.90, 1.0, 1.5, "plastic", r=0.02))   # roof hatch
    return p


def tractor():
    parts = cab() + front() + lower() + mirrors() + roof_details()
    return trimesh.util.concatenate([m for m in parts if m is not None])


def main():
    os.makedirs(OUT, exist_ok=True)
    meshes = (("tractor", tractor()), ("wheel", kit.wheel(0.52, 0.34)))
    for name, mesh in meshes:
        path = os.path.join(OUT, f"{name}.glb")
        mesh.export(path)
        print(f"wrote {os.path.normpath(path)}  ({len(mesh.faces)} tris)")


if __name__ == "__main__":
    main()
