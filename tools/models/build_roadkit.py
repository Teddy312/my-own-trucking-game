"""
Builds the Dutch road-furniture + countryside kit: RVV traffic signs (+ digit glyphs for their numbers),
motorway direction panel and exit-number sign, traffic lights (pole, mast arm, cycle and pedestrian
signals), noise barrier, crash cushion, reflector post, bollard, hectometre post, street lamps, wind
turbine, high-voltage pylons (Wintrack bipole, lattice 'Donau') + a medium-voltage pole, fences, hedge,
farm gate, cattle grid, a ground-sail windmill, a church tower, bus stop shelter, bike rack, a fuel station
(canopy, pump island, kiosk, price totem; fictional brand) and the map's six tree species.

Same style and conventions as tools/models/build_infra.py (it reuses its palette and helpers):
flat-shaded, vertex-coloured, chamfered, flat normals in the glb, unit-size stretchable nodes, identity
node transforms. Writes assets/models/roadkit/*.glb + data/road_kit.json (same format as
data/infra_kit.json; 'use' says which map data places each part).

Frames (metres, +Y up):
  * point: signs, lights, posts, pylons, buildings: +Z along the road (traffic drives along +Z), +X across
    (= the traffic's left). Sign faces look towards -Z, i.e. at the approaching traffic.
  * edge: fences, hedges, noise barrier, lamps (as in the infra kit): X = out (away from the traffic),
    Y up, Z = X x Y; Godot Basis(out, UP, out.cross(UP)).
  * Rotating parts (windmill sails, turbine hub/blades, farm gate) are modelled around their own pivot at
    the node origin; 'assembly' gives the pivot position and the rotation axis.

Run:  python tools/models/build_roadkit.py
"""
import json
import math
import os
import sys

import numpy as np
import shapely.affinity as sa
import shapely.geometry as sg
import shapely.ops as so
import trimesh

sys.path.insert(0, os.path.dirname(__file__))
import kit  # noqa: E402
from kit import bbox, box, hull  # noqa: E402
import build_infra as infra  # noqa: E402
from build_infra import (CONCRETE, CONCRETE_LT, CONCRETE_DK, CONCRETE_NEW, GALV, GALV_DK, ANTHRACITE,  # noqa: E402
                         STEEL_WHITE, RUBBER, ASPHALT, GRASS, GRASS2, GRASS3, STONE, STONE2, STONE_DK, SIGN_BLUE,
                         SIGN_WHITE, MATRIX, LAMP, ext_z, ext_y)

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT = os.path.join(ROOT, "assets", "models", "roadkit")
RES = "res://assets/models/roadkit/"

# --- palette additions (Dutch sign colours per RVV / NEN 3381, plus countryside materials) ---------------
SIGN_RED = (0.78, 0.07, 0.09)
SIGN_YELLOW = (0.98, 0.74, 0.05)       # B1 priority road (oranjegeel)
SIGN_BLACK = (0.06, 0.06, 0.07)
SIGN_GREY = (0.45, 0.46, 0.47)          # A2 end-of-limit number
SIGN_GREEN = (0.05, 0.42, 0.25)         # hectometre plate, E-route shield
SIGN_BACK = (0.60, 0.62, 0.63)          # unpainted aluminium sign back
LENS_RED = (0.32, 0.05, 0.04)           # traffic light lenses when off (json 'emissive' has the lit colour)
LENS_AMBER = (0.34, 0.21, 0.04)
LENS_GREEN = (0.04, 0.24, 0.16)
LIT_RED = (1.00, 0.12, 0.06)
LIT_AMBER = (1.00, 0.62, 0.08)
LIT_GREEN = (0.10, 0.88, 0.48)          # Dutch greens are slightly bluish
LED = (1.00, 0.97, 0.88)                # street lamp lens (warm white LED)
WOOD = (0.47, 0.36, 0.25)
WOOD_DK = (0.33, 0.25, 0.18)
WOOD_GREY = (0.52, 0.50, 0.46)          # weathered posts
MOSS_GREEN = (0.10, 0.24, 0.17)         # RAL 6005 mesh fences
BRICK = (0.60, 0.35, 0.27)              # = build_map BRICK[0] #9a5a44
BRICK_DK = (0.45, 0.26, 0.20)
THATCH = (0.42, 0.36, 0.24)             # = building_gen ROOF_THATCH
SLATE = (0.24, 0.26, 0.29)              # = building_gen ROOF_SLATE
MILL_GREEN = (0.13, 0.30, 0.22)         # traditional mill paint
MILL_WHITE = (0.90, 0.89, 0.85)
SAIL_RED = (0.55, 0.20, 0.15)
GOLD = (0.80, 0.62, 0.20)
BAND_RED = (0.80, 0.10, 0.08)
BARK = (0.33, 0.26, 0.20)               # = props.gd C_TRUNK
BARK_LT = (0.52, 0.48, 0.42)            # poplar
BIRCH = (0.85, 0.84, 0.80)
BRAND_A = (0.00, 0.52, 0.55)            # fictional fuel brand 'Polderpomp': teal + orange
BRAND_B = (0.96, 0.46, 0.10)
GLASS = (0.30, 0.40, 0.46)              # json material 'glass' (transparent in the game)
LEAF = [(0.22, 0.42, 0.18), (0.26, 0.48, 0.20), (0.20, 0.38, 0.17), (0.29, 0.50, 0.22)]   # = props.gd C_LEAF
CONIFER = [(0.13, 0.30, 0.18), (0.16, 0.34, 0.20)]
WILLOW = [(0.40, 0.52, 0.30), (0.45, 0.56, 0.33)]
BIRCH_LEAF = [(0.36, 0.55, 0.24), (0.40, 0.58, 0.26)]
HEDGE = [(0.20, 0.36, 0.16), (0.24, 0.41, 0.18), (0.18, 0.33, 0.15)]

KIT = {"about": "", "frames": {}, "palette": {}, "materials": {}, "parts": {}}
TRIS = {}


# --- geometry helpers ------------------------------------------------------------------------------------

def tri_mesh(verts, faces, colour):
    m = trimesh.Trimesh(np.asarray(verts, float), np.asarray(faces, int), process=False)
    return kit.paint(m, colour)


def faces_xy(geom, z, colour, nz=-1.0, reader=True):
    """Flat single-sided face(s) of a shapely (Multi)Polygon in the plane z = const, normal (0, 0, nz).
    reader=True: the geometry is drawn as the viewer reads it (u right, v up); a face looking -Z is seen from
    -Z, where the viewer's right is -X, so u is mirrored to x = -u (text and arrows come out the right way)."""
    out = []
    if reader and nz < 0:
        geom = sa.scale(geom, -1.0, 1.0, origin=(0, 0))
    polys = [geom] if geom.geom_type == "Polygon" else list(getattr(geom, "geoms", []))
    for p in polys:
        if p.geom_type != "Polygon" or p.area < 1e-7:
            continue
        v2, f = trimesh.creation.triangulate_polygon(p)
        v = np.column_stack([v2, np.full(len(v2), z)])
        f = np.asarray(f)
        n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])[:, 2]
        flip = n * nz < 0
        f[flip] = f[flip][:, ::-1]
        out.append(tri_mesh(v, f, colour))
    return out


def ngon(r, n, rot=0.0, cx=0.0, cy=0.0):
    return [(cx + r * math.cos(rot + 2 * math.pi * k / n), cy + r * math.sin(rot + 2 * math.pi * k / n))
            for k in range(n)]


def plate(outline, z0, z1, colour):
    """Convex plate: outline in (x, y), thickness z0..z1."""
    return hull([(x, y, z) for x, y in outline for z in (z0, z1)], colour)


def loft(rings, colour, caps=(True, True)):
    """Tube through rings [(centre (3,), radius_x, radius_y?, n, axis)] simplified: each ring is an array of
    3D points (same count). Faces are oriented away from the ring centres; optional end caps."""
    R = [np.asarray(r, float) for r in rings]
    n = len(R[0])
    verts = np.vstack(R)
    faces = []
    for i in range(len(R) - 1):
        for j in range(n):
            a0, a1 = i * n + j, i * n + (j + 1) % n
            b0, b1 = a0 + n, a1 + n
            faces += [(a0, b0, b1), (a0, b1, a1)]
    cents = [r.mean(axis=0) for r in R]
    extra = []
    if caps[0]:
        extra.append((0, cents[0], cents[0] - cents[1]))
    if caps[1]:
        extra.append((len(R) - 1, cents[-1], cents[-1] - cents[-2]))
    for ri, c, d in extra:
        ci = len(verts)
        verts = np.vstack([verts, c])
        for j in range(n):
            faces.append((ci, ri * n + j, ri * n + (j + 1) % n))
    F = np.array(faces)
    # orient: side faces away from the local axis point, caps along the end direction
    V = verts
    nrm = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    fc = V[F].mean(axis=1)
    ring_of = np.minimum(F // n, len(R) - 1)
    ref = np.zeros_like(fc)
    side_count = (len(R) - 1) * n * 2
    for k in range(len(F)):
        if k < side_count:
            i = k // (2 * n)
            ref[k] = fc[k] - (cents[i] + cents[i + 1]) / 2
        else:
            ci = F[k][0]
            ref[k] = V[ci] - cents[1] if np.allclose(V[ci], cents[0]) else V[ci] - cents[-2]
    del ring_of
    flip = np.einsum("ij,ij->i", nrm, ref) < 0
    F[flip] = F[flip][:, ::-1]
    return tri_mesh(V, F, colour)


def ring(centre, r, n, axis="y", rot=0.0, rz=None):
    """Points of a horizontal (axis y) / other-axis n-gon around centre."""
    c = np.asarray(centre, float)
    rz = r if rz is None else rz
    pts = []
    for k in range(n):
        a = rot + 2 * math.pi * k / n
        u, v = r * math.cos(a), rz * math.sin(a)
        if axis == "y":
            pts.append(c + (u, 0, v))
        elif axis == "x":
            pts.append(c + (0, u, v))
        else:
            pts.append(c + (u, v, 0))
    return pts


def post(y0, y1, r0, r1=None, n=8, colour=GALV, x=0.0, z=0.0, rot=None, caps=(False, True)):
    """Vertical (tapered) post."""
    r1 = r0 if r1 is None else r1
    rot = math.pi / n if rot is None else rot
    return loft([ring((x, y0, z), r0, n, "y", rot), ring((x, y1, z), r1, n, "y", rot)], colour, caps)


def bar(p0, p1, r, colour, n=4, caps=False, rot=None):
    """Straight bar from p0 to p1 with an n-gon section (open ends by default: cheap)."""
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    d = p1 - p0
    d /= np.linalg.norm(d)
    u = np.cross(d, (0, 1, 0) if abs(d[1]) < 0.9 else (1, 0, 0))
    u /= np.linalg.norm(u)
    v = np.cross(d, u)
    rot = math.pi / n if rot is None else rot
    rings = []
    for p in (p0, p1):
        rings.append([p + r * (math.cos(rot + 2 * math.pi * k / n) * u + math.sin(rot + 2 * math.pi * k / n) * v)
                      for k in range(n)])
    return loft(rings, colour, (caps, caps))


def xform(meshes, M):
    out = []
    for m in meshes:
        c = m.copy()
        c.apply_transform(M)          # trimesh flips the winding itself for mirrors
        out.append(c)
    return out


def rot_y(a):
    return trimesh.transformations.rotation_matrix(a, (0, 1, 0))


def rot_x(a):
    return trimesh.transformations.rotation_matrix(a, (1, 0, 0))


def rot_z(a):
    return trimesh.transformations.rotation_matrix(a, (0, 0, 1))


def move(meshes, d):
    return xform(meshes, trimesh.transformations.translation_matrix(d))


def face_paint(mesh, colours, seed=0, shade_y=None):
    """Per-face colours (cycled / hashed from a palette) on an unmerged copy; optional darkening towards
    the bottom (shade_y = (y_low, y_high))."""
    m = mesh.copy()
    m.unmerge_vertices()
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(colours), len(m.faces))
    cols = np.array([colours[i] for i in idx], float)
    if shade_y is not None:
        fy = m.vertices[m.faces].mean(axis=1)[:, 1]
        t = np.clip((fy - shade_y[0]) / max(shade_y[1] - shade_y[0], 1e-3), 0, 1)
        cols *= (0.82 + 0.18 * t)[:, None]
    rgba = np.column_stack([cols, np.ones(len(cols))])
    vc = (np.repeat(rgba, 3, axis=0) * 255).astype(np.uint8)
    m.visual = trimesh.visual.ColorVisuals(m, vertex_colors=vc)
    return m


def blob(centre, radii, colours, seed, subdiv=1, jitter=0.12, shade=True):
    """Faceted crown: icosphere (subdiv 1 = 80 faces) scaled to an ellipsoid, vertices jittered."""
    s = trimesh.creation.icosphere(subdivisions=subdiv)
    rng = np.random.default_rng(seed)
    v = s.vertices * (1.0 + rng.uniform(-jitter, jitter, (len(s.vertices), 1)))
    v = v * np.asarray(radii) + np.asarray(centre)
    m = trimesh.Trimesh(v, s.faces, process=False)
    c = np.asarray(centre)
    return face_paint(m, colours, seed, (c[1] - radii[1], c[1] + radii[1]) if shade else None)


# --- writing ---------------------------------------------------------------------------------------------

def tris_of(parts):
    return int(sum(len(p.faces) for p in parts if p is not None))


def write(name, nodes):
    sc = trimesh.Scene()
    counts = {}
    for node, parts in nodes:
        m = trimesh.util.concatenate([q for q in parts if q is not None])
        sc.add_geometry(m, node_name=node, geom_name=f"{name}_{node}")
        counts[node] = len(m.faces)
    path = os.path.join(OUT, f"{name}.glb")
    sc.export(path, include_normals=True)    # flat normals (Godot would smooth shallow angles)
    TRIS[name] = (sum(counts.values()), counts)
    print(f"wrote {os.path.relpath(path, ROOT)}  ({sum(counts.values())} tris: "
          + ", ".join(f"{k} {v}" for k, v in counts.items()) + ")")
    return counts


def bounds(parts):
    m = trimesh.util.concatenate([q for q in parts if q is not None])
    return [[round(float(v), 3) for v in m.bounds[0]], [round(float(v), 3) for v in m.bounds[1]]]


def part(name, kind, nodes, **info):
    counts = write(name, nodes)
    entry = {"file": RES + name + ".glb", "kind": kind, "tris": sum(counts.values()), "nodes": {}}
    node_info = info.pop("node_info", {})
    for node, parts in nodes:
        e = {"tris": counts[node], "bounds": bounds(parts)}
        e.update(node_info.get(node, {}))
        entry["nodes"][node] = e
    entry.update(info)
    KIT["parts"][name] = entry


# =========================================================================================================
# Signs
# =========================================================================================================
SIGN_Z = -0.05       # sign plate front (faces at SIGN_Z - 0.002, legend glyphs 2 mm further)
FACE_Z = SIGN_Z - 0.002
LEGEND_Z = SIGN_Z - 0.004
POLE_R = 0.038       # 76 mm galvanised sign pole
SIGN_Y = 2.6         # default sign centre (underside >= 2.2 m above a footway / cycle path, RVV BABW)


def sign_pole():
    return [post(0.0, 1.0, POLE_R, n=8, colour=GALV, caps=(False, True))]


def clamps(h, z_back=SIGN_Z + 0.008):
    out = []
    for y in (-h * 0.3, h * 0.3):
        out.append(box(-0.05, 0.05, y - 0.03, y + 0.03, z_back, POLE_R + 0.012, GALV_DK))
    return out


def sign_body(outline, regions, legend=()):
    """Sign node: aluminium plate (convex outline) + coloured front regions + legend parts, around the
    sign centre (0, 0), facing -Z."""
    p = [plate(outline, SIGN_Z, SIGN_Z + 0.02, SIGN_BACK)]
    for geom, col in regions:
        p += faces_xy(geom, FACE_Z, col)
    p += list(legend)
    return p


# 7-segment glyphs (unit height 1, width 0.56, origin at the bottom centre, facing -Z) -----------------------
SEG_T = 0.15
SEG_W = 0.56


def seg_quads(segs, colour, z=0.0, h=1.0, x0=0.0):
    """segs: subset of 'abcdefg' (a top, b top right, c bottom right, d bottom, e bottom left, f top left,
    g middle) plus 'v' (centre vertical) and 'h' (centre half-height bar) for letters."""
    w, t = SEG_W * h, SEG_T * h
    hx = w / 2
    R = {
        "a": (-hx, hx, h - t, h), "d": (-hx, hx, 0.0, t), "g": (-hx, hx, h / 2 - t / 2, h / 2 + t / 2),
        "b": (hx - t, hx, h / 2, h), "c": (hx - t, hx, 0.0, h / 2), "e": (-hx, -hx + t, 0.0, h / 2),
        "f": (-hx, -hx + t, h / 2, h), "v": (-t / 2, t / 2, 0.0, h),
    }
    geoms = [sg.box(x0 + R[s][0], R[s][2], x0 + R[s][1], R[s][3]) for s in segs if s in R]
    return faces_xy(so.unary_union(geoms), z, colour)


DIGITS = {"0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc", "5": "afgcd", "6": "afgedc",
          "7": "abc", "8": "abcdefg", "9": "abcdfg", "T": "defg"}


def sign_digits():
    """Glyph nodes for sign numbers: K* black, W* white, G* grey; digits 0-9, T (the 't' of C21 tonnes),
    C (decimal comma). Unit height 1 m, origin at the glyph's bottom centre, face at z 0 looking -Z."""
    nodes = []
    for prefix, col in (("K", SIGN_BLACK), ("W", SIGN_WHITE), ("G", SIGN_GREY)):
        for ch, segs in DIGITS.items():
            nodes.append((prefix + ch, seg_quads(segs, col)))
        nodes.append((prefix + "C", faces_xy(sg.Polygon([(-0.07, 0.0), (0.07, 0.0), (0.07, 0.15), (0.0, -0.16)]),
                                             0.0, col)))
    part("sign_digits", "glyphs", nodes,
         about="7-segment style glyphs for the numbers on signs (speed, height, weight, hectometre, exit numbers): "
               "K0-K9 / KT / KC black, W* white, G* grey (A2 end-of-limit). Place one node per character.",
         frame="glyph plane x/y, face at z 0 looking -Z (like the sign faces); origin at the glyph's bottom centre",
         dims={"height": 1.0, "width": SEG_W, "advance": 0.72, "comma_advance": 0.3},
         node_info={n: {"stretch": "uniform", "unit": 1.0} for n, _ in nodes},
         assembly={"text": "for each character c of the string (advance a = 0.72 h, comma 0.3 h, total = sum): node "
                           "<colour><c> at number_face.centre + (-(u_i + a_i/2), -h/2, -0.001) with scale h, where u_i "
                           "runs from -total/2 in reading order: the faces look -Z, so the reader's right is -X; "
                           "h = number_face.glyph_height",
                   "colours": {"K": "black (RVV signs)", "W": "white (blue / green plates)", "G": "grey (A2)"}},
         use={"for": "every sign's attach.number_face (see each sign part)"})


def number_face(centre_y, w, h, glyph_h, colour="K"):
    return {"centre": [0.0, round(centre_y, 3), round(LEGEND_Z, 4)], "size": [w, h], "facing": "-Z",
            "glyph_height": glyph_h, "glyphs": colour}


def round_sign(name, about, d, regions_fn, legend_fn=None, attach=None, use=None, default_text=None):
    r = d / 2
    outline = ngon(r, 12, math.pi / 12)
    disc = sg.Polygon(ngon(r, 12, math.pi / 12))
    regions = regions_fn(disc, r)
    legend = legend_fn(r) if legend_fn else []
    sign = sign_body(outline, regions, legend) + clamps(d)
    part(name, "sign", [("Pole", sign_pole()), ("Sign", sign)],
         about=about, **sign_common(d, d, attach, use, default_text))


def sign_common(w, h, attach, use, default_text=None, y=SIGN_Y):
    info = dict(
        frame="point frame: origin on the ground at the pole; traffic approaches along +Z and sees the face (looking "
              "-Z); stand it ~0.6-1.5 m beside the paved edge on the traffic's right (x < 0 of the road)",
        dims={"sign_width": round(w, 3), "sign_height": round(h, 3), "default_centre_y": y,
              "pole_diameter": 2 * POLE_R, "sizes": "RVV 'middel' size; scale the Sign node by 1.5 on motorways / "
                                                     "fast N-roads (groot) and 0.67 in 30 km/h zones (klein)"},
        node_info={"Pole": {"stretch": "y", "unit": 1.0, "place": "position (0, 0, 0), scale y = Y + s h/2 - 0.05"},
                   "Sign": {"stretch": "uniform (sign size)", "place": "position (0, Y, 0), scale s"}},
        assembly={"Y": "sign centre height (default_centre_y; under a second sign: Y - (h + 0.1))",
                  "s": "size factor (1 = middel)",
                  "Pole": {"position": [0, 0, 0], "scale": [1, "Y + s * %.3f - 0.05" % (h / 2), 1]},
                  "Sign": {"position": [0, "Y", 0], "scale": ["s", "s", "s"]}},
        attach=attach or {}, use=use or {})
    if default_text:
        info["attach"]["default_text"] = default_text
    return info


def signs():
    # A1 maximum speed: white disc, red rim (RVV: rim 1/10 of the diameter) ---------------------------------
    def red_rim(disc, r):
        inner = sg.Polygon(ngon(r * 0.80, 12, math.pi / 12))
        return [(disc.difference(inner), SIGN_RED), (inner, SIGN_WHITE)]

    round_sign("sign_speed", "A1 maximum speed (maximumsnelheid): white disc with a red rim. The number goes on "
               "attach.number_face with the sign_digits K glyphs (e.g. 50, 80, 100).", 0.6, red_rim,
               attach={"number_face": number_face(0.0, 0.42, 0.26, 0.24)},
               use={"data": "official WKD 'Maximum snelheden' (r maxspeed, osm:maxspeed) at every change of the limit "
                             "along a road, facing the traffic entering the new limit, both sides of one-way roads "
                             "with >= 2 lanes; repeat after junctions (at the start of each road piece) on roads whose "
                             "limit differs from the default for its kind (no sign needed for 50 inside / 80 outside "
                             "built-up areas, so skip those); OSM maxspeed where no WKD; maxspeed:conditional -> add "
                             "a sub-plate later",
                    "scale": "1.5 on motorways (900 mm), 0.67 in 30 zones"}, default_text="50")

    # A2 end of maximum speed: white disc, thin black rim, grey number, black diagonal stripes
    def end_rim(disc, r):
        inner = sg.Polygon(ngon(r * 0.95, 12, math.pi / 12))
        stripes = []
        for k in (-1, 0, 1):
            s = sg.box(-r * 1.2, -0.012, r * 1.2, 0.012)
            s = sa.translate(sa.rotate(s, 45, origin=(0, 0)), k * 0.032, -k * 0.032)
            stripes.append(s)
        band = so.unary_union(stripes).intersection(inner)
        return [(disc.difference(inner), SIGN_BLACK), (inner.difference(band), SIGN_WHITE), (band, SIGN_BLACK)]

    round_sign("sign_speed_end", "A2 end of maximum speed (einde maximumsnelheid): white disc, thin black rim, grey "
               "number (sign_digits G glyphs, drawn over the stripes) crossed by black diagonal stripes.", 0.6, end_rim,
               attach={"number_face": number_face(0.0, 0.42, 0.26, 0.24, "G")},
               use={"data": "end of a zone limit: WKD speed change from a zone (30 km/h zone, maxspeed:type / "
                             "zone:maxspeed) back to the default; rare in NL (zone boards are used more)"},
               default_text="30")

    # C19 maximum height: red rim, black triangles at the top and bottom pointing at the number
    def height_regions(disc, r):
        regs = red_rim(disc, r)
        tri_top = sg.Polygon([(-0.07, 0.205), (0.07, 0.205), (0.0, 0.125)])
        tri_bot = sg.Polygon([(-0.07, -0.205), (0.07, -0.205), (0.0, -0.125)])
        arrows = tri_top.union(tri_bot)
        regs[1] = (regs[1][0].difference(arrows), SIGN_WHITE)
        regs.append((arrows, SIGN_BLACK))
        return regs

    round_sign("sign_height", "C19 maximum height (maximum hoogte): red rim, black triangles above and below the "
               "height (e.g. 3,8 m: glyphs K3 KC K8) on attach.number_face.", 0.6, height_regions,
               attach={"number_face": number_face(0.0, 0.36, 0.2, 0.17)},
               use={"data": "official WKD 'Hoogtebeperkingen' / OSM maxheight on the road below a structure: one at "
                             "the structure face (on its edge beam or a pole) and one at the last junction before it "
                             "(vooraankondiging); generator clearance list gives the spot"},
               default_text="3,8")

    round_sign("sign_weight", "C21 maximum total weight (maximum massa): white disc, red rim, the weight + t "
               "(e.g. K1 K5 KT = 15 t) on attach.number_face.", 0.6, red_rim,
               attach={"number_face": number_face(0.0, 0.42, 0.24, 0.2)},
               use={"data": "official WKD 'Lastbeperkingen' / OSM maxweight: both ends of the restricted piece "
                             "(bridges, rural roads); trucks route around these"},
               default_text="15T")

    # B7 stop: red octagon, white border, 'STOP' --------------------------------------------------------------
    d = 0.7
    r = d / 2 / math.cos(math.pi / 8)
    oct_out = ngon(r, 8, math.pi / 8)
    octo = sg.Polygon(oct_out)
    inner = sg.Polygon(ngon(r * 0.90, 8, math.pi / 8))
    legend = []
    h, x0 = 0.15, -0.165
    for k, segs in enumerate(("afgcd", "", "abcdef", "abfge")):
        x = x0 + k * 0.11
        if k == 1:     # T: top bar + centre stem
            legend += faces_xy(sg.box(x - 0.042, h / 2 - 0.022, x + 0.042, h / 2), LEGEND_Z, SIGN_WHITE)
            legend += faces_xy(sg.box(x - 0.011, -h / 2, x + 0.011, h / 2 - 0.022), LEGEND_Z, SIGN_WHITE)
        else:
            legend += move(seg_quads(segs, SIGN_WHITE, 0.0, h, x), (0.0, -h / 2, LEGEND_Z))
    sign = sign_body(oct_out, [(octo.difference(inner), SIGN_WHITE), (inner, SIGN_RED)], legend) \
        + [box(-0.05, 0.05, -0.03, 0.03, SIGN_Z + 0.008, POLE_R + 0.012, GALV_DK)]
    part("sign_stop", "sign", [("Pole", sign_pole()), ("Sign", sign)],
         about="B7 stop (stop): red octagon with a white border and STOP in block letters.",
         **sign_common(d, d, {}, {"data": "OSM highway=stop nodes (direction tag) on the minor approach, at the stop "
                                          "line from junctions.marks; rare in NL - most minor legs get B6"}))

    # B6 give way: inverted triangle, red border, white centre ------------------------------------------------
    side = 0.9
    hgt = side * math.sqrt(3) / 2
    cy = hgt / 3                        # centroid: the sign is hung at its centroid
    tri = [(-side / 2, hgt - cy), (side / 2, hgt - cy), (0.0, -cy)]
    T = sg.Polygon(tri)
    inner = sa.scale(T, 0.62, 0.62, origin=(0, 0))
    rim = sa.scale(T, 0.95, 0.95, origin=(0, 0))
    sign = sign_body(tri, [(T.difference(rim), SIGN_WHITE), (rim.difference(inner), SIGN_RED), (inner, SIGN_WHITE)]) \
        + clamps(0.5)
    part("sign_give_way", "sign", [("Pole", sign_pole()), ("Sign", sign)],
         about="B6 give way (voorrang verlenen): inverted triangle with a red border; the Dutch sign also stands at "
               "every roundabout entry (with 'shark teeth' painted on the road).",
         **sign_common(side, hgt, {"hang_point": "the triangle's centroid is the sign origin"},
                       {"data": "junctions.find(): minor legs of priority junctions and roundabout entries "
                                "(the same legs that get give-way teeth in junctions.marks); OSM highway=give_way "
                                "nodes; cycle paths crossing a main road"}))

    # B1 priority road: yellow square on its point, white border, black edge -----------------------------------
    s = 0.5
    rr = s / math.sqrt(2)
    dia = [(rr, 0.0), (0.0, rr), (-rr, 0.0), (0.0, -rr)]
    D = sg.Polygon(dia)
    edge = sa.scale(D, 0.97, 0.97, origin=(0, 0))
    white = sa.scale(D, 0.62, 0.62, origin=(0, 0))
    sign = sign_body(dia, [(D.difference(edge), SIGN_BLACK), (edge.difference(white), SIGN_WHITE),
                           (white, SIGN_YELLOW)]) + clamps(0.5)
    part("sign_priority", "sign", [("Pole", sign_pole()), ("Sign", sign)],
         about="B1 priority road (voorrangsweg): orange-yellow square on its point with a white border and thin black "
               "edge.",
         **sign_common(2 * rr, 2 * rr, {}, {"data": "major legs of priority junctions outside built-up areas "
                                                    "(junctions.find type 'priority', major = highest RANK), just after "
                                                    "the junction; OSM priority_road=designated"}))

    # H1/H2 built-up area boundary: blue plate, white border; back = H2 with a red bar ----------------------
    w, h = 1.4, 0.65
    rect = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
    R0 = sg.Polygon(rect)
    b1 = R0.buffer(-0.025, join_style=2)
    b2 = R0.buffer(-0.045, join_style=2)
    front = [(R0.difference(b1), SIGN_BLUE), (b1.difference(b2), SIGN_WHITE), (b2, SIGN_BLUE)]
    reg = []
    for geom, col in front:
        reg += faces_xy(geom, FACE_Z, col)
    zb = SIGN_Z + 0.022
    bar_ = sa.rotate(sg.box(-w, -0.03, w, 0.03), -math.degrees(math.atan2(h, w)), origin=(0, 0)).intersection(b2)
    back = [(R0.difference(b1), SIGN_BLUE), (b1.difference(b2), SIGN_WHITE), (b2.difference(bar_), SIGN_BLUE),
            (bar_, SIGN_RED)]
    for geom, col in back:
        reg += faces_xy(geom, zb, col, nz=1.0)
    plate_ = [plate(rect, SIGN_Z, SIGN_Z + 0.02, SIGN_BACK)]
    poles = []
    for x in (-0.5, 0.5):
        poles += move(sign_pole(), (x, 0, SIGN_Z + 0.02 + POLE_R))
    sign = plate_ + reg
    for x in (-0.5, 0.5):
        sign += move(clamps(h, SIGN_Z + 0.02), (x, 0, SIGN_Z + 0.02 + POLE_R - POLE_R))
    part("sign_place", "sign", [("Poles", poles), ("Sign", sign)],
         about="H1 / H2 place-name sign at a built-up area boundary (komgrens): blue plate with a white border; the "
               "front (looking -Z) is H1 'begin built-up area', the back is H2 'end' with a red diagonal bar. Two "
               "posts. The place name goes on attach.name_face (white, front and back).",
         frame="point frame: origin on the ground between the two posts; traffic entering the built-up area drives "
               "along +Z and sees H1; traffic leaving sees the back (H2)",
         dims={"sign_width": w, "sign_height": h, "default_centre_y": 2.0, "post_x": [-0.5, 0.5]},
         node_info={"Poles": {"stretch": "y", "unit": 1.0, "place": "scale y = Y + %.3f - 0.05" % (h / 2)},
                    "Sign": {"stretch": None, "place": "position (0, Y, 0)"}},
         assembly={"Y": "sign centre height, default 2.0",
                   "Poles": {"position": [0, 0, 0], "scale": [1, "Y + %.3f" % (h / 2 - 0.05), 1]},
                   "Sign": {"position": [0, "Y", 0]}},
         attach={"name_face": {"centre": [0.0, 0.03, round(FACE_Z - 0.001, 4)], "size": [w - 0.14, 0.3],
                               "facing": "-Z", "colour": "white"},
                 "name_face_back": {"centre": [0.0, 0.03, round(zb + 0.001, 4)], "size": [w - 0.14, 0.3],
                                    "facing": "+Z", "colour": "white"}},
         use={"data": "official WKD 'Komgrenzen' (nl:kom changes along a road, r['official']): one sign per boundary "
                      "crossing of each road, on the right for traffic entering; the name from the WKD record / OSM "
                      "place polygon (municipality / woonplaats)"})


def direction_panel():
    """Blue motorway route sign for the infra gantry: unit Panel exactly like infra gantry Panel (1 x 1 m,
    origin bottom centre, face looking -Z), + lane arrows and route shields."""
    pnl = infra.panel()
    arrow = sg.Polygon([(-0.04, 0.5), (0.04, 0.5), (0.04, 0.16), (0.12, 0.16), (0.0, 0.0), (-0.12, 0.16),
                        (-0.04, 0.16)])
    arr = faces_xy(sa.translate(arrow, 0, -0.25), -0.04, SIGN_WHITE)
    shield = [plate([(-0.22, -0.13), (0.22, -0.13), (0.22, 0.13), (-0.22, 0.13)], -0.045, -0.035, SIGN_WHITE)]
    shield += faces_xy(sg.box(-0.2, -0.11, 0.2, 0.11), -0.0455, SIGN_RED)
    eshield = [plate([(-0.22, -0.13), (0.22, -0.13), (0.22, 0.13), (-0.22, 0.13)], -0.045, -0.035, SIGN_WHITE)]
    eshield += faces_xy(sg.box(-0.2, -0.11, 0.2, 0.11), -0.0455, SIGN_GREEN)
    part("direction_panel", "sign",
         [("Panel", pnl), ("Arrow", arr), ("Shield", shield), ("EShield", eshield)],
         about="Dutch motorway direction sign (blauw bord) for the infra gantry / cantilever: Panel = the same unit "
               "board as infra gantry Panel (1 x 1 m blue with a white border, scaled to w x h), plus white lane "
               "arrows (pointing down at the lanes) and route shields: red A-road (Shield) and green E-route "
               "(EShield) with white edges; their numbers use sign_digits W glyphs, destinations a Label3D.",
         frame="as infra gantry Panel: origin at the bottom centre of the board, face looking -Z (traffic along +Z)",
         dims={"unit": 1.0, "arrow_height": 0.5, "shield": [0.44, 0.26]},
         node_info={"Panel": {"stretch": "x, y", "unit": 1.0, "place": "as infra gantry assembly.Panel: position "
                                                                       "(x, truss_bottom + 0.2, -sign_front_z) scale (w, h, 1)"},
                    "Arrow": {"stretch": "uniform", "place": "one per lane under the destinations: position "
                                                             "(lane_x, panel_y + 0.35 s, panel_z) scale s (s = 1..1.4)"},
                    "Shield": {"stretch": "uniform", "place": "top left (as read; the reader's left is +X) of a "
                                                              "destination block: position (panel_x + w/2 - 0.45, "
                                                              "panel_y + h - 0.4, panel_z)"},
                    "EShield": {"stretch": "uniform", "place": "right of the A shield as read: x - 0.5"}},
         assembly={"Panel": {"position": ["x", "truss_bottom + 0.2", "sign_front_z"], "scale": ["w", "h", 1]},
                   "Arrow": {"position": ["lane_x", "panel_y + 0.35", "sign_front_z"], "per": "lane"},
                   "Shield": {"position": ["x + w/2 - 0.45", "panel_y + h - 0.4", "sign_front_z"]},
                   "EShield": {"position": ["x + w/2 - 0.95", "panel_y + h - 0.4", "sign_front_z"]}},
         attach={"destination_face": "the board's blue area: x -w/2+0.1 .. w/2-0.1, y 0.1 .. h-0.1 (scaled), white "
                                     "text; reading direction is -X (face looks -Z)", "shield_number_face": {"centre": [0.0, 0.0, -0.047], "size": [0.36, 0.18],
                                                                    "glyph_height": 0.15, "glyphs": "W"}},
         use={"data": "infra gantry / gantry_cantilever before motorway exits (junctions.ramps; 600 m, 300 m and at the "
                      "gore), text from OSM destination / destination:ref (NWB has no destinations); route shields from "
                      "ref (A15) and int_ref (E31)"})


def exit_number():
    w, h = 0.9, 0.5
    rect = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
    R0 = sg.Polygon(rect)
    b1 = R0.buffer(-0.02, join_style=2)
    b2 = R0.buffer(-0.035, join_style=2)
    arrow = sa.translate(sa.rotate(sg.Polygon([(-0.03, -0.12), (0.03, -0.12), (0.03, 0.04), (0.08, 0.04), (0.0, 0.13),
                                               (-0.08, 0.04), (-0.03, 0.04)]), -45, origin=(0, 0)), 0.3, 0.0)
    num = sg.box(-0.38, -0.17, 0.16, 0.17)
    regs = [(R0.difference(b1), SIGN_BLUE), (b1.difference(b2), SIGN_WHITE),
            (b2.difference(arrow).difference(num), SIGN_BLUE), (arrow, SIGN_WHITE), (num, SIGN_WHITE)]
    sign = sign_body(rect, regs)
    poles = []
    for x in (-0.3, 0.3):
        poles += move(sign_pole(), (x, 0, 0))
    for x in (-0.3, 0.3):
        sign += move(clamps(h), (x, 0, 0))
    part("sign_exit", "sign", [("Poles", poles), ("Sign", sign)],
         about="Exit number sign at the gore (uitrit / afritnummer): blue plate with a white border, a white number "
               "field (sign_digits K glyphs) and an arrow up-right towards the slip road.",
         frame="point frame: origin on the ground between the posts in the gore (verdrijvingsvlak nose); faces the "
               "traffic on the main carriageway (looking -Z)",
         dims={"sign_width": w, "sign_height": h, "default_centre_y": 1.6},
         node_info={"Poles": {"stretch": "y", "unit": 1.0, "place": "scale y = Y + %.2f" % (h / 2 - 0.05)},
                    "Sign": {"stretch": "uniform", "place": "position (0, Y, 0)"}},
         assembly={"Y": "1.6", "Poles": {"position": [0, 0, 0], "scale": [1, "Y + %.2f" % (h / 2 - 0.05), 1]},
                   "Sign": {"position": [0, "Y", 0]}},
         attach={"number_face": number_face(0.0, 0.5, 0.3, 0.24)},
         use={"data": "OSM highway=motorway_junction nodes (ref = exit number) at the gore of each exit "
                      "(junctions.gores start point), behind the crash cushion if there is one"})


# =========================================================================================================
# Traffic lights
# =========================================================================================================

def head(n_lamps=3, lamp_r=0.1, pitch=0.3, width=0.32, depth=0.24, backplate=True):
    """Signal head around (0, 0) = bottom centre on the pole axis, lamps facing -Z. Returns
    (housing parts, [lamp node parts...])."""
    hh = n_lamps * pitch + 0.05
    zf = -0.07 - depth                          # housing front
    hs = [bbox(-width / 2, width / 2, 0.0, hh, zf, -0.07, SIGN_BLACK, r=0.03),
          box(-0.05, 0.05, 0.1, 0.2, -0.08, POLE_R + 0.03, GALV_DK), box(-0.05, 0.05, hh - 0.2, hh - 0.1, -0.08,
                                                                         POLE_R + 0.03, GALV_DK)]
    if backplate:
        bw, bh = width + 0.22, hh + 0.2
        bp = sg.box(-bw / 2, -0.1, bw / 2, hh + 0.1)
        hs.append(plate([(-bw / 2, -0.1), (bw / 2, -0.1), (bw / 2, hh + 0.1), (-bw / 2, hh + 0.1)],
                        -0.07 - depth * 0.55, -0.07 - depth * 0.55 + 0.012, SIGN_BLACK))
        hs += faces_xy(bp.difference(bp.buffer(-0.035, join_style=2)), -0.07 - depth * 0.55 - 0.002, SIGN_WHITE)
    lamps = []
    for k, col in enumerate((LENS_RED, LENS_AMBER, LENS_GREEN)[3 - n_lamps:] if n_lamps < 3 else
                            (LENS_RED, LENS_AMBER, LENS_GREEN)):
        if n_lamps == 2:
            col = (LENS_RED, LENS_GREEN)[k]
        cy = hh - pitch / 2 - 0.025 - k * pitch
        lamps.append(faces_xy(sg.Polygon(ngon(lamp_r, 10, 0, 0, cy)), zf - 0.002, col))
        # visor (hood): top + two sloped sides
        hs.append(hull([(x, y, z) for x, y in ((-lamp_r * 1.15, cy + lamp_r * 1.1), (lamp_r * 1.15, cy + lamp_r * 1.1),
                                               (-lamp_r * 1.15, cy + lamp_r * 1.1 + 0.02),
                                               (lamp_r * 1.15, cy + lamp_r * 1.1 + 0.02))
                        for z in (zf, zf - lamp_r * 1.6)], SIGN_BLACK))
    return hs, lamps, hh


def traffic_lights():
    hs, lamps, hh = head()
    pole = [post(0.0, 1.0, 0.055, n=8, colour=GALV, caps=(False, True))]
    base = [post(0.0, 0.35, 0.09, 0.075, n=8, colour=GALV_DK, caps=(False, True))]
    lamp_nodes = [("LampRed", lamps[0]), ("LampAmber", lamps[1]), ("LampGreen", lamps[2])]
    emissive = {"LampRed": list(LIT_RED), "LampAmber": list(LIT_AMBER), "LampGreen": list(LIT_GREEN)}
    Y = 2.3
    info_nodes = {"Pole": {"stretch": "y", "unit": 1.0, "place": "scale y = Y + %.2f" % (hh - 0.05)},
                  "Base": {"stretch": None, "place": "position (0, 0, 0)"},
                  "Housing": {"stretch": None, "place": "position (0, Y, 0)"}}
    for n, _ in lamp_nodes:
        info_nodes[n] = {"stretch": None, "place": "same transform as Housing; light it with the json emissive colour",
                         "emissive": emissive[n]}
    part("traffic_light", "signal",
         [("Base", base), ("Pole", pole), ("Housing", hs)] + lamp_nodes,
         about="Dutch traffic light (verkeerslicht) on a 114 mm pole: black housing with three 200 mm lamps under "
               "visors and a black backplate with a white edge. The lenses are separate nodes (modelled dark = "
               "off); light the active one with its 'emissive' colour (red / amber / bluish green).",
         frame="point frame: origin on the ground at the pole, lamps face -Z (traffic along +Z); stand it 0.5-1 m "
               "beyond the stop line on the traffic's right, a second one (repeater) on the far side / median",
         dims={"housing_height": round(hh, 3), "default_housing_y": Y, "lamp_diameter": 0.2},
         node_info=info_nodes,
         assembly={"Y": "housing bottom, default %.1f" % Y,
                   "Base": {"position": [0, 0, 0]},
                   "Pole": {"position": [0, 0, 0], "scale": [1, "Y + %.2f" % (hh - 0.05), 1]},
                   "Housing": {"position": [0, "Y", 0]}, "LampRed": {"position": [0, "Y", 0]},
                   "LampAmber": {"position": [0, "Y", 0]}, "LampGreen": {"position": [0, "Y", 0]}},
         attach={"emissive": emissive, "cycle": "red -> green -> amber (3 s) -> red; flashing amber at night"},
         use={"data": "OSM highway=traffic_signals (R.signals, junctions.find type 'signals'): one per approach at "
                      "the stop line from junctions.marks (right side), plus a far-side repeater; use "
                      "traffic_light_arm instead on approaches with >= 2 lanes"})

    # mast arm (galg) ------------------------------------------------------------------------------------------
    mast = [post(0.0, 6.4, 0.13, 0.095, n=10, colour=GALV, caps=(False, True))]
    mast_base = [post(0.0, 0.4, 0.2, 0.17, n=10, colour=GALV_DK, caps=(False, True))]
    ARM_Y = 6.0
    arm = [loft([ring((0.0, ARM_Y, 0.0), 0.07, 8, "x", math.pi / 8), ring((1.0, ARM_Y, 0.0), 0.07, 8, "x", math.pi / 8)],
                GALV, (False, False))]
    hs2, lamps2, hh2 = head(backplate=True)
    hs2.append(bar((0, hh2, 0.0), (0, hh2 + 0.45, 0.0), 0.03, GALV_DK, 6))
    hs2.append(box(-0.1, 0.1, hh2 + 0.4, hh2 + 0.5, -0.1, 0.1, GALV_DK))
    hang = ARM_Y - 0.07 - hh2 - 0.45
    info2 = {"Base": {"stretch": None}, "Mast": {"stretch": None, "place": "position (0, 0, 0)"},
             "Arm": {"stretch": "x", "unit": 1.0, "place": "position (0, 0, 0), scale x = R (reach, 4-12 m)"},
             "Housing": {"stretch": None, "place": "one per lane under the arm: position (lane_x, %.2f, 0)" % hang}}
    for n, _ in lamp_nodes:
        info2[n] = {"stretch": None, "place": "same transform as each Housing", "emissive": emissive[n]}
    part("traffic_light_arm", "signal",
         [("Base", mast_base), ("Mast", mast), ("Arm", arm), ("Housing", hs2),
          ("LampRed", lamps2[0]), ("LampAmber", lamps2[1]), ("LampGreen", lamps2[2])],
         about="Mast-arm traffic light (galg): 6.4 m tapered mast on the traffic's right, a horizontal arm over the "
               "lanes and heads hanging under it above each lane (same head + lamp nodes as traffic_light). A normal "
               "traffic_light on the mast (housing at 2.3 m) is usual as well.",
         frame="point frame: origin on the ground at the mast; the arm reaches along +X (the traffic's left) over "
               "the road, heads face -Z (traffic along +Z) - like infra gantry_cantilever",
         dims={"arm_y": ARM_Y, "head_hang_y": round(hang, 3), "mast_height": 6.4, "reach": [3.0, 12.0]},
         node_info=info2,
         assembly={"R": "reach = distance from the mast to the far edge of the last lane",
                   "Base": {"position": [0, 0, 0]}, "Mast": {"position": [0, 0, 0]},
                   "Arm": {"position": [0, 0, 0], "scale": ["R", 1, 1]},
                   "Housing": {"position": ["lane_x", round(hang, 3), 0], "per": "lane"},
                   "Lamp*": {"position": ["lane_x", round(hang, 3), 0], "per": "lane"}},
         attach={"emissive": emissive, "pole_head": "add traffic_light Housing + lamps at (0, 2.3, 0) on the mast"},
         use={"data": "OSM highway=traffic_signals approaches with >= 2 lanes (r lanes per direction) or a speed "
                      ">= 70 km/h"})

    # cycle + pedestrian signals -------------------------------------------------------------------------------
    for name, n, about in (("signal_cycle", 3, "Cycle signal (fietslicht): small 3-lamp head (100 mm lamps, "
                                                 "bicycle symbols left to the lens material) at 2.0 m and a "
                                                 "push-button box (drukknop) at 1.0 m facing the cycle path."),
                           ("signal_ped", 2, "Pedestrian signal (voetgangerslicht): 2-lamp head (red standing, green "
                                              "walking) at 2.1 m and a push-button box with a tactile cone (rateltikker) "
                                              "at 1.0 m.")):
        hs3, lamps3, hh3 = head(n, 0.06, 0.17, 0.2, 0.15, backplate=False)
        btn = [bbox(-0.07, 0.07, 0.95, 1.2, -0.17, -0.06, SIGN_BLACK, r=0.015),
               faces_xy(sg.box(-0.05, 1.06, 0.05, 1.16), -0.172, SIGN_YELLOW)[0],
               box(-0.025, 0.025, 0.99, 1.03, -0.19, -0.17, SIGN_WHITE)]
        pole3 = [post(0.0, 1.0, 0.045, n=8, colour=GALV, caps=(False, True))]
        Y3 = 2.0 if n == 3 else 2.1
        nodes = [("Pole", pole3), ("Housing", hs3), ("Button", btn)]
        cols = ("LampRed", "LampAmber", "LampGreen") if n == 3 else ("LampRed", "LampGreen")
        nodes += [(c, lamps3[k]) for k, c in enumerate(cols)]
        ni = {"Pole": {"stretch": "y", "unit": 1.0, "place": "scale y = Y + %.2f" % hh3},
              "Housing": {"stretch": None, "place": "position (0, Y, 0)"},
              "Button": {"stretch": None, "place": "position (0, 0, 0) (modelled at 1.0 m); rotate the pole so it "
                                                   "faces the waiting cyclist / pedestrian"}}
        for c in cols:
            ni[c] = {"stretch": None, "place": "same transform as Housing", "emissive": emissive[c]}
        part(name, "signal", nodes, about=about,
             frame="point frame: origin on the ground at the pole, head and button face -Z (towards the waiting "
                   "user)",
             dims={"housing_height": round(hh3, 3), "default_housing_y": Y3},
             node_info=ni,
             assembly={"Y": str(Y3), "Pole": {"position": [0, 0, 0], "scale": [1, "Y + %.2f" % hh3, 1]},
                       "Housing": {"position": [0, "Y", 0]}, "Button": {"position": [0, 0, 0]}},
             attach={"emissive": {c: emissive[c] for c in cols}},
             use={"data": ("cycleway / cycle lanes at signal junctions (junctions.find 'signals' with a cycleway leg); "
                           "OSM crossing=traffic_signals on highway=cycleway") if n == 3 else
                          ("OSM crossing=traffic_signals on footway crossings / highway=crossing with "
                           "crossing=traffic_signals; both kerbs of each crossing")})


# =========================================================================================================
# Roadside: noise barrier, crash cushion, reflector post, bollard, hectometre post, street lamps
# =========================================================================================================
NB_BAY = 5.0
NB_PLINTH = 0.5


def noise_barrier():
    """Edge frame: traffic face at x 0, the barrier stands on the reference line; bay z 0..5, post at z 0."""
    plinth = [box(0.0, 0.22, -0.3, NB_PLINTH, 0.0, NB_BAY, CONCRETE)]
    post_ = [box(0.02, 0.20, 0.0, 1.0, -0.09, 0.09, GALV_DK), box(0.10, 0.12, 0.0, 1.0, -0.1, 0.1, GALV_DK)]
    # absorbing aluminium cassettes (grey-green) with horizontal grooves; unit height (y 0..1 from the plinth top)
    panel = [box(0.04, 0.18, 0.0, 1.0, 0.09, NB_BAY - 0.09, (0.46, 0.53, 0.48))]
    for y in (0.25, 0.5, 0.75):
        panel.append(box(0.035, 0.04, y - 0.012, y + 0.012, 0.09, NB_BAY - 0.09, (0.36, 0.42, 0.38)))
    glass = [box(0.09, 0.11, 0.0, 1.0, 0.09, NB_BAY - 0.09, GLASS)]
    gframe = [box(0.07, 0.13, 0.0, 1.0, z0, z1, ANTHRACITE) for z0, z1 in ((0.09, 0.15), (NB_BAY - 0.15, NB_BAY - 0.09))]
    cap = [box(0.0, 0.22, 0.0, 0.08, -0.1, NB_BAY + 0.1, GALV_DK)]
    part("noise_barrier", "linear",
         [("Plinth", plinth), ("Post", post_), ("Panel", panel), ("Glass", glass), ("GlassFrame", gframe), ("Cap", cap)],
         about="Noise barrier (geluidsscherm) bay of 5 m: concrete plinth 0.5 m, HE steel posts, grey-green absorbing "
               "aluminium cassettes with grooves (Panel) or a transparent bay (Glass + GlassFrame, used on viaducts "
               "and near houses), top cap rail. Height H = 2-6 m (stretch).",
         frame="edge frame (X out, Y up, Z along); origin at the plinth foot on the traffic face at the bay start; "
               "the bay fills z 0..5, its post at z 0 (add one post at the end of a run)",
         dims={"bay": NB_BAY, "plinth": NB_PLINTH, "thickness": 0.22, "height": [2.0, 6.0]},
         node_info={
             "Plinth": {"stretch": "z", "unit": NB_BAY, "place": "position (0, 0, 0)"},
             "Post": {"stretch": "y", "unit": 1.0, "place": "position (0, 0, 0), scale y = H"},
             "Panel": {"stretch": "y", "unit": 1.0, "place": "position (0, %.1f, 0), scale y = H - %.1f - 0.08"
                       % (NB_PLINTH, NB_PLINTH)},
             "Glass": {"stretch": "y", "unit": 1.0, "material": "glass", "place": "instead of Panel, same transform"},
             "GlassFrame": {"stretch": "y", "unit": 1.0, "place": "with Glass, same transform"},
             "Cap": {"stretch": "z", "unit": NB_BAY, "place": "position (0, H - 0.08, 0)"}},
         assembly={"H": "barrier height above the plinth foot (OSM height, else 4 m)",
                   "Plinth": {"position": [0, 0, 0]}, "Post": {"position": [0, 0, 0], "scale": [1, "H", 1]},
                   "Panel": {"position": [0, NB_PLINTH, 0], "scale": [1, "H - %.2f" % (NB_PLINTH + 0.08), 1]},
                   "Glass": {"position": [0, NB_PLINTH, 0], "scale": [1, "H - %.2f" % (NB_PLINTH + 0.08), 1]},
                   "Cap": {"position": [0, "H - 0.08", 0]},
                   "run": "bays every 5 m along the barrier line (straight chords; scale z 0.8-1.2 to fit a run)"},
         use={"data": "OSM barrier=noise_barrier (+ wall=noise_barrier, height=*, material=glass -> Glass bays) ways; "
                      "place on the side of the way facing the nearest road (traffic face = out of the road)",
              "classes": ["motorway", "trunk", "primary"]})


def crash_cushion():
    """Point frame: nose at z 0 facing -Z (approaching traffic), body runs back along +Z to z 6."""
    L, W = 6.0, 0.9
    nose = [bbox(-W / 2, W / 2, 0.1, 0.9, 0.0, 0.45, SIGN_YELLOW, r=0.08)]
    for k in range(3):              # black chevrons on the nose face
        x = -0.3 + 0.3 * k
        nose += faces_xy(sg.Polygon([(x - 0.06, 0.2), (x + 0.02, 0.2), (x + 0.1, 0.8), (x + 0.02, 0.8)]), -0.002,
                         SIGN_BLACK)
    body = []
    n = 5
    for k in range(n):
        z0 = 0.45 + k * (L - 0.45) / n
        z1 = z0 + (L - 0.45) / n + 0.08
        w = W / 2 + 0.02 * k
        for s in (1, -1):
            body.append(hull([(s * x, y, z) for x in (w - 0.04, w) for y in (0.25, 0.85) for z in (z0, z1)]
                             + [(s * (w + 0.03), y, z) for y in (0.45, 0.65) for z in (z0, z1)], GALV))
        body.append(box(-w + 0.04, w - 0.04, 0.2, 0.9, z0 + 0.02, z0 + 0.06, GALV_DK))          # diaphragm
    body.append(box(-0.12, 0.12, 0.0, 0.08, 0.3, L, GALV_DK))                                     # rail
    back = [bbox(-0.6, 0.6, 0.0, 0.8, L, L + 0.5, CONCRETE_LT, r=0.05)]
    part("crash_cushion", "point",
         [("Nose", nose), ("Body", body), ("Backstop", back)],
         about="Crash cushion (obstakelbeveiliger, telescoping type) at a gore nose: yellow nose with black chevrons, "
               "five overlapping galvanised bays on a ground rail, concrete backstop where the barrier / guardrail "
               "pair starts.",
         frame="point frame: origin on the ground at the nose, the nose looks -Z at the approaching traffic (traffic "
               "along +Z), the body runs back along +Z into the gore",
         dims={"length": L + 0.5, "width": W, "height": 0.9},
         node_info={"Nose": {"stretch": None}, "Body": {"stretch": "z (0.7..1.3)", "unit": L},
                    "Backstop": {"stretch": None, "place": "position (0, 0, 0) (modelled at z %.1f)" % L}},
         assembly={"Nose": {"position": [0, 0, 0]}, "Body": {"position": [0, 0, 0]},
                   "Backstop": {"position": [0, 0, 0]}},
         attach={"barrier_start_z": L + 0.5,
                 "note": "guardrail (infra) / concrete_barrier runs start at the backstop, one each side of the gore"},
         use={"data": "generator gores (junctions.gores): the nose point where the main road and slip road edges are "
                      "~1.2 m apart, at exits with a barrier in the gore (motorway, trunk); also tunnel / pier fronts "
                      "next to the carriageway"})


def reflector_post():
    """Dutch bermpaal (reflectorpaal): white, rounded-triangle section, black band, red reflector facing -Z."""
    sec = [(-0.06, 0.035), (0.06, 0.035), (0.04, -0.05), (-0.04, -0.05)]
    p = [hull([(x, y, z) for x, z in sec for y in (-0.3, 0.98)] + [(x * 0.8, 1.02, z * 0.8) for x, z in sec], SIGN_WHITE)]
    p.append(hull([(x * 1.01, y, z * 1.01) for x, z in sec for y in (0.8, 0.95)], SIGN_BLACK))
    refl = faces_xy(sg.box(-0.035, 0.83, 0.035, 0.92), -0.0515, (0.85, 0.12, 0.05))
    back = faces_xy(sg.box(-0.03, 0.84, 0.03, 0.91), 0.0365, SIGN_WHITE, nz=1.0)
    back += faces_xy(sg.box(-0.02, 0.86, 0.02, 0.89), 0.0368, (0.92, 0.92, 0.88), nz=1.0)
    part("reflector_post", "post",
         [("Post", p), ("Reflector", refl + back)],
         about="Dutch reflector post (bermpaal / reflectorpaaltje), 1.0 m: white, trapezoid section, black band at the "
               "top with a red reflector facing the approaching traffic (right-hand side of the road) and a white one "
               "on the back (seen by oncoming traffic, for whom the post is on the left).",
         frame="point frame: origin on the ground, red reflector looks -Z (towards traffic along +Z)",
         dims={"height": 1.02},
         node_info={"Post": {"stretch": None}, "Reflector": {"stretch": None, "emissive_when_lit": [1.0, 0.25, 0.1]}},
         assembly={"Post": {"position": [0, 0, 0]}, "Reflector": {"position": [0, 0, 0]}},
         use={"data": "rural roads without lighting (WKD Verlichting lit=no / OSM lit=no, outside nl:kom): every 50 m on "
                      "both sides, 0.5-1 m outside the paved edge (more in bends, R < 300 m: every 25 m); not on "
                      "motorways (guardrails + hm posts) and not where a guardrail runs",
              "classes": ["trunk", "primary", "secondary", "tertiary", "unclassified"]})


def bollard():
    p = [post(0.0, 0.85, 0.07, 0.065, 8, ANTHRACITE, caps=(False, False)),
         loft([ring((0, 0.85, 0), 0.065, 8, "y", math.pi / 8), ring((0, 0.9, 0), 0.045, 8, "y", math.pi / 8)],
              ANTHRACITE, (False, True))]
    band = [post(0.62, 0.72, 0.072, n=8, colour=SIGN_WHITE, caps=(False, False)),
            post(0.72, 0.76, 0.072, n=8, colour=BAND_RED, caps=(False, False))]
    part("bollard", "post",
         [("Bollard", p), ("Band", band)],
         about="Steel bollard (paaltje / afzetpaal), 0.9 m anthracite with a white + red reflective band: closes cycle "
               "paths and bus lanes to cars, protects footways.",
         frame="point frame: origin on the ground",
         dims={"height": 0.9, "diameter": 0.14},
         node_info={"Bollard": {"stretch": None}, "Band": {"stretch": None}},
         assembly={"Bollard": {"position": [0, 0, 0]}, "Band": {"position": [0, 0, 0]}},
         use={"data": "OSM barrier=bollard nodes (on cycleways one in the centre line; on wider ways every 1.6 m across "
                      "the way, leaving 1.5 m gaps)"})


def hm_post():
    p = [box(-0.03, 0.03, -0.3, 1.05, -0.03, 0.03, GALV)]
    plate_ = [plate([(-0.21, 0.98), (0.21, 0.98), (0.21, 1.28), (-0.21, 1.28)], -0.05, -0.03, SIGN_BACK)]
    plate_ += faces_xy(sg.box(-0.21, 0.98, 0.21, 1.28), -0.052, SIGN_GREEN)
    plate_ += faces_xy(sg.box(-0.2, 0.99, 0.2, 1.27).difference(sg.box(-0.19, 1.0, 0.19, 1.26)), -0.053, SIGN_WHITE)
    plate_.append(box(-0.04, 0.04, 1.0, 1.06, -0.03, 0.03, GALV_DK))
    part("hm_post", "post",
         [("Post", p), ("Plate", plate_)],
         about="Hectometre post (hectometerpaaltje), kit version of props.gd hm_post(): galvanised post with a green "
               "plate (white edge) carrying the kilometre value (e.g. 42,3) in sign_digits W glyphs.",
         frame="point frame: origin on the ground, the plate looks -Z (approaching traffic); stand it ~1 m outside "
               "the paved edge / behind the guardrail",
         dims={"height": 1.28, "plate": [0.42, 0.30]},
         node_info={"Post": {"stretch": None}, "Plate": {"stretch": None}},
         assembly={"Post": {"position": [0, 0, 0]}, "Plate": {"position": [0, 0, 0]}},
         attach={"number_face": {"centre": [0.0, 1.13, -0.054], "size": [0.36, 0.2], "facing": "-Z",
                                 "glyph_height": 0.14, "glyphs": "W"}},
         use={"data": "official NWB hectopunten (R.hectopunten: e, n, hm, side, road) -> real number (hm / 10 with "
                      "one decimal); replaces props P_HM / Props.hm_post()",
              "classes": ["motorway", "trunk", "primary"]})


def lamp(name, H_default, outreach, about, use):
    """Edge frame: pole foot at the origin, arm reaches -X over the road (as infra lamp_bracket)."""
    base = [post(0.0, 0.6, 0.11, 0.1, 8, GALV_DK, caps=(False, True)),
            box(-0.08, -0.06, 0.15, 0.45, -0.05, 0.05, GALV)]                 # door on the road side... (cable door)
    pole = [post(0.0, 1.0, 0.085, 0.055, 8, GALV, caps=(False, True))]
    rise = 0.35 if outreach < 2.0 else 0.5
    arm = [bar((0.0, -0.25, 0.0), (-outreach * 0.45, rise * 0.8, 0.0), 0.04, GALV, 6, caps=False),
           bar((-outreach * 0.45, rise * 0.8, 0.0), (-outreach, rise, 0.0), 0.035, GALV, 6, caps=True)]
    hw, hl = 0.17, 0.32 if outreach < 2.0 else 0.4
    hx = -outreach - hl + 0.05
    head_ = [hull([(x, y, z) for x in (-outreach - 0.05, -outreach - 2 * hl) for y in (rise - 0.05, rise + 0.08)
                   for z in (-hw, hw)] + [(x, rise + 0.12, z) for x in (-outreach - 0.15, -outreach - 2 * hl + 0.1)
                                          for z in (-hw * 0.7, hw * 0.7)], ANTHRACITE)]
    light = faces_xy(sg.box(-outreach - 2 * hl + 0.06, -hw + 0.04, -outreach - 0.12, hw - 0.04), 0.0, LED, reader=False)
    light = xform(light, rot_x(-math.pi / 2))          # xy-plane face -> horizontal, normal -Z -> -Y (down)
    light = move(light, (0, rise - 0.052, 0))
    del hx
    part(name, "lamp",
         [("Base", base), ("Pole", pole), ("Arm", arm), ("Head", head_), ("Light", light)],
         about=about,
         frame="edge frame (X out, Y up, Z along) as infra lamp_bracket: origin at the pole foot; the arm reaches "
               "towards -X over the road",
         dims={"default_height": H_default, "outreach": outreach + hl * 2, "light_drop": round(0.05, 3)},
         node_info={"Base": {"stretch": None, "place": "position (0, 0, 0)"},
                    "Pole": {"stretch": "y", "unit": 1.0, "place": "position (0, 0, 0), scale y = H"},
                    "Arm": {"stretch": None, "place": "position (0, H, 0)"},
                    "Head": {"stretch": None, "place": "position (0, H, 0)"},
                    "Light": {"stretch": None, "place": "position (0, H, 0); lens facing down", "emissive": list(LED)}},
         assembly={"H": "pole height (default %.0f m)" % H_default, "Base": {"position": [0, 0, 0]},
                   "Pole": {"position": [0, 0, 0], "scale": [1, "H", 1]}, "Arm": {"position": [0, "H", 0]},
                   "Head": {"position": [0, "H", 0]}, "Light": {"position": [0, "H", 0]}},
         attach={"light_at": [round(-outreach - hl, 3), "H + %.2f" % (rise - 0.06), 0.0],
                 "spot": {"angle_deg": 70, "range": round(H_default * 2.5, 1), "energy_hint": 1.0},
                 "emissive": list(LED)},
         use=use)


def lamps():
    lamp("lamp_urban", 8.0, 1.2,
         "Urban street lamp (kit version of props.gd lamp()): 8 m galvanised pole on a dark base with a cable door, "
         "a short rising arm and a flat LED luminaire. Nodes Base / Pole (stretch) / Arm / Head / Light (the lens, "
         "emissive at night).",
         {"data": "generator _build_props urban lamps (every 32-36 m on the right of urban tertiary-and-up / "
                  "residential roads), WKD Verlichting lit=yes / OSM lit=yes, highway=street_lamp nodes; H 6 m on "
                  "residential streets, 8 m on through roads",
          "classes": ["primary", "secondary", "tertiary", "unclassified", "residential", "living_street"]})
    lamp("lamp_motorway", 12.0, 2.2,
         "Motorway / N-road lamp: 12 m mast with a 2.2 m outreach arm and a longer LED luminaire (same nodes as "
         "lamp_urban). For lamps on viaduct edge beams use infra lamp_bracket.",
         {"data": "WKD Verlichting lit=yes on motorway / trunk / slip roads (mostly near junctions, tunnel approaches "
                  "and urban stretches; Dutch motorways are largely unlit): every 40-50 m on the right edge (or on the "
                  "median barrier, twin-arm), H 12-15 m",
          "classes": ["motorway", "trunk", "motorway_link", "trunk_link", "primary"]})


# =========================================================================================================
# Wind turbine, power lines
# =========================================================================================================

def wind_turbine():
    hub_h = 95.0
    found = [post(-0.5, 0.6, 3.2, 3.0, 12, CONCRETE, caps=(False, True))]
    tower = [loft([ring((0, 0.6, 0), 2.3, 12, "y", math.pi / 12), ring((0, 41.0, 0), 1.9, 12, "y", math.pi / 12),
                   ring((0, 93.8, 0), 1.35, 12, "y", math.pi / 12)], SIGN_WHITE, (False, True))]
    tower.append(post(0.6, 6.0, 2.32, 2.3, 12, (0.35, 0.55, 0.40), caps=(False, False)))      # green base band
    tower.append(box(-0.5, 0.5, 0.7, 2.9, 2.2, 2.38, GALV))                                     # door
    tower.append(box(-1.0, 1.0, 2.9, 3.0, 2.0, 3.0, GALV_DK))                                   # door landing
    nac = [bbox(-1.8, 1.8, hub_h - 1.6, hub_h + 1.8, -4.2, 5.4, SIGN_WHITE, r=0.45),
           box(-0.9, 0.9, hub_h + 1.8, hub_h + 1.95, -3.6, -1.6, GALV_DK),                       # cooler / anemometer mast
           box(-0.03, 0.03, hub_h + 1.95, hub_h + 2.8, -3.2, -3.14, GALV_DK)]
    hub = [loft([ring((0, 0, -0.5), 1.45, 10, "z"), ring((0, 0, 1.2), 1.35, 10, "z"),
                 ring((0, 0, 2.6), 0.55, 10, "z"), ring((0, 0, 3.0), 0.05, 10, "z")], SIGN_WHITE, (True, True))]
    # blade along +Y in the rotor plane (x/y), chord in x, thickness in z, slight twist
    sec = [(1.2, 0.0, 0.9, 0.9), (4.0, 0.0, 3.0, 0.7), (12.0, 0.1, 2.6, 0.45), (28.0, 0.2, 1.7, 0.3), (44.0, 0.3, 0.55, 0.1)]
    rings = []
    for r, tw, c, t in sec:
        pts = [(c * 0.35, 0.0), (0.0, t * 0.5), (-c * 0.65, 0.0), (0.0, -t * 0.5)]
        rings.append([(x * math.cos(tw) - z * math.sin(tw), r, x * math.sin(tw) + z * math.cos(tw)) for x, z in pts])
    blade = [loft(rings, SIGN_WHITE, (False, True))]
    blade.append(loft([[(p[0] * 1.01, p[1], p[2] * 1.01) for p in rings[-2]], [(p[0] * 1.01, p[1], p[2] * 1.01)
                                                                            for p in rings[-1]]],
                      (0.80, 0.18, 0.12), (False, True)))          # red tip mark
    rotor_z = 5.6
    part("wind_turbine", "turbine",
         [("Foundation", found), ("Tower", tower), ("Nacelle", nac), ("Hub", hub), ("Blade", blade)],
         about="3 MW class wind turbine (kit version of props.gd turbine()), 95 m hub height, 88 m rotor: tapered "
               "white tower with a green base band and door, chamfered nacelle with cooler, spinner hub, three "
               "twisted blades with red tip marks. Hub and Blade rotate around the rotor axis (+Z).",
         frame="point frame: origin on the ground at the tower axis; the nacelle points along +Z (into the wind), "
               "the rotor is in front (z %.1f). Uniform scale s = hub_height / 95 for other sizes." % rotor_z,
         dims={"hub_height": hub_h, "rotor_diameter": 88.0, "rotor_z": rotor_z, "blade_length": 44.0,
               "tilt_deg": 5.0, "rpm": [10, 16]},
         node_info={"Foundation": {"stretch": None}, "Tower": {"stretch": "uniform s"},
                    "Nacelle": {"stretch": "uniform s", "place": "rotate around Y to face the wind"},
                    "Hub": {"stretch": "uniform s", "place": "pivot: position (0, %.1f s, %.1f s), rotation x = -tilt; "
                                                            "spins around its local Z" % (hub_h, rotor_z)},
                    "Blade": {"stretch": "uniform s", "place": "3 copies at the hub pivot with rotation z = spin + "
                                                              "k * 120 deg (blade along local +Y)"}},
         assembly={"s": "hub_height / 95", "Tower": {"position": [0, 0, 0], "scale": ["s", "s", "s"]},
                   "Nacelle": {"position": [0, 0, 0], "scale": ["s", "s", "s"]},
                   "Hub": {"position": [0, "%.1f s" % hub_h, "%.1f s" % rotor_z], "rotation_deg": [-5.0, 0, "spin"]},
                   "Blade": {"position": [0, "%.1f s" % hub_h, "%.1f s" % rotor_z], "rotation_deg":
                             [-5.0, 0, "spin + k * 120"], "per": "k in 0..2"}},
         attach={"rotor_pivot": [0.0, hub_h, rotor_z], "rotor_axis": [0.0, 0.0, 1.0],
                 "aviation_light": [0.0, hub_h + 2.8, -3.2], "emissive": {"aviation_light": [1.0, 0.1, 0.05]}},
         use={"data": "OSM power=generator + generator:source=wind (height / rotor:diameter tags -> s); replaces "
                      "Props.turbine(); face all turbines of a park the same way (prevailing SW wind: yaw 225 deg)"})


def lattice_leg(p0, p1, r, col):
    return bar(p0, p1, r, col, 4, caps=False)


def pylon_donau():
    """Lattice 'Donau' tower (150/380 kV): two cross-arms, upper 1 + 1, lower 2 + 2 conductors, earth wire peak."""
    col = GALV
    H_WAIST, H_TOP = 28.0, 44.0
    b, w, t = 4.2, 1.3, 0.8                  # half widths at foot, waist, top
    p = []
    corners = [(1, 1), (1, -1), (-1, -1), (-1, 1)]
    for sx, sz in corners:
        p.append(lattice_leg((sx * b, 0, sz * b), (sx * w, H_WAIST, sz * w), 0.17, col))
        p.append(lattice_leg((sx * w, H_WAIST, sz * w), (sx * t, H_TOP, sz * t), 0.12, col))
    def hw_at(y):
        return b + (w - b) * y / H_WAIST if y <= H_WAIST else w + (t - w) * (y - H_WAIST) / (H_TOP - H_WAIST)
    levels = [0.0, 6.0, 11.5, 16.5, 21.0, 25.0, H_WAIST, 33.0, 38.0, H_TOP]
    for k in range(len(levels) - 1):
        y0, y1 = levels[k], levels[k + 1]
        a0, a1 = hw_at(y0), hw_at(y1)
        for f in range(4):
            (sx0, sz0), (sx1, sz1) = corners[f], corners[(f + 1) % 4]
            q0 = (sx0 * a0, y0, sz0 * a0)
            q1 = (sx1 * a1, y1, sz1 * a1)
            if k % 2 == 1:
                q0, q1 = (sx1 * a0, y0, sz1 * a0), (sx0 * a1, y1, sz0 * a1)
            p.append(lattice_leg(q0, q1, 0.07, col))
            if k > 0:
                p.append(lattice_leg((sx0 * a0, y0, sz0 * a0), (sx1 * a0, y0, sz1 * a0), 0.06, col))
    arms = []
    attach = {}
    conductors = []
    for y, reach, tag in ((H_WAIST, 9.5, "lower"), (36.0, 6.5, "upper")):
        a = hw_at(y)
        for s in (1, -1):
            # arm: bottom chords + top chords meeting at the tip, cross bracing
            tip = (s * reach, y, 0.0)
            for z in (-a, a):
                arms.append(lattice_leg((s * a, y, z), tip, 0.09, col))
                arms.append(lattice_leg((s * a, y + 2.2, z), (s * reach, y + 0.3, 0.0), 0.07, col))
                for f in (0.35, 0.7):
                    xb = s * (a + (reach - a) * f)
                    zb = z * (1 - f)
                    arms.append(lattice_leg((xb, y, zb), (xb, y + 2.2 - 1.9 * f, zb), 0.05, col))
            xs = (reach - 0.4, a + 1.2) if tag == "lower" else (reach - 0.4,)
            for x in xs:
                ins = [bar((s * x, y, 0), (s * x, y - 3.2, 0), 0.09, (0.80, 0.80, 0.78), 6)]
                for k in range(3):
                    ins.append(post(y - 0.8 - k * 0.9, y - 0.72 - k * 0.9, 0.2, n=6, colour=(0.82, 0.82, 0.80),
                                    x=s * x, caps=(False, True)))
                arms += ins
                conductors.append([round(s * x, 2), round(y - 3.3, 2), 0.0])
    peak = [lattice_leg((sx * t, H_TOP, sz * t), (0, H_TOP + 3.0, 0), 0.05, col) for sx, sz in corners]
    attach["conductors"] = conductors
    attach["earth_wire"] = [[0.0, H_TOP + 3.0, 0.0]]
    found = []
    for sx, sz in corners:
        found.append(bbox(sx * b - 0.6, sx * b + 0.6, -0.3, 0.4, sz * b - 0.6, sz * b + 0.6, CONCRETE, r=0.06))
    part("pylon_donau", "pylon",
         [("Footings", found), ("Tower", p + peak), ("Arms", arms)],
         about="Classic lattice transmission tower, 'Donau' design (150 / 380 kV, two circuits): square tapered "
               "lattice body (44 m), two cross-arms (lower carries two conductors per side, upper one), earth-wire "
               "peak, porcelain insulator strings. Wires are drawn by the generator as catenaries between "
               "attach.conductors of neighbouring towers.",
         frame="point frame: origin on the ground at the tower centre; +Z along the line, arms along X",
         dims={"height": H_TOP + 3.0, "base": 2 * b, "lower_arm_reach": 9.5, "upper_arm_reach": 6.5,
               "span": [250, 400]},
         node_info={"Footings": {"stretch": None}, "Tower": {"stretch": "y (0.8..1.3: body height)"},
                    "Arms": {"stretch": None}},
         assembly={"Footings": {"position": [0, 0, 0]}, "Tower": {"position": [0, 0, 0]},
                   "Arms": {"position": [0, 0, 0]},
                   "yaw": "+Z along the bisector of the line directions at an angle tower"},
         attach={**attach, "wire": {"conductor_radius": 0.03, "colour": [0.30, 0.31, 0.32],
                                    "sag": "catenary, sag ~ span^2 / 1600 m (e.g. 6 m on 300 m)",
                                    "bundles": "380 kV: 4 conductors per phase 0.4 m apart (optional)"}},
         use={"data": "OSM power=tower nodes with design=donau or design unknown and voltage <= 380000 on lines "
                      "(power=line) not tagged wintrack; neighbours from the power=line way order"})


def pylon_wintrack():
    """Wintrack bipole (380 kV, 2010s Randstad line): two slender tapered tubes, one circuit each."""
    H = 58.0
    xs = 3.6
    poles = []
    found = []
    ins = []
    conductors = []
    for s in (1, -1):
        poles.append(loft([ring((s * xs, 0, 0), 1.25, 12, "y", math.pi / 12),
                           ring((s * xs, H * 0.55, 0), 0.85, 12, "y", math.pi / 12),
                           ring((s * xs, H, 0), 0.5, 12, "y", math.pi / 12)], (0.80, 0.81, 0.80), (False, True)))
        found.append(post(-0.5, 0.35, 2.0, 1.8, 12, CONCRETE, x=s * xs, caps=(False, True)))
        # three phases on the outside, one above the other, V insulator strings from short brackets
        for y in (30.0, 39.0, 48.0):
            r_here = 1.25 + (0.5 - 1.25) * y / H
            ax = s * (xs + r_here + 0.2)
            cx = s * (xs + r_here + 4.2)
            for z in (-1.4, 1.4):
                ins.append(bar((ax, y + 0.6, z * 0.5), (cx, y - 2.6, 0.0), 0.11, (0.55, 0.58, 0.55), 6, caps=True))
            ins.append(box(cx - 0.4, cx + 0.4, y - 2.75, y - 2.55, -0.25, 0.25, GALV_DK))
            conductors.append([round(cx, 2), round(y - 2.8, 2), 0.0])
        ins.append(bar((s * xs, H, 0), (s * xs, H + 2.5, 0), 0.12, GALV, 6, caps=True))     # earth wire spike
    part("pylon_wintrack", "pylon",
         [("Foundations", found), ("Poles", poles), ("Insulators", ins)],
         about="Wintrack bipole (Dutch 380 kV design of the 2010s, e.g. Randstad 380 Zuidring near Rotterdam): two "
               "slender tapered light-grey tubular poles 7.2 m apart, one circuit each: three phases above each "
               "other on the outer side, hung from composite V insulators; earth wire spikes on top.",
         frame="point frame: origin on the ground between the poles; +Z along the line, the poles stand at x = "
               "+-%.1f" % xs,
         dims={"height": H + 2.5, "pole_spacing": 2 * xs, "span": [250, 350]},
         node_info={"Foundations": {"stretch": None}, "Poles": {"stretch": "y (0.85..1.15)"},
                    "Insulators": {"stretch": None}},
         assembly={"Foundations": {"position": [0, 0, 0]}, "Poles": {"position": [0, 0, 0]},
                   "Insulators": {"position": [0, 0, 0]}},
         attach={"conductors": conductors, "earth_wire": [[xs, H + 2.5, 0.0], [-xs, H + 2.5, 0.0]],
                 "wire": {"conductor_radius": 0.035, "colour": [0.30, 0.31, 0.32],
                          "sag": "catenary, sag ~ span^2 / 1600 m"}},
         use={"data": "OSM power=tower with design=wintrack (or line_management / operator TenneT 380 kV lines "
                      "built after 2012: Zuidring Maasvlakte-Bleiswijk)"})


def mv_pole():
    p = [post(-1.5, 10.0, 0.14, 0.1, 8, WOOD_GREY, caps=(False, True))]
    arm = [box(-1.1, 1.1, 9.2, 9.32, -0.07, 0.07, WOOD_GREY),
           bar((0, 8.4, 0.08), (-0.8, 9.2, 0.08), 0.03, GALV_DK, 4), bar((0, 8.4, 0.08), (0.8, 9.2, 0.08), 0.03, GALV_DK, 4)]
    ins = []
    conductors = []
    for x in (-0.95, 0.0, 0.95):
        y0 = 9.32 if x else 10.0
        ins.append(post(y0, y0 + 0.08, 0.02, n=6, colour=GALV_DK, x=x, caps=(False, False)))
        ins.append(post(y0 + 0.08, y0 + 0.28, 0.065, 0.04, 6, (0.80, 0.80, 0.78), x=x, caps=(True, True)))
        conductors.append([x, round(y0 + 0.3, 2), 0.0])
    part("mv_pole", "pylon",
         [("Pole", p), ("Crossarm", arm), ("Insulators", ins)],
         about="Medium-voltage pole (10 kV, wooden, crossarm with three pin insulators). Rare in the Netherlands "
               "(the MV grid is almost entirely underground): use only where OSM maps power=pole with a line.",
         frame="point frame: origin on the ground at the pole; +Z along the line, crossarm along X",
         dims={"height": 10.3, "span": [40, 80]},
         node_info={"Pole": {"stretch": "y (0.8..1.2)"}, "Crossarm": {"stretch": None}, "Insulators": {"stretch": None}},
         assembly={"Pole": {"position": [0, 0, 0]}, "Crossarm": {"position": [0, 0, 0]},
                   "Insulators": {"position": [0, 0, 0]}},
         attach={"conductors": conductors, "wire": {"conductor_radius": 0.008, "colour": [0.35, 0.35, 0.36],
                                                     "sag": "span^2 / 2000 m"}},
         use={"data": "OSM power=pole on power=minor_line ways"})


# =========================================================================================================
# Fences, hedge, gate, cattle grid
# =========================================================================================================

def fences():
    # farm fence: weathered wooden posts every 4 m + 3 barbed / electric wires ---------------------------------
    L = 4.0
    post_ = [post(-0.4, 1.15, 0.06, 0.055, 6, WOOD_GREY, caps=(False, True))]
    wire = [bar((0, y, 0), (0, y, L), 0.006, (0.45, 0.46, 0.47), 3) for y in (0.45, 0.75, 1.05)]
    part("fence_farm", "linear",
         [("Post", post_), ("Wire", wire)],
         about="Farm fence (weide-afrastering): weathered round wooden posts every 4 m with three wires.",
         frame="edge frame (X out, Y up, Z along): origin on the ground at the first post; the segment fills z 0..4",
         dims={"length": L, "height": 1.15},
         node_info={"Post": {"stretch": None, "place": "one per segment at z 0 (+ one at the end)"},
                    "Wire": {"stretch": "z", "unit": L, "place": "same transform, scale z = segment length / 4"}},
         assembly={"segment": "every 4 m along the fence line (chords)",
                   "Post": {"position": [0, 0, 0]}, "Wire": {"position": [0, 0, 0], "scale": [1, 1, "L/4"]}},
         use={"data": "OSM barrier=fence with fence_type=wire / barbed_wire / electric / pole or missing outside "
                      "built-up areas; generator option: field edges (landuse=meadow/farmland) along roads without a "
                      "ditch"})
    # mesh fence (dubbelstaafmat) 2.5 m panels, moss green ---------------------------------------------------
    L = 2.5
    H = 2.0
    post_ = [box(-0.03, 0.03, -0.3, H + 0.05, -0.03, 0.03, MOSS_GREEN)]
    pnl = []
    for y in (0.05, H * 0.5, H - 0.05):
        pnl.append(bar((0, y, 0.05), (0, y, L - 0.05), 0.012, MOSS_GREEN, 4))
    for k in range(1, 10):
        z = L * k / 10
        pnl.append(bar((0.01, 0.05, z), (0.01, H - 0.02, z), 0.008, MOSS_GREEN, 3))
    part("fence_mesh", "linear",
         [("Post", post_), ("Panel", pnl)],
         about="Welded mesh panel fence (dubbelstaafmat / Heras-style), 2.0 m, RAL 6005 moss green: industrial sites, "
               "yards, motorway right-of-way. Thin bars are modelled sparsely (every 0.25 m) so they read at a "
               "distance without a texture.",
         frame="edge frame; origin on the ground at the first post; panel z 0..2.5",
         dims={"length": L, "height": H},
         node_info={"Post": {"stretch": "y (0.6..1.5)", "unit": H}, "Panel": {"stretch": "y, z", "unit": [H, L]}},
         assembly={"segment": "every 2.5 m", "Post": {"position": [0, 0, 0]},
                   "Panel": {"position": [0, 0, 0], "scale": [1, "H/2", "L/2.5"]}},
         use={"data": "OSM barrier=fence with fence_type=metal / chain_link / mesh / metal_bars, or around "
                      "landuse=industrial / port yards; company yards (yards.py) outline"})
    # wooden post-and-rail (paardenhek) ---------------------------------------------------------------------
    L = 3.0
    post_ = [box(-0.06, 0.06, -0.4, 1.2, -0.06, 0.06, WOOD)]
    post_.append(hull([(x, 1.2, z) for x in (-0.06, 0.06) for z in (-0.06, 0.06)] + [(0, 1.27, z) for z in (-0.06, 0.06)],
                      WOOD))
    rails = [box(-0.075, -0.035, y - 0.06, y + 0.06, -0.02, L + 0.02, WOOD) for y in (0.45, 0.8, 1.12)]
    part("fence_wood", "linear",
         [("Post", post_), ("Rails", rails)],
         about="Wooden post-and-rail fence (paardenhek / houten hek) with three rails: farmyards, horse paddocks, "
               "gardens of farms along polder roads.",
         frame="edge frame; origin on the ground at the first post; rails on the traffic side (x < 0), z 0..3",
         dims={"length": L, "height": 1.27},
         node_info={"Post": {"stretch": None}, "Rails": {"stretch": "z", "unit": L}},
         assembly={"segment": "every 3 m", "Post": {"position": [0, 0, 0]},
                   "Rails": {"position": [0, 0, 0], "scale": [1, 1, "L/3"]}},
         use={"data": "OSM barrier=fence with fence_type=wood / split_rail / railing, landuse=farmyard edges"})


def hedge():
    """Faceted hedge segment 4 m long, 1.5 m high, 1.0 m deep; ends are straight so segments join."""
    L, H, D = 4.0, 1.5, 1.0
    xs = np.array([-D / 2, -D / 2 - 0.05, -D / 2, 0.0, D / 2, D / 2 + 0.05, D / 2])
    nz = 5
    rng = np.random.default_rng(5)
    # section loop (x, y) around the hedge: bottom-left up over the top to bottom-right
    sec = [(-D / 2 + 0.05, 0.0), (-D / 2 - 0.04, H * 0.45), (-D / 2 + 0.05, H * 0.9), (-0.15, H), (0.2, H * 0.97),
           (D / 2 - 0.05, H * 0.9), (D / 2 + 0.04, H * 0.45), (D / 2 - 0.05, 0.0)]
    del xs
    rings = []
    for k in range(nz + 1):
        z = L * k / nz
        jit = 0.0 if k in (0, nz) else 1.0
        rings.append([(x + jit * rng.uniform(-0.08, 0.08), max(0.0, y + jit * rng.uniform(-0.1, 0.06) * (y > 0.01)), z)
                      for x, y in sec])
    V = np.array([p for r in rings for p in r])
    n = len(sec)
    F = []
    for k in range(nz):
        for j in range(n - 1):
            a0, a1 = k * n + j, k * n + j + 1
            F += [(a0, a1, a1 + n), (a0, a1 + n, a0 + n)]
    m = trimesh.Trimesh(V, F, process=False)
    # orient outward (away from the hedge core line x 0, y H/2)
    nrm = m.face_normals
    fc = m.triangles_center
    out = fc - np.column_stack([np.zeros(len(fc)), np.full(len(fc), H * 0.4), fc[:, 2]])
    F = np.array(F)
    flip = np.einsum("ij,ij->i", nrm, out) < 0
    F[flip] = F[flip][:, ::-1]
    m = trimesh.Trimesh(V, F, process=False)
    body = [face_paint(m, HEDGE, 3, (0.0, H))]
    # end caps (only shown at run ends): flat sections
    caps = []
    for k, nzs in ((0, 1.0), (nz, -1.0)):
        poly = sg.Polygon([(x, y) for x, y, _ in rings[k]])
        f = faces_xy(poly, rings[k][0][2], HEDGE[2], nz=-nzs, reader=False)
        caps += f
    part("hedge", "linear",
         [("Hedge", body), ("EndCap", caps)],
         about="Clipped hedge segment (haag, beech / hawthorn / privet): faceted, 4 m long, 1.5 m high, 1 m deep; ends "
               "straight so segments join; EndCap closes a run.",
         frame="edge frame (X out, Y up, Z along); origin on the ground at the hedge centre line, segment z 0..4",
         dims={"length": L, "height": H, "depth": D},
         node_info={"Hedge": {"stretch": "x, y, z", "unit": [D, H, L],
                              "place": "scale (depth, height / 1.5, length / 4)"},
                    "EndCap": {"stretch": "x, y", "place": "both caps are in the node (z 0 and z 4); show the node on "
                                                           "the first / last segment only"}},
         assembly={"segment": "every 4 m (chords)", "Hedge": {"position": [0, 0, 0], "scale": ["D", "H/1.5", "L/4"]}},
         use={"data": "OSM barrier=hedge (height tag -> H, default 1.5 m; field hedges 2-3 m), natural=hedge"})


def farm_gate():
    W = 4.0
    posts = [post(-0.5, 1.3, 0.1, 0.09, 8, WOOD_GREY, caps=(False, True)),
             post(-0.5, 1.3, 0.1, 0.09, 8, WOOD_GREY, x=W + 0.12, caps=(False, True))]
    g = []
    gal = GALV
    x0, x1 = 0.12, W - 0.02
    for y in (0.25, 0.47, 0.69, 0.91, 1.13):
        g.append(bar((x0, y, 0), (x1, y, 0), 0.024, gal, 6))
    for x in (x0, x1):
        g.append(bar((x, 0.2, 0), (x, 1.18, 0), 0.03, gal, 6, caps=True))
    g.append(bar((x0, 0.25, 0), (x0 + 1.9, 1.13, 0), 0.02, gal, 6))
    g.append(bar((x0 + 1.9, 0.25, 0), (x0 + 1.9, 1.13, 0), 0.02, gal, 6))
    for y in (0.4, 1.0):
        g.append(box(0.0, 0.14, y - 0.03, y + 0.03, -0.03, 0.03, GALV_DK))             # hinges
    part("farm_gate", "point",
         [("Posts", posts), ("Gate", g)],
         about="Dutch farm gate (boerenhek / Hollands hek) 4 m: galvanised five-bar tube gate with a half diagonal, "
               "between two weathered wooden posts. Gate swings around the hinge post.",
         frame="point frame: origin on the ground at the hinge post; the gate spans +X (closed), the field entrance "
               "is crossed along Z",
         dims={"width": W, "height": 1.3},
         node_info={"Posts": {"stretch": None}, "Gate": {"stretch": "x (0.75..1.25)", "unit": W,
                                                          "place": "pivot at the origin, rotate around Y to open "
                                                                   "(0..100 deg)"}},
         assembly={"Posts": {"position": [0, 0, 0]}, "Gate": {"position": [0, 0, 0], "rotation_deg": [0, "open", 0]}},
         use={"data": "OSM barrier=gate nodes on highway=track / service ways into fields (access=private / agricultural)"})


def cattle_grid():
    L = 2.0
    frame_ = [box(-0.5, 0.5, -0.4, 0.0, -0.15, 0.0, CONCRETE_DK), box(-0.5, 0.5, -0.4, 0.0, L, L + 0.15, CONCRETE_DK),
              box(-0.5, 0.5, -0.45, -0.38, 0.0, L, (0.12, 0.12, 0.12))]                    # dark pit floor
    bars = []
    for k in range(9):
        z = 0.12 + k * (L - 0.24) / 8
        bars.append(box(-0.5, 0.5, -0.12, -0.005, z - 0.035, z + 0.035, GALV_DK))
    sides = []
    for s in (1, -1):
        sides.append(box(s * 0.5 - 0.0, s * 0.5 + s * 0.25, -0.4, 0.05, -0.15, L + 0.15, CONCRETE) if s > 0 else
                     box(-0.75, -0.5, -0.4, 0.05, -0.15, L + 0.15, CONCRETE))
    part("cattle_grid", "point",
         [("Frame", frame_), ("Bars", bars), ("SideL", [sides[0]]), ("SideR", [sides[1]])],
         about="Cattle grid (wildrooster / veerooster) set into the road: steel bars over a dark pit in a concrete "
               "frame; unit width, stretch across the road.",
         frame="point frame: origin at road height on the road centre line at the grid's start; +Z along the road "
               "(grid z 0..2), +X across",
         dims={"length": L, "unit_width": 1.0, "road_cut": "the generator lowers nothing: the bars sit 5 mm below the "
                                                          "road surface, the pit is under the road (draw it over the "
                                                          "asphalt; no collision change)"},
         node_info={"Frame": {"stretch": "x", "unit": 1.0}, "Bars": {"stretch": "x", "unit": 1.0},
                    "SideL": {"stretch": None, "place": "position (W/2 - 0.5, 0, 0)"},
                    "SideR": {"stretch": None, "place": "position (-W/2 + 0.5, 0, 0)"}},
         assembly={"W": "road width", "Frame": {"position": [0, 0, 0], "scale": ["W", 1, 1]},
                   "Bars": {"position": [0, 0, 0], "scale": ["W", 1, 1]},
                   "SideL": {"position": ["W/2 - 0.5", 0, 0]}, "SideR": {"position": ["-W/2 + 0.5", 0, 0]}},
         use={"data": "OSM barrier=cattle_grid nodes on roads / tracks (dyke roads with grazing sheep, nature areas)"})


# =========================================================================================================
# Countryside buildings: windmill, church tower, bus stop, bike rack, fuel station
# =========================================================================================================

def windmill():
    """Achtkante grondzeiler (octagonal ground-sail drainage mill), Kinderdijk type."""
    body = []
    body.append(loft([ring((0, -0.3, 0), 4.9, 8, "y", math.pi / 8), ring((0, 1.6, 0), 4.8, 8, "y", math.pi / 8)],
                     BRICK, (False, True)))                                                   # brick base
    body.append(loft([ring((0, 1.6, 0), 4.6, 8, "y", math.pi / 8), ring((0, 2.1, 0), 4.5, 8, "y", math.pi / 8)],
                     MILL_WHITE, (False, False)))                                             # white sill
    body.append(loft([ring((0, 2.1, 0), 4.45, 8, "y", math.pi / 8), ring((0, 12.6, 0), 2.6, 8, "y", math.pi / 8)],
                     THATCH, (False, True)))                                                  # thatched body
    body.append(box(-0.6, 0.6, 0.0, 2.2, -4.95, -4.6, MILL_GREEN))                              # door
    body.append(box(-0.75, 0.75, 2.2, 2.35, -4.95, -4.5, MILL_WHITE))
    for a in (math.pi / 2, math.pi):
        body += xform([box(-0.35, 0.35, 6.0, 6.8, -3.85, -3.55, MILL_WHITE)], rot_y(a))          # windows
    body.append(box(-0.5, 0.5, 0.0, 1.0, 4.4, 6.5, BRICK_DK))                                    # scoop wheel housing
    cap = [loft([ring((0, 12.6, 0), 2.75, 8, "y", math.pi / 8), ring((0, 13.2, 0), 2.7, 8, "y", math.pi / 8)],
                MILL_WHITE, (True, False))]
    cap.append(hull([(x, 13.2, z) for x in (-2.4, 2.4) for z in (-2.7, 2.6)] +
                    [(x, 15.3, z) for x in (-0.5, 0.5) for z in (-2.2, 2.2)] +
                    [(x, 14.4, z) for x in (-1.6, 1.6) for z in (-3.0, 3.0)], MILL_GREEN))  # boat-shaped cap
    cap.append(bar((0, 14.2, -2.9), (0, 13.6, -4.2), 0.32, MILL_WHITE, 8, caps=True))      # windshaft head (front)
    # tail (staart) with struts down to the winch near the ground at the back
    cap.append(bar((0, 13.0, 2.5), (0, 0.8, 9.5), 0.16, WOOD, 4, caps=True))
    for s in (1, -1):
        cap.append(bar((s * 2.0, 12.8, 1.8), (0, 3.0, 8.5), 0.1, WOOD, 4))
    cap.append(post(0.6, 1.6, 0.8, n=8, colour=WOOD, x=0.0, z=9.6, caps=(True, True)))      # winch wheel (kruirad) ~
    # sails: 4 arms in the x/y plane around the origin (the hub), axis +Z out of the front (towards -Z = front)
    sails = []
    Rs, sw = 12.0, 1.0
    for k in range(4):
        a = math.pi / 4 + k * math.pi / 2
        arm = [box(-0.18, 0.18, 0.0, Rs, -0.12, 0.12, MILL_WHITE)]                            # whip
        arm.append(box(0.18, 0.18 + sw * 1.9, 2.4, Rs - 0.3, -0.05, 0.05, SAIL_RED) if False else
                   box(0.2, 0.26, 2.4, Rs - 0.3, -0.04, 0.04, MILL_WHITE))                     # outer stile
        arm.append(box(0.18 + sw * 1.9, 0.24 + sw * 1.9, 2.4, Rs - 0.3, -0.04, 0.04, MILL_WHITE))
        for y in np.linspace(2.4, Rs - 0.3, 7):
            arm.append(box(0.18, 0.24 + sw * 1.9, y - 0.04, y + 0.04, -0.04, 0.04, MILL_WHITE))   # bars (hekken)
        arm.append(box(-0.6, -0.18, 2.4, Rs - 0.3, -0.035, 0.035, MILL_GREEN))                   # leading board
        arm.append(box(0.3, 0.75, 3.0, Rs - 1.0, 0.04, 0.09, SAIL_RED))                         # furled cloth
        sails += xform(arm, rot_z(a))
    sails.append(post(-0.4, 0.4, 0.45, n=8, colour=MILL_GREEN))
    sails = xform(sails, rot_x(math.pi / 2)) if False else sails
    hub = [0.0, 13.6, -4.3]
    part("windmill", "building",
         [("Body", body), ("Cap", cap), ("Sails", sails)],
         about="Dutch octagonal ground-sail drainage mill (achtkante grondzeiler, Kinderdijk type): brick base, white "
               "sill, thatched tapering octagon, green boat-shaped cap with the windshaft head, tail pole with struts "
               "and winch wheel, 24 m sails (white lattice, red furled cloth, green leading boards) that nearly reach "
               "the ground. Sails is modelled around the hub at its origin and turns around its local Z.",
         frame="point frame: origin on the ground at the mill axis; the sails are at the front (-Z), the tail at the "
               "back (+Z); turn the whole mill (Cap + Sails) to the wind",
         dims={"height": 15.3, "base_diameter": 9.8, "sail_span": 2 * Rs, "hub": hub, "sail_tilt_deg": 10.0},
         node_info={"Body": {"stretch": None}, "Cap": {"stretch": None},
                    "Sails": {"stretch": None, "place": "position (0, %.1f, %.1f), rotation x = +10 deg (shaft "
                                                        "tilt), spin around local Z (10-20 rpm when working)"
                                                        % (hub[1], hub[2])}},
         assembly={"Body": {"position": [0, 0, 0]}, "Cap": {"position": [0, 0, 0]},
                   "Sails": {"position": hub, "rotation_deg": [10.0, 0, "spin"]}},
         attach={"sail_pivot": hub, "sail_axis": [0.0, 0.17, -0.98]},
         use={"data": "OSM man_made=windmill nodes / ways (mill_type / windmill:type; replace the building footprint "
                      "there); Kinderdijk, Alblasserwaard, polder edges"})


def church_tower():
    T = 6.0
    body = []
    levels = [(0.0, 12.0, 3.0), (12.0, 22.0, 2.75), (22.0, 30.0, 2.5)]
    for y0, y1, h in levels:
        body.append(bbox(-h, h, y0, y1, -h, h, BRICK, r=0.12))
        body.append(box(-h - 0.12, h + 0.12, y1 - 0.25, y1, -h - 0.12, h + 0.12, (0.78, 0.74, 0.66)))   # stone band
    body.append(box(-3.1, 3.1, -0.3, 0.6, -3.1, 3.1, BRICK_DK))                                # plinth
    # portal, belfry louvres (2 per side), clock faces
    body.append(hull([(x, y, -3.06) for x in (-0.9, 0.9) for y in (0.0, 3.2)] + [(0, 4.0, -3.06), (0, 4.0, -3.02)]
                     + [(x, y, -3.02) for x in (-0.9, 0.9) for y in (0.0, 3.2)], (0.25, 0.17, 0.12)))
    for a in range(4):
        side = []
        for x in (-1.1, 1.1):
            side.append(hull([(x + dx, y, -2.56) for dx in (-0.45, 0.45) for y in (24.0, 27.5)]
                             + [(x, 28.1, -2.56), (x, 28.1, -2.52)]
                             + [(x + dx, y, -2.52) for dx in (-0.45, 0.45) for y in (24.0, 27.5)], (0.16, 0.15, 0.15)))
        side += faces_xy(sg.Polygon(ngon(1.0, 12, 0, 0, 18.0)), -2.77, (0.92, 0.91, 0.86))
        side += faces_xy(sg.Polygon(ngon(1.0, 12, 0, 0, 18.0)).difference(sg.Polygon(ngon(0.9, 12, 0, 0, 18.0))),
                         -2.775, GOLD)
        side.append(box(-0.04, 0.04, 18.0, 18.75, -2.79, -2.78, SIGN_BLACK))
        side.append(box(0.0, 0.55, 17.96, 18.04, -2.79, -2.78, SIGN_BLACK))
        body += xform(side, rot_y(a * math.pi / 2))
    # corner pinnacles + octagonal spire
    spire = []
    for sx, sz in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
        spire.append(loft([ring((sx * 2.3, 30.0, sz * 2.3), 0.3, 4, "y", math.pi / 4),
                           ring((sx * 2.3, 32.5, sz * 2.3), 0.02, 4, "y", math.pi / 4)], SLATE, (False, False)))
    spire.append(loft([ring((0, 30.0, 0), 2.6, 8, "y", math.pi / 8), ring((0, 31.2, 0), 2.1, 8, "y", math.pi / 8),
                       ring((0, 48.0, 0), 0.08, 8, "y", math.pi / 8)], SLATE, (True, False)))
    spire.append(bar((0, 47.5, 0), (0, 50.5, 0), 0.05, GOLD, 4, caps=True))
    spire.append(hull([(-0.35, 50.2, 0), (0.35, 50.6, 0), (0.35, 50.9, 0), (-0.2, 50.9, 0), (0, 50.5, 0.05),
                       (0, 50.5, -0.05)], GOLD))                                               # weathercock
    spire.append(post(49.4, 49.5, 0.25, n=6, colour=GOLD, caps=(True, True)))
    part("church_tower", "building",
         [("Tower", body), ("Spire", spire)],
         about="Dutch village church tower (dorpskerk): brick tower in three set-back stages with stone bands, portal, "
               "clock faces on all sides, belfry louvres, corner pinnacles and an octagonal slate spire with a golden "
               "weathercock (50 m).",
         frame="point frame: origin on the ground at the tower centre; the portal faces -Z (put it towards the "
               "street / the nave's west end)",
         dims={"footprint": [T, T], "height": 50.9, "tower_top": 30.0},
         node_info={"Tower": {"stretch": "y (0.7..1.3)"}, "Spire": {"stretch": "y (0.6..1.4)",
                                                                     "place": "position (0, 30 (sy - 1), 0) when the "
                                                                              "Tower is scaled by sy"}},
         assembly={"Tower": {"position": [0, 0, 0], "scale": [1, "sy", 1]},
                   "Spire": {"position": [0, "30 * (sy - 1)", 0], "scale": [1, "sz", 1]}},
         use={"data": "OSM building=church / amenity=place_of_worship (religion=christian) ways: the tower stands at "
                      "the end of the footprint's long axis (or OSM man_made=tower + tower:type=bell_tower / "
                      "building:part=tower with height); building_gen draws the nave, this replaces the tower part. "
                      "Scale to OSM height / 50.9"})


def bus_stop():
    L, D, H = 4.0, 1.5, 2.45
    frame_ = []
    for z in (0.0, L / 2, L):
        for x in (0.0, D):
            frame_.append(box(x - 0.04, x + 0.04, 0.0, H, z - 0.04, z + 0.04, ANTHRACITE))
    frame_.append(box(D - 0.06, D + 0.06, 0.0, 0.08, 0.0, L, ANTHRACITE))
    roof = [bbox(-0.25, D + 0.2, H, H + 0.14, -0.15, L + 0.15, ANTHRACITE, r=0.04),
            box(-0.2, D + 0.15, H - 0.02, H, -0.1, L + 0.1, (0.35, 0.36, 0.38))]
    glass = [box(D - 0.01, D + 0.01, 0.12, H - 0.08, 0.04, L - 0.04, GLASS),
             box(0.04, D - 0.04, 0.12, H - 0.08, L - 0.01, L + 0.01, GLASS)]
    bench = [box(D - 0.5, D - 0.12, 0.45, 0.5, 0.6, L - 0.6, (0.55, 0.56, 0.57)),
             box(D - 0.45, D - 0.4, 0.0, 0.45, 0.8, 0.9, ANTHRACITE), box(D - 0.45, D - 0.4, 0.0, 0.45, L - 0.9, L - 0.8,
                                                                          ANTHRACITE)]
    ad = [box(0.02, 0.18, 0.15, 1.95, -0.65, 0.0, ANTHRACITE)]
    light = faces_xy(sg.box(-0.6, 0.25, -0.05, 1.85), 0.0, (0.95, 0.94, 0.88), reader=False)
    light = xform(light, rot_y(math.pi / 2))         # face normal -Z -> -X (towards the road)
    light = move(light, (0.015, 0.0, 0.0))
    sign = [post(0.0, 3.0, 0.04, n=8, colour=GALV, x=-0.3, z=L + 0.6, caps=(False, True))]
    sp = sg.box(-0.25, 2.45, 0.25, 2.95)
    sgn = [plate([(-0.25, 2.45), (0.25, 2.45), (0.25, 2.95), (-0.25, 2.95)], -0.06, -0.04, SIGN_BACK)]
    sgn += faces_xy(sp.difference(sg.box(-0.23, 2.47, 0.23, 2.75)), -0.062, SIGN_BLUE)
    sgn += faces_xy(sg.box(-0.23, 2.47, 0.23, 2.75), -0.062, SIGN_YELLOW)
    sgn += faces_xy(sg.box(-0.12, 2.52, 0.12, 2.68), -0.064, SIGN_BLACK)          # bus pictogram block
    sgn += faces_xy(sp, -0.039, SIGN_BLUE, nz=1.0)
    sign += move(sgn, (-0.3, 0, L + 0.6))
    sign.append(box(-0.42, -0.18, 1.2, 1.8, L + 0.5, L + 0.7, (0.85, 0.85, 0.83)))                  # timetable case
    M = np.diag([-1.0, 1.0, 1.0, 1.0])          # modelled on +X; the shelter stands on the traffic's right (-X)
    frame_, roof, glass, bench, ad, light, sign = (xform(q, M) for q in (frame_, roof, glass, bench, ad, light, sign))
    part("bus_stop", "point",
         [("Frame", frame_), ("Roof", roof), ("Glass", glass), ("Bench", bench), ("AdPanel", ad), ("Light", light),
          ("Sign", sign)],
         about="Bus stop (bushalte): 4 m glass shelter with an anthracite frame, flat roof, back and one side glazed, "
               "bench inside, lit advertising panel at the open end (Light, emissive), and a stop pole with a blue / "
               "yellow sign (bus pictogram block, no text) and a timetable case.",
         frame="point frame: origin on the ground at the shelter's road-side corner; +Z = the direction of travel "
               "of the buses stopping here; the shelter stands at x -1.5..0 (the traffic's right), its open front and "
               "the stop pole (x +0.3, downstream end) towards the road at x > 0",
         dims={"length": L, "depth": D, "height": H + 0.14},
         node_info={"Frame": {"stretch": None}, "Roof": {"stretch": None},
                    "Glass": {"stretch": None, "material": "glass"}, "Bench": {"stretch": None},
                    "AdPanel": {"stretch": None}, "Light": {"stretch": None, "emissive": [0.95, 0.94, 0.88]},
                    "Sign": {"stretch": None}},
         assembly={n: {"position": [0, 0, 0]} for n in ("Frame", "Roof", "Glass", "Bench", "AdPanel", "Light", "Sign")},
         attach={"stop_name_face": {"centre": [0.3, 2.85, round(L + 0.6 - 0.065, 3)], "note": "the white/blue top band "
                                                                                              "of the sign"}},
         use={"data": "OSM highway=bus_stop / public_transport=platform nodes (shelter=yes / bench=yes; no shelter "
                      "-> only the Sign node), placed 1.5 m behind the kerb on the side of the stop, +Z along the "
                      "road's direction of travel"})


def bike_rack():
    st = []
    r = 0.025
    w, h = 0.55, 0.8
    pts = [(-w / 2, 0.0), (-w / 2, h - 0.12), (-w / 2 + 0.08, h), (w / 2 - 0.08, h), (w / 2, h - 0.12), (w / 2, 0.0)]
    for k in range(len(pts) - 1):
        a, b = pts[k], pts[k + 1]
        st.append(bar((0, a[1], a[0]), (0, b[1], b[0]), r, GALV, 6))
    st.append(bar((0, 0.25, -w / 2), (0, 0.25, w / 2), 0.015, GALV, 4))
    part("bike_rack", "repeat",
         [("Staple", st)],
         about="Bicycle stand (fietsnietje): galvanised inverted-U tube 0.8 m high, 0.55 m wide, with a lower cross "
               "bar; repeat in rows (two bikes per staple).",
         frame="point frame: origin on the ground at the staple's centre; the staple lies in the y/z plane (bikes "
               "park along X beside it)",
         dims={"height": h, "width": w, "spacing": 0.9},
         node_info={"Staple": {"stretch": None}},
         assembly={"Staple": {"position": ["0", 0, "k * 0.9"], "per": "k in 0..n-1 along the rack row"}},
         use={"data": "OSM amenity=bicycle_parking (capacity -> n = ceil(capacity / 2), bicycle_parking=stands); "
                      "station squares, shops (along footways)"})


def fuel_station():
    CW, CD, CH = 22.0, 13.0, 5.2           # canopy footprint and clearance
    can = []
    for x in (-6.5, 6.5):
        for z in (-3.0, 3.0):
            can.append(bbox(x - 0.25, x + 0.25, 0.0, CH, z - 0.25, z + 0.25, SIGN_WHITE, r=0.05))
    can.append(bbox(-CW / 2, CW / 2, CH, CH + 1.1, -CD / 2, CD / 2, (0.92, 0.92, 0.90), r=0.12))
    can.append(box(-CW / 2 + 0.2, CW / 2 - 0.2, CH - 0.03, CH, -CD / 2 + 0.2, CD / 2 - 0.2, (0.80, 0.81, 0.82)))
    fascia = [box(-CW / 2 - 0.05, CW / 2 + 0.05, CH + 0.3, CH + 0.85, -CD / 2 - 0.05, CD / 2 + 0.05, BRAND_A),
              box(-CW / 2 - 0.07, CW / 2 + 0.07, CH + 0.3, CH + 0.42, -CD / 2 - 0.07, CD / 2 + 0.07, BRAND_B)]
    light = []
    for x in (-8.0, -2.7, 2.7, 8.0):
        for z in (-4.0, 0.0, 4.0):
            light += move(xform(faces_xy(sg.box(-0.6, -0.3, 0.6, 0.3), 0.0, LED), rot_x(-math.pi / 2)),
                          (x, CH - 0.035, z))
    # pump island: kerbed island + two dispensers + bollards, centred at the origin, along X
    isl = [bbox(-3.0, 3.0, 0.0, 0.18, -0.7, 0.7, CONCRETE_LT, r=0.05)]
    for x in (-1.3, 1.3):
        isl.append(bbox(x - 0.45, x + 0.45, 0.18, 2.0, -0.3, 0.3, SIGN_WHITE, r=0.06))
        isl.append(box(x - 0.46, x + 0.46, 1.55, 1.85, -0.31, 0.31, BRAND_A))
        for s in (1, -1):
            isl += faces_xy(sg.box(x - 0.25, 1.0, x + 0.25, 1.35), s * 0.302, (0.10, 0.12, 0.14), nz=s)
            isl.append(box(x + 0.3, x + 0.4, 0.6, 1.0, s * 0.3, s * 0.38, SIGN_BLACK) if s > 0 else
                       box(x + 0.3, x + 0.4, 0.6, 1.0, -0.38, -0.3, SIGN_BLACK))
    for x in (-2.75, 2.75):
        isl.append(post(0.18, 1.0, 0.06, n=8, colour=SIGN_YELLOW, x=x, caps=(False, True)))
    # kiosk shop: 16 x 10 m, glass front facing -Z
    KW, KD, KH = 16.0, 10.0, 4.2
    kiosk = [bbox(-KW / 2, KW / 2, 0.0, KH, 0.0, KD, (0.86, 0.86, 0.84), r=0.08),
             box(-KW / 2 - 0.3, KW / 2 + 0.3, KH, KH + 0.6, -0.3, KD + 0.3, BRAND_A),
             box(-KW / 2 - 0.32, KW / 2 + 0.32, KH, KH + 0.12, -0.32, KD + 0.32, BRAND_B),
             box(-KW / 2 + 0.3, KW / 2 - 0.3, 0.0, 0.25, -0.02, 0.0, (0.4, 0.4, 0.4)),
             box(-1.0, 1.0, 0.0, 2.5, -0.06, -0.01, (0.20, 0.21, 0.22))]                           # door frame
    kglass = [box(-KW / 2 + 0.5, KW / 2 - 0.5, 0.3, 3.6, -0.03, 0.0, GLASS)]
    totem = [bbox(-0.9, 0.9, 0.0, 7.0, -0.25, 0.25, SIGN_WHITE, r=0.06),
             box(-0.92, 0.92, 5.2, 6.9, -0.27, 0.27, BRAND_A),
             faces_xy(sg.Polygon(ngon(0.45, 10, 0, 0, 6.05)), -0.272, BRAND_B)[0],
             faces_xy(sg.Polygon(ngon(0.45, 10, 0, 0, 6.05)), 0.272, BRAND_B, nz=1.0)[0]]
    for s in (1, -1):
        for k in range(3):
            y = 4.4 - k * 1.1
            totem += faces_xy(sg.box(-0.75, y - 0.45, 0.75, y + 0.45), s * 0.252, (0.10, 0.11, 0.12), nz=s)
    part("fuel_station", "building",
         [("Canopy", can), ("Fascia", fascia), ("Light", light), ("PumpIsland", isl), ("Kiosk", kiosk),
          ("GlassKiosk", kglass), ("Totem", totem)],
         about="Fuel station (tankstation) of the fictional brand 'Polderpomp' (teal + orange, no text): 22 x 13 m "
               "canopy on four columns with a brand fascia and LED panels underneath (Light), a pump island (two "
               "dispensers, bollards) to repeat under the canopy, a 16 x 10 m kiosk shop with a glass front, and a "
               "7 m price totem with three blank price fields (sign_digits W glyphs, both sides).",
         frame="point frame per node, all modelled around the origin: Canopy / Fascia / Light centred on the canopy "
               "(long side along X); PumpIsland centred on one island (along X); Kiosk with its glass front on z 0 "
               "facing -Z, extending to +Z; Totem centred, faces +-Z",
         dims={"canopy": [CW, CD], "canopy_clearance": CH, "island": [6.0, 1.4], "kiosk": [KW, KD, KH],
               "totem_height": 7.0},
         node_info={"Canopy": {"stretch": "x (0.7..1.4)"}, "Fascia": {"stretch": "x, tint", "place": "same as Canopy; "
                                                                                                    "re-tint for other "
                                                                                                    "brands"},
                    "Light": {"stretch": None, "emissive": list(LED)},
                    "PumpIsland": {"stretch": None, "place": "under the canopy at z = -3.5, 0, +3.5 (rows of islands "
                                                             "along Z), x 0"},
                    "Kiosk": {"stretch": None, "place": "beside the canopy, front facing the forecourt"},
                    "GlassKiosk": {"stretch": None, "material": "glass", "place": "same as Kiosk"},
                    "Totem": {"stretch": None, "place": "at the forecourt entrance next to the road, faces along the "
                                                        "road (rotate 90 deg)"}},
         assembly={"layout": "canopy at the forecourt centre (long side parallel to the road, 12 m from the kerb), "
                             "PumpIsland x 3 at z -3.5 / 0 / 3.5 under it, Kiosk 6 m behind the canopy facing it, "
                             "Totem at the entrance",
                   "Canopy": {"position": [0, 0, 0]}, "Fascia": {"position": [0, 0, 0]},
                   "Light": {"position": [0, 0, 0]}, "PumpIsland": {"position": [0, 0, "z_i"], "per": "island"},
                   "Kiosk": {"position": [0, 0, "%.1f" % (CD / 2 + 6.0)]},
                   "GlassKiosk": {"position": [0, 0, "%.1f" % (CD / 2 + 6.0)]}},
         attach={"price_faces": [{"centre": [0.0, 4.4 - k * 1.1, -0.255], "size": [1.5, 0.9], "glyph_height": 0.5,
                                  "glyphs": "W"} for k in range(3)], "brand": "fictional; never a real brand"},
         use={"data": "OSM amenity=fuel (node or area; brand tags ignored): forecourt beside the road it is mapped "
                      "on, truck stops (hgv=yes) get a second canopy; the generator flattens a 40 x 30 m pad like "
                      "the company yards. Motorway service areas (highway=services) on A-roads"})


# =========================================================================================================
# Trees (kit versions of props.gd tree species)
# =========================================================================================================

def trunk(r, h, col, n=5, lean=(0.0, 0.0)):
    return loft([ring((0, -0.3, 0), r, n, "y", 0.3), ring((lean[0], h, lean[1]), r * 0.7, n, "y", 0.3)], col,
                (False, True))


def branch(p0, p1, r, col):
    return bar(p0, p1, r, col, 4, caps=False)


def trees():
    species = {}
    # oak: broad, three lobes
    species["oak"] = (
        [trunk(0.34, 3.6, BARK, 6), branch((0, 3.0, 0), (1.3, 5.0, -0.5), 0.13, BARK),
         branch((0, 3.2, 0), (-1.4, 4.9, 0.8), 0.12, BARK)],
        [blob((0, 5.8, 0), (3.6, 2.8, 3.6), LEAF, 11), blob((1.3, 7.3, -0.6), (2.4, 1.9, 2.4), LEAF, 23),
         blob((-1.4, 6.9, 1.0), (2.2, 1.8, 2.2), LEAF, 37)],
        "English oak (zomereik): broad irregular crown of three lobes, ~10 m")
    species["lime"] = (
        [trunk(0.28, 4.0, BARK, 6)],
        [blob((0, 7.0, 0), (3.0, 4.2, 3.0), LEAF, 5), blob((0.4, 9.6, 0.2), (1.8, 1.6, 1.8), LEAF, 6)],
        "Lime (linde): tall egg-shaped crown, the Dutch avenue / street tree, ~11.5 m")
    # poplar: columnar, two stacked lobes
    species["poplar"] = (
        [trunk(0.26, 4.0, BARK_LT, 6)],
        [blob((0, 8.4, 0), (1.7, 6.0, 1.7), LEAF, 17), blob((0.1, 13.2, 0.1), (1.1, 3.0, 1.1), LEAF, 18)],
        "Lombardy / black poplar (populier): narrow column along polder roads and canals, ~16 m")
    # conifer: stacked faceted cones
    con = []
    for k in range(4):
        y = 1.3 + k * 2.2
        r = 2.8 - k * 0.6
        ring0 = ring((0, y, 0), r, 7, "y", k * 0.4)
        ring1 = ring((0, y + 3.2, 0), 0.05, 7, "y", k * 0.4)
        con.append(face_paint(loft([ring0, ring1], CONIFER[k % 2], (True, False)), [CONIFER[k % 2],
                              tuple(c * 0.9 for c in CONIFER[k % 2])], k))
    species["conifer"] = ([trunk(0.22, 1.8, BARK, 5)], con, "Spruce / pine (naaldboom): four stacked cones, ~10.5 m")
    # pollard willow: fat short trunk, ball of shoots
    species["willow"] = (
        [loft([ring((0, -0.3, 0), 0.45, 6, "y"), ring((0, 1.2, 0), 0.4, 6, "y"), ring((0, 2.2, 0), 0.55, 6, "y")],
              BARK, (False, True))],
        [blob((0, 3.5, 0), (2.1, 1.7, 2.1), WILLOW, 3)],
        "Pollard willow (knotwilg): short fat trunk with a ball of shoots, along ditches, ~5 m")
    species["birch"] = (
        [trunk(0.17, 4.6, BIRCH, 5), branch((0, 2.2, 0), (0.0, 2.21, 0.0), 0.01, BIRCH)],
        [blob((0, 6.6, 0), (2.0, 3.2, 2.0), BIRCH_LEAF, 29), blob((0.6, 8.6, -0.3), (1.2, 1.4, 1.2), BIRCH_LEAF, 30)],
        "Birch (berk): white trunk, light open crown, ~10 m")
    for name, (tr, cr, about) in species.items():
        top = max(float(m.bounds[1][1]) for m in cr)
        width = max(float(m.bounds[1][0] - m.bounds[0][0]) for m in cr)
        part("tree_" + name, "tree",
             [("Trunk", tr), ("Crown", cr)],
             about=about + ". Kit version of props.gd tree('%s'): faceted (icosphere) crown with per-face greens "
                           "darkening downwards, chamfer-level detail like the infra kit." % name,
             frame="point frame: origin on the ground at the trunk",
             dims={"height": round(top, 2), "crown_width": round(width, 2)},
             node_info={"Trunk": {"stretch": "uniform"},
                        "Crown": {"stretch": "uniform", "tint": "multiply by a per-tree colour variation (as "
                                                                "MapStreamer._trees does)"}},
             assembly={"Trunk": {"position": [0, 0, 0], "scale": ["s", "s", "s"]},
                       "Crown": {"position": [0, 0, 0], "scale": ["s", "s", "s"]},
                       "s": "0.75..1.25 per tree (random from the position), yaw random"},
             use={"data": "MapStreamer tree scatter (species picked by TREE_WEIGHTS), OSM natural=tree / tree_row "
                          "(genus / leaf_type tags pick the species: Quercus oak, Tilia lime, Populus poplar, "
                          "needleleaved conifer, Salix willow, Betula birch), landuse=forest / natural=wood"})


def main():
    os.makedirs(OUT, exist_ok=True)
    KIT["about"] = ("Written by tools/models/build_roadkit.py: Dutch road furniture + countryside kit for the map "
                    "generator (same format as data/infra_kit.json). parts = glb models (nodes with identity "
                    "transforms; 'assembly' says where each node goes and how it scales; expressions use the "
                    "variables named in the part's assembly); 'use' says which map data places the part. Do not "
                    "hand-edit: change the script and re-run it.")
    KIT["frames"] = {
        "point": "signs, signals, posts, pylons, buildings: +Y up, +Z along the road (traffic drives along +Z), +X "
                 "across (= the traffic's left). Sign faces look -Z, at the approaching traffic.",
        "edge": "fences, hedges, noise barrier, street lamps: X = out (away from the traffic), Y = up, Z = X x Y; "
                "Godot: Basis(out, Vector3.UP, out.cross(Vector3.UP)). Same model on both road sides.",
        "pivot": "rotating nodes (Sails, Hub, Blade, Gate) are modelled around their pivot at the node origin; "
                 "assembly gives the pivot position and the rotation axis",
        "units": "metres; 'unit' on a node = the modelled length along its stretch axis",
    }
    KIT["materials"] = {
        "default": "LowPoly.material() (vertex colours) for every node not listed here",
        "glass": {"nodes": "any node named Glass*", "albedo": [0.30, 0.40, 0.46, 0.32],
                  "note": "transparent, no shadow (as the truck's Glass material)"},
        "emissive": {"nodes": "Light (street lamps, canopy, ad panels), Lamp* (signals)",
                     "note": "vertex colour = the unlit look; the part's attach.emissive / node 'emissive' gives the "
                             "lit colour for a night system"},
    }
    sign_digits()
    signs()
    direction_panel()
    exit_number()
    traffic_lights()
    noise_barrier()
    crash_cushion()
    reflector_post()
    bollard()
    hm_post()
    lamps()
    wind_turbine()
    pylon_donau()
    pylon_wintrack()
    mv_pole()
    fences()
    hedge()
    farm_gate()
    cattle_grid()
    windmill()
    church_tower()
    bus_stop()
    bike_rack()
    fuel_station()
    trees()
    KIT["palette"] = {k.lower(): [round(c, 3) for c in v] for k, v in (
        ("SIGN_RED", SIGN_RED), ("SIGN_WHITE", SIGN_WHITE), ("SIGN_BLUE", SIGN_BLUE), ("SIGN_YELLOW", SIGN_YELLOW),
        ("SIGN_BLACK", SIGN_BLACK), ("SIGN_GREEN", SIGN_GREEN), ("SIGN_BACK", SIGN_BACK), ("GALV", GALV),
        ("GALV_DK", GALV_DK), ("CONCRETE", CONCRETE), ("WOOD", WOOD), ("MOSS_GREEN", MOSS_GREEN), ("BRICK", BRICK),
        ("THATCH", THATCH), ("SLATE", SLATE), ("BARK", BARK), ("BRAND_A", BRAND_A), ("BRAND_B", BRAND_B))}
    path = os.path.join(ROOT, "data", "road_kit.json")
    with open(path, "w") as f:
        json.dump(KIT, f, indent=1)
    print("wrote data/road_kit.json")
    print("total tris per part:", ", ".join(f"{k} {v[0]}" for k, v in TRIS.items()))


if __name__ == "__main__":
    main()
