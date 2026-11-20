"""Low-poly modelling kit shared by all model scripts (trucks, trailers, traffic, props).

The look: flat-shaded, vertex-coloured, chamfered edges (one bevel segment), simple shapes with enough
detail to read at a glance (grilles, lights, steps, rims). Everything is plain trimesh, no textures.

Conventions: +Y up, +Z forward, +X = left side. Sizes in metres.
"""
import numpy as np
import trimesh

# Shared palette (sRGB 0..1). Model scripts can pass any RGB tuple instead of a name.
PALETTE = {
    "chassis": (0.11, 0.11, 0.12),
    "black": (0.06, 0.06, 0.07),
    "plastic": (0.17, 0.17, 0.18),
    "glass": (0.09, 0.14, 0.19),
    "chrome": (0.78, 0.79, 0.81),
    "alu": (0.66, 0.68, 0.70),
    "light": (1.00, 0.97, 0.86),
    "amber": (1.00, 0.58, 0.08),
    "tail": (0.78, 0.04, 0.04),
    "reflector": (0.85, 0.20, 0.05),
    "tyre": (0.07, 0.07, 0.075),
    "rim": (0.82, 0.82, 0.84),
    "hub": (0.30, 0.30, 0.32),
}


def rgb(c):
    return PALETTE[c] if isinstance(c, str) else c


def paint(mesh, colour, flat=True):
    m = mesh.copy()
    if flat:
        m.unmerge_vertices()          # hard edges -> flat shading
    rgba = (np.array([*rgb(colour), 1.0]) * 255).astype(np.uint8)
    m.visual = trimesh.visual.ColorVisuals(m, vertex_colors=np.tile(rgba, (len(m.vertices), 1)))
    return m


def hull(points, colour):
    return paint(trimesh.convex.convex_hull(np.asarray(points, float)), colour)


def box(x0, x1, y0, y1, z0, z1, colour):
    m = trimesh.creation.box(extents=(x1 - x0, y1 - y0, z1 - z0))
    m.apply_translation(((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2))
    return paint(m, colour)


def bbox(x0, x1, y0, y1, z0, z1, colour, r=0.05, rx=None, ry=None, rz=None):
    """Box with chamfered edges (one 45-degree bevel of size r; rx/ry/rz override per axis)."""
    rx = r if rx is None else rx
    ry = r if ry is None else ry
    rz = r if rz is None else rz
    return hull(_bevel_points(x0, x1, y0, y1, z0, z1, rx, ry, rz), colour)


def _bevel_points(x0, x1, y0, y1, z0, z1, rx, ry, rz):
    pts = []
    for X, sx in ((x0, 1), (x1, -1)):
        for Y, sy in ((y0, 1), (y1, -1)):
            for Z, sz in ((z0, 1), (z1, -1)):
                pts += [(X + sx * rx, Y + sy * ry, Z), (X + sx * rx, Y, Z + sz * rz), (X, Y + sy * ry, Z + sz * rz)]
    return pts


def prism(profile, x0, x1, colour, bevel=0.0):
    """Extrude a 2D profile in the (z, y) plane (side view: z forward, y up, convex) from x0 to x1.
    With bevel > 0 the side faces are chamfered inwards by that much."""
    P = np.asarray(profile, float)
    pts = []
    if bevel > 0:
        c = P.mean(axis=0)
        inner = c + (P - c) * (1.0 - bevel / max(np.linalg.norm(P - c, axis=1).min(), 1e-3))
        for X, s in ((x0, 1), (x1, -1)):
            pts += [(X + s * bevel, y, z) for z, y in P]
            pts += [(X, y, z) for z, y in inner]
    else:
        for X in (x0, x1):
            pts += [(X, y, z) for z, y in P]
    return hull(pts, colour)


def slab_y(outline_zx, y0, y1, colour):
    """Extrude a convex outline in the (z, x) plane (top view) from y0 to y1."""
    pts = [(x, y, z) for z, x in outline_zx for y in (y0, y1)]
    return hull(pts, colour)


def cyl(radius, length, axis, centre, colour, sections=12):
    m = trimesh.creation.cylinder(radius=radius, height=length, sections=sections)
    if axis == "x":
        m.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (0, 1, 0)))
    elif axis == "y":
        m.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (1, 0, 0)))
    m.apply_translation(centre)
    return paint(m, colour)


def lathe_x(profile_rx, centre, colour, sections=16, flat=True, caps=True):
    """Solid of revolution around the X axis. profile_rx = [(radius, x), ...] from one face to the other.
    caps=False: the profile is a closed loop (a ring, e.g. a tyre); no centre caps."""
    P = np.asarray(profile_rx, float)
    a = np.linspace(0, 2 * np.pi, sections, endpoint=False)
    verts = []
    for r, x in P:
        verts += [(x, r * np.cos(t), r * np.sin(t)) for t in a]
    verts = np.array(verts) + np.asarray(centre)
    faces = []
    n = sections
    for i in range(len(P) - 1):
        for j in range(n):
            a0, a1 = i * n + j, i * n + (j + 1) % n
            b0, b1 = a0 + n, a1 + n
            faces += [(a0, b0, b1), (a0, b1, a1)]
    if not caps:
        for j in range(n):           # close the loop: last profile point back to the first
            a0, a1 = (len(P) - 1) * n + j, (len(P) - 1) * n + (j + 1) % n
            faces += [(a0, j, (j + 1) % n), (a0, (j + 1) % n, a1)]
        m = trimesh.Trimesh(verts, np.array(faces), process=False)
        m.fix_normals()
        return paint(m, colour, flat)
    # caps
    c0 = len(verts)
    verts = np.vstack([verts, [np.asarray(centre) + (P[0][1], 0, 0), np.asarray(centre) + (P[-1][1], 0, 0)]])
    for j in range(n):
        faces.append((c0, (j + 1) % n, j))
        k = (len(P) - 1) * n
        faces.append((c0 + 1, k + j, k + (j + 1) % n))
    m = trimesh.Trimesh(verts, np.array(faces), process=False)
    m.fix_normals()
    return paint(m, colour, flat)


def wheel(radius, width, rim_colour="rim", sections=16, dual_dish=True, studs=10):
    """Truck wheel: chamfered tyre with a sidewall step, dished rim, hub with studs."""
    w = width / 2
    tyre = lathe_x([(radius * 0.68, -w), (radius * 0.93, -w), (radius, -w * 0.72), (radius, w * 0.72),
                    (radius * 0.93, w), (radius * 0.68, w)], (0, 0, 0), "tyre", sections, caps=False)
    parts = [tyre]
    # rim faces on both sides (one wheel model serves both sides of the truck)
    for s in ((1, -1) if dual_dish else (1,)):
        x = s * (w + 0.005)
        parts.append(lathe_x([(radius * 0.70, x - s * 0.02), (radius * 0.66, x), (radius * 0.50, x - s * 0.05),
                              (radius * 0.30, x - s * 0.05), (radius * 0.30, x - s * 0.06)], (0, 0, 0), rim_colour, sections))
        parts.append(cyl(radius * 0.22, 0.05, "x", (x - s * 0.06, 0, 0), "hub", 10))
        parts.append(cyl(radius * 0.08, 0.06, "x", (x - s * 0.05, 0, 0), "chrome", 8))
        for k in range(studs):
            t = 2 * np.pi * k / studs
            parts.append(box(x - s * 0.04 - 0.012, x - s * 0.04 + 0.012, np.cos(t) * radius * 0.17 - 0.012,
                             np.cos(t) * radius * 0.17 + 0.012, np.sin(t) * radius * 0.17 - 0.012,
                             np.sin(t) * radius * 0.17 + 0.012, "chrome"))
    return trimesh.util.concatenate(parts)


def mirror_x(meshes):
    """The same parts on the other side (x -> -x)."""
    out = []
    for m in meshes:
        c = m.copy()
        c.apply_transform(np.diag([-1.0, 1.0, 1.0, 1.0]))
        c.invert()                     # keep faces pointing outwards after the mirror
        out.append(c)
    return out


def both(fn):
    """Call fn(side) for side +1 (left) and -1 (right) and return all parts."""
    return list(fn(1)) + list(fn(-1))


def subdivide(mesh, max_edge):
    """Split into small triangles (dentable panels); keeps the vertex colours."""
    col = mesh.visual.vertex_colors[0]
    v, f = trimesh.remesh.subdivide_to_size(mesh.vertices, mesh.faces, max_edge=max_edge)
    m = trimesh.Trimesh(v, f, process=False)
    m.visual = trimesh.visual.ColorVisuals(m, vertex_colors=np.tile(col, (len(m.vertices), 1)))
    return m
