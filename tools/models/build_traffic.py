"""
Builds the AI traffic vehicles as flat-shaded, vertex-coloured .glb files in assets/models/traffic/.
Generic shapes only (no real brands or badges). Shapes come from tools/models/kit.py.

Every model has two mesh nodes:
  "Paint" - body panels in white (1, 1, 1) / light greys; the game tints them per vehicle
            (material albedo = colour, vertex colour multiplied in).
  "Fixed" - glass, tyres, rims, lights, trim, chassis: drawn with the shared LowPoly material.

Conventions (as scripts/traffic/traffic_vehicle.gd): +Y up, +Z forward, +X = left side,
origin on the road at the middle of the vehicle's collision box (between the axles).
  cars 1.8 x 1.45 x 4.5, van 2.0 x 2.4 x 5.6, rigid 2.5 x 3.5 x 9.5,
  semi tractor 2.55 x 6.4 (kingpin 1.3 behind its middle), trailer 2.55 x 4.0 x 13.6
  (origin at its middle, kingpin 1.6 behind the front, middle axle 7.6 behind the kingpin).

Run:  python tools/models/build_traffic.py
"""
import math
import os
import sys

import numpy as np
import trimesh

sys.path.insert(0, os.path.dirname(__file__))
import kit  # noqa: E402
from kit import bbox, box, cyl, hull, prism  # noqa: E402

OUT = os.path.join(os.path.dirname(__file__), "..", "..", "assets", "models", "traffic")

P = (1.0, 1.0, 1.0)               # paint (tinted in game)
P2 = (0.80, 0.80, 0.80)           # paint, darker shade (door gaps, panels in shadow)
TRIM = (0.15, 0.15, 0.16)
PLATE = (0.96, 0.78, 0.10)        # Dutch yellow number plate
WHITE_BOX = (0.93, 0.93, 0.91)


class Parts:
    """Collects paint and fixed parts of one model."""

    def __init__(self):
        self.paint = []
        self.fixed = []

    def add(self, m):
        if m is None:
            return
        if isinstance(m, (list, tuple)):
            for x in m:
                self.add(x)
            return
        (self.paint if getattr(m, "_paint", False) else self.fixed).append(m)

    def meshes(self):
        return (trimesh.util.concatenate(self.paint) if self.paint else None,
                trimesh.util.concatenate(self.fixed))


def pt(m):
    """Mark a mesh as a paint part."""
    if m is None:
        return None
    m._paint = True
    return m


def sx(a, b):
    return tuple(sorted((a, b)))


# ---------------------------------------------------------------- geometry helpers

def clip(poly, axis, value, keep_above):
    """Sutherland-Hodgman: clip a convex (z, y) polygon to one side of z/y = value."""
    out = []
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        ina = (a[axis] >= value) if keep_above else (a[axis] <= value)
        inb = (b[axis] >= value) if keep_above else (b[axis] <= value)
        if ina:
            out.append(a)
        if ina != inb:
            t = (value - a[axis]) / (b[axis] - a[axis])
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


def clip_box(poly, z0=-1e9, z1=1e9, y0=-1e9, y1=1e9):
    p = list(poly)
    for axis, v, above in ((0, z0, True), (0, z1, False), (1, y0, True), (1, y1, False)):
        if len(p) < 3:
            return []
        p = clip(p, axis, v, above)
    return p


def z_at(poly, y, front=True):
    """Front-most (or rear-most) z of the profile at height y."""
    band = clip_box(poly, y0=y - 0.005, y1=y + 0.005)
    zs = [q[0] for q in band]
    return max(zs) if front else min(zs)


def prism_c(profile, x0, x1, colour, bevel=0.0):
    if len(profile) < 3:
        return None
    return prism(profile, x0, x1, colour, bevel)


def side_panel(poly_zy, x, s, t, colour):
    """Thin plate on a side face at x (outwards = s) with outline poly in (z, y)."""
    return hull([(x + s * d, y, z) for z, y in poly_zy for d in (0.0, t)], colour)


def slant(z0, y0, z1, y1, xa, xb, out, colour, xb_top=None):
    """Plate on a sloped face between (z0, y0) and (z1, y1), out = thickness along the outward normal
    (normal towards +z for a windscreen when going up/back). xb_top narrows it at the top edge."""
    n = np.array([y1 - y0, -(z1 - z0)])
    n = n / np.linalg.norm(n) * out
    pts = []
    for (z, y), x in (((z0, y0), xa), ((z1, y1), xa if xb_top is None else xb_top)):
        for xx in (-x, x):
            pts += [(xx, y, z), (xx, y + n[1], z + n[0])]
    return hull(pts, colour)


def arc_segments(zc, yc, r_in, r_out, x0, x1, colour, a0=0, a1=180, n=6):
    parts = []
    angs = np.radians(np.linspace(a0, a1, n + 1))
    for i in range(n):
        pts = []
        for a in (angs[i], angs[i + 1]):
            for r in (r_in, r_out):
                pts += [(x0, yc + math.sin(a) * r, zc + math.cos(a) * r), (x1, yc + math.sin(a) * r, zc + math.cos(a) * r)]
        parts.append(hull(pts, colour))
    return parts


def arch_fill(zc, yc, R, ytop, x0, x1, colour, n=5):
    """Panel pieces between a wheel arch (radius R around (zc, yc)) and the line y = ytop above it."""
    parts = []
    angs = np.radians(np.linspace(0, 180, n + 1))
    for i in range(n):
        pts = []
        for a in (angs[i], angs[i + 1]):
            z, y = zc + math.cos(a) * R, yc + math.sin(a) * R
            pts += [(x0, y, z), (x1, y, z), (x0, ytop, z), (x1, ytop, z)]
        parts.append(hull(pts, colour))
    return parts


def light_wheel(r, w, sections=10, rim="rim", s=1, rim_r=0.62, hub=True):
    """Light wheel (~11 x sections tris): tyre ring with chamfered shoulders, a dished rim face on the
    outer side (s = +1 left) and a dark disc closing the inner side."""
    h = w / 2
    n = sections
    a = np.linspace(0, 2 * np.pi, n, endpoint=False) + np.pi / n
    ring = lambda rad, x: [(x, rad * np.cos(t), rad * np.sin(t)) for t in a]
    xo = s * h                                   # outer face
    prof = [(r * rim_r, -h), (r * 0.94, -h), (r, -h * 0.6), (r, h * 0.6), (r * 0.94, h), (r * rim_r, h)]
    V, F, C = [], [], []

    def add(verts, faces, col):
        o = len(V)
        V.extend(verts)
        F.extend([(o + i, o + j, o + k) for i, j, k in faces])
        C.extend([col] * len(faces))

    tv = []
    for rad, x in prof:
        tv += ring(rad, x)
    tf = []
    for i in range(len(prof) - 1):
        for j in range(n):
            a0, a1 = i * n + j, i * n + (j + 1) % n
            tf += [(a0, a0 + n, a1 + n), (a0, a1 + n, a1)]
    add(tv, tf, "tyre")
    # rim: outer ring (flat, slightly recessed) + centre cone
    x1 = xo - s * 0.015
    rv = ring(r * rim_r, xo) + ring(r * rim_r * 0.55, x1) + [(x1 - s * 0.02, 0, 0)]
    rf = []
    for j in range(n):
        j1 = (j + 1) % n
        rf += [(j, n + j, n + j1), (j, n + j1, j1)]
    add(rv, rf, rim)
    add(rv, [(n + j, 2 * n, n + (j + 1) % n) for j in range(n)], "hub" if hub else rim)
    # inner side
    iv = ring(r * rim_r, -xo) + [(-xo, 0, 0)]
    add(iv, [(j, n, (j + 1) % n) for j in range(n)], "hub")
    V = np.array(V)
    m = trimesh.Trimesh(V, np.array(F), process=False)
    # orient faces outwards (away from the wheel axis / to the sides)
    cen = m.triangles_center
    nrm = m.face_normals
    out = np.c_[cen[:, 0] * 4, cen[:, 1], cen[:, 2]]
    flip = (nrm * out).sum(axis=1) < 0
    f = m.faces.copy()
    f[flip] = f[flip][:, ::-1]
    m = trimesh.Trimesh(V, f, process=False)
    m.unmerge_vertices()
    cols = np.repeat(np.array([[*kit.rgb(c), 1.0] for c in C]) * 255, 3, axis=0).astype(np.uint8)
    m.visual = trimesh.visual.ColorVisuals(m, vertex_colors=cols)
    return m


def place(m, pos):
    m = m.copy()
    m.apply_translation(pos)
    return m


def wheels(axles, r, w, xc, sections=10, rim="rim", rim_r=0.62):
    """axles = [z, ...]; wheel centres at (+-xc, r, z)."""
    out = []
    for s in (1, -1):
        wm = light_wheel(r, w, sections, rim, s, rim_r)
        for z in axles:
            out.append(place(wm, (s * xc, r, z)))
    return out


# ---------------------------------------------------------------- cars

def car(style):
    """Parametric car. style: dict with dimensions, see CAR_STYLES."""
    q = Parts()
    L, W = style["L"], style["W"]
    hl, hw = L / 2, W / 2
    r = style["wr"]
    fa, ra = style["fa"], style["ra"]
    yb = style["belt"]                 # belt line (window bottom)
    yr = style["roof"]
    ybot = style["bottom"]             # body bottom
    ra_r = r + 0.05                    # arch radius
    atop = r + ra_r + 0.04             # top of the arches (lower/upper body split)
    prof = style["profile"]           # convex side profile (z, y) of the lower body (up to the belt)
    bev = 0.07

    # upper body (above the arches) over the full length
    q.add(pt(prism_c(clip_box(prof, y0=atop), -hw, hw, P, bevel=bev)))
    # lower body pieces between the wheel openings
    cuts = [(-9, ra - ra_r), (ra + ra_r, fa - ra_r), (fa + ra_r, 9)]
    for z0, z1 in cuts:
        q.add(pt(prism_c(clip_box(prof, z0=z0, z1=z1, y1=atop + 0.02), -hw, hw, P, bevel=0.04)))
    # arches: panel fill above each opening, dark well behind, black lip
    for zc in (fa, ra):
        for s in (1, -1):
            x0, x1 = sx(s * (hw - 0.10), s * (hw - 0.012))
            q.add([pt(m) for m in arch_fill(zc, r, ra_r, atop + 0.02, x0, x1, P, n=4)])
            lip = style.get("cladding", False)
            a0, a1 = sx(s * (hw - 0.10), s * (hw + (0.02 if lip else 0.0)))
            q.add(arc_segments(zc, r, ra_r - 0.01, ra_r + (0.07 if lip else 0.025), a0, a1, TRIM, -8 if lip else 0,
                               188 if lip else 180, 4))
        q.add(box(-(hw - 0.12), hw - 0.12, ybot + 0.02, atop, zc - ra_r, zc + ra_r, "black"))
    # underbody
    q.add(box(-(hw - 0.15), hw - 0.15, ybot - 0.08, ybot + 0.05, ra, fa, "chassis"))
    if style.get("cladding"):          # SUV: black sill cladding
        for s in (1, -1):
            q.add(box(*sx(s * (hw - 0.04), s * (hw + 0.012)), ybot, ybot + 0.14, ra + ra_r, fa - ra_r, TRIM))

    # greenhouse: glass hull, roof + pillars in paint
    zb0, zb1 = style["belt_z"]         # belt line rear / front (windscreen base)
    zr0, zr1 = style["roof_z"]         # roof rear / front
    tb, tr = hw - 0.05, hw - 0.05 - style.get("tumble", 0.10)
    q.add(hull([(x, yb - 0.02, z) for z in (zb0, zb1) for x in (-tb, tb)] +
               [(x, yr, z) for z in (zr0, zr1) for x in (-tr, tr)], "glass"))
    roof = hull([(x, y, z) for z in (zr0 - 0.02, zr1 + 0.01) for x in (-(tr + 0.02), tr + 0.02)
                 for y in (yr - 0.03, yr + 0.035)], P)
    q.add(pt(roof))

    def pillar(zb, zr, wb, wr_, s, colour=P):
        x0, x1 = s * (tb + 0.005), s * (tr + 0.005)
        pts = []
        for (z, y, x) in ((zb, yb - 0.01, x0), (zr, yr - 0.01, x1)):
            for dz in (-wb / 2, wb / 2) if (z == zb) else (-wr_ / 2, wr_ / 2):
                for d in (0.0, 0.03):
                    pts.append((x + s * d, y, z + dz))
        return pt(hull(pts, colour))

    for s in (1, -1):
        q.add(pillar(zb1 - 0.04, zr1 + 0.02, 0.10, 0.08, s))                   # A
        zB = style["b_z"]
        q.add(pillar(zB, zB - 0.06, 0.09, 0.09, s))                            # B
        cw = style.get("c_w", (0.30, 0.22))
        q.add(pillar(zb0 + cw[0] / 2, zr0 + cw[1] / 2 - 0.02, cw[0], cw[1], s))  # C / D
        if style.get("d_z") is not None:
            zD = style["d_z"]
            q.add(pillar(zD, zD - 0.10, 0.08, 0.08, s))
        # mirror on the door, ahead of the A pillar base
        mz = zb1 - 0.12
        q.add(pt(box(*sx(s * (hw - 0.02), s * (hw + 0.17)), yb - 0.02, yb + 0.12, mz - 0.10, mz + 0.02, P)))
        q.add(box(*sx(s * (hw + 0.02), s * (hw + 0.16)), yb, yb + 0.10, mz - 0.105, mz - 0.10, "glass"))
        # door handles + gaps
        for zz in ([zB + 0.25, zB - 0.65] if style.get("doors", 4) == 4 else [zB - 0.15]):
            q.add(box(*sx(s * hw, s * (hw + 0.012)), yb - 0.12, yb - 0.09, zz - 0.07, zz + 0.07, TRIM))
        q.add(pt(box(*sx(s * (hw - 0.01), s * (hw + 0.004)), ybot + 0.12, yb - 0.02, zB - 0.01, zB + 0.01, P2)))
        # side indicator repeater
        q.add(box(*sx(s * hw, s * (hw + 0.01)), atop - 0.02, atop + 0.03, fa + ra_r + 0.05, fa + ra_r + 0.14, "amber"))

    # front: lights, grille, bumper intake, plate
    yl = style["lamp_y"]
    zf = z_at(prof, yl, True)
    for s in (1, -1):
        a, b = sx(s * (hw - 0.08), s * (hw - 0.42))
        q.add(box(a, b, yl - 0.055, yl + 0.065, zf - 0.08, zf + 0.012, "light"))
        c0, c1 = sx(s * (hw - 0.10), s * (hw - 0.22))
        zl = z_at(prof, ybot + 0.18, True)
        q.add(box(c0, c1, ybot + 0.14, ybot + 0.20, zl - 0.03, zl + 0.008, "plastic"))     # fog lamp recess
    zg = z_at(prof, yl - 0.04, True)
    q.add(box(-(hw - 0.46), hw - 0.46, yl - 0.08, yl + 0.05, zg - 0.06, zg + 0.008, "black"))
    zi = z_at(prof, ybot + 0.17, True)
    q.add(box(-(hw - 0.35), hw - 0.35, ybot + 0.08, ybot + 0.26, zi - 0.06, zi + 0.01, TRIM))
    zp = z_at(prof, ybot + 0.32, True)
    q.add(box(-0.26, 0.26, ybot + 0.28, ybot + 0.39, zp - 0.02, zp + 0.012, PLATE))
    # rear: lights, plate, bumper
    yt = style["tail_y"]
    zt = z_at(prof, yt, False)
    for s in (1, -1):
        a, b = sx(s * (hw - 0.04), s * (hw - 0.38))
        q.add(box(a, b, yt - 0.06, yt + 0.07, zt - 0.012, zt + 0.08, "tail"))
        a, b = sx(s * (hw - 0.10), s * (hw - 0.20))
        zr_ = z_at(prof, ybot + 0.16, False)
        q.add(box(a, b, ybot + 0.13, ybot + 0.18, zr_ - 0.008, zr_ + 0.03, "reflector"))
    zq = z_at(prof, ybot + 0.45, False)
    q.add(box(-0.26, 0.26, ybot + 0.40, ybot + 0.51, zq - 0.012, zq + 0.02, PLATE))
    zr2 = z_at(prof, ybot + 0.08, False)
    q.add(box(-(hw - 0.10), hw - 0.10, ybot - 0.02, ybot + 0.12, zr2 - 0.02, zr2 + 0.10, TRIM))
    if style.get("roof_rails"):
        for s in (1, -1):
            q.add(box(*sx(s * (tr - 0.10), s * (tr - 0.04)), yr + 0.035, yr + 0.07, zr0 + 0.05, zr1 - 0.10, "alu"))
    if style.get("spoiler"):
        q.add(pt(box(-(tr - 0.02), tr - 0.02, yr - 0.02, yr + 0.05, zr0 - 0.10, zr0 + 0.05, P)))
    # wheels
    q.add(wheels([fa, ra], r, style.get("ww", 0.21), hw - 0.11, 9, style.get("rim", "rim"), 0.64))
    return q


CAR_STYLES = {
    # hatchback, 4.2 m
    "car_hatch": dict(
        L=4.2, W=1.78, wr=0.31, fa=1.33, ra=-1.27, bottom=0.17, belt=0.93, roof=1.45,
        profile=[(-2.08, 0.17), (2.02, 0.17), (2.10, 0.33), (2.10, 0.60), (2.04, 0.72), (1.90, 0.78),
                 (0.85, 0.92), (-1.95, 0.95), (-2.06, 0.90), (-2.10, 0.55)],
        belt_z=(-1.98, 0.80), roof_z=(-1.72, -0.02), b_z=-0.32, c_w=(0.40, 0.26), lamp_y=0.70, tail_y=0.86,
        tumble=0.11, spoiler=True),
    # estate, 4.5 m, long roof with rails
    "car_estate": dict(
        L=4.5, W=1.80, wr=0.31, fa=1.42, ra=-1.30, bottom=0.17, belt=0.93, roof=1.43,
        profile=[(-2.20, 0.17), (2.16, 0.17), (2.25, 0.32), (2.25, 0.58), (2.18, 0.69), (2.02, 0.74),
                 (0.95, 0.91), (-2.12, 0.95), (-2.21, 0.88), (-2.25, 0.52)],
        belt_z=(-2.15, 0.90), roof_z=(-2.05, 0.05), b_z=-0.32, d_z=-1.42, c_w=(0.16, 0.14), lamp_y=0.67,
        tail_y=0.82, tumble=0.10, roof_rails=True),
    # SUV / crossover, 4.45 m, higher, black cladding
    "car_suv": dict(
        L=4.45, W=1.84, wr=0.35, fa=1.36, ra=-1.30, bottom=0.25, belt=1.08, roof=1.64,
        profile=[(-2.18, 0.25), (2.14, 0.25), (2.22, 0.42), (2.22, 0.75), (2.14, 0.88), (1.95, 0.94),
                 (0.95, 1.06), (-2.10, 1.10), (-2.20, 1.02), (-2.22, 0.62)],
        belt_z=(-2.08, 0.92), roof_z=(-1.95, 0.02), b_z=-0.32, c_w=(0.42, 0.30), lamp_y=0.84, tail_y=0.99,
        tumble=0.11, cladding=True, roof_rails=True, spoiler=True, ww=0.24, rim="alu"),
    # small city car, 3.6 m, tall, short nose
    "car_city": dict(
        L=3.6, W=1.66, wr=0.29, fa=1.17, ra=-1.17, bottom=0.16, belt=0.92, roof=1.50,
        profile=[(-1.76, 0.16), (1.72, 0.16), (1.80, 0.32), (1.80, 0.58), (1.72, 0.70), (1.55, 0.77),
                 (0.98, 0.90), (-1.70, 0.94), (-1.78, 0.88), (-1.80, 0.52)],
        belt_z=(-1.72, 0.92), roof_z=(-1.60, 0.20), b_z=-0.22, c_w=(0.30, 0.22), lamp_y=0.70, tail_y=0.85,
        tumble=0.09, doors=2, ww=0.18),
}


# ---------------------------------------------------------------- van

def van():
    q = Parts()
    L, W = 5.6, 2.0
    hl, hw = L / 2, W / 2
    r, fa, ra = 0.35, 1.95, -1.75
    ybot = 0.22
    # cab + load box, and the short bonnet in front of the windscreen (two convex profiles)
    profs = [[(-2.80, 0.22), (1.92, 0.22), (1.92, 1.22), (1.22, 2.18), (1.00, 2.40), (-2.76, 2.42), (-2.80, 2.36)],
             [(1.60, 0.22), (2.72, 0.22), (2.80, 0.40), (2.80, 0.72), (2.70, 0.95), (2.52, 1.08), (1.92, 1.225),
              (1.60, 1.225)]]
    ra_r = r + 0.06
    atop = r + ra_r + 0.05
    for prof in profs:
        q.add(pt(prism_c(clip_box(prof, y0=atop), -hw, hw, P, bevel=0.08)))
        for z0, z1 in [(-9, ra - ra_r), (ra + ra_r, fa - ra_r), (fa + ra_r, 9)]:
            q.add(pt(prism_c(clip_box(prof, z0=z0, z1=z1, y1=atop + 0.02), -hw, hw, P, bevel=0.04)))
    for zc in (fa, ra):
        for s in (1, -1):
            x0, x1 = sx(s * (hw - 0.10), s * (hw - 0.012))
            q.add([pt(m) for m in arch_fill(zc, r, ra_r, atop + 0.02, x0, x1, P, n=4)])
            a0, a1 = sx(s * (hw - 0.10), s * (hw + 0.015))
            q.add(arc_segments(zc, r, ra_r - 0.01, ra_r + 0.06, a0, a1, TRIM, -6, 186, 4))
        q.add(box(-(hw - 0.12), hw - 0.12, ybot + 0.02, atop, zc - ra_r, zc + ra_r, "black"))
    q.add(box(-(hw - 0.15), hw - 0.15, ybot - 0.06, ybot + 0.05, ra, fa, "chassis"))
    # windscreen + frame
    q.add(slant(1.90, 1.24, 1.21, 2.16, hw - 0.08, 0, 0.012, "black"))
    q.add(slant(1.88, 1.28, 1.24, 2.12, hw - 0.13, 0, 0.02, "glass"))
    for s in (1, -1):
        x = s * hw
        # cab door window (front edge follows the A pillar)
        q.add(side_panel([(1.84, 1.30), (1.30, 2.08), (0.55, 2.08), (0.55, 1.30)], x - s * 0.01, s, 0.02, "glass"))
        # sliding door line + rail, cab door gap, handles
        for z in (0.45, 0.40 - 1.25):
            q.add(pt(box(*sx(x - s * 0.01, x + s * 0.006), ybot + 0.15, 2.22, z - 0.012, z + 0.012, P2)))
        q.add(pt(box(*sx(x - s * 0.01, x + s * 0.006), ybot + 0.15, 1.20, 1.88 - 0.012, 1.88 + 0.012, P2)))
        q.add(box(*sx(x, x + s * 0.02), 1.88, 1.91, -0.85, 0.40, TRIM))
        for z in (0.62, 0.30):
            q.add(box(*sx(x, x + s * 0.025), 1.12, 1.16, z - 0.08, z + 0.08, TRIM))
        # rubbing strip + side marker
        q.add(box(*sx(x - s * 0.01, x + s * 0.025), 0.78, 0.86, ra + ra_r + 0.05, fa - ra_r - 0.05, TRIM))
        q.add(box(*sx(x, x + s * 0.012), 0.95, 1.00, -2.0, -1.9, "amber"))
        # mirror on an arm
        q.add(box(*sx(x - s * 0.02, x + s * 0.12), 1.55, 1.60, 1.72, 1.80, TRIM))
        q.add(box(*sx(x + s * 0.10, x + s * 0.25), 1.40, 1.78, 1.70, 1.82, TRIM))
        q.add(box(*sx(x + s * 0.11, x + s * 0.24), 1.43, 1.75, 1.695, 1.70, "glass"))
        # front lamps on the hood corners, tail light columns on the rear corners
        q.add(box(*sx(s * (hw - 0.06), s * (hw - 0.42)), 0.90, 1.05, 2.62, 2.73, "light"))
        q.add(box(*sx(s * (hw - 0.03), s * (hw - 0.16)), 0.75, 1.40, -2.83, -2.78, "tail"))
        q.add(box(*sx(s * (hw - 0.05), s * (hw - 0.14)), 1.05, 1.13, -2.84, -2.82, "amber"))
    # grille, bumpers, plates
    q.add(box(-(hw - 0.44), hw - 0.44, 0.78, 1.02, 2.70, 2.775, "black"))
    q.add(bbox(-(hw - 0.02), hw - 0.02, ybot - 0.02, 0.60, 2.66, 2.85, TRIM, r=0.05))
    q.add(box(-0.26, 0.26, 0.36, 0.47, 2.85, 2.86, PLATE))
    q.add(bbox(-(hw - 0.02), hw - 0.02, ybot - 0.02, 0.50, -2.86, -2.70, TRIM, r=0.04))
    q.add(box(-0.26, 0.26, 0.55, 0.66, -2.815, -2.80, PLATE))
    # rear doors: split line, handle, high brake light, two small windows
    q.add(pt(box(-0.012, 0.012, 0.70, 2.30, -2.815, -2.79, P2)))
    q.add(box(0.03, 0.18, 1.30, 1.34, -2.82, -2.80, TRIM))
    for s in (1, -1):
        q.add(box(*sx(s * 0.08, s * 0.82), 1.70, 2.20, -2.815, -2.80, "glass"))
    q.add(box(-0.20, 0.20, 2.30, 2.35, -2.80, -2.76, "tail"))
    q.add(wheels([fa, ra], r, 0.23, hw - 0.12, 9, "alu", 0.60))
    return q


# ---------------------------------------------------------------- trucks (shared parts)

def fender(q, zc, yc, s, xo, xi, a0=0, a1=180, colour=TRIM, n=6, r_in=0.56, r_out=0.63):
    q.add(arc_segments(zc, yc, r_in, r_out, *sx(xo, xi), colour, a0, a1, n))


def truck_rear_lights(q, z, y, hw, bar=True):
    if bar:
        q.add(bbox(-(hw - 0.05), hw - 0.05, y - 0.11, y + 0.11, z, z + 0.12, "black", r=0.02))
    for s in (1, -1):
        for x, c in ((hw - 0.55, "amber"), (hw - 0.38, "tail"), (hw - 0.20, "light")):
            q.add(bbox(*sx(s * (x - 0.075), s * (x + 0.075)), y - 0.07, y + 0.07, z - 0.025, z + 0.01, c, r=0.01))
        q.add(box(*sx(s * (hw - 0.95), s * (hw - 0.80)), y - 0.05, y + 0.05, z - 0.02, z, "reflector"))


def underrun_rear(q, z, hw, y=0.50):
    q.add(box(-(hw - 0.15), hw - 0.15, y - 0.08, y + 0.08, z - 0.06, z + 0.06, "alu"))
    for s in (1, -1):
        q.add(box(*sx(s * 0.60, s * 0.70), y, 1.10, z, z + 0.25, "chassis"))


def side_guard(q, z0, z1, hw, ys=(0.60, 0.88)):
    for s in (1, -1):
        for y in ys:
            q.add(box(*sx(s * (hw - 0.07), s * (hw - 0.02)), y - 0.05, y + 0.05, z0, z1, "alu"))
        for z in np.linspace(z0 + 0.1, z1 - 0.1, 3):
            q.add(box(*sx(s * (hw - 0.20), s * (hw - 0.07)), ys[0] - 0.05, ys[1] + 0.1, z - 0.04, z + 0.04, "chassis"))


def cab_mirrors(q, zf, ym, hw):
    for s in (1, -1):
        q.add(bbox(*sx(s * (hw - 0.05), s * (hw + 0.22)), ym + 0.55, ym + 0.60, zf - 0.16, zf - 0.10, "black", r=0.01))
        q.add(bbox(*sx(s * (hw + 0.12), s * (hw + 0.25)), ym, ym + 0.62, zf - 0.14, zf - 0.03, "black", r=0.03))
        q.add(box(*sx(s * (hw + 0.135), s * (hw + 0.235)), ym + 0.05, ym + 0.58, zf - 0.145, zf - 0.14, "glass"))
        q.add(bbox(*sx(s * (hw + 0.12), s * (hw + 0.25)), ym - 0.30, ym - 0.06, zf - 0.13, zf - 0.04, "black", r=0.03))


# ---------------------------------------------------------------- rigid distribution truck

def rigid():
    q = Parts()
    hw = 1.25
    r, fa, ra = 0.48, 3.30, -1.85
    CZ0, CZ1 = 2.55, 4.62
    # cab: compact day cab, flat front, slight slant up top
    prof = [(CZ0, 1.20), (CZ1, 1.20), (CZ1 + 0.03, 1.95), (CZ1, 2.02), (4.45, 2.92), (4.30, 3.08), (CZ0, 3.08)]
    q.add(pt(prism(prof, -hw, hw, P, bevel=0.10)))
    # roof deflector up to the box height
    q.add(pt(prism([(CZ0 + 0.05, 3.06), (4.25, 3.06), (3.85, 3.30), (CZ0 + 0.05, 3.46)], -1.18, 1.18, P, bevel=0.06)))
    q.add(slant(CZ1 + 0.005, 2.00, 4.455, 2.90, 1.18, 0, 0.012, "black"))
    q.add(slant(CZ1 + 0.01, 2.06, 4.465, 2.85, 1.10, 0, 0.018, "glass"))
    q.add(hull([(x, y, z) for x in (-1.15, 1.15) for (z, y) in ((4.30, 3.05), (4.52, 3.01), (4.52, 2.96), (4.30, 2.98))],
               "black"))   # sun visor
    for s in (1, -1):
        x = s * hw
        q.add(side_panel([(3.40, 2.02), (4.55, 2.02), (4.40, 2.88), (3.40, 2.88)], x - s * 0.01, s, 0.022, "black"))
        q.add(side_panel([(3.46, 2.07), (4.48, 2.07), (4.35, 2.83), (3.46, 2.83)], x - s * 0.005, s, 0.03, "glass"))
        q.add(pt(box(*sx(x - s * 0.005, x + s * 0.008), 1.25, 2.90, 3.34, 3.36, P2)))
        q.add(box(*sx(x, x + s * 0.03), 1.90, 1.94, 3.45, 3.62, "chrome"))
        # steps + front fender
        q.add(bbox(*sx(s * (hw - 0.25), s * (hw + 0.01)), 0.55, 0.62, 3.95, 4.45, "alu", r=0.01))
        fender(q, fa, r + 0.04, s, s * (hw + 0.005), s * (hw - 0.22), 0, 180, TRIM, 6)
        q.add(pt(bbox(*sx(s * (hw - 0.22), s * hw), 0.70, 1.22, 3.92, CZ1 - 0.02, P, r=0.04)))
        q.add(box(*sx(s * hw, s * (hw + 0.01)), 1.30, 1.40, 4.20, 4.40, "amber"))
    cab_mirrors(q, 4.60, 2.25, hw)
    # grille + bumper with lamps
    q.add(bbox(-0.85, 0.85, 1.28, 1.92, CZ1 - 0.02, CZ1 + 0.06, TRIM, r=0.03))
    for y in np.linspace(1.40, 1.82, 4):
        q.add(box(-0.80, 0.80, y - 0.03, y + 0.03, CZ1 + 0.05, CZ1 + 0.08, "plastic"))
    q.add(bbox(-hw, hw, 0.42, 1.24, 4.42, 4.75, TRIM, r=0.08))
    for s in (1, -1):
        q.add(bbox(*sx(s * 0.62, s * 1.10), 0.92, 1.14, 4.70, 4.765, "light", r=0.02))
        q.add(bbox(*sx(s * 0.80, s * 1.02), 0.58, 0.70, 4.70, 4.76, "light", r=0.015))
    q.add(box(-0.26, 0.26, 0.62, 0.74, 4.75, 4.76, PLATE))
    # chassis
    for s in (1, -1):
        q.add(box(*sx(s * 0.38, s * 0.50), 0.70, 1.00, -4.55, 4.40, "chassis"))
    for z in (-4.0, -1.2, 1.2, 2.6):
        q.add(box(-0.38, 0.38, 0.78, 0.92, z - 0.06, z + 0.06, "chassis"))
    # box body (white, fixed) on a subframe
    BZ0, BZ1 = -4.72, 2.45
    q.add(box(-1.15, 1.15, 1.00, 1.15, BZ0 + 0.1, BZ1 - 0.05, "chassis"))
    q.add(bbox(-hw, hw, 1.15, 3.50, BZ0, BZ1, WHITE_BOX, r=0.04))
    for s in (1, -1):
        for z in (BZ0, BZ1 - 0.06):     # corner posts
            q.add(box(*sx(s * (hw - 0.06), s * (hw + 0.012)), 1.15, 3.50, z, z + 0.07, "alu"))
        q.add(box(*sx(s * (hw - 0.06), s * (hw + 0.012)), 3.42, 3.51, BZ0, BZ1, "alu"))
        q.add(box(*sx(s * (hw - 0.06), s * (hw + 0.015)), 1.13, 1.26, BZ0, BZ1, "alu"))
        # side marker lamps
        for z in (-3.6, -0.8, 1.6):
            q.add(box(*sx(s * hw, s * (hw + 0.02)), 1.30, 1.36, z - 0.05, z + 0.05, "amber"))
    # coloured stripe along the box in paint (so the company colour shows on the body too)
    for s in (1, -1):
        q.add(pt(box(*sx(s * (hw - 0.01), s * (hw + 0.006)), 1.45, 1.75, BZ0 + 0.2, BZ1 - 0.2, P)))
    # rear doors, hinges, lock bars
    q.add(box(-0.01, 0.01, 1.25, 3.40, BZ0 - 0.012, BZ0, "alu"))
    for x in (-1.0, -0.45, 0.45, 1.0):
        q.add(box(x - 0.025, x + 0.025, 1.30, 3.35, BZ0 - 0.04, BZ0, "chrome"))
    # column tail lift folded up against the doors (lower part)
    for s in (1, -1):
        q.add(box(*sx(s * 1.08, s * 1.20), 0.30, 1.55, BZ0 - 0.18, BZ0 - 0.02, "chassis"))
    q.add(bbox(-1.08, 1.08, 0.40, 1.55, BZ0 - 0.13, BZ0 - 0.06, "alu", r=0.02))
    for y in (0.60, 0.85, 1.10, 1.35):
        q.add(box(-1.05, 1.05, y - 0.012, y + 0.012, BZ0 - 0.14, BZ0 - 0.13, "chrome"))
    truck_rear_lights(q, BZ0 - 0.25, 0.30, hw, bar=False)
    q.add(box(-1.10, 1.10, 0.24, 0.40, BZ0 - 0.30, BZ0 - 0.18, "alu"))
    q.add(box(-0.26, 0.26, 0.46, 0.57, BZ0 - 0.19, BZ0 - 0.18, PLATE))
    # side skirts between the axles (paint panels) + rear mudguards
    for s in (1, -1):
        q.add(pt(bbox(*sx(s * (hw - 0.05), s * (hw - 0.01)), 0.45, 1.12, ra + 0.62, fa - 0.62, P2, r=0.02)))
        fender(q, ra, r + 0.04, s, s * (hw - 0.02), s * (hw - 0.60), 15, 165, "black", 5, 0.53, 0.58)
        q.add(box(*sx(s * (hw - 0.02), s * (hw - 0.60)), 0.18, 0.75, ra - 0.62, ra - 0.60, "black"))
    # tanks behind the skirts are hidden; exhaust tip
    q.add(cyl(0.05, 0.20, "y", (-0.95, 0.35, 0.6), "chrome", 6))
    q.add(wheels([fa], r, 0.32, hw - 0.20, 12, "rim", 0.66))
    q.add(wheels([ra], r, 0.58, hw - 0.33, 12, "rim", 0.66))
    return q


# ---------------------------------------------------------------- semi tractors

FA_T, RA_T = 1.85, -1.95      # tractor axles (6.4 m tractor, origin at its middle)
R_T = 0.52


def tractor_chassis(q, hw, cz0):
    for s in (1, -1):
        q.add(box(*sx(s * 0.38, s * 0.50), 0.72, 1.02, -3.15, 2.80, "chassis"))
    for z in (-2.9, -1.2, 0.4):
        q.add(box(-0.38, 0.38, 0.80, 0.95, z - 0.06, z + 0.06, "chassis"))
    # fifth wheel (kingpin 1.3 behind the middle)
    q.add(bbox(-0.62, 0.62, 1.02, 1.14, -1.90, -0.70, "chassis", r=0.04))
    q.add(box(-0.12, 0.12, 1.12, 1.15, -1.90, -1.35, "black"))
    # fuel tank left, battery box + AdBlue right
    tank = kit.lathe_x([(0.0, -0.55), (0.29, -0.55), (0.32, -0.51), (0.32, 0.51), (0.29, 0.55), (0.0, 0.55)],
                       (0, 0, 0), "alu", 10)
    tank.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, (0, 1, 0)))
    tank.apply_translation((0.86, 0.80, -0.30))
    q.add(tank)
    q.add(bbox(-1.12, -0.58, 0.55, 1.02, -1.00, -0.35, "plastic", r=0.04))
    q.add(bbox(-1.12, -0.58, 0.55, 1.02, -0.30, 0.30, (0.85, 0.86, 0.88), r=0.05))
    # rear light bar + mudguards over the drive axle
    truck_rear_lights(q, -3.20, 0.88, hw - 0.05)
    for s in (1, -1):
        fender(q, RA_T, 0.56, s, s * 0.70, s * 1.20, 20, 160, "black", 5, 0.58, 0.64)
        q.add(box(*sx(s * 0.70, s * 1.20), 0.25, 0.80, RA_T - 0.72, RA_T - 0.70, "black"))
    q.add(cyl(0.06, 0.25, "y", (-0.72, 0.45, 0.60), "chrome", 6))


def tractor_a():
    """Aero cab: rounded nose, strongly raked windscreen, medium roof with a spoiler and side deflectors."""
    q = Parts()
    hw = 1.25
    CZ0, CZ1 = 1.05, 3.05
    prof = [(CZ0, 1.30), (CZ1, 1.30), (CZ1 + 0.10, 1.55), (CZ1 + 0.10, 1.95), (CZ1 + 0.02, 2.15),
            (2.70, 3.02), (2.45, 3.18), (CZ0, 3.20)]
    q.add(pt(prism(prof, -hw, hw, P, bevel=0.16)))
    # roof spoiler
    q.add(pt(prism([(CZ0 + 0.02, 3.17), (2.45, 3.17), (2.05, 3.55), (1.75, 3.88), (CZ0 + 0.02, 3.90)],
                   -1.18, 1.18, P, bevel=0.10)))
    # side deflectors behind the cab
    for s in (1, -1):
        q.add(pt(hull([(x, y, z) for x in sx(s * 1.10, s * 1.24) for (z, y) in
                       ((CZ0 + 0.02, 1.40), (CZ0 + 0.02, 3.80), (CZ0 - 0.40, 3.75), (CZ0 - 0.40, 1.60))], P2)))
    # windscreen
    q.add(slant(CZ1 + 0.03, 2.13, 2.705, 3.00, 1.16, 0, 0.012, "black", xb_top=1.08))
    q.add(slant(CZ1 + 0.035, 2.19, 2.715, 2.95, 1.08, 0, 0.02, "glass", xb_top=1.00))
    for s in (1, -1):
        x = s * hw
        q.add(side_panel([(2.10, 2.12), (3.00, 2.12), (2.66, 2.98), (2.10, 2.98)], x - s * 0.012, s, 0.022, "black"))
        q.add(side_panel([(2.15, 2.17), (2.94, 2.17), (2.63, 2.93), (2.15, 2.93)], x - s * 0.006, s, 0.03, "glass"))
        q.add(pt(box(*sx(x - s * 0.005, x + s * 0.008), 1.40, 3.00, 2.04, 2.06, P2)))
        q.add(box(*sx(x, x + s * 0.03), 1.98, 2.02, 2.15, 2.32, "chrome"))
        # front corner panel + fender + steps
        fender(q, FA_T, 0.56, s, s * (hw + 0.005), s * (hw - 0.22), 0, 180, TRIM, 6, 0.60, 0.68)
        q.add(pt(bbox(*sx(s * (hw - 0.22), s * hw), 0.60, 1.32, 2.48, 2.95, P, r=0.05)))
        q.add(pt(bbox(*sx(s * (hw - 0.22), s * hw), 0.50, 1.32, CZ0, 1.20, P, r=0.05)))
        for y in (0.62, 0.98):
            q.add(bbox(*sx(s * (hw - 0.17), s * (hw + 0.02)), y, y + 0.05, CZ0 + 0.03, 1.17, "alu", r=0.01))
        # chassis side skirt (paint) between the axles
        q.add(pt(bbox(*sx(s * (hw - 0.06), s * (hw - 0.01)), 0.42, 1.05, RA_T + 0.68, CZ0 - 0.02, P2, r=0.03)))
        q.add(box(*sx(s * hw, s * (hw + 0.01)), 1.40, 1.50, 2.60, 2.80, "amber"))
    cab_mirrors(q, 2.88, 2.30, hw)
    # nose: dark grille with horizontal bars in a body-coloured surround, light clusters swept to the corners
    q.add(bbox(-0.95, 0.95, 1.40, 2.10, CZ1 + 0.06, CZ1 + 0.12, TRIM, r=0.04))
    for y in np.linspace(1.52, 1.98, 5):
        q.add(bbox(-0.90, 0.90, y - 0.022, y + 0.022, CZ1 + 0.11, CZ1 + 0.14, "plastic", r=0.008))
    q.add(bbox(-0.20, 0.20, 1.80, 1.86, CZ1 + 0.12, CZ1 + 0.15, "chrome", r=0.01))      # generic badge bar
    q.add(pt(bbox(-hw, hw, 0.48, 1.32, 2.88, 3.24, P2, r=0.10)))                        # bumper
    q.add(bbox(-1.15, 1.15, 0.40, 0.50, 2.92, 3.22, "black", r=0.03))                  # spoiler lip
    for s in (1, -1):
        q.add(bbox(*sx(s * 0.58, s * 1.16), 1.00, 1.26, 3.18, 3.262, "black", r=0.02))
        q.add(hull([(x, y, z) for (x, y) in [(s * 0.62, 1.04), (s * 0.98, 1.04), (s * 1.02, 1.22), (s * 0.66, 1.22)]
                    for z in (3.22, 3.272)], "light"))
        q.add(box(*sx(s * 1.00, s * 1.13), 1.05, 1.21, 3.22, 3.268, "amber"))
        q.add(bbox(*sx(s * 0.95, s * 1.10), 0.62, 0.74, 3.20, 3.262, "light", r=0.015))
    q.add(bbox(-0.48, 0.48, 0.62, 0.88, 3.22, 3.25, "black", r=0.01))
    q.add(box(-0.26, 0.26, 0.66, 0.78, 3.25, 3.255, PLATE))
    for x in (-0.5, -0.17, 0.17, 0.5):
        q.add(bbox(x - 0.06, x + 0.06, 3.88, 3.93, 1.65, 1.75, "amber", r=0.01))
    tractor_chassis(q, hw, CZ0)
    q.add(wheels([FA_T], R_T, 0.32, hw - 0.20, 12, "rim", 0.66))
    q.add(wheels([RA_T], R_T, 0.58, hw - 0.33, 12, "rim", 0.66))
    return q


def tractor_b():
    """Square cab: upright flat front, black band below the windscreen, sun visor, low roof with a tall
    separate roof deflector, vertical grille slats."""
    q = Parts()
    hw = 1.24
    CZ0, CZ1 = 1.00, 3.12
    prof = [(CZ0, 1.25), (CZ1, 1.25), (CZ1 + 0.02, 2.95), (CZ1 - 0.05, 3.05), (CZ0, 3.05)]
    q.add(pt(prism(prof, -hw, hw, P, bevel=0.07)))
    # roof deflector on struts (paint), with a gap visible above the roof
    q.add(pt(prism([(CZ0 + 0.10, 3.22), (2.75, 3.22), (2.65, 3.30), (CZ0 + 0.30, 3.92), (CZ0 + 0.10, 3.92)],
                   -1.16, 1.16, P, bevel=0.05)))
    for x in (-0.9, 0.9):
        q.add(box(x - 0.04, x + 0.04, 3.04, 3.23, 2.0, 2.3, "black"))
        q.add(box(x - 0.04, x + 0.04, 3.04, 3.23, 1.2, 1.4, "black"))
    # windscreen (upright), black band below it, sun visor
    q.add(box(-1.17, 1.17, 2.02, 2.88, CZ1, CZ1 + 0.03, "black"))
    q.add(box(-1.10, 1.10, 2.08, 2.82, CZ1 + 0.02, CZ1 + 0.045, "glass"))
    q.add(box(-0.02, 0.02, 2.08, 2.82, CZ1 + 0.03, CZ1 + 0.05, "black"))
    q.add(hull([(x, y, z) for x in (-1.18, 1.18) for (z, y) in ((CZ1 - 0.02, 2.98), (CZ1 + 0.28, 2.95),
                                                                   (CZ1 + 0.28, 2.90), (CZ1 - 0.02, 2.90))], "black"))
    for s in (1, -1):
        x = s * hw
        q.add(side_panel([(2.15, 2.02), (3.10, 2.02), (3.10, 2.86), (2.15, 2.86)], x - s * 0.012, s, 0.022, "black"))
        q.add(side_panel([(2.20, 2.07), (3.04, 2.07), (3.04, 2.81), (2.20, 2.81)], x - s * 0.006, s, 0.03, "glass"))
        q.add(pt(box(*sx(x - s * 0.005, x + s * 0.008), 1.30, 2.95, 2.10, 2.12, P2)))
        q.add(box(*sx(x, x + s * 0.03), 1.86, 1.90, 2.22, 2.40, "chrome"))
        # corner deflector strip down the front edge
        q.add(bbox(*sx(s * (hw - 0.10), s * (hw + 0.02)), 1.30, 2.95, CZ1 - 0.12, CZ1 + 0.02, TRIM, r=0.02))
        fender(q, FA_T, 0.56, s, s * (hw + 0.005), s * (hw - 0.22), 0, 180, "black", 6, 0.60, 0.67)
        q.add(pt(bbox(*sx(s * (hw - 0.22), s * hw), 0.55, 1.27, 2.47, CZ1 - 0.05, P, r=0.04)))
        q.add(bbox(*sx(s * (hw - 0.22), s * hw), 0.45, 1.27, CZ0, 1.22, TRIM, r=0.04))
        for y in (0.58, 0.95):
            q.add(bbox(*sx(s * (hw - 0.17), s * (hw + 0.02)), y, y + 0.05, CZ0 + 0.03, 1.19, "alu", r=0.01))
        q.add(box(*sx(s * hw, s * (hw + 0.01)), 1.35, 1.45, 2.65, 2.85, "amber"))
    cab_mirrors(q, 3.05, 2.22, hw)
    # grille: chrome frame, vertical slats
    q.add(bbox(-0.90, 0.90, 1.30, 1.98, CZ1 + 0.01, CZ1 + 0.06, "chrome", r=0.02))
    q.add(box(-0.85, 0.85, 1.34, 1.94, CZ1 + 0.04, CZ1 + 0.065, "black"))
    for x in np.linspace(-0.75, 0.75, 9):
        q.add(box(x - 0.025, x + 0.025, 1.36, 1.92, CZ1 + 0.06, CZ1 + 0.08, "plastic"))
    q.add(bbox(-hw, hw, 0.46, 1.27, 2.95, 3.25, "plastic", r=0.06))                   # bumper
    for s in (1, -1):
        q.add(bbox(*sx(s * 0.70, s * 1.15), 0.98, 1.20, 3.23, 3.27, "black", r=0.015))
        q.add(bbox(*sx(s * 0.74, s * 0.98), 1.01, 1.17, 3.25, 3.29, "light", r=0.015))
        q.add(bbox(*sx(s * 1.00, s * 1.12), 1.01, 1.17, 3.25, 3.29, "amber", r=0.015))
        q.add(bbox(*sx(s * 0.85, s * 1.05), 0.62, 0.72, 3.24, 3.28, "light", r=0.015))
    q.add(box(-0.26, 0.26, 0.64, 0.76, 3.25, 3.26, PLATE))
    q.add(bbox(-1.15, 1.15, 0.38, 0.47, 2.98, 3.20, "black", r=0.03))
    for x in (-0.6, -0.2, 0.2, 0.6):                           # roof lamps on the deflector edge
        q.add(bbox(x - 0.06, x + 0.06, 3.92, 3.97, 1.20, 1.30, "amber", r=0.01))
    tractor_chassis(q, hw, CZ0)
    # exposed chassis between the axles, no skirts: air tank
    q.add(cyl(0.14, 0.9, "z", (-0.90, 0.55, 0.65), "chassis", 8))
    q.add(wheels([FA_T], R_T, 0.32, hw - 0.20, 12, "rim", 0.66))
    q.add(wheels([RA_T], R_T, 0.58, hw - 0.33, 12, "rim", 0.66))
    return q


# ---------------------------------------------------------------- semi trailers

T_HL = 6.8                     # trailer half length (origin at its middle)
T_KP = T_HL - 1.6              # kingpin z
T_AX = [T_KP - 7.6 + 1.31, T_KP - 7.6, T_KP - 7.6 - 1.31]
T_HW = 1.275
T_FLOOR = 1.30
T_R = 0.47


def trailer_chassis(q, rear_doors=True):
    hw = T_HW
    # main beams, kingpin plate, landing legs, side guards, mudguards, rear bumper + lights
    for s in (1, -1):
        q.add(box(*sx(s * 0.40, s * 0.52), 0.92, T_FLOOR, -T_HL + 0.3, T_HL - 0.2, "chassis"))
    q.add(box(-1.10, 1.10, 1.14, T_FLOOR, T_KP - 0.6, T_HL - 0.05, "chassis"))
    q.add(cyl(0.05, 0.10, "y", (0, 1.09, T_KP), "chrome", 6))
    for s in (1, -1):
        q.add(box(*sx(s * 0.80, s * 0.92), 0.30, 1.14, 2.95, 3.07, "alu"))
        q.add(box(*sx(s * 0.78, s * 0.94), 0.05, 0.12, 2.88, 3.14, "chassis"))
        q.add(box(*sx(s * 0.40, s * 0.80), 0.80, 0.86, 2.98, 3.04, "chassis"))
    side_guard(q, T_AX[0] + 0.62, 2.70, hw, (0.62, 0.92))
    for s in (1, -1):
        q.add(hull([(x, y, z) for x in sx(s * 0.45, s * (hw - 0.02)) for (z, y) in
                    ((T_AX[0] + 0.62, T_FLOOR - 0.01), (T_AX[2] - 0.62, T_FLOOR - 0.01),
                     (T_AX[2] - 0.62, T_FLOOR - 0.10), (T_AX[0] + 0.62, T_FLOOR - 0.10))], "black"))
        q.add(box(*sx(s * 0.60, s * (hw - 0.05)), 0.20, T_FLOOR - 0.05, T_AX[2] - 0.64, T_AX[2] - 0.62, "black"))
    underrun_rear(q, -T_HL + 0.12, hw, 0.52)
    truck_rear_lights(q, -T_HL + 0.05, 0.80, hw)
    q.add(box(-0.26, 0.26, 0.98, 1.09, -T_HL + 0.04, -T_HL + 0.05, PLATE))
    # axles + air tank
    for z in T_AX:
        q.add(box(-0.90, 0.90, T_R - 0.06, T_R + 0.06, z - 0.06, z + 0.06, "chassis"))
    q.add(cyl(0.14, 1.0, "z", (0, 0.95, T_AX[0] + 1.3), "chassis", 8))
    q.add(wheels(T_AX, T_R, 0.58, hw - 0.33, 10, "rim", 0.66))


def trailer_box(reefer=False):
    q = Parts()
    hw, top = T_HW, 4.0
    z0, z1 = -T_HL, T_HL
    q.add(pt(bbox(-hw, hw, T_FLOOR, top, z0 + 0.05, z1, P, r=0.05)))
    # frame: corner posts, top + bottom rails
    for s in (1, -1):
        for z in (z0, z1 - 0.08):
            q.add(box(*sx(s * (hw - 0.07), s * (hw + 0.012)), T_FLOOR, top, z, z + 0.08, "alu"))
        q.add(box(*sx(s * (hw - 0.07), s * (hw + 0.012)), top - 0.09, top + 0.01, z0, z1, "alu"))
        q.add(box(*sx(s * (hw - 0.07), s * (hw + 0.015)), T_FLOOR - 0.04, T_FLOOR + 0.12, z0, z1, "alu"))
        for z in np.linspace(-5.0, 5.0, 4):            # side marker lamps
            q.add(box(*sx(s * hw, s * (hw + 0.02)), T_FLOOR + 0.02, T_FLOOR + 0.08, z - 0.05, z + 0.05, "amber"))
        # a few panel seams in a darker paint shade
        for z in np.linspace(-4.5, 4.5, 4):
            q.add(pt(box(*sx(s * (hw - 0.01), s * (hw + 0.004)), T_FLOOR + 0.12, top - 0.09, z - 0.01, z + 0.01, P2)))
    q.add(box(-hw, hw, top - 0.09, top + 0.01, z1 - 0.08, z1, "alu"))
    # rear: doors + lock bars, hinges
    q.add(box(-hw + 0.06, hw - 0.06, T_FLOOR + 0.1, top - 0.1, z0 - 0.01, z0 + 0.05, "alu"))
    q.add(box(-0.012, 0.012, T_FLOOR + 0.1, top - 0.1, z0 - 0.02, z0, "chassis"))
    for x in (-0.95, -0.40, 0.40, 0.95):
        q.add(box(x - 0.022, x + 0.022, T_FLOOR + 0.12, top - 0.12, z0 - 0.05, z0 - 0.01, "chrome"))
    for s in (1, -1):
        for y in (T_FLOOR + 0.4, 2.6, top - 0.4):
            q.add(box(*sx(s * (hw - 0.12), s * (hw - 0.02)), y - 0.05, y + 0.05, z0 - 0.04, z0, "chassis"))
    if reefer:
        # fridge unit on the front wall
        q.add(bbox(-1.05, 1.05, 2.30, 3.85, z1, z1 + 0.42, (0.85, 0.86, 0.87), r=0.06))
        q.add(bbox(-0.85, 0.85, 2.55, 3.60, z1 + 0.41, z1 + 0.45, "plastic", r=0.02))
        for x in (-0.42, 0.42):
            q.add(cyl(0.30, 0.02, "z", (x, 3.08, z1 + 0.455), "black", 10))
        q.add(box(-0.5, 0.5, 2.36, 2.48, z1 + 0.42, z1 + 0.43, (0.15, 0.30, 0.65)))
    trailer_chassis(q)
    return q


def trailer_curtain():
    q = Parts()
    hw, top = T_HW, 4.0
    z0, z1 = -T_HL, T_HL
    # curtain body (paint), slightly inset between the rails
    q.add(pt(bbox(-(hw - 0.02), hw - 0.02, T_FLOOR + 0.12, top - 0.12, z0 + 0.06, z1 - 0.06, P, r=0.03)))
    # front wall (solid, paint) + roof (alu)
    q.add(pt(bbox(-hw, hw, T_FLOOR, top, z1 - 0.12, z1, P2, r=0.03)))
    q.add(bbox(-hw, hw, top - 0.13, top, z0, z1 - 0.1, "alu", r=0.03))
    for s in (1, -1):
        q.add(box(*sx(s * (hw - 0.07), s * (hw + 0.015)), T_FLOOR - 0.04, T_FLOOR + 0.12, z0, z1, "alu"))
        # straps with buckles every ~1.1 m
        for z in np.linspace(z0 + 0.5, z1 - 0.5, 12):
            q.add(box(*sx(s * (hw - 0.02), s * (hw + 0.004)), T_FLOOR + 0.10, top - 0.10, z - 0.022, z + 0.022,
                      (0.22, 0.22, 0.24)))
            q.add(box(*sx(s * (hw - 0.02), s * (hw + 0.02)), T_FLOOR + 0.05, T_FLOOR + 0.20, z - 0.04, z + 0.04, "alu"))
        # a mid post
        q.add(box(*sx(s * (hw - 0.06), s * (hw + 0.01)), T_FLOOR, top - 0.1, -0.05, 0.05, "alu"))
        for z in np.linspace(-5.0, 5.0, 4):
            q.add(box(*sx(s * hw, s * (hw + 0.02)), T_FLOOR + 0.02, T_FLOOR + 0.08, z - 0.05, z + 0.05, "amber"))
    # rear frame + doors
    for s in (1, -1):
        q.add(box(*sx(s * (hw - 0.10), s * hw), T_FLOOR, top, z0, z0 + 0.10, "alu"))
    q.add(box(-hw + 0.08, hw - 0.08, T_FLOOR + 0.1, top - 0.1, z0 - 0.01, z0 + 0.06, "alu"))
    q.add(box(-0.012, 0.012, T_FLOOR + 0.1, top - 0.1, z0 - 0.02, z0, "chassis"))
    for x in (-0.95, -0.40, 0.40, 0.95):
        q.add(box(x - 0.022, x + 0.022, T_FLOOR + 0.12, top - 0.12, z0 - 0.05, z0 - 0.01, "chrome"))
    trailer_chassis(q)
    return q


# ---------------------------------------------------------------- export

def export(name, q):
    paint, fixed = q.meshes()
    sc = trimesh.Scene()
    if paint is not None:
        sc.add_geometry(paint, node_name="Paint", geom_name="Paint")
    sc.add_geometry(fixed, node_name="Fixed", geom_name="Fixed")
    path = os.path.join(OUT, f"{name}.glb")
    sc.export(path)
    np_ = len(paint.faces) if paint is not None else 0
    print(f"wrote {os.path.normpath(path)}  ({np_ + len(fixed.faces)} tris: paint {np_}, fixed {len(fixed.faces)})")


def main():
    os.makedirs(OUT, exist_ok=True)
    for name, st in CAR_STYLES.items():
        export(name, car(st))
    export("van", van())
    export("rigid_box", rigid())
    export("tractor_aero", tractor_a())
    export("tractor_square", tractor_b())
    export("trailer_box", trailer_box())
    export("trailer_reefer", trailer_box(reefer=True))
    export("trailer_curtain", trailer_curtain())


if __name__ == "__main__":
    main()
