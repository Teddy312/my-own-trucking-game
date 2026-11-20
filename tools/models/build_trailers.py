"""
Builds the five low-poly semi-trailers (box, curtain, reefer, container, tank), their landing-leg
feet and the trailer wheel as flat-shaded, vertex-coloured .glb files. Shapes come from
tools/models/kit.py (same style as build_truck.py).

Frame = the trailer's kingpin frame (scripts/jobs/trailer.gd): origin on the ground below the
kingpin, +Y up, +Z forward, +X = left side. Body front z +1.6, rear z -12.0 (13.6 m), floor 1.35,
roof <= 4.00 m, width 2.55 m (reefer 2.60 m). Axles z -6.29 / -7.6 / -8.91, wheels r 0.48 at x +-0.92
(twin tyres at x +-0.75 / +-1.09, placed by trailer.gd).

Each trailer glb has two mesh nodes:
  Body  - the panels that take the job colour, modelled white (or light grey for darker trim); the
          game multiplies them with the job colour (vertex_color_use_as_albedo on a coloured material).
  Frame - everything else (chassis, running gear, lights, rails, ...), shared LowPoly material.
trailer_legs.glb holds the inner legs + feet that slide up when the trailer is coupled.

Run:  python tools/models/build_trailers.py
"""
import math
import os
import sys

import numpy as np
import trimesh

sys.path.insert(0, os.path.dirname(__file__))
import kit  # noqa: E402
from kit import bbox, box, cyl, hull  # noqa: E402

OUT = os.path.join(os.path.dirname(__file__), "..", "..", "assets", "models")

FZ, RZ = 1.6, -12.0              # body front / rear
FL = 1.35                        # floor (top of the chassis)
TOP = 4.0
AX = (-6.29, -7.6, -8.91)        # axles
LEG_Z = -1.6
WR = 0.48                        # wheel radius

WHITE = (1.0, 1.0, 1.0)          # Body tints (multiplied with the job colour)
SEAM = (0.80, 0.80, 0.80)
TINT = (0.88, 0.88, 0.88)
DARKT = (0.62, 0.62, 0.62)

STEEL = (0.20, 0.20, 0.21)       # chassis paint
ALU = "alu"
STAINLESS = (0.74, 0.75, 0.77)
RUBBER = (0.05, 0.05, 0.05)
STRAP = (0.20, 0.21, 0.23)
YELLOW_TAPE = (0.95, 0.75, 0.05)
PLATE = (0.96, 0.78, 0.08)       # Dutch yellow plate
ADR = (0.95, 0.42, 0.04)
WHITE_LAMP = (0.95, 0.95, 0.92)


def xs(s, a, b):
    """x range a..b on side s (+1 left, -1 right), sorted."""
    return tuple(sorted((s * a, s * b)))


def seg_hull(z0, z1, top0, bot0, top1, bot1, x0, x1, colour):
    """Hull of a beam piece whose top/bottom heights change from z0 to z1."""
    pts = []
    for z, t, b in ((z0, top0, bot0), (z1, top1, bot1)):
        for x in (x0, x1):
            pts += [(x, t, z), (x, b, z)]
    return hull(pts, colour)


def rod(p0, p1, r, colour, sections=6):
    """Round bar from p0 to p1."""
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    d = p1 - p0
    L = float(np.linalg.norm(d))
    m = trimesh.creation.cylinder(radius=r, height=L, sections=sections)
    m.apply_transform(trimesh.geometry.align_vectors((0, 0, 1), d / L))
    m.apply_translation((p0 + p1) / 2)
    return kit.paint(m, colour)


def plate_z(x0, x1, y0, y1, z, t, colour):
    """Thin plate facing +-z (t = thickness, may be negative to grow backwards)."""
    return box(x0, x1, y0, y1, *sorted((z, z + t)), colour)


def tri_reflector(cx, cy, z, size, colour, t=-0.012):
    """Triangular trailer reflector (point up) facing -z."""
    h = size * math.sqrt(3) / 2
    pts = []
    for zz in (z, z + t):
        pts += [(cx - size / 2, cy - h / 3, zz), (cx + size / 2, cy - h / 3, zz), (cx, cy + 2 * h / 3, zz)]
    return hull(pts, colour)


def corrugated(axis, u0, u1, v0, v1, d_in, d_out, pitch, out_dir, colour, flat_frac=0.3):
    """Trapezoidal corrugated sheet. axis 'z': runs along z (side wall at x = d), extruded in y from v0 to v1;
    axis 'x': runs along x (end wall at z = d). out_dir = outward unit vector; faces are oriented to it."""
    n = max(1, int(round((u1 - u0) / pitch)))
    p = (u1 - u0) / n
    f = p * flat_frac
    fl = (p - 2 * f) / 2
    prof = []
    for k in range(n):
        u = u0 + k * p
        prof += [(u, d_in), (u + f, d_in), (u + f + fl, d_out), (u + 2 * f + fl, d_out)]
    prof.append((u1, d_in))
    verts = []
    for u, d in prof:
        for v in (v0, v1):
            verts.append((d, v, u) if axis == "z" else (u, v, d))
    verts = np.array(verts)
    faces = []
    for i in range(len(prof) - 1):
        a, b, c, e = 2 * i, 2 * i + 1, 2 * i + 2, 2 * i + 3
        faces += [(a, c, e), (a, e, b)]
    m = trimesh.Trimesh(verts, np.array(faces), process=False)
    fn = m.face_normals
    flip = fn @ np.asarray(out_dir, float) < 0
    F = m.faces.copy()
    F[flip] = F[flip][:, ::-1]
    m = trimesh.Trimesh(verts, F, process=False)
    return kit.paint(m, colour)


def ellipse_ring(a, b, cy, z, scale, n=24):
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    return [(a * scale * math.cos(q), cy + b * scale * math.sin(q), z) for q in t]


# --- shared chassis --------------------------------------------------------------------------------

def beams(profile):
    """Two I-beams at x +-0.5; profile = [(z, top, bottom), ...] front to back."""
    p = []
    for s in (1, -1):
        for (za, ta, ba), (zb, tb, bb) in zip(profile, profile[1:]):
            p.append(seg_hull(za, zb, ta - 0.02, ba, tb - 0.02, bb, *xs(s, 0.488, 0.512), STEEL))       # web
            p.append(seg_hull(za, zb, ba + 0.025, ba, bb + 0.025, bb, *xs(s, 0.43, 0.57), STEEL))     # bottom flange
        p.append(box(*xs(s, 0.43, 0.57), profile[0][1] - 0.02, profile[0][1], profile[-1][0], profile[0][0], STEEL))
    return p


def chassis(top=FL, outer=True, left="toolbox", right="pallet", rails_left=-3.15, rails_right=-3.75,
            mudguards=True, profile=None):
    """Main beams, cross members, kingpin plate, landing gear, tri-axle air suspension, side underrun
    rails, mudguards, rear underrun bar, light bar with clusters, reflectors, plate, spare wheel, boxes."""
    p = []
    bot = 0.92
    prof = profile or [(FZ - 0.06, top, 1.22), (-0.9, top, 1.22), (-2.0, top, bot), (-11.2, top, bot),
                       (RZ + 0.06, top, top - 0.2)]
    p += beams(prof)
    # cross members between the beams (+ outriggers to the outer side rails)
    for z in np.arange(1.2, -11.7, -0.9):
        p.append(box(-0.49, 0.49, top - 0.14, top - 0.02, z - 0.04, z + 0.04, STEEL))
    if outer:
        for z in np.arange(1.2, -11.7, -1.8):
            for s in (1, -1):
                p.append(seg_hull(z - 0.035, z + 0.035, top, top - 0.16, top, top - 0.16,
                                  *xs(s, 0.57, 0.80), STEEL))
                p.append(hull([(s * 0.80, top, z - 0.035), (s * 0.80, top - 0.16, z - 0.035),
                               (s * 0.80, top, z + 0.035), (s * 0.80, top - 0.16, z + 0.035),
                               (s * 1.24, top, z - 0.035), (s * 1.24, top - 0.07, z - 0.035),
                               (s * 1.24, top, z + 0.035), (s * 1.24, top - 0.07, z + 0.035)], STEEL))
        for s in (1, -1):                                       # outer side rail (C-profile)
            p.append(box(*xs(s, 1.235, 1.275), top - 0.15, top, RZ + 0.02, FZ - 0.02, STEEL))
    # front cross member + coupling panel (air: red/yellow palm couplings, 7-pin sockets)
    p.append(box(-1.0, 1.0, top - 0.16, top, FZ - 0.12, FZ - 0.04, STEEL))
    # kingpin plate + pin
    p.append(box(-0.95, 0.95, 1.22, 1.26, -1.0, 1.45, STEEL))
    p.append(cyl(0.10, 0.02, "y", (0, 1.21, 0), "chassis", 12))
    p.append(cyl(0.045, 0.10, "y", (0, 1.16, 0), "chrome", 10))
    # landing gear (outer housings; the inner legs + feet are trailer_legs.glb)
    for s in (1, -1):
        p.append(bbox(*xs(s, 0.83, 0.97), 0.58, 1.24, LEG_Z - 0.07, LEG_Z + 0.07, STEEL, r=0.012))
        p.append(box(*xs(s, 0.57, 0.83), 0.98, 1.22, LEG_Z + 0.055, LEG_Z + 0.075, STEEL))           # mounting plate
        p.append(rod((s * 0.90, 0.78, LEG_Z - 0.06), (s * 0.53, 1.05, LEG_Z - 0.95), 0.03, STEEL))   # diagonal brace
    p.append(box(-0.83, 0.83, 0.70, 0.76, LEG_Z - 0.03, LEG_Z + 0.03, STEEL))                        # cross brace
    p.append(rod((-0.83, 1.10, LEG_Z), (0.83, 1.10, LEG_Z), 0.022, STEEL))                           # cross shaft
    p.append(bbox(-1.04, -0.80, 0.98, 1.22, LEG_Z - 0.12, LEG_Z + 0.12, STEEL, r=0.03))               # gearbox (right)
    p.append(rod((-1.04, 1.10, LEG_Z), (-1.13, 1.10, LEG_Z), 0.02, "chrome"))
    p.append(box(-1.15, -1.12, 0.80, 1.13, LEG_Z - 0.025, LEG_Z + 0.025, STEEL))                      # crank arm
    p.append(rod((-1.15, 0.82, LEG_Z), (-1.26, 0.82, LEG_Z), 0.022, RUBBER))                         # handle
    p.append(box(-1.15, -1.10, 0.86, 0.92, LEG_Z - 0.08, LEG_Z - 0.03, STEEL))                        # crank clip
    # running gear: axle tubes, hangers, trailing arms, air bags, shocks, brake chambers
    bb = prof[2][2]
    for z in AX:
        p.append(cyl(0.065, 1.22, "x", (0, 0.48, z), STEEL, 8))
        for s in (1, -1):
            x0, x1 = xs(s, 0.44, 0.56)
            p.append(hull([(x, y, zz) for x in (x0, x1) for (y, zz) in
                           ((bb, z + 0.30), (bb, z + 0.66), (0.60, z + 0.52), (0.60, z + 0.42))], STEEL))
            p.append(seg_hull(z + 0.47, z, 0.66, 0.58, 0.54, 0.43, x0, x1, STEEL))           # arm to the axle
            p.append(seg_hull(z, z - 0.48, 0.54, 0.43, 0.56, 0.50, x0, x1, STEEL))           # arm to the bag
            p.append(cyl(0.14, 0.30, "y", (s * 0.50, 0.71, z - 0.46), RUBBER, 10))           # air bag
            p.append(box(x0 - 0.03, x1 + 0.03, 0.86, bb, z - 0.62, z - 0.30, STEEL))          # bag top plate
            p.append(rod((s * 0.40, 0.55, z + 0.12), (s * 0.40, bb, z + 0.32), 0.035, (0.12, 0.12, 0.12)))
            p.append(cyl(0.085, 0.20, "z", (s * 0.28, 0.58, z - 0.16), (0.12, 0.12, 0.13), 8))  # brake chamber
            p.append(box(s * 0.28 - 0.015, s * 0.28 + 0.015, 0.50, 0.58, z - 0.07, z - 0.04, "chrome"))
    # air tank, EBS valve, spare wheel cradle at the rear
    p.append(cyl(0.13, 0.86, "x", (0, bb - 0.18, -4.6), (0.30, 0.30, 0.32), 10))
    for x in (-0.3, 0.3):
        p.append(box(x - 0.02, x + 0.02, bb - 0.33, bb, -4.62, -4.58, STEEL))
    p.append(bbox(-0.22, 0.22, bb - 0.22, bb, -7.0, -6.75, (0.15, 0.15, 0.16), r=0.02))
    spare = spare_wheel()
    spare.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, (0, 0, 1)))
    spare.apply_translation((0, bb - 0.24, -10.45))
    p.append(spare)
    for z in (-10.75, -10.15):
        p.append(box(-0.52, 0.52, bb - 0.43, bb - 0.39, z - 0.03, z + 0.03, STEEL))
        for s in (1, -1):
            p.append(box(*xs(s, 0.49, 0.52), bb - 0.43, bb, z - 0.03, z + 0.03, STEEL))
    # side underrun rails (aluminium) with brackets
    for s, z0 in ((1, rails_left), (-1, rails_right)):
        if z0 is None:
            continue
        z1 = AX[0] + 0.72
        for y in (0.50, 0.80):
            p.append(bbox(*xs(s, 1.215, 1.255), y, y + 0.12, z1, z0, ALU, r=0.01))
            p.append(box(*xs(s, 1.255, 1.258), y + 0.03, y + 0.09, z1 + 0.05, z0 - 0.05, (0.55, 0.56, 0.58)))
        for z in np.linspace(z0 - 0.15, z1 + 0.15, 3):
            p.append(box(*xs(s, 1.17, 1.215), 0.50, top - 0.12, z - 0.03, z + 0.03, STEEL))
        p.append(box(*xs(s, 1.255, 1.262), 0.84, 0.88, (z0 + z1) / 2 - 0.06, (z0 + z1) / 2 + 0.06, "amber"))
    # boxes between the legs and the rails
    if left == "toolbox":
        p.append(bbox(0.68, 1.24, 0.70, top - 0.17, -2.95, -2.05, (0.10, 0.10, 0.11), r=0.03))
        p.append(box(1.24, 1.25, 0.76, top - 0.24, -2.90, -2.10, (0.16, 0.16, 0.17)))
        p.append(box(1.25, 1.262, top - 0.36, top - 0.30, -2.55, -2.40, "chrome"))                   # latch
    if right == "pallet":
        p.append(bbox(-1.24, -0.62, 0.62, top - 0.17, -3.65, -2.05, ALU, r=0.02))
        for z in np.linspace(-3.5, -2.2, 6):
            p.append(box(-1.25, -1.24, 0.68, top - 0.23, z - 0.02, z + 0.02, (0.55, 0.56, 0.58)))
        p.append(box(-1.262, -1.25, 0.70, 0.78, -2.95, -2.75, (0.15, 0.15, 0.16)))                 # handle
    elif right == "fuel":                                            # reefer unit diesel tank
        p.append(bbox(-1.22, -0.66, 0.70, top - 0.17, -3.55, -2.15, ALU, r=0.08))
        for z in (-3.25, -2.45):
            p.append(box(-1.235, -0.64, 0.68, top - 0.15, z - 0.025, z + 0.025, (0.12, 0.12, 0.13)))
        p.append(cyl(0.05, 0.05, "y", (-0.95, top - 0.15, -2.85), (0.12, 0.12, 0.13), 8))
    # mudguards over the tri-axle (flat top, front/rear lips, brush skirt, mud flap)
    if mudguards:
        zf, zr = AX[0] + 0.66, AX[2] - 0.64
        for s in (1, -1):
            x0, x1 = xs(s, 0.58, 1.27)
            p.append(box(x0, x1, 1.13, 1.16, zr, zf, RUBBER))
            p.append(hull([(x, y, z) for x in (x0, x1) for (y, z) in
                           ((1.16, zf), (1.13, zf), (0.86, zf + 0.10), (0.83, zf + 0.10))], RUBBER))
            p.append(box(x0, x1, 0.20, 1.16, zr - 0.03, zr, RUBBER))                               # mud flap
            p.append(box(*xs(s, 0.75, 1.10), 0.32, 0.42, zr - 0.035, zr - 0.03, (0.75, 0.76, 0.78)))
            p.append(box(*xs(s, 1.255, 1.27), 0.98, 1.13, zr, zf, (0.10, 0.10, 0.10)))             # skirt
            for z in (zf - 0.3, (zf + zr) / 2, zr + 0.3):
                p.append(box(*xs(s, 0.90, 0.94), 1.16, top - 0.15, z - 0.03, z + 0.03, STEEL))
            for z in (-6.95, -8.25):                                                               # reflectors
                p.append(box(*xs(s, 1.27, 1.276), 1.02, 1.09, z - 0.05, z + 0.05, "amber"))
    # side marker lamps (amber, black housing) under the side rail
    for s in (1, -1):
        for z in (0.9, -2.0, -5.2, -10.2):
            p.append(box(*xs(s, 1.22, 1.265), top - 0.24, top - 0.15, z - 0.09, z + 0.09, RUBBER))
            p.append(box(*xs(s, 1.265, 1.275), top - 0.225, top - 0.165, z - 0.07, z + 0.07, "amber"))
    p += rear_end(top)
    return p


def spare_wheel():
    """Light spare wheel (axis x): tyre ring + rim dish, 10 sections."""
    w = 0.15
    tyre = kit.lathe_x([(WR * 0.68, -w), (WR * 0.93, -w), (WR, -w * 0.7), (WR, w * 0.7), (WR * 0.93, w),
                        (WR * 0.68, w)], (0, 0, 0), "tyre", 10, caps=False)
    rim = kit.lathe_x([(WR * 0.70, -w + 0.02), (WR * 0.30, -w + 0.06), (WR * 0.30, w - 0.06), (WR * 0.70, w - 0.02)],
                      (0, 0, 0), "rim", 10)
    return trimesh.util.concatenate([tyre, rim])


def rear_end(top):
    p = []
    bb = 0.92
    # rear underrun bar + struts
    p.append(bbox(-1.20, 1.20, 0.40, 0.55, RZ + 0.12, RZ + 0.26, STEEL, r=0.03))
    for s in (1, -1):
        p.append(seg_hull(RZ + 0.14, RZ + 0.60, 0.55, 0.48, top - 0.18, top - 0.32, *xs(s, 0.46, 0.54), STEEL))
        p.append(box(*xs(s, 0.40, 1.15), 0.42, 0.53, RZ + 0.115, RZ + 0.12, (0.85, 0.10, 0.08)))   # red reflective strip
    # light bar + clusters (amber indicator / red tail+brake / white reverse or red fog)
    p.append(box(-1.24, 1.24, 0.84, 1.06, RZ + 0.0, RZ + 0.10, STEEL))
    for s in (1, -1):
        p.append(seg_hull(RZ + 0.05, RZ + 0.40, 1.06, 0.96, top - 0.12, top - 0.22, *xs(s, 0.30, 0.36), STEEL))
        p.append(bbox(*xs(s, 0.42, 1.22), 0.86, 1.04, RZ - 0.02, RZ + 0.01, RUBBER, r=0.01))
        p.append(box(*xs(s, 0.61, 0.83), 0.89, 1.01, RZ - 0.03, RZ - 0.02, "amber"))
        p.append(box(*xs(s, 0.86, 1.14), 0.89, 1.01, RZ - 0.03, RZ - 0.02, "tail"))
        p.append(box(*xs(s, 0.46, 0.58), 0.89, 1.01, RZ - 0.03, RZ - 0.02, "light" if s < 0 else "tail"))
        p.append(box(*xs(s, 0.84, 1.10), 0.60, 0.84, RZ + 0.02, RZ + 0.04, STEEL))                  # reflector plate
        p.append(tri_reflector(s * 0.97, 0.69, RZ + 0.02, 0.20, "reflector"))
    # number plate + holder + plate lamp
    p.append(box(-0.30, 0.30, 0.62, 0.84, RZ + 0.01, RZ + 0.04, STEEL))
    p.append(box(-0.26, 0.26, 0.655, 0.765, RZ + 0.0, RZ + 0.01, PLATE))
    for k in range(6):
        p.append(box(-0.20 + k * 0.07, -0.16 + k * 0.07, 0.68, 0.74, RZ - 0.003, RZ + 0.0, RUBBER))
    p.append(box(-0.06, 0.06, 0.785, 0.82, RZ - 0.03, RZ + 0.01, (0.15, 0.15, 0.16)))
    return p


def front_details(z, y, marker_y, marker_x=1.18, couplings=True):
    """Coupling panel (air + electrics), white front reflectors, white outline marker lamps (front face z)."""
    p = []
    if couplings:
        p.append(box(-0.45, 0.45, y, y + 0.22, z, z + 0.03, RUBBER))
        for x, c in ((0.33, (0.85, 0.10, 0.08)), (0.20, (0.95, 0.80, 0.10))):
            p.append(cyl(0.045, 0.06, "z", (x, y + 0.11, z + 0.05), c, 8))
        for x in (-0.12, -0.25):
            p.append(cyl(0.04, 0.07, "z", (x, y + 0.11, z + 0.05), (0.12, 0.12, 0.12), 8))
    for s in (1, -1):
        p.append(box(*xs(s, 1.02, 1.14), 1.55, 1.65, z, z + 0.012, WHITE_LAMP))                   # reflectors
        p.append(box(*xs(s, marker_x - 0.08, marker_x + 0.04), marker_y - 0.06, marker_y, z, z + 0.04, RUBBER))
        p.append(box(*xs(s, marker_x - 0.07, marker_x + 0.03), marker_y - 0.05, marker_y - 0.01, z + 0.04,
                     z + 0.05, WHITE_LAMP))
    return p


def rear_markers(z, y=3.92, x=1.14):
    p = []
    for s in (1, -1):
        p.append(box(*xs(s, x - 0.06, x + 0.06), y - 0.07, y, z - 0.04, z, RUBBER))
        p.append(box(*xs(s, x - 0.05, x + 0.05), y - 0.06, y - 0.01, z - 0.05, z - 0.04, "tail"))
    return p


# --- rear doors (box, curtain, reefer) --------------------------------------------------------------

def portal(w, colour, z_face=RZ):
    """Rear door frame: corner posts, header, sill with dock bumpers, yellow contour strips."""
    f = []
    for s in (1, -1):
        f.append(bbox(*xs(s, 1.16, w), FL - 0.05, TOP, z_face, z_face + 0.14, colour, r=0.015))
        f.append(box(*xs(s, w - 0.035, w - 0.008), 1.55, 3.70, z_face - 0.003, z_face, YELLOW_TAPE))
        f.append(box(*xs(s, 0.55, 0.85), FL - 0.15, FL + 0.05, z_face - 0.04, z_face + 0.02, RUBBER))
    f.append(bbox(-w, w, 3.80, TOP, z_face, z_face + 0.14, colour, r=0.015))
    f.append(box(-w, w, FL - 0.07, FL + 0.08, z_face, z_face + 0.14, colour))
    f.append(box(-1.10, 1.10, 3.86, 3.90, z_face - 0.003, z_face, YELLOW_TAPE))
    return f


def rear_doors(metal, body_col=WHITE, thick=0.06, hinge_col="chrome"):
    """Two doors (Body) + hinges, 2 locking bars per door with cam keepers and handles (Frame)."""
    b, f = [], []
    z0 = RZ + 0.10
    for s in (1, -1):
        b.append(bbox(*xs(s, 0.008, 1.16), 1.44, 3.80, z0 - thick, z0, body_col, r=0.015))
        b.append(box(*xs(s, 0.08, 1.08), 3.70, 3.72, z0 - thick - 0.004, z0 - thick, SEAM))
        b.append(box(*xs(s, 0.08, 1.08), 1.52, 1.54, z0 - thick - 0.004, z0 - thick, SEAM))
        zf = z0 - thick
        for h in (1.62, 2.30, 2.98, 3.62):
            f.append(bbox(*xs(s, 1.08, 1.245), h - 0.05, h + 0.05, zf - 0.025, zf + 0.01, hinge_col, r=0.008))
        for xb in (0.30, 0.86):
            x = s * xb
            f.append(cyl(0.021, 2.44, "y", (x, 2.62, zf - 0.03), metal, 6))
            for y in (1.40, 3.84):
                f.append(box(x - 0.045, x + 0.045, y - 0.04, y + 0.04, zf - 0.06, zf + 0.01, metal))
            for y in (2.15, 3.10):
                f.append(box(x - 0.035, x + 0.035, y - 0.025, y + 0.025, zf - 0.05, zf, metal))
            hx = sorted((x, x - s * 0.32))
            f.append(box(hx[0], hx[1], 1.72, 1.77, zf - 0.065, zf - 0.035, metal))                     # handle
            f.append(box(x - s * 0.34 - 0.03, x - s * 0.34 + 0.03, 1.66, 1.82, zf - 0.04, zf, metal))  # keeper
    f.append(box(-0.008, 0.008, 1.44, 3.80, z0 - thick + 0.01, z0, RUBBER))                         # centre seal
    f.append(box(-0.04, 0.04, 1.44, 3.80, z0 - thick - 0.012, z0 - thick, (0.14, 0.14, 0.15)))     # seal strip
    return b, f


# --- kinds ----------------------------------------------------------------------------------------

def dry_box():
    b, f = [], []
    w = 1.2775
    b.append(bbox(-1.265, 1.265, FL + 0.01, 3.985, RZ + 0.10, FZ - 0.015, WHITE, r=0.025))
    for s in (1, -1):
        for z in np.arange(FZ - 1.2, RZ + 0.6, -1.2):                                                # panel seams
            b.append(box(*xs(s, 1.265, 1.2685), 1.48, 3.88, z - 0.012, z + 0.012, SEAM))
        f.append(bbox(*xs(s, 1.20, w), FL - 0.02, TOP, FZ - 0.09, FZ, ALU, r=0.012))                 # front corners
        f.append(box(*xs(s, 1.25, w), 3.90, TOP, RZ + 0.1, FZ - 0.05, ALU))                          # top rail
        f.append(box(*xs(s, 1.25, w), FL - 0.02, 1.46, RZ + 0.1, FZ - 0.05, ALU))                    # bottom rail
        for z in np.arange(FZ - 0.5, RZ + 0.5, -1.0):
            f.append(box(*xs(s, w, w + 0.004), 1.38, 1.43, z - 0.40, z, YELLOW_TAPE))
    f.append(box(-w, w, 3.91, TOP, FZ - 0.06, FZ, ALU))
    f.append(box(-1.24, 1.24, 3.985, 3.997, RZ + 0.12, FZ - 0.05, (0.90, 0.90, 0.88)))               # roof sheet
    f += portal(w, (0.30, 0.31, 0.33))
    db, df = rear_doors((0.55, 0.56, 0.58))
    b += db
    f += df
    f += front_details(FZ, FL + 0.10, 3.90)
    f += rear_markers(RZ)
    return b, f, chassis()


def curtain():
    b, f = [], []
    w = 1.2775
    zc0, zc1 = RZ + 0.16, FZ - 0.12
    for s in (1, -1):
        b.append(box(*xs(s, 1.235, 1.262), 1.46, 3.85, zc0, zc1, WHITE))                            # curtain
        b.append(box(*xs(s, 1.262, 1.264), 1.47, 1.58, zc0, zc1, TINT))                             # hems
        b.append(box(*xs(s, 1.262, 1.264), 3.74, 3.84, zc0, zc1, TINT))
        for z in np.linspace(zc1 - 0.30, zc0 + 0.30, 23):                                             # straps
            f.append(box(*xs(s, 1.262, 1.271), 1.40, 3.82, z - 0.024, z + 0.024, STRAP))
            f.append(box(*xs(s, 1.266, 1.280), 1.50, 1.64, z - 0.034, z + 0.034, ALU))                 # buckle
        f.append(bbox(*xs(s, 1.205, w), 3.84, 3.99, RZ + 0.10, FZ - 0.02, ALU, r=0.02))              # top rail
        f.append(box(*xs(s, 1.22, 1.272), 3.84, 3.86, RZ + 0.12, FZ - 0.04, (0.45, 0.46, 0.48)))
        f.append(bbox(*xs(s, 1.215, w), FL - 0.03, 1.47, RZ + 0.10, FZ - 0.02, ALU, r=0.015))        # side rave
        for z in np.arange(FZ - 0.5, RZ + 0.5, -1.0):
            f.append(box(*xs(s, w, w + 0.004), 1.38, 1.43, z - 0.40, z, YELLOW_TAPE))
        # tensioning pole + ratchet at the rear post
        f.append(cyl(0.032, 2.40, "y", (s * 1.245, 2.66, RZ + 0.20), ALU, 8))
        f.append(bbox(*xs(s, 1.20, 1.282), 1.48, 1.66, RZ + 0.15, RZ + 0.27, (0.15, 0.15, 0.16), r=0.01))
        # middle posts (stanchions) seen as alu strips between curtain sections
        for z in (-4.4, -8.0):
            f.append(bbox(*xs(s, 1.20, 1.272), 1.46, 3.85, z - 0.05, z + 0.05, ALU, r=0.01))
    # headboard: ribbed aluminium front wall + corner posts
    f.append(bbox(-1.2775, 1.2775, FL - 0.02, 3.99, FZ - 0.12, FZ - 0.015, ALU, r=0.02))
    for y in np.arange(1.70, 3.80, 0.30):
        f.append(bbox(-1.16, 1.16, y - 0.04, y + 0.04, FZ - 0.02, FZ, (0.58, 0.60, 0.62), r=0.01))
    b.append(box(-1.21, 1.21, 3.86, 3.975, RZ + 0.12, FZ - 0.10, WHITE))                            # roof tarp
    b.append(hull([(x, y, z) for z in (RZ + 0.14, FZ - 0.12) for (x, y) in
                   ((-1.15, 3.97), (1.15, 3.97), (0.6, 3.99), (-0.6, 3.99))], TINT))
    f += portal(w, ALU)
    db, df = rear_doors((0.55, 0.56, 0.58))
    b += db
    f += df
    f += front_details(FZ, FL + 0.10, 3.96, couplings=True)
    f += rear_markers(RZ, y=3.97)
    return b, f, chassis()


def reefer():
    b, f = [], []
    w = 1.30
    b.append(bbox(-1.29, 1.29, FL + 0.02, 3.985, RZ + 0.10, FZ - 0.02, WHITE, r=0.06))
    for s in (1, -1):
        for z in np.arange(FZ - 2.8, RZ + 1.0, -2.8):
            b.append(box(*xs(s, 1.29, 1.293), 1.50, 3.86, z - 0.015, z + 0.015, SEAM))
        f.append(bbox(*xs(s, 1.21, w), FL - 0.02, 3.995, FZ - 0.11, FZ, STAINLESS, r=0.04))         # front caps
        f.append(box(*xs(s, 1.275, w), FL - 0.03, 1.50, RZ + 0.1, FZ - 0.05, STAINLESS))            # bottom rail
        f.append(box(*xs(s, 1.283, w), 3.90, 3.995, RZ + 0.1, FZ - 0.05, STAINLESS))                # top rail
        for z in np.arange(FZ - 0.5, RZ + 0.5, -1.0):
            f.append(box(*xs(s, w, w + 0.004), 1.40, 1.45, z - 0.40, z, YELLOW_TAPE))
        f.append(box(*xs(s, 1.10, 1.21), 3.30, 3.38, FZ - 0.03, FZ, (0.12, 0.12, 0.13)))           # drain/vent
    f.append(box(-w, w, 3.92, 3.995, FZ - 0.07, FZ, STAINLESS))
    # cooling unit on the front wall
    u0, u1 = FZ - 0.02, FZ + 0.40
    unit = (0.90, 0.91, 0.92)
    f.append(hull([(x, y, z) for (x, y, z) in
                   [(sx * 1.04, y, u0) for sx in (1, -1) for y in (1.98, 3.90)] +
                   [(sx * 0.98, y, u1) for sx in (1, -1) for y in (2.04, 3.84)] +
                   [(sx * 0.90, y, u1 + 0.02) for sx in (1, -1) for y in (2.10, 3.78)]], unit))
    zf = u1 + 0.02
    f.append(box(-0.98, 0.98, 2.88, 2.92, u1 - 0.04, zf + 0.005, (0.70, 0.71, 0.73)))               # split line
    # condenser fan behind a round guard
    f.append(cyl(0.40, 0.012, "z", (0, 3.36, zf), (0.25, 0.26, 0.28), 16))
    f.append(cyl(0.36, 0.012, "z", (0, 3.36, zf + 0.004), (0.05, 0.05, 0.06), 16))
    for k in range(5):
        a = 2 * math.pi * k / 5
        ca, sa = math.cos(a), math.sin(a)
        pts = []
        for (r, wd) in ((0.08, 0.05), (0.32, 0.10)):
            for t in (-wd, wd):
                for dz in (0.008, 0.018):
                    pts.append((ca * r - sa * t, 3.36 + sa * r + ca * t, zf + dz))
        f.append(hull(pts, (0.30, 0.31, 0.33)))
    f.append(cyl(0.075, 0.03, "z", (0, 3.36, zf + 0.02), (0.55, 0.56, 0.58), 10))
    for y in (3.18, 3.36, 3.54):
        h = math.sqrt(max(0.37 ** 2 - (y - 3.36) ** 2, 0))
        f.append(box(-h, h, y - 0.008, y + 0.008, zf + 0.025, zf + 0.035, (0.55, 0.56, 0.58)))
    f.append(box(-0.008, 0.008, 2.99, 3.73, zf + 0.025, zf + 0.035, (0.55, 0.56, 0.58)))
    # lower evaporator grille with slats, control panel with display, brand strip
    f.append(box(-0.55, 0.88, 2.14, 2.80, zf, zf + 0.006, (0.06, 0.06, 0.07)))
    for y in np.linspace(2.20, 2.74, 7):
        f.append(box(-0.53, 0.86, y - 0.012, y + 0.012, zf + 0.006, zf + 0.02, (0.62, 0.63, 0.65)))
    f.append(bbox(-0.94, -0.62, 2.20, 2.72, zf, zf + 0.03, (0.18, 0.18, 0.19), r=0.01))
    f.append(box(-0.90, -0.66, 2.54, 2.66, zf + 0.03, zf + 0.035, (0.25, 0.85, 0.40)))
    for k in range(3):
        f.append(box(-0.90 + k * 0.09, -0.84 + k * 0.09, 2.30, 2.36, zf + 0.03, zf + 0.04, (0.6, 0.6, 0.62)))
    f.append(box(-0.70, 0.70, 3.80, 3.84, zf - 0.03, zf + 0.004, (0.15, 0.35, 0.65)))
    for s in (1, -1):                                                                              # side louvres
        for y in np.linspace(2.3, 3.5, 5):
            f.append(box(*xs(s, 1.02, 1.035), y - 0.03, y + 0.03, u0 + 0.08, u1 - 0.08, (0.35, 0.36, 0.38)))
    f += portal(w, STAINLESS)
    db, df = rear_doors(STAINLESS, thick=0.09, hinge_col=STAINLESS)
    b += db
    f += df
    f += front_details(FZ, FL + 0.10, 1.85, marker_x=1.20)
    f += rear_markers(RZ)
    return b, f, chassis(right="fuel")


CT_Z0, CT_Z1 = RZ, RZ + 13.716      # 45 ft pallet-wide container, standard height
CT_W = 1.25
CT_Y0 = FL + 0.01
CT_Y1 = CT_Y0 + 2.591


def container():
    b, f = [], []
    z0, z1, y0, y1, w = CT_Z0, CT_Z1, CT_Y0, CT_Y1, CT_W
    cp = 0.16                                   # corner post depth
    # inner core (closes the gaps behind the corrugation)
    b.append(box(-w + 0.04, w - 0.04, y0 + 0.02, y1 - 0.02, z0 + 0.04, z1 - 0.04, DARKT))
    for s in (1, -1):
        b.append(corrugated("z", z0 + cp, z1 - cp, y0 + 0.15, y1 - 0.10, s * (w - 0.04), s * (w - 0.005),
                            0.278, (s, 0, 0), WHITE))
        b.append(box(*xs(s, w - 0.075, w), y1 - 0.11, y1, z0 + 0.05, z1 - 0.05, TINT))           # top side rail
        b.append(box(*xs(s, w - 0.075, w), y0, y0 + 0.16, z0 + 0.05, z1 - 0.05, TINT))           # bottom side rail
        for zz in (z0, z1 - cp):                                                                 # corner posts
            b.append(box(*xs(s, w - 0.13, w), y0 + 0.11, y1 - 0.11, zz, zz + cp, SEAM))
        for zz in (z0, z1 - 0.178):                                                              # corner castings
            for yy in (y0, y1 - 0.118):
                b.append(box(*xs(s, w - 0.162, w + 0.002), yy, yy + 0.118, zz - 0.002, zz + 0.178, DARKT))
                f.append(box(*xs(s, w + 0.002, w + 0.004), yy + 0.03, yy + 0.09, zz + 0.05, zz + 0.13, RUBBER))
                zc = zz - 0.004 if zz == z0 else zz + 0.178
                f.append(box(*xs(s, w - 0.13, w - 0.04), yy + 0.03, yy + 0.09, zc, zc + 0.004, RUBBER))
        # forklift-free gooseneck look: bottom cross members seen between the rails are skipped
    # front end wall (corrugated across), front top/bottom rails
    b.append(corrugated("x", -w + 0.13, w - 0.13, y0 + 0.15, y1 - 0.10, z1 - 0.04, z1 - 0.008, 0.28,
                        (0, 0, 1), WHITE))
    b.append(box(-w, w, y1 - 0.11, y1, z1 - 0.06, z1, TINT))
    b.append(box(-w, w, y0, y0 + 0.16, z1 - 0.06, z1, TINT))
    # roof (slightly lower than the rails, shallow ribs)
    b.append(box(-w + 0.07, w - 0.07, y1 - 0.05, y1 - 0.015, z0 + 0.1, z1 - 0.1, TINT))
    for z in np.arange(z1 - 0.6, z0 + 0.4, -0.9):
        b.append(box(-w + 0.08, w - 0.08, y1 - 0.015, y1 - 0.008, z - 0.10, z + 0.10, SEAM))
    # rear: header, sill, doors with ribs, 4 locking rods, hinges, handles, CSC plate
    b.append(box(-w, w, y1 - 0.16, y1, z0, z0 + 0.10, SEAM))
    b.append(box(-w, w, y0, y0 + 0.14, z0, z0 + 0.10, SEAM))
    for s in (1, -1):
        b.append(box(*xs(s, 0.006, w - 0.13), y0 + 0.14, y1 - 0.16, z0 + 0.02, z0 + 0.06, WHITE))
        for xr in (0.18, 0.46, 0.74, 1.00):
            b.append(box(*xs(s, xr - 0.05, xr + 0.05), y0 + 0.20, y1 - 0.22, z0 + 0.005, z0 + 0.02, TINT))
        for h in (y0 + 0.35, (y0 + y1) / 2, y1 - 0.35):
            f.append(box(*xs(s, w - 0.16, w - 0.03), h - 0.05, h + 0.05, z0 - 0.02, z0 + 0.02, (0.25, 0.25, 0.27)))
        for xr in (0.32, 0.88):
            x = s * xr
            f.append(cyl(0.022, y1 - y0 + 0.04, "y", (x, (y0 + y1) / 2, z0 - 0.025), (0.40, 0.41, 0.43), 6))
            for y in (y0 + 0.07, y1 - 0.08):
                f.append(box(x - 0.05, x + 0.05, y - 0.045, y + 0.045, z0 - 0.06, z0 + 0.01, (0.40, 0.41, 0.43)))
            hx = sorted((x, x - s * 0.30))
            f.append(box(hx[0], hx[1], y0 + 0.62, y0 + 0.67, z0 - 0.06, z0 - 0.035, (0.40, 0.41, 0.43)))
            f.append(box(x - s * 0.32 - 0.03, x - s * 0.32 + 0.03, y0 + 0.56, y0 + 0.72, z0 - 0.04, z0,
                         (0.40, 0.41, 0.43)))
    f.append(box(-0.006, 0.006, y0 + 0.14, y1 - 0.16, z0 + 0.01, z0 + 0.06, RUBBER))
    f.append(box(0.62, 0.86, y0 + 1.20, y0 + 1.36, z0 - 0.004, z0, (0.70, 0.71, 0.72)))            # CSC plate
    f.append(box(0.15, 0.95, y1 - 0.46, y1 - 0.30, z0 - 0.004, z0, (0.92, 0.92, 0.92)))           # ISO code panel
    for k in range(8):
        f.append(box(0.18 + k * 0.095, 0.24 + k * 0.095, y1 - 0.43, y1 - 0.33, z0 - 0.006, z0 - 0.004, RUBBER))
    # skeletal chassis: beams, bolsters with twistlocks, no outer side rails
    cf = []
    cf += chassis(outer=False)
    for zb, d in ((z1 - 0.38, 0.30), (-4.30, 0.18), (z0 + 0.06, 0.30)):
        cf.append(box(-1.22, 1.22, FL - 0.16, FL, zb - d / 2, zb + d / 2, STEEL))
        cf.append(box(-1.0, 1.0, FL - 0.20, FL - 0.16, zb - d / 2 + 0.03, zb + d / 2 - 0.03, STEEL))
    for zb in (z1 - 0.10, z0 + 0.09, -4.30):
        for s in (1, -1):
            cf.append(box(*xs(s, 1.10, 1.24), FL - 0.10, FL, zb - 0.08, zb + 0.08, (0.35, 0.36, 0.38)))
            cf.append(box(*xs(s, 1.24, 1.27), FL - 0.07, FL - 0.03, zb - 0.02, zb + 0.02, (0.70, 0.12, 0.08)))
    f += front_details(FZ, FL - 0.30, FL - 0.06, marker_x=1.15)
    f += rear_markers(z0 - 0.06, y=y1 - 0.20, x=1.0)
    return b, f, cf


T_A, T_B, T_CY = 1.24, 1.06, 2.47       # tank cross-section half axes + centre height
T_Z0, T_Z1 = -11.42, 1.05              # cylindrical part
T_DOME = 0.30
T_MAN = [-0.2, -2.7, -5.2, -7.7, -10.2]


def tank():
    b, f = [], []
    pts = []
    for z, sc in ((T_Z1, 1.0), (T_Z0, 1.0)):
        pts += ellipse_ring(T_A, T_B, T_CY, z, sc)
    for d, sc in ((0.10, 0.95), (0.19, 0.82), (0.26, 0.60), (0.30, 0.25)):
        pts += ellipse_ring(T_A, T_B, T_CY, T_Z1 + d * T_DOME / 0.30, sc)
        pts += ellipse_ring(T_A, T_B, T_CY, T_Z0 - d * T_DOME / 0.30, sc)
    b.append(hull(pts, WHITE))
    # reinforcing / compartment bands
    for z in [T_Z1 - 0.03, T_Z0 + 0.03] + [(T_MAN[k] + T_MAN[k + 1]) / 2 for k in range(4)]:
        ring = ellipse_ring(T_A, T_B, T_CY, z - 0.05, 1.012) + ellipse_ring(T_A, T_B, T_CY, z + 0.05, 1.012)
        b.append(hull(ring, SEAM))
    top = T_CY + T_B
    # saddles onto the chassis
    for z in (0.7, -2.0, -5.0, -9.6, -11.1):
        f.append(hull([(x, y, zz) for zz in (z - 0.06, z + 0.06) for (x, y) in
                       ((-0.62, FL), (0.62, FL), (0.86, 1.64), (-0.86, 1.64), (-0.4, 1.46), (0.4, 1.46))], STEEL))
    # top: spill trough, manholes with lids and vents, walkway gratings, folding handrails
    f.append(box(-0.40, 0.40, top - 0.08, top + 0.05, T_MAN[-1] - 0.6, T_MAN[0] + 0.6, (0.55, 0.56, 0.58)))
    for z in T_MAN:
        f.append(cyl(0.26, 0.10, "y", (0, top + 0.08, z), (0.68, 0.69, 0.71), 14))
        f.append(cyl(0.28, 0.04, "y", (0, top + 0.15, z), (0.78, 0.79, 0.81), 14))
        f.append(cyl(0.06, 0.10, "y", (0.12, top + 0.21, z + 0.08), (0.20, 0.20, 0.22), 8))
    for s in (1, -1):
        f.append(box(*xs(s, 0.40, 0.66), top + 0.03, top + 0.06, T_MAN[-1] - 0.6, T_MAN[0] + 0.6, (0.62, 0.63, 0.65)))
        for z in np.arange(T_MAN[0] + 0.5, T_MAN[-1] - 0.5, -0.45):
            f.append(box(*xs(s, 0.41, 0.65), top + 0.06, top + 0.065, z - 0.015, z + 0.015, (0.38, 0.39, 0.41)))
        for z in np.linspace(T_MAN[0] + 0.5, T_MAN[-1] - 0.5, 6):
            f.append(box(*xs(s, 0.62, 0.66), top - 0.12, top + 0.03, z - 0.03, z + 0.03, STEEL))      # bracket
            f.append(box(*xs(s, 0.635, 0.655), top + 0.06, 3.96, z - 0.015, z + 0.015, (0.95, 0.75, 0.05)))
        f.append(box(*xs(s, 0.63, 0.66), 3.94, 3.97, T_MAN[-1] - 0.5, T_MAN[0] + 0.5, (0.95, 0.75, 0.05)))
        f.append(box(*xs(s, 0.635, 0.655), 3.74, 3.76, T_MAN[-1] - 0.5, T_MAN[0] + 0.5, (0.95, 0.75, 0.05)))
    # vapour recovery line along the top left
    f.append(cyl(0.05, T_Z1 - T_Z0 - 0.6, "z", (0.78, top - 0.32, (T_Z0 + T_Z1) / 2), (0.65, 0.66, 0.68), 8))
    # bottom outlets + discharge pipes to the valve cabinet on the right
    cab_z0, cab_z1 = -4.55, -2.15
    for z in T_MAN:
        f.append(cyl(0.08, 0.20, "y", (0, 1.38, z), (0.55, 0.56, 0.58), 8))
        f.append(rod((0, 1.22, z), (-0.66, 1.22, z), 0.055, (0.55, 0.56, 0.58)))
    f.append(rod((-0.66, 1.22, T_MAN[0]), (-0.66, 1.22, T_MAN[-1]), 0.06, (0.62, 0.63, 0.65), 8))
    f.append(bbox(-1.24, -0.70, 0.66, FL - 0.03, cab_z0, cab_z1, (0.70, 0.71, 0.73), r=0.03))
    for z in np.linspace(cab_z0 + 0.12, cab_z1 - 0.12, 9):
        f.append(box(-1.25, -1.24, 0.72, FL - 0.09, z - 0.02, z + 0.02, (0.52, 0.53, 0.55)))
    for k, z in enumerate(np.linspace(cab_z0 + 0.3, cab_z1 - 0.3, 5)):                              # valves
        f.append(cyl(0.065, 0.12, "x", (-1.20, 0.60, z), (0.45, 0.46, 0.48), 8))
        f.append(box(-1.27, -1.24, 0.66, 0.70, z - 0.10, z + 0.10, (0.85, 0.10, 0.08)))
    # hose tubes on the left
    for y in (1.0, 1.21):
        f.append(cyl(0.09, 2.30, "z", (1.06, y, -4.35), (0.60, 0.61, 0.63), 10))
        f.append(cyl(0.095, 0.04, "z", (1.06, y, -3.18), (0.15, 0.15, 0.16), 10))
    # front: ADR plate on a bracket, coupling panel on the chassis front, front markers
    f.append(box(-0.04, 0.04, FL, 1.60, 1.28, 1.32, STEEL))
    f.append(box(-0.20, 0.20, 1.45, 1.75, 1.32, 1.335, ADR))
    f.append(box(-0.20, 0.20, 1.594, 1.606, 1.335, 1.337, RUBBER))
    f += front_details(FZ - 0.06, FL - 0.13, FL + 0.06, marker_x=1.15)
    # rear: ladder up to the walkway, ADR plate, outline markers
    zl = RZ + 0.18
    for x in (0.42, 0.80):
        f.append(rod((x, 1.10, zl), (x, 3.92, zl), 0.022, ALU))
        f.append(rod((x, 3.40, zl), (x, 3.40, T_Z0 - 0.15), 0.02, ALU))
        f.append(rod((x, 1.75, zl), (x, 1.75, T_Z0 - 0.18), 0.02, ALU))
    for y in np.arange(1.25, 3.60, 0.30):
        f.append(rod((0.42, y, zl), (0.80, y, zl), 0.018, ALU))
    f.append(box(-0.04, 0.04, 1.06, 1.46, RZ + 0.08, RZ + 0.12, STEEL))
    f.append(box(-0.20, 0.20, 1.12, 1.42, RZ + 0.065, RZ + 0.08, ADR))
    f.append(box(-0.20, 0.20, 1.264, 1.276, RZ + 0.063, RZ + 0.065, RUBBER))
    for s in (1, -1):
        f.append(box(*xs(s, 1.02, 1.14), 1.20, 1.32, RZ + 0.06, RZ + 0.20, RUBBER))
        f.append(box(*xs(s, 1.06, 1.10), 1.06, 1.20, RZ + 0.08, RZ + 0.14, STEEL))
        f.append(box(*xs(s, 1.03, 1.13), 1.21, 1.31, RZ + 0.055, RZ + 0.06, "tail"))
    return b, f, chassis(outer=False, right=None, rails_right=-4.65)


# --- legs + wheel ---------------------------------------------------------------------------------

def legs():
    p = []
    for s in (1, -1):
        p.append(box(*xs(s, 0.85, 0.95), 0.10, 0.95, LEG_Z - 0.05, LEG_Z + 0.05, (0.28, 0.28, 0.30)))
        p.append(hull([(x, y, z) for (y, hw) in ((0.0, 0.16), (0.04, 0.16), (0.11, 0.07))
                       for x in (s * 0.90 - hw, s * 0.90 + hw) for z in (LEG_Z - hw, LEG_Z + hw)], STEEL))
        p.append(box(*xs(s, 0.84, 0.96), 0.10, 0.16, LEG_Z - 0.06, LEG_Z + 0.06, STEEL))
    return trimesh.util.concatenate(p)


def write_scene(name, nodes):
    sc = trimesh.Scene()
    tris = 0
    for node, parts in nodes:
        m = trimesh.util.concatenate([q for q in parts if q is not None])
        sc.add_geometry(m, node_name=node, geom_name=f"{name}_{node}")
        tris += len(m.faces)
    path = os.path.join(OUT, f"{name}.glb")
    sc.export(path, include_normals=True)    # flat normals (Godot would smooth shallow angles)
    print(f"wrote {os.path.normpath(path)}  ({tris} tris)")
    return tris


def main():
    os.makedirs(OUT, exist_ok=True)
    for name, fn in (("box", dry_box), ("curtain", curtain), ("reefer", reefer), ("container", container),
                     ("tank", tank)):
        b, f, ch = fn()
        write_scene(f"trailer_{name}", (("Body", b), ("Frame", f + ch)))
    write_scene("trailer_legs", (("Legs", [legs()]),))
    write_scene("trailer_wheel", (("Wheel", [kit.wheel(WR, 0.30, sections=16, studs=10)]),))


if __name__ == "__main__":
    main()
