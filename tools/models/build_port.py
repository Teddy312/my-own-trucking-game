"""
Builds the port + industry kit for the Rotterdam harbour: ship-to-shore container cranes, stacking gantry
cranes (rail / rubber-tyred), a straddle carrier, ISO containers (instancing-friendly) + a pre-stacked far LOD
block, ships (container ship, tanker, Rhine barge: bow / stretchable mid body / stern), refinery pieces (pipe
rack, distillation column, flare stack, chimney, process unit, horizontal vessel, spherical gas tank) and quay
details (bollard, fender, quay ladder + sweep profiles for the quay edge and crane rails).

Writes assets/models/port/*.glb (flat-shaded, vertex-coloured, flat normals; shapes from tools/models/kit.py
and the helpers of build_infra.py, same palette family) and data/port_kit.json in the conventions of
data/infra_kit.json (frames, parts with file/kind/tris/nodes{stretch, unit, place}/dims/assembly/attach/use,
profiles with ccw points + per-edge normals + repeat pieces).

Frames (metres, +Y up), same as the infrastructure kit:
  * Point parts (stacking cranes, straddle carrier, containers, ships, industry): +Z along the part's main axis
    (crane rails, driving direction, ship bow, rack length), +X across (= left when facing +Z).
  * Quay parts (STS crane, bollard, fender, ladder) and the sweep profiles use the edge frame
    X = out (towards the water), Y = up, Z = X x Y: Basis(out, UP, out.cross(UP)).
  * Stretchable nodes are modelled at unit size along their stretch axis (or at a stated modelled length);
    all glb nodes have identity transforms; the json says where each node goes.

Run:  python tools/models/build_port.py
"""
import json
import math
import os
import random
import sys

import numpy as np
import trimesh

sys.path.insert(0, os.path.dirname(__file__))
import kit  # noqa: E402
from kit import bbox, box, cyl, hull  # noqa: E402
import build_infra as bi  # noqa: E402  (helpers + palette only; its main() is not run)
from build_infra import (rod, sq, prof_part, rect,  # noqa: E402
                         CONCRETE, CONCRETE_LT, CONCRETE_DK, GALV, GALV_DK, ANTHRACITE, STEEL_WHITE, RUBBER,
                         STONE_DK, RED, SIGN_WHITE)

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT = os.path.join(ROOT, "assets", "models", "port")
RES = "res://assets/models/port/"

# --- palette additions (port / ships / industry) ---------------------------------------------------
CRANE_BLUE = (0.22, 0.45, 0.70)        # terminal crane paint (Rotterdam terminals: blue / white)
CRANE_BLUE_DK = (0.14, 0.30, 0.48)
YELLOW = (0.95, 0.74, 0.10)            # spreaders, ladders, handrails, safety paint
HULL_NAVY = (0.13, 0.17, 0.26)
HULL_BLACK = (0.10, 0.10, 0.11)
HULL_RED = (0.50, 0.12, 0.10)          # tanker topsides (red-brown)
ANTIFOUL = (0.56, 0.14, 0.11)          # below the waterline
DECK_GREEN = (0.33, 0.42, 0.36)
DECK_RED = (0.48, 0.20, 0.15)
HATCH_GREY = (0.45, 0.47, 0.48)
HOUSE_WHITE = (0.92, 0.92, 0.90)
WINDOW = kit.PALETTE["glass"]
LIFEBOAT = (1.00, 0.45, 0.05)
FUNNEL_BLUE = (0.10, 0.28, 0.55)
BRONZE = (0.55, 0.42, 0.22)
STRUCT_GREY = (0.47, 0.49, 0.49)       # refinery steelwork
INSUL = (0.76, 0.78, 0.80)             # aluminium insulation cladding
PIPE_GREY = (0.58, 0.60, 0.60)
PIPE_YELLOW = (0.85, 0.70, 0.20)
PIPE_GREEN = (0.35, 0.52, 0.38)
PIPE_RED = (0.62, 0.16, 0.12)
TANK_WHITE = (0.90, 0.91, 0.90)
FLAME = (1.00, 0.55, 0.10)
FLAME_CORE = (1.00, 0.85, 0.35)
BOLLARD = (0.12, 0.12, 0.13)
CAR_RED = (0.70, 0.12, 0.10)

# Container colours for per-instance tinting (generic shipping-line style colours, weights ~ how common).
CONTAINER_COLOURS = {
    "light_blue": ((0.33, 0.62, 0.78), 14), "beige_yellow": ((0.85, 0.75, 0.45), 12),
    "dark_blue": ((0.13, 0.30, 0.58), 12), "navy": ((0.10, 0.18, 0.38), 8), "orange": ((0.90, 0.42, 0.10), 8),
    "green": ((0.20, 0.45, 0.25), 7), "magenta": ((0.75, 0.15, 0.45), 6), "grey": ((0.55, 0.57, 0.58), 10),
    "red": ((0.65, 0.15, 0.12), 9), "brown": ((0.45, 0.25, 0.15), 6), "white": ((0.92, 0.92, 0.90), 5),
    "teal": ((0.18, 0.48, 0.48), 5)}

KIT = {"about": "", "frames": {}, "palette": {}, "container_colours": {}, "parts": {}, "profiles": {}}
TRIS = {}


# --- helpers --------------------------------------------------------------------------------------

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


def part(name, kind, nodes, **info):
    counts = write(name, nodes)
    entry = {"file": RES + name + ".glb", "kind": kind, "tris": sum(counts.values()), "nodes": {}}
    node_info = info.pop("node_info", {})
    for node, parts in nodes:
        e = {"tris": counts[node], "bounds": bi.bounds(parts)}
        e.update(node_info.get(node, {}))
        entry["nodes"][node] = e
    entry.update(info)
    KIT["parts"][name] = entry


def quad(a, b, c, d, colour, n):
    """Single quad (2 tris) facing along n."""
    m = trimesh.Trimesh(np.array([a, b, c, d], float), [[0, 1, 2], [0, 2, 3]], process=False)
    if np.dot(m.face_normals[0], n) < 0:
        m.invert()
    return kit.paint(m, colour)


def openbox(x0, x1, y0, y1, z0, z1, colour, skip=("-y",)):
    """Box from quads, leaving out hidden faces (default: the bottom)."""
    out = []
    F = {"+x": ((x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1), (1, 0, 0)),
         "-x": ((x0, y0, z0), (x0, y1, z0), (x0, y1, z1), (x0, y0, z1), (-1, 0, 0)),
         "+y": ((x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1), (0, 1, 0)),
         "-y": ((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1), (0, -1, 0)),
         "+z": ((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1), (0, 0, 1)),
         "-z": ((x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (0, 0, -1))}
    for k, (a, b, c, d, n) in F.items():
        if k not in skip:
            out.append(quad(a, b, c, d, colour, n))
    return out


def ycyl(r, y0, y1, centre_xz, colour, sections=12):
    return cyl(r, y1 - y0, "y", (centre_xz[0], (y0 + y1) / 2, centre_xz[1]), colour, sections)


def zcyl(r, z0, z1, x, y, colour, sections=12):
    return cyl(r, z1 - z0, "z", (x, y, (z0 + z1) / 2), colour, sections)


def xcyl(r, x0, x1, y, z, colour, sections=12):
    return cyl(r, x1 - x0, "x", ((x0 + x1) / 2, y, z), colour, sections)


def frustum_y(r0, r1, y0, y1, centre_xz, colour, sections=12):
    pts = []
    for y, r in ((y0, r0), (y1, r1)):
        for k in range(sections):
            a = 2 * math.pi * (k + 0.5) / sections
            pts.append((centre_xz[0] + r * math.cos(a), y, centre_xz[1] + r * math.sin(a)))
    return hull(pts, colour)


def lathe_y(profile_ry, centre, colour, sections=12):
    """Solid of revolution around +Y: profile = [(radius, y), ...] bottom to top."""
    m = kit.lathe_x([(r, y) for r, y in profile_ry], (0, 0, 0), colour, sections)
    m.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, (0, 0, 1)))   # x -> y
    m.apply_translation(centre)
    return m


def railing(p0, p1, colour=YELLOW, h=1.1, post=2.5):
    """Handrail + knee rail with posts from p0 to p1 (both on the walking surface)."""
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    L = float(np.linalg.norm(p1 - p0))
    out = [sq(p0 + (0, h, 0), p1 + (0, h, 0), 0.03, colour), sq(p0 + (0, h / 2, 0), p1 + (0, h / 2, 0), 0.025, colour)]
    n = max(1, int(round(L / post)))
    for k in range(n + 1):
        p = p0 + (p1 - p0) * k / n
        out.append(sq(p, p + (0, h, 0), 0.03, colour))
    return out


def ring_railing(cx, cz, r, y, colour=YELLOW, n=10, h=1.1):
    out = []
    pts = [(cx + r * math.cos(2 * math.pi * k / n), y, cz + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
    for k in range(n):
        a, b = np.array(pts[k]), np.array(pts[(k + 1) % n])
        out.append(sq(a + (0, h, 0), b + (0, h, 0), 0.03, colour))
        out.append(sq(a, a + (0, h, 0), 0.03, colour))
    return out


def ladder_y(x, z, y0, y1, colour=YELLOW, w=0.45, axis="x"):
    """Cage-less ladder: two stiles + a few rungs (cheap)."""
    out = []
    d = np.array((w / 2, 0, 0)) if axis == "x" else np.array((0, 0, w / 2))
    base = np.array((x, 0, z), float)
    for s in (1, -1):
        out.append(sq(base + s * d + (0, y0, 0), base + s * d + (0, y1, 0), 0.025, colour))
    for y in np.arange(y0 + 0.6, y1, 1.2):
        out.append(sq(base - d + (0, y, 0), base + d + (0, y, 0), 0.015, colour))
    return out


# --- hull lofting (ships) ---------------------------------------------------------------------------

def band_poly(prof, y0, y1):
    """Section polygon (x, y) of the hull between heights y0..y1. prof = [(y, half_width)] bottom to top."""
    ys = [p[0] for p in prof]
    ws = [p[1] for p in prof]
    lo, hi = max(y0, ys[0]), min(y1, ys[-1])
    if hi - lo < 0.05:
        return None
    yy = [lo] + [y for y in ys if lo < y < hi] + [hi]
    right = [(float(np.interp(y, ys, ws)), y) for y in yy]
    return right + [(-x, y) for x, y in reversed(right)]


def loft(sections, bands):
    """sections = [(z, prof)], bands = [(y0, y1, colour)]: convex hull per section pair and band."""
    out = []
    for (z0, p0), (z1, p1) in zip(sections, sections[1:]):
        for y0, y1, c in bands:
            a, b = band_poly(p0, y0, y1), band_poly(p1, y0, y1)
            if a is None or b is None:
                continue
            out.append(hull([(x, y, z0) for x, y in a] + [(x, y, z1) for x, y in b], c))
    return out


def deck_plate(sections, colour, inset=0.4, t=0.12):
    """Deck surface slightly above the hull top, inset from the sheer line (leaves a hull-coloured rim)."""
    out = []
    for (z0, p0), (z1, p1) in zip(sections, sections[1:]):
        pts = []
        for z, p in ((z0, p0), (z1, p1)):
            y, w = p[-1]
            w = max(w - inset, 0.05)
            pts += [(-w, y, z), (w, y, z), (-w, y + t, z), (w, y + t, z)]
        out.append(hull(pts, colour))
    return out


def ship_prof(keel, bilge, hw_bottom, hw_wl, hw_deck, deck):
    """Half-width profile: flat bottom, bilge chamfer, side to the waterline (y 0), flare to the deck."""
    yb = min(keel + bilge, -0.3)
    return [(keel, hw_bottom), (yb, hw_wl), (0.0, hw_wl), (deck, hw_deck)]


def windows_band(x0, x1, y0, y1, z, n, colour=WINDOW):
    """Window strip quad on a face at z (facing +-z by sign of n)."""
    return quad((x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z), colour, (0, 0, n))


def windows_x(x, z0, z1, y0, y1, n, colour=WINDOW):
    return quad((x, y0, z0), (x, y1, z0), (x, y1, z1), (x, y0, z1), colour, (n, 0, 0))


# =====================================================================================================
# Containers
# =====================================================================================================
C_W, C_H = 2.438, 2.591
C_L = {20: 6.058, 40: 12.192}
RIB = 0.025          # rib / detail offset (no z-fighting at range)


def container_nodes(length, ribs_per_side):
    hw, L = C_W / 2, length / 2
    body = openbox(-hw, hw, 0.0, C_H, -L, L, (1, 1, 1))
    # corrugation hint: lighter-grey raised ribs on both long sides (tinted with the body)
    span = length - 0.9
    for s in (1, -1):
        x = s * (hw + RIB)
        for k in range(ribs_per_side):
            zc = -span / 2 + span * (k + 0.5) / ribs_per_side
            body.append(quad((x, 0.22, zc - 0.28), (x, C_H - 0.12, zc - 0.28), (x, C_H - 0.12, zc + 0.28),
                             (x, 0.22, zc + 0.28), (0.80, 0.80, 0.80), (s, 0, 0)))
    fixed = []
    # door end at -Z: door seam + 4 locking bars
    z = -L - RIB
    fixed.append(quad((-0.03, 0.15, z), (0.03, 0.15, z), (0.03, C_H - 0.12, z), (-0.03, C_H - 0.12, z),
                      kit.PALETTE["black"], (0, 0, -1)))
    for x in (-0.95, -0.45, 0.45, 0.95):
        fixed.append(quad((x - 0.025, 0.12, z), (x + 0.025, 0.12, z), (x + 0.025, C_H - 0.1, z),
                          (x - 0.025, C_H - 0.1, z), GALV_DK, (0, 0, -1)))
    # bottom side rails + front bottom rail (corner castings read as part of them)
    for s in (1, -1):
        x = s * (hw + RIB)
        fixed.append(quad((x, 0.0, -L), (x, 0.2, -L), (x, 0.2, L), (x, 0.0, L), (0.14, 0.14, 0.15), (s, 0, 0)))
    fixed.append(quad((-hw, 0.0, L + RIB), (hw, 0.0, L + RIB), (hw, 0.2, L + RIB), (-hw, 0.2, L + RIB),
                      (0.14, 0.14, 0.15), (0, 0, 1)))
    return body, fixed


def containers():
    for ft, ribs in ((20, 3), (40, 6)):
        body, fixed = container_nodes(C_L[ft], ribs)
        part(f"container_{ft}", "container",
             [("Body", body), ("Fixed", fixed)],
             about=f"ISO {ft} ft dry container ({C_L[ft]} x {C_W} x {C_H} m) for MultiMesh instancing: 'Body' is "
                   "modelled white (+ light-grey corrugation ribs) and takes the per-instance colour, 'Fixed' holds "
                   "the dark door bars / seam and bottom rails (untinted). No bottom face (stacked or on the ground).",
             frame="origin at the centre of the bottom face; +Z along the container (doors at -Z), +X across",
             dims={"length": C_L[ft], "width": C_W, "height": C_H, "high_cube_height": 2.896,
                   "stack_pitch_y": C_H, "row_pitch_x": 2.438 + 0.35, "bay_pitch_z": round(C_L[ft] + 0.6, 2)},
             node_info={
                 "Body": {"stretch": None, "instancing": "MultiMesh with use_colors; instance colour = a pick from "
                                                          "container_colours (x 0.9-1.05 brightness jitter)"},
                 "Fixed": {"stretch": None, "instancing": "second MultiMesh with the same transforms, no colours "
                                                           "(or merge it into Body: dark x tint stays dark)"}},
             assembly={"Body": {"position": [0, "tier * %.3f" % C_H, 0]},
                       "Fixed": {"position": [0, "tier * %.3f" % C_H, 0]},
                       "high_cube": "scale y 1.118 (2.896 m): ~1 in 3 of the 40 ft boxes"},
             attach={"top_y": C_H, "corner_castings": [[s * 1.143, 0, t * (C_L[ft] / 2 - 0.09)]
                                                       for s in (1, -1) for t in (1, -1)]},
             use={"where": "stack yards inside industrial=container_terminal / landuse=port, container depots "
                           "(industrial=depot, landuse=industrial with 'container' in the name), on trailers / ships",
                  "tags": ["industrial=container_terminal", "landuse=port", "industrial=port"],
                  "note": "near the camera (< ~400 m); farther away use container_stack"})


def container_stack():
    rnd = random.Random(7)
    names = list(CONTAINER_COLOURS)
    weights = [CONTAINER_COLOURS[n][1] for n in names]
    hw, L = C_W / 2, C_L[40] / 2
    nodes = []
    for v in "ABC":
        p = []
        for tier in range(4):
            c = CONTAINER_COLOURS[rnd.choices(names, weights)[0]][0]
            y0, y1 = tier * C_H, (tier + 1) * C_H
            p += openbox(-hw, hw, y0, y1, -L, L, c, skip=("-y",) if tier == 3 else ("-y", "+y"))
            # dark seam under each box (side faces only)
            for s in (1, -1):
                x = s * (hw + RIB)
                p.append(quad((x, y0, -L), (x, y0 + 0.12, -L), (x, y0 + 0.12, L), (x, y0, L), (0.14, 0.14, 0.15),
                              (s, 0, 0)))
        nodes.append((f"Stack{v}", p))
    part("container_stack", "container",
         nodes,
         about="Far LOD: four 40 ft containers stacked (4 high x 1 wide), colours baked (three variants StackA/B/C). "
               "One instance replaces four container_40 instances (~40 vs ~200 tris).",
         frame="origin at the centre of the bottom face; +Z along the containers",
         dims={"length": C_L[40], "width": C_W, "height": 4 * C_H, "tiers": 4},
         node_info={k: {"stretch": None, "instancing": "MultiMesh per variant; instance colour = grey jitter "
                                                        "0.85-1.0 (colours are baked)"} for k, _ in nodes},
         assembly={"StackA": {"position": [0, 0, 0]},
                   "note": "pick the variant from the slot id; rotate 180 deg around Y at random; stacks lower than 4 "
                           "use container_40 tiers"},
         use={"where": "stack blocks farther than ~400 m from the camera (or blocks the camera never gets close to)",
              "tags": ["industrial=container_terminal", "landuse=port"]})


# =====================================================================================================
# Ship-to-shore container crane (STS)
# =====================================================================================================
STS_GAUGE = 30.48           # rail gauge (100 ft)
STS_LEG_Z = 9.0             # legs at z +-9 (18 m between legs: room for 40 ft hatch covers)
STS_GIRDER_Y = 46.0         # underside of the boom / girder
STS_GIRDER_Z = 2.6          # two girders at z +-2.6
STS_OUTREACH = 65.0         # waterside rail -> farthest spreader position
STS_BACKREACH = 20.0        # landside rail -> backreach end
STS_HINGE = (2.0, STS_GIRDER_Y)
STS_APEX = (-3.0, 80.0)
STS_TROLLEY_Y = STS_GIRDER_Y + 2.6     # trolley rail top
STS_ROPE_TOP = STS_GIRDER_Y - 0.6


def bogie_set(x, z, colour=CRANE_BLUE_DK, wheels=4, along="z", tyre=False):
    """Crane travel bogies under a leg: equaliser beam + wheels (rail wheels, or tyres)."""
    out = []
    n = wheels
    pitch = 1.3 if not tyre else 2.4
    L = pitch * (n - 1) / 2 + 0.8
    out.append(bbox(x - 0.55, x + 0.55, 0.9, 1.9, z - L, z + L, colour, r=0.08))
    for k in range(n):
        zz = z - pitch * (n - 1) / 2 + pitch * k
        if tyre:
            for s in (1, -1):
                out.append(cyl(0.9, 0.6, "x", (x + s * 0.55, 0.9, zz), kit.PALETTE["tyre"], 10))
                out.append(cyl(0.5, 0.62, "x", (x + s * 0.56, 0.9, zz), kit.PALETTE["rim"], 8))
        else:
            out.append(cyl(0.45, 0.35, "x", (x, 0.45, zz), GALV_DK, 8))
    return out


def sts_crane():
    G, LZ = STS_GAUGE, STS_LEG_Z
    xw, xl = 0.0, -G
    gy = STS_GIRDER_Y
    portal = []
    for x in (xw, xl):
        for z in (LZ, -LZ):
            portal.append(bbox(x - 0.8, x + 0.8, 2.6, gy - 2.0, z - 0.8, z + 0.8, CRANE_BLUE, r=0.12))   # leg
        portal.append(bbox(x - 0.9, x + 0.9, 1.9, 3.4, -LZ - 3.6, LZ + 3.6, CRANE_BLUE, r=0.12))        # sill beam
        portal.append(bbox(x - 0.9, x + 0.9, gy - 2.6, gy - 0.6, -LZ - 0.9, LZ + 0.9, CRANE_BLUE, r=0.12))  # portal beam
        for z in (LZ, -LZ):
            portal += bogie_set(x, z + 2.4, wheels=4)
            portal += bogie_set(x, z - 2.4, wheels=4)
        for z in (LZ + 3.6, -LZ - 3.6):                                                             # buffers
            portal.append(box(x - 0.3, x + 0.3, 2.2, 2.8, z, z + math.copysign(0.4, z), YELLOW))
    for z in (LZ, -LZ):
        portal.append(bbox(xl - 0.6, xw + 0.6, gy - 2.4, gy - 0.8, z - 0.6, z + 0.6, CRANE_BLUE, r=0.1))   # side beam
        portal.append(sq((xl, 6.0, z), (xw, gy - 3.0, z), 0.35, CRANE_BLUE))                           # diagonal
        portal.append(bbox(xl - 0.5, xw + 0.5, 15.5, 16.7, z - 0.5, z + 0.5, CRANE_BLUE, r=0.08))       # lower tie
    # stair / lift tower on a landside leg + cable reel housing
    portal.append(openbox(xl - 3.2, xl - 0.9, 3.4, 16.0, LZ - 1.2, LZ + 1.2, STEEL_WHITE, skip=()))
    for y in np.arange(5.0, 16.0, 2.8):
        portal.append(quad((xl - 3.21, y, LZ - 0.8), (xl - 3.21, y + 0.8, LZ - 0.8), (xl - 3.21, y + 0.8, LZ + 0.8),
                           (xl - 3.21, y, LZ + 0.8), WINDOW, (-1, 0, 0)))
    portal.append(cyl(1.6, 1.2, "x", (xl - 1.2, 5.0, -LZ - 3.0), CRANE_BLUE_DK, 12))
    # girder (landside, incl. backreach) + boom (waterside, hinged) + catwalk rails
    girder = []
    boom = []
    for z in (STS_GIRDER_Z, -STS_GIRDER_Z):
        girder.append(bbox(xl - STS_BACKREACH, STS_HINGE[0] - 0.05, gy, gy + 2.6, z - 0.6, z + 0.6, CRANE_BLUE, r=0.1))
        girder.append(box(xl - STS_BACKREACH, STS_HINGE[0], gy + 2.6, gy + 2.75, z - 0.12, z + 0.12, GALV_DK))
        boom.append(hull([(x, y, zz) for zz in (z - 0.6, z + 0.6) for x, y in
                          ((STS_HINGE[0], gy), (STS_HINGE[0], gy + 2.6), (STS_OUTREACH + 5.0, gy + 2.6),
                           (STS_OUTREACH + 5.0, gy + 1.0), (STS_OUTREACH + 1.0, gy))], CRANE_BLUE))
        boom.append(box(STS_HINGE[0] + 0.05, STS_OUTREACH + 4.8, gy + 2.6, gy + 2.75, z - 0.12, z + 0.12, GALV_DK))
    for x in np.linspace(STS_HINGE[0] + 6, STS_OUTREACH + 3, 6):                                    # cross frames
        boom.append(box(x - 0.25, x + 0.25, gy + 0.6, gy + 1.4, -STS_GIRDER_Z, STS_GIRDER_Z, CRANE_BLUE))
    for x in np.linspace(xl - STS_BACKREACH + 2, -4.0, 5):
        girder.append(box(x - 0.25, x + 0.25, gy + 0.6, gy + 1.4, -STS_GIRDER_Z, STS_GIRDER_Z, CRANE_BLUE))
    boom.append(box(STS_OUTREACH + 4.3, STS_OUTREACH + 5.0, gy + 2.6, gy + 3.2, -0.3, 0.3, RED))       # tip light
    # A-frame (apex) + back stays to the landside portal
    apex = []
    ax, ay = STS_APEX
    for z0, z1 in ((LZ, 3.2), (-LZ, -3.2)):
        apex.append(sq((xw, gy - 0.6, z0), (ax, ay, z1), 0.55, CRANE_BLUE))                         # front post
        apex.append(sq((xl, gy - 0.6, z0), (ax, ay, z1), 0.42, CRANE_BLUE))                         # back stay
        apex.append(sq((xw - 1.6, 62.0, z0 * 0.72 + z1 * 0.28), (xl + 9.0, 55.5, z0 * 0.72 + z1 * 0.28), 0.25,
                       CRANE_BLUE))                                                                 # strut
    apex.append(bbox(ax - 1.0, ax + 1.0, ay - 1.0, ay + 1.0, -3.8, 3.8, CRANE_BLUE, r=0.1))
    apex.append(box(ax - 0.2, ax + 0.2, ay + 1.0, ay + 1.6, -0.2, 0.2, RED))                        # aviation light
    apex.append(cyl(0.9, 1.6, "z", (ax + 1.2, ay - 0.4, 0.0), CRANE_BLUE_DK, 10))                   # boom hoist sheaves
    fore = []
    for z in (STS_GIRDER_Z + 0.2, -STS_GIRDER_Z - 0.2):
        for x in (32.0, 58.0):
            fore.append(sq((ax + 0.8, ay - 0.5, z * 1.2), (x, gy + 2.6, z), 0.12, GALV))
    # machinery house on the backreach
    mh = []
    mx0, mx1 = xl - STS_BACKREACH + 1.0, xl - 4.0
    mh.append(bbox(mx0, mx1, gy + 2.75, gy + 8.5, -5.2, 5.2, STEEL_WHITE, r=0.15))
    mh.append(box(mx0 - 0.1, mx1 + 0.1, gy + 8.5, gy + 8.8, -5.3, 5.3, CRANE_BLUE_DK))
    mh.append(box(mx0 + 1.0, mx0 + 5.0, gy + 8.8, gy + 9.8, -2.0, 2.0, GALV_DK))                     # roof units
    for z in (5.21, -5.21):
        mh.append(quad((mx0 + 1.0, gy + 6.4, z), (mx1 - 1.0, gy + 6.4, z), (mx1 - 1.0, gy + 7.4, z),
                       (mx0 + 1.0, gy + 7.4, z), CRANE_BLUE_DK, (0, 0, math.copysign(1, z))))
    mh.append(box(mx0 - 3.5, mx0, gy + 2.75, gy + 4.5, -2.5, 2.5, CRANE_BLUE_DK))                   # counterweight box
    # trolley (modelled at x 0) + operator cab hanging under it on the +z side, looking down
    tr = []
    tr.append(bbox(-3.0, 3.0, STS_TROLLEY_Y - 0.1, STS_TROLLEY_Y + 1.5, -3.4, 3.4, STEEL_WHITE, r=0.12))
    tr.append(box(-2.6, 2.6, STS_TROLLEY_Y + 1.5, STS_TROLLEY_Y + 1.7, -1.4, 1.4, YELLOW))
    for x in (-2.0, 2.0):
        for z in (STS_GIRDER_Z, -STS_GIRDER_Z):
            tr.append(cyl(0.35, 0.3, "z", (x, STS_TROLLEY_Y + 0.15, z), GALV_DK, 8))
    tr.append(box(-1.8, 1.8, STS_ROPE_TOP, STS_TROLLEY_Y - 0.1, -1.4, 1.4, STEEL_WHITE))             # headblock frame
    cz0, cz1 = 3.6, 6.0
    tr.append(box(-0.3, 0.3, STS_GIRDER_Y - 1.0, STS_TROLLEY_Y, 3.3, 3.7, STEEL_WHITE))             # hanger
    tr.append(bbox(-1.5, 1.6, STS_GIRDER_Y - 3.6, STS_GIRDER_Y - 0.9, cz0, cz1, STEEL_WHITE, r=0.12))
    tr += [quad((1.61, STS_GIRDER_Y - 3.2, cz0 + 0.3), (1.61, STS_GIRDER_Y - 1.4, cz0 + 0.3),
                (1.61, STS_GIRDER_Y - 1.4, cz1 - 0.3), (1.61, STS_GIRDER_Y - 3.2, cz1 - 0.3), WINDOW, (1, 0, 0)),
           quad((-1.2, STS_GIRDER_Y - 3.61, cz0 + 0.3), (1.3, STS_GIRDER_Y - 3.61, cz0 + 0.3),
                (1.3, STS_GIRDER_Y - 3.61, cz1 - 0.3), (-1.2, STS_GIRDER_Y - 3.61, cz1 - 0.3), WINDOW, (0, -1, 0))]
    ropes = [sq((x, 0.0, z), (x, -1.0, z), 0.03, GALV_DK) for x in (-0.9, 0.9) for z in (-1.0, 1.0)]
    spreader = spreader_40()
    part("sts_crane", "crane",
         [("Portal", portal), ("Girder", girder), ("Boom", boom), ("Apex", apex), ("Forestays", fore),
          ("MachineHouse", mh), ("Trolley", tr), ("Ropes", ropes), ("Spreader", spreader)],
         about="Ship-to-shore container crane (STS / kade-kraan), post-Panamax A-frame type: 30.48 m (100 ft) rail "
               "gauge, 18 m between the legs along the quay, 65 m outreach, 20 m backreach, boom underside 46 m above "
               "the rails (lift height ~42 m under the spreader), apex 81 m. Box-girder boom + landside girder, "
               "machinery house on the backreach, trolley with a hanging operator cab, 40 ft spreader on 4 ropes. "
               "Modelled with the boom down (working pose).",
         frame="edge frame (quay): X = out towards the water (boom side), Y up, Z along the quay = X x Y; origin on "
               "the waterside crane rail at rail-top height, in the middle between the legs. The landside rail is at "
               "x = -gauge.",
         dims={"rail_gauge": STS_GAUGE, "leg_spacing_z": 2 * STS_LEG_Z, "bumper_to_bumper_z": round(2 * (STS_LEG_Z + 4.0), 2),
               "girder_underside_y": STS_GIRDER_Y, "trolley_rail_y": STS_TROLLEY_Y, "outreach": STS_OUTREACH,
               "backreach": STS_BACKREACH, "apex_y": STS_APEX[1] + 1.6, "boom_tip_x": STS_OUTREACH + 5.0,
               "hinge": list(STS_HINGE), "rope_top_y": STS_ROPE_TOP, "spreader_height": 1.0,
               "trolley_x_range": [-STS_GAUGE - STS_BACKREACH + 4.0, STS_OUTREACH],
               "waterside_rail_to_quay_edge": 3.0, "min_crane_spacing_z": 27.0},
         node_info={
             "Portal": {"stretch": None, "place": "position (0, 0, 0): legs, sill beams, bogies, portal / side beams, "
                                                    "lift tower, cable reel"},
             "Girder": {"stretch": None, "place": "position (0, 0, 0): landside girders incl. backreach"},
             "Boom": {"stretch": None, "pivot": list(STS_HINGE),
                      "place": "position (0, 0, 0) = boom down. Raised (ship arriving / storm): rotate about the local +Z "
                               "axis through (hinge x, hinge y) by up to 80 deg (tip goes up); hide Forestays then"},
             "Apex": {"stretch": None, "place": "position (0, 0, 0)"},
             "Forestays": {"stretch": None, "place": "position (0, 0, 0); hidden when the boom is raised"},
             "MachineHouse": {"stretch": None, "place": "position (0, 0, 0)"},
             "Trolley": {"stretch": None, "place": "position (t, 0, 0), t = trolley x within trolley_x_range "
                                                   "(over the ship: quay edge + 5 .. outreach; over the lanes: -2 .. -28)"},
             "Ropes": {"stretch": "y", "unit": 1.0,
                       "place": "position (t, rope_top_y, 0), scale y = rope_top_y - s (s = spreader top height)"},
             "Spreader": {"stretch": None, "place": "position (t, s, 0); a held container hangs with its top at s - 1.0 "
                                                    "(container origin (t, s - 1.0 - 2.591, 0), long axis along Z)"}},
         assembly={"t": "trolley x", "s": "spreader top y (rail level 0; typ. 3.5 .. 42)",
                   "Portal": {"position": [0, 0, 0]}, "Girder": {"position": [0, 0, 0]},
                   "Boom": {"position": [0, 0, 0], "rotate_z_about_hinge_deg": "0 (working) .. 80 (raised)"},
                   "Apex": {"position": [0, 0, 0]}, "Forestays": {"position": [0, 0, 0]},
                   "MachineHouse": {"position": [0, 0, 0]}, "Trolley": {"position": ["t", 0, 0]},
                   "Ropes": {"position": ["t", STS_ROPE_TOP, 0], "scale": [1, "%.1f - s" % STS_ROPE_TOP, 1]},
                   "Spreader": {"position": ["t", "s", 0]}},
         attach={"waterside_rail_x": 0.0, "landside_rail_x": -STS_GAUGE, "rail_profile": "crane_rail",
                 "quay_edge_x": 3.0, "container_under_spreader_y": "s - 1.0",
                 "truck_lanes_x": [-27.0, -3.0], "lane_note": "trucks / straddle carriers drive along Z between the "
                                                             "rails, under the portal"},
         use={"tags": ["man_made=crane (node or way, crane:type=portal_crane / container_crane / gantry_crane) next "
                       "to a quay", "industrial=container_terminal", "landuse=port"],
              "where": "along the berth of container terminals (quay edge inside industrial=container_terminal): use "
                       "mapped man_made=crane positions (projected onto the quay, rails 3 m behind the edge); if none "
                       "are mapped, one crane per ~60-100 m of berth (min spacing 27 m), more opposite a moored ship",
              "count_note": "ECT Delta / Euromax / APMT / RWG berths have 8-25 cranes each"})


def spreader_40():
    """40 ft telescopic spreader, top at y 0, bottom (twist locks) at y -1.0, long axis along Z."""
    p = [bbox(-0.9, 0.9, -0.55, 0.0, -1.6, 1.6, YELLOW, r=0.06),                        # headblock
         bbox(-0.45, 0.45, -1.0, -0.55, -6.1, 6.1, YELLOW, r=0.05),                     # main beam / arms
         box(-1.22, 1.22, -0.95, -0.7, -6.1, -5.8, YELLOW), box(-1.22, 1.22, -0.95, -0.7, 5.8, 6.1, YELLOW),
         box(-0.6, 0.6, -0.95, -0.6, -1.2, 1.2, GALV_DK)]
    for s in (1, -1):
        for z in (6.0, -6.0):
            p.append(box(s * 1.08 - 0.08, s * 1.08 + 0.08, -1.0, -0.95, z - 0.08, z + 0.08, GALV_DK))
    return p


# =====================================================================================================
# Stacking gantry crane (RMG / RTG)
# =====================================================================================================
RMG_SPAN = 30.0          # modelled rail span (centre to centre)
RMG_GIRDER_Y = 21.0      # girder underside (1-over-5 stacking: 6 x 2.59 = 15.5 + spreader + clearance)
RMG_LEG_Z = 7.5
RMG_GZ = 3.2


def stacking_crane():
    gy = RMG_GIRDER_Y
    leg = []
    for z in (RMG_LEG_Z, -RMG_LEG_Z):
        leg.append(hull([(x, y, zz) for y, hx, hz in ((2.0, 0.6, 0.6), (gy + 2.4, 0.55, 0.55))
                         for x in (-hx, hx) for zz in (z - hz, z + hz)], CRANE_BLUE))
    leg.append(bbox(-0.75, 0.75, 1.9, 3.0, -RMG_LEG_Z - 1.4, RMG_LEG_Z + 1.4, CRANE_BLUE, r=0.1))         # sill
    leg.append(bbox(-0.8, 0.8, gy - 0.2, gy + 2.6, -RMG_LEG_Z - 0.8, RMG_LEG_Z + 0.8, CRANE_BLUE, r=0.1))  # end tie
    leg.append(sq((0, 3.0, RMG_LEG_Z), (0, gy - 0.2, -RMG_LEG_Z * 0.15), 0.18, CRANE_BLUE))
    leg.append(sq((0, 3.0, -RMG_LEG_Z), (0, gy - 0.2, RMG_LEG_Z * 0.15), 0.18, CRANE_BLUE))
    leg += ladder_y(0.0, RMG_LEG_Z + 0.85, 3.0, gy, axis="z")
    rail_b = bogie_set(0.0, RMG_LEG_Z, wheels=2) + bogie_set(0.0, -RMG_LEG_Z, wheels=2)
    tyre_b = bogie_set(0.0, RMG_LEG_Z, wheels=2, tyre=True) + bogie_set(0.0, -RMG_LEG_Z, wheels=2, tyre=True)
    hs = RMG_SPAN / 2 + 0.8
    girder = []
    for z in (RMG_GZ, -RMG_GZ):
        girder.append(bbox(-hs, hs, gy, gy + 2.4, z - 0.55, z + 0.55, CRANE_BLUE, r=0.1))
        girder.append(box(-hs + 0.5, hs - 0.5, gy + 2.4, gy + 2.52, z - 0.1, z + 0.1, GALV_DK))
        girder += railing((-hs + 0.5, gy + 2.4, z + math.copysign(0.45, z)), (hs - 0.5, gy + 2.4, z + math.copysign(0.45, z)),
                          YELLOW, 1.0, 5.0)
    ehouse = [bbox(-1.4, 1.4, gy + 2.6, gy + 5.4, -RMG_LEG_Z, -RMG_LEG_Z + 5.0, STEEL_WHITE, r=0.1),
              box(-1.45, 1.45, gy + 5.4, gy + 5.6, -RMG_LEG_Z - 0.05, -RMG_LEG_Z + 5.05, CRANE_BLUE_DK),
              cyl(1.5, 1.0, "x", (0.0, 4.2, -RMG_LEG_Z - 2.2), CRANE_BLUE_DK, 12)]                    # cable reel / genset
    tr = [bbox(-2.6, 2.6, gy + 2.5, gy + 4.2, -RMG_GZ - 0.8, RMG_GZ + 0.8, STEEL_WHITE, r=0.1),
          box(-2.2, 2.2, gy + 4.2, gy + 4.4, -1.2, 1.2, YELLOW),
          box(-1.6, 1.6, gy - 0.6, gy + 2.5, -1.2, 1.2, STEEL_WHITE)]
    tr.append(bbox(1.0, 3.2, gy - 2.8, gy - 0.6, RMG_GZ - 0.4, RMG_GZ + 1.8, STEEL_WHITE, r=0.1))           # cab (RTG/RMG)
    tr.append(quad((3.21, gy - 2.4, RMG_GZ - 0.2), (3.21, gy - 1.0, RMG_GZ - 0.2), (3.21, gy - 1.0, RMG_GZ + 1.6),
                   (3.21, gy - 2.4, RMG_GZ + 1.6), WINDOW, (1, 0, 0)))
    ropes = [sq((x, 0.0, z), (x, -1.0, z), 0.03, GALV_DK) for x in (-0.9, 0.9) for z in (-1.0, 1.0)]
    part("stacking_crane", "crane",
         [("Leg", leg), ("RailBogies", rail_b), ("TyreBogies", tyre_b), ("Girder", girder), ("EHouse", ehouse),
          ("Trolley", tr), ("Ropes", ropes), ("Spreader", spreader_40())],
         about="Stacking gantry crane over a container block: rail-mounted (RMG / ASC, RailBogies) or rubber-tyred "
               "(RTG, TyreBogies). Two leg frames with sill beams, twin box girders spanning the block (stretchable), "
               "electrical house / genset on one leg, trolley with cab, 40 ft spreader. 1-over-5 stacking "
               "(girder underside 21 m).",
         frame="origin on the ground in the middle of the span, at the crane centre; X across the block (span), "
               "Z along the rails / the block",
         dims={"modelled_span": RMG_SPAN, "girder_underside_y": RMG_GIRDER_Y, "leg_spacing_z": 2 * RMG_LEG_Z,
               "girder_z": [-RMG_GZ, RMG_GZ], "rope_top_y": RMG_GIRDER_Y - 0.6, "spreader_height": 1.0,
               "span_range": [20.0, 40.0], "stack_rows": "floor((S - 4.5) / 2.79): 6 rows + truck lane at 23.5 m (RTG), "
                                                          "9-10 rows at 30-32 m (RMG)", "max_tiers": 6},
         node_info={
             "Leg": {"stretch": None, "place": "twice: position (+S/2, 0, 0) and (-S/2, 0, 0)"},
             "RailBogies": {"stretch": None, "optional": True, "place": "RMG: under both legs, position (+-S/2, 0, 0)"},
             "TyreBogies": {"stretch": None, "optional": True, "place": "RTG: under both legs, position (+-S/2, 0, 0)"},
             "Girder": {"stretch": "x", "unit": RMG_SPAN, "place": "position (0, 0, 0), scale x = S / %.0f" % RMG_SPAN},
             "EHouse": {"stretch": None, "place": "position (-S/2, 0, 0) (cable reel for RMG, genset for RTG)"},
             "Trolley": {"stretch": None, "place": "position (t, 0, 0), |t| <= S/2 - 3"},
             "Ropes": {"stretch": "y", "unit": 1.0, "place": "position (t, rope_top_y, 0), scale y = rope_top_y - s"},
             "Spreader": {"stretch": None, "place": "position (t, s, 0); held container origin (t, s - 1.0 - 2.591, 0)"}},
         assembly={"S": "rail span", "t": "trolley x", "s": "spreader top y",
                   "Leg": [{"position": ["S/2", 0, 0]}, {"position": ["-S/2", 0, 0]}],
                   "RailBogies": [{"position": ["S/2", 0, 0]}, {"position": ["-S/2", 0, 0]}],
                   "Girder": {"position": [0, 0, 0], "scale": ["S/%.0f" % RMG_SPAN, 1, 1]},
                   "EHouse": {"position": ["-S/2", 0, 0]}, "Trolley": {"position": ["t", 0, 0]},
                   "Ropes": {"position": ["t", RMG_GIRDER_Y - 0.6, 0], "scale": [1, "%.1f - s" % (RMG_GIRDER_Y - 0.6), 1]},
                   "Spreader": {"position": ["t", "s", 0]}},
         attach={"rail_x": ["-S/2", "S/2"], "rail_profile": "crane_rail (RMG)", "containers_along": "Z"},
         use={"tags": ["man_made=crane (crane:type=gantry_crane, crane:mobile=no -> RMG; rubber tyred / "
                       "crane:mobile=yes -> RTG)", "industrial=container_terminal"],
              "where": "one or two per stack block (blocks = runs of container_40 slots in the yard); ECT Delta / "
                       "Euromax / APMT Maasvlakte use automated RMGs (ASC) with blocks perpendicular to the quay"})


# =====================================================================================================
# Straddle carrier
# =====================================================================================================

def straddle_carrier():
    H = 14.6
    hw = 2.45
    frame = []
    for s in (1, -1):
        x = s * hw
        frame.append(bbox(x - 0.35, x + 0.35, 0.75, 1.75, -4.9, 4.9, STEEL_WHITE, r=0.08))           # wheel beam
        for z in (-3.6, 3.6):
            frame.append(hull([(xx, y, zz) for y, hx, hz in ((1.7, 0.32, 0.45), (H - 1.4, 0.28, 0.35))
                               for xx in (x - hx, x + hx) for zz in (z - hz, z + hz)], STEEL_WHITE))  # legs
        frame.append(bbox(x - 0.32, x + 0.32, H - 1.5, H - 0.5, -4.2, 4.2, STEEL_WHITE, r=0.06))     # top side beam
        frame.append(sq((x, 2.0, -3.4), (x, H - 1.6, 3.4), 0.12, STEEL_WHITE))
        for z in (-4.85, 4.85):
            frame.append(box(x - 0.3, x + 0.3, 0.9, 1.6, z, z + math.copysign(0.15, z), YELLOW))     # bumpers
    for z in (-4.0, 4.0):
        frame.append(bbox(-hw - 0.3, hw + 0.3, H - 1.0, H - 0.2, z - 0.35, z + 0.35, STEEL_WHITE, r=0.06))  # cross beams
    frame.append(bbox(-hw + 0.2, hw - 0.2, H - 0.6, H + 1.2, -2.8, 2.6, CRANE_BLUE, r=0.1))          # engine / hoist house
    frame.append(box(-1.0, 1.0, H + 1.2, H + 1.6, -1.6, -0.2, GALV_DK))
    frame.append(cyl(0.12, 1.2, "y", (1.2, H + 1.8, -2.0), kit.PALETTE["black"], 6))                 # exhaust
    frame.append(box(-0.15, 0.15, H + 1.6, H + 1.8, 1.8, 2.1, kit.PALETTE["amber"]))                 # beacon
    frame += ladder_y(hw + 0.45, -3.6, 1.0, H - 1.4, axis="z")
    cab = [bbox(hw - 1.6, hw + 0.4, H - 2.9, H - 0.6, 3.0, 5.1, STEEL_WHITE, r=0.1),
           quad((hw - 1.4, H - 2.5, 5.11), (hw + 0.2, H - 2.5, 5.11), (hw + 0.2, H - 1.0, 5.11), (hw - 1.4, H - 1.0, 5.11),
                WINDOW, (0, 0, 1)),
           quad((hw + 0.41, H - 2.5, 3.2), (hw + 0.41, H - 1.0, 3.2), (hw + 0.41, H - 1.0, 4.9), (hw + 0.41, H - 2.5, 4.9),
                WINDOW, (1, 0, 0)),
           box(hw - 1.65, hw + 0.45, H - 0.6, H - 0.45, 2.95, 5.15, CRANE_BLUE_DK)]
    wheels = []
    for s in (1, -1):
        for z in (-3.6, -1.2, 1.2, 3.6):
            wheels.append(kit.lathe_x([(0.5, -0.24), (0.75, -0.18), (0.75, 0.18), (0.5, 0.24)], (s * hw, 0.75, z),
                                      "tyre", 10, caps=False))
            wheels.append(xcyl(0.5, s * hw - 0.23, s * hw + 0.23, 0.75, z, kit.PALETTE["rim"], 8))
    ropes = [sq((x, 0.0, z), (x, -1.0, z), 0.03, GALV_DK) for x in (-0.9, 0.9) for z in (-1.0, 1.0)]
    rope_top = H - 1.0
    part("straddle_carrier", "vehicle",
         [("Frame", frame), ("Cab", cab), ("Wheels", wheels), ("Ropes", ropes), ("Spreader", spreader_40())],
         about="Straddle carrier (1-over-3): two wheel beams with four wheels each, four legs, top frame with the "
               "engine / hoist house, operator cab high on the front right corner, 40 ft spreader between the legs.",
         frame="origin on the ground at the centre; +Z = driving direction (cab end), X across",
         dims={"length": 9.9, "width": round(2 * hw + 0.7, 2), "height": round(H + 1.8, 2), "inner_width": round(2 * hw - 0.7, 2),
               "rope_top_y": rope_top, "spreader_height": 1.0, "lift_tiers": 3, "speed_kmh": 30},
         node_info={
             "Frame": {"stretch": None, "place": "position (0, 0, 0)"},
             "Cab": {"stretch": None, "place": "position (0, 0, 0)"},
             "Wheels": {"stretch": None, "place": "position (0, 0, 0) (8 wheels, r 0.75; spin about X when moving)"},
             "Ropes": {"stretch": "y", "unit": 1.0, "place": "position (0, rope_top_y, 0), scale y = rope_top_y - s"},
             "Spreader": {"stretch": None, "place": "position (0, s, 0); carried container origin (0, s - 3.591, 0): "
                                                    "s = 4.5 when driving with a box"}},
         assembly={"s": "spreader top y", "Frame": {"position": [0, 0, 0]}, "Cab": {"position": [0, 0, 0]},
                   "Wheels": {"position": [0, 0, 0]},
                   "Ropes": {"position": [0, rope_top, 0], "scale": [1, "%.1f - s" % rope_top, 1]},
                   "Spreader": {"position": [0, "s", 0]}},
         use={"tags": ["industrial=container_terminal"],
              "where": "terminals running straddle carriers (smaller / older terminals, empty depots): parked in rows "
                       "or driving between the quay and the stacks; animated as decor (not AI traffic yet)"})


# =====================================================================================================
# Ships
# =====================================================================================================
SHIP_BANDS = lambda topside, wl=0.8: [(-40.0, wl, ANTIFOUL), (wl, 60.0, topside)]   # noqa: E731


def container_ship():
    B, T, D = 40.0, 13.0, 24.0
    deck = D - T
    hb = B / 2
    bilge = 3.0
    unit = 13.0
    mid_prof = ship_prof(-T, bilge, hb - bilge, hb, hb, deck)
    bands = SHIP_BANDS(HULL_NAVY)
    mid_secs = [(0.0, mid_prof), (unit, mid_prof)]
    mid = loft(mid_secs, bands) + deck_plate(mid_secs, DECK_GREEN)
    mid.append(bbox(-hb + 1.8, hb - 1.8, deck + 0.1, deck + 1.6, 0.6, unit - 0.6, HATCH_GREY, r=0.15))       # hatch covers
    mid.append(box(-hb + 1.8, hb - 1.8, deck + 1.6, deck + 1.63, unit / 2 - 0.05, unit / 2 + 0.05, (0.3, 0.32, 0.33)))
    mid.append(quad((hb + 0.01, deck - 2.2, 0), (hb + 0.01, deck - 1.6, 0), (hb + 0.01, deck - 1.6, unit),
                    (hb + 0.01, deck - 2.2, unit), SIGN_WHITE, (1, 0, 0)))                                   # sheer stripe
    mid.append(quad((-hb - 0.01, deck - 2.2, 0), (-hb - 0.01, deck - 1.6, 0), (-hb - 0.01, deck - 1.6, unit),
                    (-hb - 0.01, deck - 2.2, unit), SIGN_WHITE, (-1, 0, 0)))
    # bow
    Lb = 42.0
    bow_secs = []
    for t in (0.0, 0.15, 0.3, 0.45, 0.6, 0.72, 0.82, 0.9, 0.96, 1.0):
        hd = max(hb * math.sqrt(max(0.0, 1 - t ** 2.6)), 0.35)
        hwl = max(hb * (1 - t ** 1.5), 0.3)
        keel = -T if t < 0.7 else -T + (T - 3.5) * ((t - 0.7) / 0.3) ** 1.3
        hbot = max((hb - bilge) * (1 - t) ** 1.4, 0.2)
        dk = deck + 3.0 * t ** 2 + (2.4 if t > 0.5 else 2.4 * t / 0.5)
        bow_secs.append((Lb * t, ship_prof(keel, bilge * (1 - t) + 0.3, hbot, hwl, hd, dk)))
    bow = loft(bow_secs, bands) + deck_plate(bow_secs[:-1], DECK_GREEN, inset=0.6)
    bow.append(hull([(x, y, z) for z in (Lb * 0.78, Lb + 4.5) for x, y in
                     ((-2.6, -T + 1.0), (2.6, -T + 1.0), (2.8, -T + 4.0), (2.0, -T + 7.0), (-2.0, -T + 7.0),
                      (-2.8, -T + 4.0))] + [(0, -T + 4.0, Lb + 6.0)], ANTIFOUL))                            # bulb
    bow.append(bbox(-hb * 0.55, hb * 0.55, deck + 2.5, deck + 4.5, Lb * 0.52, Lb * 0.56, HULL_NAVY, r=0.1))  # breakwater
    bow.append(cyl(0.25, 9.0, "y", (0, deck + 9.0, Lb * 0.8), STEEL_WHITE, 6))                          # fore mast
    bow.append(box(-0.6, 0.6, deck + 13.4, deck + 13.6, Lb * 0.8 - 0.3, Lb * 0.8 + 0.3, STEEL_WHITE))
    for s in (1, -1):
        bow.append(cyl(0.9, 1.2, "x", (s * 4.5, deck + 3.6, Lb * 0.7), GALV_DK, 8))                    # windlass
    # stern
    Ls = 34.0
    st_secs = []
    for t in (0.0, 0.2, 0.4, 0.6, 0.75, 0.88, 1.0):
        hd = hb * (1 - 0.14 * t ** 2)
        hwl = hb * (1 - 0.38 * t ** 1.5)
        keel = -T + (T - 2.5) * t ** 1.6
        hbot = max((hb - bilge) * (1 - t) ** 1.2, 0.3)
        st_secs.append((-Ls * t, ship_prof(keel, bilge, hbot, hwl, hd, deck + 0.6 * t)))
    st_secs = st_secs[::-1]
    stern = loft(st_secs, bands) + deck_plate(st_secs, DECK_GREEN, inset=0.5)
    stern.append(box(-0.5, 0.5, -T + 1.5, -1.5, -Ls + 2.0, -Ls + 7.5, ANTIFOUL))                         # rudder
    stern.append(zcyl(1.0, -Ls + 7.6, -Ls + 9.0, 0.0, -T + 5.0, BRONZE, 8))
    for k in range(5):
        a = 2 * math.pi * k / 5
        stern.append(hull([(math.cos(a) * r - math.sin(a) * w, math.sin(a) * r + math.cos(a) * w - T + 5.0,
                            -Ls + 8.3 + zz) for r in (0.9, 3.6) for w in (-0.5, 0.5) for zz in (-0.15, 0.15)], BRONZE))
    stern.append(bbox(-hb + 1.0, hb - 1.0, deck + 0.6, deck + 3.2, -Ls + 0.5, -Ls + 8.0, HULL_NAVY, r=0.1))   # mooring deck
    for s in (1, -1):
        stern.append(cyl(0.8, 1.0, "x", (s * 6.0, deck + 3.9, -Ls + 4.0), GALV_DK, 8))
    stern.append(quad((-hb * 0.86 + 0.5, deck - 6.0, -Ls - 0.02), (hb * 0.86 - 0.5, deck - 6.0, -Ls - 0.02),
                      (hb * 0.86 - 0.5, deck - 4.6, -Ls - 0.02), (-hb * 0.86 + 0.5, deck - 4.6, -Ls - 0.02),
                      SIGN_WHITE, (0, 0, -1)))                                                          # name band
    # deckhouse (one bay long) + funnel
    dh = []
    dk = deck + 0.1
    levels = 8
    top = dk + levels * 2.8
    dh.append(bbox(-11.0, 11.0, dk, top, 1.5, 11.5, HOUSE_WHITE, r=0.2))
    dh.append(bbox(-hb, hb, top, top + 3.0, 3.5, 11.0, HOUSE_WHITE, r=0.15))                            # bridge + wings
    dh.append(box(-hb - 0.05, hb + 0.05, top + 3.0, top + 3.3, 3.4, 11.1, CONCRETE_LT))
    dh.append(windows_band(-hb + 0.5, hb - 0.5, top + 1.3, top + 2.6, 11.01, 1))
    dh.append(windows_band(-9.0, 9.0, top + 1.3, top + 2.6, 3.49, -1))
    for k in range(levels):
        y = dk + k * 2.8 + 1.2
        dh.append(windows_band(-9.5, 9.5, y, y + 0.9, 11.51, 1))
        dh.append(windows_band(-9.5, 9.5, y, y + 0.9, 1.49, -1))
        for s in (1, -1):
            dh.append(windows_x(s * 11.01, 3.0, 10.0, y, y + 0.9, s))
    dh.append(cyl(0.3, 6.0, "y", (0, top + 6.3, 6.5), STEEL_WHITE, 6))                                 # radar mast
    dh.append(box(-1.6, 1.6, top + 7.0, top + 7.25, 6.2, 6.8, ANTHRACITE))
    dh.append(box(-1.2, 1.2, top + 8.6, top + 8.85, 6.2, 6.8, ANTHRACITE))
    for s in (1, -1):                                                                                   # free-fall boat
        dh.append(hull([(s * 11.2 + s * w, y, z) for w in (0.0, 2.4) for y in (dk + 9.0, dk + 11.6)
                        for z in (2.0, 9.0)] + [(s * 12.4, dk + 10.3, 9.8)], LIFEBOAT))
    funnel = [hull([(x, y, z) for y, sx, sz, dz in ((deck, 3.2, 4.0, 0.0), (deck + 16.0, 2.7, 3.4, -1.5))
                    for x in (-sx, sx) for z in (-sz + dz, sz + dz)], HOUSE_WHITE),
              hull([(x, y, z) for y in (deck + 11.0, deck + 14.0) for x in (-2.82, 2.82) for z in (-3.55 - 1.1 * (y - deck) / 16,
                                                                                              3.55 - 1.1 * (y - deck) / 16)],
                   FUNNEL_BLUE),
              hull([(x, y, z) for y in (deck + 15.0, deck + 16.05) for x in (-2.75, 2.75) for z in (-3.45 - 1.5, 3.45 - 1.5)],
                   HULL_BLACK)]
    funnel.append(cyl(0.5, 1.5, "y", (0.8, deck + 16.6, -2.0), HULL_BLACK, 8))
    funnel.append(cyl(0.4, 1.3, "y", (-0.8, deck + 16.5, -1.0), HULL_BLACK, 8))
    # deck cargo: two bay variants (8 stack groups of 2 rows each, baked colours)
    rnd = random.Random(11)
    names = list(CONTAINER_COLOURS)
    weights = [CONTAINER_COLOURS[n][1] for n in names]
    cargo = []
    for v in range(2):
        c = []
        groups = 8
        gw = (B - 4.0) / groups
        for g in range(groups):
            x0 = -hb + 2.0 + g * gw
            edge = min(g, groups - 1 - g)
            tiers = rnd.randint(3, 7) if edge > 0 else rnd.randint(2, 5)
            if v == 1:
                tiers = max(1, tiers - rnd.randint(0, 3))
            for k in range(tiers):
                col = CONTAINER_COLOURS[rnd.choices(names, weights)[0]][0]
                y0 = deck + 1.6 + k * C_H
                c += openbox(x0 + 0.08, x0 + gw - 0.08, y0, y0 + C_H, 0.4, 12.6, col,
                             skip=("-y",) if k == tiers - 1 else ("-y", "+y"))
        cargo.append(c)
    total_bow, total_stern = Lb, Ls
    part("container_ship", "ship",
         [("Stern", stern), ("Mid", mid), ("Bow", bow), ("Deckhouse", dh), ("Funnel", funnel),
          ("CargoA", cargo[0]), ("CargoB", cargo[1])],
         about="Container ship (Post-Panamax, beam 40 m, depth 24 m, design draught 13 m): stern with transom, rudder, "
               "propeller and mooring deck; a mid body section one 40 ft bay (13 m) long with hatch covers that is "
               "repeated (or stretched) to set the length; bow with flare, forecastle, breakwater, mast and bulb; a "
               "separate deckhouse (8 decks + bridge with wings over the full beam, free-fall lifeboats) and funnel; "
               "two baked deck-cargo bay variants (8 stack groups, 1-7 tiers).",
         frame="origin on the centre line at the waterline, at the aft end of the first mid bay; +Z = towards the bow, "
               "+X = port side (left); y 0 = waterline at design draught",
         dims={"beam": B, "depth": D, "design_draught": T, "freeboard": deck, "deck_y": deck, "mid_unit": unit,
               "stern_length": total_stern, "bow_length": total_bow + 6.0, "hatch_top_y": deck + 1.6,
               "length_overall": "stern_length + n * mid_unit + bow_length (n = 14 -> 264 m, n = 22 -> 368 m)",
               "draught_range": [8.0, 14.5], "air_draught_cargo": "deck + 1.6 + tiers * 2.591"},
         node_info={
             "Stern": {"stretch": None, "place": "position (0, 0, 0); extends to z = -stern_length"},
             "Mid": {"stretch": "z", "unit": unit, "place": "repeat per bay k = 0..n-1 at position (0, 0, k * 13) "
                                                            "(preferred), or one instance scaled z = n for far LOD"},
             "Bow": {"stretch": None, "place": "position (0, 0, n * 13)"},
             "Deckhouse": {"stretch": None, "place": "occupies one bay: position (0, 0, k_h * 13); big ships have the "
                                                     "house about a third of the length from the bow: k_h = "
                                                     "round(0.65 n); feeder style (house aft): position (0, 0.5, -21)"},
             "Funnel": {"stretch": None, "place": "behind the house or near the stern: position (0, 0, (k_h - 1) * 13 + 6.5) "
                                                  "or (0, 0.6, -14)"},
             "CargoA": {"stretch": None, "optional": True,
                        "place": "per loaded bay k (not the bays k_h and k_h - 1 of the deckhouse / funnel): position (0, 0, k * 13); flip by "
                                 "rotating 180 deg about Y around (0, 0, k * 13 + 6.5) for variety"},
             "CargoB": {"stretch": None, "optional": True, "place": "as CargoA (lower stacks)"}},
         assembly={"n": "mid bays (14-22)", "k_h": "deckhouse bay", "dy": "draught offset: y = T_design - T (ballast "
                                                                          "-> ship sits higher)",
                   "Stern": {"position": [0, "dy", 0]},
                   "Mid": {"position": [0, "dy", "k * %.0f" % unit], "per": "k in 0..n-1"},
                   "Bow": {"position": [0, "dy", "n * %.0f" % unit]},
                   "Deckhouse": {"position": [0, "dy", "k_h * %.0f" % unit]},
                   "Funnel": {"position": [0, "dy", "(k_h - 1) * %.0f + 6.5" % unit]},
                   "CargoA": {"position": [0, "dy", "k * %.0f" % unit], "per": "loaded bay"}},
         attach={"side_x": [-hb, hb], "moored": "ship side against the fenders: centre line at quay edge + fender "
                                               "depth (2.0) + beam/2 (x of the quay frame), +Z along the quay",
                 "bollard_lines": "bow and stern lines from z ~ -stern_length + 4 and n * 13 + bow_length - 12"},
         use={"tags": ["water=harbour / harbour=yes / landuse=harbour / waterway=dock basins next to "
                       "industrial=container_terminal", "seamark:type=berth", "mooring=*"],
              "where": "moored at container terminal berths (one ship per 300-400 m of berth, under the STS cranes), "
                       "or anchored / sailing in the Nieuwe Waterweg / Maasvlakte basins"})


def tanker():
    B, T, D = 44.0, 15.0, 22.5
    deck = D - T
    hb = B / 2
    bilge = 2.5
    unit = 10.0
    prof = ship_prof(-T, bilge, hb - bilge, hb, hb, deck)
    bands = SHIP_BANDS(HULL_BLACK, 1.0)
    secs = [(0.0, prof), (unit, prof)]
    mid = loft(secs, bands) + deck_plate(secs, DECK_GREEN, inset=0.3)
    mid.append(bbox(-0.8, 0.8, deck + 2.2, deck + 2.6, 0.0, unit, GALV_DK, r=0.05))                     # catwalk
    for z in (2.0, 7.0):
        mid.append(box(-0.15, 0.15, deck + 0.1, deck + 2.2, z - 0.15, z + 0.15, GALV_DK))
    for x, r, c in ((-3.0, 0.45, PIPE_GREY), (-1.8, 0.35, PIPE_GREY), (2.0, 0.45, PIPE_GREY), (3.2, 0.3, PIPE_GREEN),
                    (4.2, 0.25, PIPE_YELLOW)):
        mid.append(zcyl(r, 0.0, unit, x, deck + 0.6 + r, c, 6))
    for x in (-10.0, 10.0):
        mid.append(bbox(x - 1.0, x + 1.0, deck + 0.1, deck + 0.7, 2.0, 8.0, DECK_RED, r=0.05))         # tank hatches
    # manifold (midships): cross pipes to both sides + hose crane
    man = []
    for z in (-2.0, -0.7, 0.6, 1.9):
        man.append(xcyl(0.3, -hb + 2.5, hb - 2.5, deck + 1.0, z, PIPE_GREY, 6))
    man.append(box(-hb + 2.0, hb - 2.0, deck + 0.1, deck + 0.3, -3.0, 3.0, GALV_DK))
    for s in (1, -1):
        man.append(ycyl(0.6, deck, deck + 9.0, (s * (hb - 6.0), 4.5), YELLOW, 8))
        man.append(sq((s * (hb - 6.0), deck + 9.0, 4.5), (s * (hb - 1.0), deck + 12.0, 0.0), 0.3, YELLOW))
    # bow (fuller, tanker style)
    Lb = 34.0
    bow_secs = []
    for t in (0.0, 0.2, 0.4, 0.55, 0.7, 0.82, 0.92, 1.0):
        hd = max(hb * math.sqrt(max(0.0, 1 - t ** 3.2)), 0.4)
        hwl = max(hb * (1 - t ** 2.2), 0.35)
        keel = -T if t < 0.75 else -T + (T - 4.0) * ((t - 0.75) / 0.25) ** 1.2
        hbot = max((hb - bilge) * (1 - t) ** 1.1, 0.25)
        bow_secs.append((Lb * t, ship_prof(keel, bilge, hbot, hwl, hd, deck + 2.6 * t ** 1.5)))
    bow = loft(bow_secs, bands) + deck_plate(bow_secs[:-1], DECK_GREEN, inset=0.5)
    bow.append(hull([(x, y, z) for z in (Lb * 0.8, Lb + 3.5) for x, y in
                     ((-3.0, -T + 1.0), (3.0, -T + 1.0), (3.2, -T + 5.0), (2.0, -T + 8.0), (-2.0, -T + 8.0),
                      (-3.2, -T + 5.0))] + [(0, -T + 5.0, Lb + 5.0)], ANTIFOUL))
    bow.append(cyl(0.25, 8.0, "y", (0, deck + 6.6, Lb * 0.72), STEEL_WHITE, 6))
    for s in (1, -1):
        bow.append(cyl(0.9, 1.2, "x", (s * 4.0, deck + 2.8, Lb * 0.6), GALV_DK, 8))
    # stern with the deckhouse aft
    Ls = 36.0
    st_secs = []
    for t in (0.0, 0.25, 0.5, 0.7, 0.85, 1.0):
        st_secs.append((-Ls * t, ship_prof(-T + (T - 3.0) * t ** 1.5, bilge, max((hb - bilge) * (1 - t), 0.3),
                                           hb * (1 - 0.3 * t ** 1.6), hb * (1 - 0.1 * t ** 2), deck + 0.5 * t)))
    st_secs = st_secs[::-1]
    stern = loft(st_secs, bands) + deck_plate(st_secs, DECK_GREEN, inset=0.5)
    stern.append(box(-0.5, 0.5, -T + 1.5, -2.0, -Ls + 2.0, -Ls + 8.0, ANTIFOUL))
    dk = deck + 0.2
    levels = 6
    top = dk + levels * 2.8
    stern.append(bbox(-15.0, 15.0, dk, top, -Ls + 6.0, -Ls + 22.0, HOUSE_WHITE, r=0.2))
    stern.append(bbox(-hb, hb, top, top + 3.0, -Ls + 14.0, -Ls + 21.0, HOUSE_WHITE, r=0.15))
    stern.append(windows_band(-hb + 0.5, hb - 0.5, top + 1.3, top + 2.6, -Ls + 21.01, 1))
    for k in range(levels):
        y = dk + k * 2.8 + 1.2
        stern.append(windows_band(-13.5, 13.5, y, y + 0.9, -Ls + 22.01, 1))
        for s in (1, -1):
            stern.append(windows_x(s * 15.01, -Ls + 8.0, -Ls + 20.0, y, y + 0.9, s))
    stern.append(hull([(x, y, z) for y, sx, sz in ((top, 3.5, 3.5), (top + 9.0, 3.0, 3.0))
                       for x in (-sx, sx) for z in (-Ls + 8.0 - sz, -Ls + 8.0 + sz)], HULL_BLACK))      # funnel
    stern.append(hull([(x, y, z) for y in (top + 3.0, top + 6.0) for x in (-3.3, 3.3)
                       for z in (-Ls + 4.8, -Ls + 11.2)], PIPE_RED))
    stern.append(cyl(0.3, 5.0, "y", (0, top + 5.5, -Ls + 16.0), STEEL_WHITE, 6))
    stern.append(hull([(x, y, z) for x in (-1.6, 1.6) for y in (dk + 2.0, dk + 4.6) for z in (-Ls + 0.5, -Ls + 6.5)]
                      + [(0, dk + 3.3, -Ls - 0.6)], LIFEBOAT))                                          # free-fall boat
    part("tanker", "ship",
         [("Stern", stern), ("Mid", mid), ("Manifold", man), ("Bow", bow)],
         about="Crude / product tanker (Aframax-Suezmax class, beam 44 m, depth 22.5 m, laden draught 15 m), black hull over "
               "red antifouling, green deck: stern with "
               "the deckhouse, funnel and free-fall lifeboat aft; a 10 m mid section (catwalk, deck pipes, tank hatches) "
               "repeated to set the length; midships manifold with hose cranes; full bow with bulb and mast.",
         frame="origin on the centre line at the waterline, at the aft end of the first mid section; +Z = towards the "
               "bow, +X = port side",
         dims={"beam": B, "depth": D, "design_draught": T, "freeboard": deck, "deck_y": deck, "mid_unit": unit,
               "stern_length": Ls, "bow_length": Lb + 5.0, "draught_range": [9.0, 16.0],
               "length_overall": "stern_length + n * 10 + bow_length (n = 18 -> 255 m)"},
         node_info={
             "Stern": {"stretch": None, "place": "position (0, dy, 0)"},
             "Mid": {"stretch": "z", "unit": unit, "place": "repeat per section k at (0, dy, k * 10); or scale z = n"},
             "Manifold": {"stretch": None, "place": "midships: position (0, dy, round(n / 2) * 10)"},
             "Bow": {"stretch": None, "place": "position (0, dy, n * 10)"}},
         assembly={"n": "mid sections (12-24)", "dy": "T_design - T",
                   "Stern": {"position": [0, "dy", 0]}, "Mid": {"position": [0, "dy", "k * 10"], "per": "k in 0..n-1"},
                   "Manifold": {"position": [0, "dy", "round(n/2) * 10"]}, "Bow": {"position": [0, "dy", "n * 10"]}},
         attach={"side_x": [-hb, hb], "manifold_z": "round(n/2) * 10 (the loading arms of the jetty go here)"},
         use={"tags": ["industrial=refinery / landuse=industrial with man_made=storage_tank (oil) near the water",
                       "man_made=pier / man_made=jetty (tanker jetties: Europoort, Botlek, Pernis)", "seamark:type=berth"],
              "where": "moored at oil jetties and quays of refineries / tank terminals (Pernis, Botlek, Europoort, "
                       "Maasvlakte) with the manifold opposite the loading arms"})


def barge():
    B, T, D = 11.45, 3.0, 4.2
    deck = D - T
    hb = B / 2
    unit = 10.0
    prof = ship_prof(-T, 0.4, hb - 0.4, hb, hb, deck)
    bands = [(-10.0, 0.5, ANTIFOUL), (0.5, deck - 0.35, HULL_BLACK), (deck - 0.35, 10.0, SIGN_WHITE)]
    secs = [(0.0, prof), (unit, prof)]
    mid = loft(secs, bands)
    hold = 1.0                                    # hold floor y = -T + 0.8
    for s in (1, -1):
        mid.append(box(s * hb - s * 0.9, s * hb, deck, deck + 0.05, 0.0, unit, DECK_RED))              # gangboard
        mid.append(box(s * (hb - 0.9), s * (hb - 1.15), -T + 0.8, deck + 0.9, 0.0, unit, HULL_BLACK))   # coaming
        mid.append(box(s * (hb - 0.88), s * (hb - 1.17), deck + 0.9, deck + 1.0, 0.0, unit, SIGN_WHITE))
    mid.append(box(-hb + 1.15, hb - 1.15, -T + 0.75, -T + 0.85, 0.0, unit, (0.35, 0.33, 0.30)))         # hold floor
    hatch = []
    for k in range(4):
        z0 = k * unit / 4 + 0.05
        hatch.append(hull([(x, y, z) for z in (z0, z0 + unit / 4 - 0.1) for x, y in
                           ((-hb + 1.0, deck + 0.95), (hb - 1.0, deck + 0.95), (hb - 1.0, deck + 1.25),
                            (0.0, deck + 1.75), (-hb + 1.0, deck + 1.25))], DECK_GREEN))
    # bow: spoon / pram bow rising out of the water
    Lb = 9.0
    bow_secs = []
    for t in (0.0, 0.3, 0.55, 0.75, 0.9, 1.0):
        bow_secs.append((Lb * t, ship_prof(-T + (T + 0.3) * t ** 1.4, 0.4 * (1 - t) + 0.1, max((hb - 0.4) * (1 - 0.5 * t), 0.3),
                                           hb * (1 - 0.35 * t ** 2), hb * (1 - 0.25 * t ** 2.5), deck + 0.9 * t ** 2)))
    bow = loft(bow_secs, bands) + deck_plate(bow_secs, DECK_RED, inset=0.3)
    bow.append(box(-hb + 1.15, hb - 1.15, -T + 0.8, deck + 1.0, -0.1, 0.15, HULL_BLACK))                # hold end wall
    bow.append(cyl(0.45, 2.0, "x", (0.0, deck + 1.5, Lb * 0.55), GALV_DK, 8))                           # anchor winch
    bow.append(cyl(0.08, 4.5, "y", (0.0, deck + 3.4, Lb * 0.85), STEEL_WHITE, 6))
    # stern: accommodation + raisable wheelhouse, car on deck
    Ls = 16.0
    st_secs = []
    for t in (0.0, 0.4, 0.7, 0.88, 1.0):
        st_secs.append((-Ls * t, ship_prof(-T + (T - 0.6) * t ** 2.2, 0.4, max((hb - 0.4) * (1 - 0.6 * t), 0.4),
                                           hb * (1 - 0.18 * t ** 2), hb * (1 - 0.06 * t ** 2), deck + 0.3 * t)))
    st_secs = st_secs[::-1]
    stern = loft(st_secs, bands) + deck_plate(st_secs, DECK_RED, inset=0.3)
    stern.append(box(-hb + 1.15, hb - 1.15, -T + 0.8, deck + 1.0, -0.15, 0.1, HULL_BLACK))
    stern.append(bbox(-hb + 0.9, hb - 0.9, deck, deck + 2.5, -Ls + 2.5, -5.5, HOUSE_WHITE, r=0.1))      # accommodation
    stern.append(box(-hb + 0.85, hb - 0.85, deck + 2.5, deck + 2.65, -Ls + 2.4, -5.4, FUNNEL_BLUE))
    for s in (1, -1):
        stern.append(windows_x(s * (hb - 0.89), -Ls + 4.0, -7.0, deck + 1.1, deck + 1.9, s))
    stern.append(box(-0.5, 0.5, deck + 2.65, deck + 4.4, -4.6, -3.6, GALV_DK))                         # wheelhouse column
    stern.append(bbox(-2.2, 2.2, deck + 4.4, deck + 6.6, -5.6, -2.6, HOUSE_WHITE, r=0.1))              # wheelhouse
    stern.append(box(-2.3, 2.3, deck + 6.6, deck + 6.8, -5.7, -2.5, FUNNEL_BLUE))
    stern.append(windows_band(-2.0, 2.0, deck + 5.4, deck + 6.4, -2.59, 1))
    for s in (1, -1):
        stern.append(windows_x(s * 2.21, -5.4, -2.8, deck + 5.4, deck + 6.4, s))
    stern.append(ycyl(0.25, deck + 2.6, deck + 4.6, (-1.8, -Ls + 4.0), HULL_BLACK, 6))                # exhaust
    stern.append(bbox(-0.85, 0.85, deck + 2.65, deck + 3.4, -Ls + 4.2, -Ls + 8.3, CAR_RED, r=0.12))    # car on deck
    stern.append(bbox(-0.75, 0.75, deck + 3.4, deck + 3.95, -Ls + 5.2, -Ls + 7.4, WINDOW, r=0.1))
    stern.append(box(-0.3, 0.3, -T + 0.6, -0.2, -Ls + 0.6, -Ls + 2.0, ANTIFOUL))                         # rudder
    # container bay (4 across x 2 high in the hold, standing above the coaming)
    rnd = random.Random(5)
    names = list(CONTAINER_COLOURS)
    weights = [CONTAINER_COLOURS[n][1] for n in names]
    cb = []
    for row in range(4):
        x0 = -hb + 1.25 + row * 2.3
        for tier in range(2):
            y0 = -T + 0.85 + tier * C_H
            col = CONTAINER_COLOURS[rnd.choices(names, weights)[0]][0]
            cb += openbox(x0, x0 + 2.2, y0, y0 + C_H, 0.35, 12.55, col, skip=("-y",) if tier == 1 else ("-y", "+y"))
    part("barge", "ship",
         [("Stern", stern), ("Mid", mid), ("Hatch", hatch), ("Bow", bow), ("ContainerBay", cb)],
         about="Rhine barge (Groot Rijnschip, 110 x 11.45 m, draught 3.0 m loaded): black hull with white gunwale "
               "stripe, side decks and hold coaming in the 10 m mid section, sliding hatch covers (Hatch, for dry "
               "bulk / closed holds), spoon bow with anchor winch, stern with accommodation, raisable wheelhouse on a "
               "column and the skipper's car on deck. ContainerBay = 4 x 2 containers standing in the hold for "
               "container barges (leave out Hatch then).",
         frame="origin on the centre line at the waterline at the aft end of the hold (first mid section); +Z = bow",
         dims={"beam": B, "depth": D, "design_draught": T, "freeboard": round(deck, 2), "deck_y": round(deck, 2),
               "mid_unit": unit, "stern_length": Ls, "bow_length": Lb, "container_bay_pitch": 13.0,
               "length_overall": "stern_length + n * 10 + bow_length (n = 8.5 -> 110 m; use n = 8 + scale or 9)",
               "draught_range": [1.2, 3.5]},
         node_info={
             "Stern": {"stretch": None, "place": "position (0, dy, 0)"},
             "Mid": {"stretch": "z", "unit": unit, "place": "repeat at (0, dy, k * 10) for k in 0..n-1"},
             "Hatch": {"stretch": "z", "unit": unit, "optional": True, "place": "same transforms as Mid"},
             "Bow": {"stretch": None, "place": "position (0, dy, n * 10)"},
             "ContainerBay": {"stretch": None, "optional": True,
                              "place": "container barges: at (0, dy, j * 13) for j in 0..floor(n * 10 / 13) - 1"}},
         assembly={"n": "mid sections", "dy": "T_design - T (empty barge ~ +1.5)",
                   "Stern": {"position": [0, "dy", 0]}, "Mid": {"position": [0, "dy", "k * 10"], "per": "k in 0..n-1"},
                   "Hatch": {"position": [0, "dy", "k * 10"], "per": "k"}, "Bow": {"position": [0, "dy", "n * 10"]},
                   "ContainerBay": {"position": [0, "dy", "j * 13"], "per": "j"}},
         attach={"side_x": [-hb, hb], "moored": "side against the quay wall (no big fenders: barges lie directly at "
                                               "the quay or alongside another barge: 'side by side' rafts up to 3 wide)"},
         use={"tags": ["waterway=river / canal / dock edges inside landuse=port", "mooring=* (barge berths)",
                       "seamark:type=mooring", "man_made=quay"],
              "where": "waiting / loading at quays, alongside sea ships (feeding), sailing on the Maas / Waal "
                       "(many: the Rotterdam port has ~100k barge calls a year)"})


# =====================================================================================================
# Industry (Botlek / Pernis / Europoort refineries)
# =====================================================================================================
RACK_BAY = 6.0
RACK_W = 6.0
RACK_Y = (5.5, 8.5)


def pipe_rack():
    hw = RACK_W / 2
    bent = []
    for x in (-hw, hw):
        bent.append(box(x - 0.18, x + 0.18, 0.0, RACK_Y[1] + 0.3, -0.18, 0.18, STRUCT_GREY))
        bent.append(box(x - 0.35, x + 0.35, -0.2, 0.25, -0.35, 0.35, CONCRETE))                       # plinth
    for y in RACK_Y:
        bent.append(box(-hw - 0.2, hw + 0.2, y - 0.35, y, -0.15, 0.15, STRUCT_GREY))
    for s in (1, -1):
        bent.append(sq((s * hw, RACK_Y[0] - 1.6, 0), (s * (hw - 1.2), RACK_Y[0] - 0.35, 0), 0.06, STRUCT_GREY))
    pipes = []
    rnd = random.Random(3)
    cols = (PIPE_GREY, PIPE_GREY, INSUL, INSUL, PIPE_YELLOW, PIPE_GREEN, PIPE_RED)
    for y, n in ((RACK_Y[0], 8), (RACK_Y[1], 6)):
        x = -hw + 0.4
        for k in range(n):
            r = rnd.choice((0.12, 0.18, 0.25, 0.3, 0.4))
            if x + 2 * r > hw - 0.3:
                break
            pipes.append(zcyl(r, 0.0, RACK_BAY, x + r, y + r, rnd.choice(cols), 6))
            x += 2 * r + 0.18
    for s in (1, -1):
        pipes.append(box(s * hw - 0.1, s * hw + 0.1, RACK_Y[1] - 0.25, RACK_Y[1], 0.0, RACK_BAY, STRUCT_GREY))   # struts
    pipes.append(box(hw - 1.4, hw - 0.3, RACK_Y[1] + 0.9, RACK_Y[1] + 1.0, 0.0, RACK_BAY, GALV))             # cable tray
    pipes.append(box(hw - 1.45, hw - 1.4, RACK_Y[1] + 0.9, RACK_Y[1] + 1.1, 0.0, RACK_BAY, GALV))
    riser = []
    for k, (x, r) in enumerate(((-1.6, 0.25), (-0.6, 0.3), (0.6, 0.18))):
        y = RACK_Y[0] + r
        riser.append(zcyl(r, -0.8, 0.0, x, y, PIPE_GREY, 6))
        riser.append(ycyl(r, 0.3, y, (x, -0.8 - r * 0.5), PIPE_GREY, 6))
        riser.append(box(x - r - 0.08, x + r + 0.08, 0.0, 0.3, -0.8 - r - 0.08 - r * 0.5, -0.8 + r + 0.08 - r * 0.5, CONCRETE))
    part("pipe_rack", "industry",
         [("Bent", bent), ("Pipes", pipes), ("Riser", riser)],
         about="Refinery pipe rack (pijpenbaan / pipe bridge): two-level steel bents every 6 m carrying insulated and "
               "painted pipes of mixed diameters and a cable tray; Riser = pipes dropping to the ground at a rack end. "
               "Lower level 5.5 m (trucks pass under at road crossings).",
         frame="origin on the ground on the rack centre line; +Z along the rack, X across",
         dims={"bay": RACK_BAY, "width": RACK_W, "levels_y": list(RACK_Y), "clearance": RACK_Y[0] - 0.35,
               "height": RACK_Y[1] + 1.1},
         node_info={
             "Bent": {"stretch": None, "place": "every 6 m: position (0, 0, k * 6), k = 0..n (n + 1 bents)"},
             "Pipes": {"stretch": "z", "unit": RACK_BAY,
                       "place": "per bay at (0, 0, k * 6), or one per straight run scaled z = L / 6 (pipes + struts "
                                "+ tray)"},
             "Riser": {"stretch": None, "optional": True, "place": "rack ends: position (0, 0, 0) (drops on -Z side) "
                                                                   "or rotated 180 deg at the far end"}},
         assembly={"L": "run length (bents snap to whole bays: n = round(L / 6))",
                   "Bent": {"position": [0, 0, "k * 6"], "per": "k in 0..n"},
                   "Pipes": {"position": [0, 0, 0], "scale": [1, 1, "n"]},
                   "Riser": {"position": [0, 0, 0]}},
         use={"tags": ["man_made=pipeline (location=overground / overhead) inside industrial=refinery / landuse=industrial",
                       "man_made=pipeline + layer>0", "industrial=refinery", "industrial=chemical"],
              "where": "along mapped overground pipelines (polyline: straight runs of bays, a Riser where it ends); "
                       "the Botlek / Pernis / Europoort refineries also have racks along the internal roads; pipe "
                       "lanes (pijpleidingenstrook) along the A15 are usually at grade: lay the Pipes node on sleepers "
                       "at y 0.4 instead of bents"})


def distillation_column():
    R = 2.2
    skirt = [cyl(R + 1.0, 0.5, "y", (0, 0.25, 0), CONCRETE, 12),
             frustum_y(R + 0.15, R, 0.5, 4.0, (0, 0), GALV_DK, 12),
             box(-0.6, 0.6, 0.5, 2.4, R - 0.05, R + 0.22, ANTHRACITE)]                                   # access opening
    shell = [cyl(R, 1.0, "y", (0, 0.5, 0), INSUL, 12)]
    top = [lathe_y([(R, 0.0), (R * 0.92, 0.7), (R * 0.6, 1.4), (0.01, 1.7)], (0, 0, 0), INSUL, 12),
           cyl(0.45, 2.2, "y", (0, 2.2, 0), PIPE_GREY, 8),
           ycyl(0.5, 0.6, 1.2, (R + 0.5, 0), INSUL, 8)]
    top.append(sq((0.0, 3.3, 0.0), (R + 1.2, 3.3, 0.0), 0.35, INSUL))                                  # vapour line
    top.append(sq((R + 1.2, 3.3, 0.0), (R + 1.2, -6.0, 0.0), 0.35, INSUL))
    top.append(sq((0.3, 1.6, 0.3), (0.3, 5.0, 0.3), 0.1, YELLOW))                                       # davit
    top.append(sq((0.3, 5.0, 0.3), (-1.8, 5.0, 0.3), 0.08, YELLOW))
    top += ring_railing(0, 0, R + 0.9, 0.0, YELLOW, 10)
    top.append(lathe_y([(R + 1.0, -0.15), (R + 1.0, 0.0), (R - 0.1, 0.0), (R - 0.1, -0.15)], (0, 0, 0), GALV_DK, 12))
    platform = [lathe_y([(R + 1.0, -0.15), (R + 1.0, 0.0), (R - 0.1, 0.0), (R - 0.1, -0.15)], (0, 0, 0), GALV_DK, 10)]
    platform += ring_railing(0, 0, R + 0.9, 0.0, YELLOW, 8)
    ladder = [sq((-0.25, 0.0, -R - 0.45), (-0.25, 1.0, -R - 0.45), 0.03, YELLOW),
              sq((0.25, 0.0, -R - 0.45), (0.25, 1.0, -R - 0.45), 0.03, YELLOW),
              box(-0.4, 0.4, 0.45, 0.5, -R - 1.0, -R - 0.15, YELLOW)]                                   # cage hoop hint
    feed = [cyl(0.3, 1.0, "y", (R + 1.2, 0.5, 0.0), INSUL, 6)]
    part("distillation_column", "industry",
         [("Skirt", skirt), ("Shell", shell), ("Top", top), ("Platform", platform), ("Ladder", ladder), ("Pipe", feed)],
         about="Distillation / fractionation column (destillatietoren): 4.4 m diameter insulated shell on a skirt with "
               "an access opening, dished head with vent, vapour line down the side, davit, ring platforms with "
               "railings every 6-8 m and a ladder. Height set by stretching the Shell.",
         frame="origin on the ground at the column axis; Z/X arbitrary (rotate freely about Y)",
         dims={"diameter": 2 * R, "skirt_height": 4.0, "head_height": 1.7, "height_range": [20.0, 75.0],
               "platform_spacing": [6.0, 8.0]},
         node_info={
             "Skirt": {"stretch": None, "place": "position (0, 0, 0)"},
             "Shell": {"stretch": "y", "unit": 1.0, "place": "position (0, 4, 0), scale y = H - 5.7"},
             "Top": {"stretch": None, "place": "position (0, H - 1.7, 0) (top platform + vapour line included)"},
             "Platform": {"stretch": None, "place": "position (0, y_i, 0) for y_i = 4 + 7 k < H - 4"},
             "Ladder": {"stretch": "y", "unit": 1.0, "place": "position (0, 1, 0), scale y = H - 3"},
             "Pipe": {"stretch": "y", "unit": 1.0, "place": "position (0, 0, 0), scale y = H - 8 (vapour line down)"}},
         assembly={"H": "total height",
                   "Skirt": {"position": [0, 0, 0]}, "Shell": {"position": [0, 4.0, 0], "scale": [1, "H - 5.7", 1]},
                   "Top": {"position": [0, "H - 1.7", 0]},
                   "Platform": {"position": [0, "4 + 7 k", 0], "per": "k while 4 + 7 k < H - 4"},
                   "Ladder": {"position": [0, 1.0, 0], "scale": [1, "H - 3", 1]},
                   "Pipe": {"position": [0, 0, 0], "scale": [1, "H - 8", 1]}},
         use={"tags": ["man_made=tower + tower:type=industrial / distillation inside industrial=refinery",
                       "man_made=works (product=oil / petroleum)", "industrial=refinery", "industrial=chemical"],
              "where": "inside refinery / chemical plants: groups of 2-6 columns of different heights (20-75 m) beside "
                       "process_unit blocks; use height=* when mapped, diameter from a mapped footprint (2-8 m: scale "
                       "x/z by d / 4.4)"})


def flare_stack():
    H = 90.0
    base_r, top_r = 6.0, 1.6
    st = []
    legs = []
    for k in range(3):
        a = 2 * math.pi * k / 3 + math.pi / 2
        legs.append(((base_r * math.cos(a), base_r * math.sin(a)), (top_r * math.cos(a), top_r * math.sin(a))))
    lv = np.linspace(0.0, H - 4.0, 9)

    def at(k, y):
        (bx, bz), (tx, tz) = legs[k]
        t = y / (H - 4.0)
        return (bx + (tx - bx) * t, y, bz + (tz - bz) * t)
    for k in range(3):
        st.append(rod(at(k, 0.0), at(k, H - 4.0), 0.25, PIPE_RED, 6))
        st.append(box(at(k, 0)[0] - 0.8, at(k, 0)[0] + 0.8, -0.2, 0.4, at(k, 0)[2] - 0.8, at(k, 0)[2] + 0.8, CONCRETE))
        for i in range(len(lv) - 1):
            j = (k + 1) % 3
            st.append(sq(at(k, lv[i + 1]), at(j, lv[i + 1]), 0.06, SIGN_WHITE if i % 2 else PIPE_RED))
            st.append(sq(at(k, lv[i]), at(j, lv[i + 1]), 0.05, SIGN_WHITE))
    st.append(cyl(0.6, H - 1.0, "y", (0, (H - 1.0) / 2, 0), GALV_DK, 8))                                # riser
    st.append(lathe_y([(top_r + 0.8, 0.0), (top_r + 0.8, 0.2), (0.6, 0.2), (0.6, 0.0)], (0, H - 4.0, 0), GALV_DK, 8))
    st += ring_railing(0, 0, top_r + 0.7, H - 3.8, YELLOW, 8)
    st.append(frustum_y(0.8, 1.1, H - 1.0, H + 0.5, (0, 0), ANTHRACITE, 8))                             # flare tip
    st.append(rod((0.9, H - 3.8, 0.0), (0.9, H + 0.3, 0.0), 0.06, GALV_DK, 4))                          # pilot line
    st.append(box(-0.15, 0.15, H - 3.8, H - 3.4, top_r + 0.4, top_r + 0.7, RED))                       # aviation light
    st.append(box(-0.15, 0.15, H / 2, H / 2 + 0.4, 0.0, 0.0 + 0.3, RED))
    ring = lambda r, y, n: [(r * math.cos(a), y, r * math.sin(a)) for a in np.linspace(0, 2 * math.pi, n, endpoint=False)]  # noqa: E731
    flame = [hull(ring(1.3, H + 0.5, 6) + ring(2.2, H + 4.0, 6) + [(1.2, H + 12.0, 0.8)], FLAME),
             hull(ring(0.8, H + 0.5, 5) + ring(1.3, H + 3.0, 5) + [(0.6, H + 7.5, 0.4)], FLAME_CORE)]
    drum = [zcyl(1.6, -4.0, 4.0, 9.0, 2.2, PIPE_GREY, 10)]
    head = lathe_y([(1.6, 0.0), (0.9, 0.8), (0.01, 1.0)], (0, 0, 0), PIPE_GREY, 10)
    head.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, (1, 0, 0)))
    drum.append(head)
    drum[-1].apply_translation((9.0, 2.2, 4.0))
    for z in (-2.5, 2.5):
        drum.append(box(7.8, 10.2, 0.0, 1.0, z - 0.3, z + 0.3, CONCRETE))
    drum.append(sq((9.0, 3.8, 0.0), (9.0, 5.5, 0.0), 0.3, PIPE_GREY))
    drum.append(sq((9.0, 5.5, 0.0), (0.6, 5.5, 0.0), 0.3, PIPE_GREY))
    part("flare_stack", "industry",
         [("Derrick", st), ("Flame", flame), ("KnockOutDrum", drum)],
         about="Elevated flare stack (fakkel): 90 m riser in a three-legged red/white lattice derrick with a top "
               "platform, flare tip with pilot line, aviation lights; optional burning Flame (bright vertex colours: give "
               "it an unshaded / emissive material and flicker its scale) and a knock-out drum at the base.",
         frame="origin on the ground at the riser axis",
         dims={"height": H, "base_width": round(base_r * math.sqrt(3), 2), "tip_y": H + 0.5, "height_range": [50.0, 140.0]},
         node_info={
             "Derrick": {"stretch": "uniform", "place": "position (0, 0, 0); scale H / 90 (all axes) for other heights"},
             "Flame": {"stretch": "uniform", "optional": True, "place": "position (0, 0, 0), same scale as the Derrick; "
                                                                        "flare burning (random small scale flicker)"},
             "KnockOutDrum": {"stretch": None, "optional": True, "place": "position (0, 0, 0) (drum 9 m off the axis)"}},
         assembly={"H": "height (mapped height=* or 90)", "Derrick": {"scale": ["H/90", "H/90", "H/90"]},
                   "Flame": {"scale": ["H/90", "H/90", "H/90"]}, "KnockOutDrum": {"position": [0, 0, 0]}},
         use={"tags": ["man_made=flare", "man_made=chimney + flare=yes", "man_made=tower + tower:type=flare"],
              "where": "one or two per refinery / cracker (Pernis, Botlek, Europoort, Moerdijk), usually at the plant "
                       "edge away from the units"})


def chimney():
    R = 2.6
    base = [bbox(-R - 1.0, R + 1.0, -0.3, 0.6, -R - 1.0, R + 1.0, CONCRETE_DK, r=0.1),
            frustum_y(R + 0.6, R, 0.6, 3.0, (0, 0), CONCRETE, 14),
            box(-0.7, 0.7, 0.6, 2.8, R + 0.25, R + 0.55, ANTHRACITE)]
    shaft = [cyl(R, 1.0, "y", (0, 0.5, 0), CONCRETE, 14)]
    top = []
    bands = [(0.0, RED), (3.0, SIGN_WHITE), (6.0, RED), (9.0, SIGN_WHITE), (12.0, RED)]
    for y, c in bands:
        top.append(cyl(R + 0.01, 3.0, "y", (0, y + 1.5, 0), c, 14))
    top.append(cyl(R + 0.2, 0.4, "y", (0, 15.2, 0), ANTHRACITE, 14))                                    # top lip
    top.append(lathe_y([(R + 1.2, 5.85), (R + 1.2, 6.0), (R, 6.0), (R, 5.85)], (0, 0, 0), GALV_DK, 12))
    top += ring_railing(0, 0, R + 1.1, 6.0, YELLOW, 10)
    for k in range(4):
        a = math.pi / 2 * k
        top.append(box(R * math.cos(a) - 0.15, R * math.cos(a) + 0.15, 15.4, 15.8, R * math.sin(a) - 0.15,
                       R * math.sin(a) + 0.15, RED))
    ladder = [sq((-0.25, 0.0, R + 0.35), (-0.25, 1.0, R + 0.35), 0.03, GALV_DK),
              sq((0.25, 0.0, R + 0.35), (0.25, 1.0, R + 0.35), 0.03, GALV_DK)]
    part("chimney", "industry",
         [("Base", base), ("Shaft", shaft), ("Top", top), ("Ladder", ladder)],
         about="Tall industrial chimney (schoorsteen): concrete shaft (d 5.2 m) on a plinth with a door, red/white "
               "aviation bands over the top 15 m, platform with railing, aviation lights at the top and a ladder.",
         frame="origin on the ground at the axis",
         dims={"diameter": 2 * R, "base_height": 3.0, "top_height": 15.6, "height_range": [40.0, 220.0]},
         node_info={
             "Base": {"stretch": None, "place": "position (0, 0, 0)"},
             "Shaft": {"stretch": "y", "unit": 1.0, "place": "position (0, 3, 0), scale y = H - 18.6 "
                                                            "(optional scale x/z d / 5.2 for slimmer steel stacks)"},
             "Top": {"stretch": None, "place": "position (0, H - 15.6, 0)"},
             "Ladder": {"stretch": "y", "unit": 1.0, "place": "position (0, 0.6, 0), scale y = H - 0.6"}},
         assembly={"H": "height (height=* tag, else 80-120)",
                   "Base": {"position": [0, 0, 0]}, "Shaft": {"position": [0, 3.0, 0], "scale": [1, "H - 18.6", 1]},
                   "Top": {"position": [0, "H - 15.6", 0]}, "Ladder": {"position": [0, 0.6, 0], "scale": [1, "H - 0.6", 1]}},
         use={"tags": ["man_made=chimney (height=*)"],
              "where": "every mapped chimney (refineries, power stations: Maasvlakte, Pernis); under ~40 m use the "
                       "Shaft without the red/white Top (plain grey stack: Top replaced by a 1 m lip)"})


def process_unit():
    W, Dp = 20.0, 14.0
    floors = (0.0, 6.0, 12.0, 18.0)
    st = []
    for x in np.linspace(-W / 2, W / 2, 4):
        for z in (-Dp / 2, 0.0, Dp / 2):
            st.append(box(x - 0.2, x + 0.2, 0.0, floors[-1] + 0.3, z - 0.2, z + 0.2, STRUCT_GREY))
            st.append(box(x - 0.4, x + 0.4, -0.2, 0.25, z - 0.4, z + 0.4, CONCRETE))
    for y in floors[1:]:
        st.append(box(-W / 2 - 0.3, W / 2 + 0.3, y - 0.4, y, -Dp / 2 - 0.3, Dp / 2 + 0.3, GALV_DK))
        for z in (-Dp / 2 - 0.3, Dp / 2 + 0.3):
            st += railing((-W / 2 - 0.3, y, z), (W / 2 + 0.3, y, z), YELLOW, 1.1, 5.0)
        for x in (-W / 2 - 0.3, W / 2 + 0.3):
            st += railing((x, y, -Dp / 2 - 0.3), (x, y, Dp / 2 + 0.3), YELLOW, 1.1, 5.0)
    for z in (-Dp / 2, Dp / 2):                                                                          # bracing
        st.append(sq((-W / 2, 0.3, z), (-W / 2 + W / 3, floors[1] - 0.4, z), 0.08, STRUCT_GREY))
        st.append(sq((W / 2, floors[1], z), (W / 2 - W / 3, floors[2] - 0.4, z), 0.08, STRUCT_GREY))
    # stair tower
    sx = W / 2 + 1.6
    st.append(box(sx - 0.1, sx + 0.1, 0.0, floors[-1] + 1.2, -Dp / 2, -Dp / 2 + 0.2, STRUCT_GREY))
    for i in range(3):
        y0, y1 = floors[i], floors[i + 1]
        st.append(sq((sx, y0 + 0.2, -Dp / 2 + 0.4 + (2.4 if i % 2 else 0)), (sx, y1, -Dp / 2 + 0.4 + (0 if i % 2 else 2.4)),
                     0.35, YELLOW))
    eq = []
    rnd = random.Random(9)
    for x, z, r, h in ((-6.0, -3.0, 1.4, 9.0), (-1.5, 3.5, 1.0, 7.0), (5.5, -2.0, 1.7, 11.0)):
        y0 = floors[1]
        eq.append(cyl(r, h, "y", (x, y0 + h / 2, z), INSUL if r > 1.2 else TANK_WHITE, 10))
        eq.append(lathe_y([(r, 0.0), (r * 0.6, 0.5), (0.01, 0.7)], (x, y0 + h, z), INSUL if r > 1.2 else TANK_WHITE, 10))
    for x0, y in ((-8.0, floors[0] + 0.6), (1.0, floors[2] + 0.6), (-8.0, floors[2] + 0.6)):
        eq.append(xcyl(0.75, x0, x0 + 7.0, y + 0.75, -5.0, PIPE_GREY, 10))                            # exchangers
        eq.append(xcyl(0.85, x0 + 6.8, x0 + 7.6, y + 0.75, -5.0, PIPE_RED, 10))
        eq.append(box(x0 + 1.0, x0 + 1.6, y - 0.6, y + 0.3, -5.6, -4.4, STRUCT_GREY))
        eq.append(box(x0 + 5.4, x0 + 6.0, y - 0.6, y + 0.3, -5.6, -4.4, STRUCT_GREY))
    for k in range(6):
        y = floors[1] + 1.0 + k * 0.7
        c = rnd.choice((PIPE_GREY, INSUL, PIPE_YELLOW, PIPE_GREEN))
        eq.append(zcyl(0.15 + 0.05 * (k % 3), -Dp / 2 - 0.5, Dp / 2 + 0.5, W / 2 - 1.0 - 0.6 * k, y, c, 6))
    eq.append(box(-3.0, 3.0, 0.0, 3.2, 2.0, 6.0, (0.62, 0.64, 0.62)))                                  # pump house
    for x in (-2.0, 0.0, 2.0):
        eq.append(xcyl(0.35, x - 0.5, x + 0.5, 0.5, -1.5, PIPE_GREEN, 8))
    ac = []
    yt = floors[-1]
    ac.append(box(-W / 2, W / 2, yt + 2.0, yt + 3.2, -Dp / 2, Dp / 2, (0.60, 0.63, 0.66)))                # fin-fan bank
    for x in np.linspace(-W / 2 + 2.5, W / 2 - 2.5, 4):
        for z in (-Dp / 4, Dp / 4):
            ac.append(ycyl(1.9, yt + 0.4, yt + 2.0, (x, z), GALV_DK, 10))
            ac.append(ycyl(1.6, yt + 3.2, yt + 3.25, (x, z), ANTHRACITE, 10))
    for x in (-W / 2, W / 2):
        for z in (-Dp / 2, Dp / 2):
            ac.append(box(x - 0.15, x + 0.15, yt, yt + 2.0, z - 0.15, z + 0.15, STRUCT_GREY))
    part("process_unit", "industry",
         [("Structure", st), ("Equipment", eq), ("AirCoolers", ac)],
         about="Refinery / chemical process unit block (installatie): 20 x 14 m steel structure with three grating "
               "floors (6, 12, 18 m) and railings, stair, vertical drums, heat exchangers, pump house, pipe runs and an "
               "air-cooler (fin-fan) bank on top.",
         frame="origin on the ground at the block centre; X along the 20 m side",
         dims={"footprint": [W, Dp], "floors_y": list(floors), "height": floors[-1] + 3.25},
         node_info={"Structure": {"stretch": None, "place": "position (0, 0, 0)"},
                    "Equipment": {"stretch": None, "place": "position (0, 0, 0) (rotate 180 deg about Y for variety)"},
                    "AirCoolers": {"stretch": None, "optional": True, "place": "position (0, 0, 0)"}},
         assembly={"Structure": {"position": [0, 0, 0]}, "Equipment": {"position": [0, 0, 0]},
                   "AirCoolers": {"position": [0, 0, 0]},
                   "tiling": "fill a unit plot with blocks on a 24 x 18 m grid (4 m between), pipe_rack along one side"},
         use={"tags": ["industrial=refinery / chemical, landuse=industrial + man_made=works",
                       "building=industrial without a roof in a refinery (often mapped as plant areas)"],
              "where": "plant areas inside refineries / chemical sites that are not tanks or buildings: rows of blocks "
                       "with columns, racks and flares around"})


def horizontal_vessel():
    R = 1.75
    shell = [zcyl(R, 0.0, 1.0, 0.0, 0.0, TANK_WHITE, 12)]
    head = [lathe_y([(R, 0.0), (R * 0.8, 0.55), (R * 0.4, 0.85), (0.01, 0.95)], (0, 0, 0), TANK_WHITE, 12)]
    head_f = head[0].copy()
    head_f.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, (1, 0, 0)))            # +y -> +z
    head_b = head[0].copy()
    head_b.apply_transform(trimesh.transformations.rotation_matrix(-math.pi / 2, (1, 0, 0)))           # +y -> -z
    saddle = [hull([(x, y, z) for z in (-0.25, 0.25) for x, y in ((-R * 0.85, -R - 0.9), (R * 0.85, -R - 0.9),
                                                                   (R * 0.85, -R * 0.55), (-R * 0.85, -R * 0.55))],
                   CONCRETE)]
    fittings = [ycyl(0.25, R - 0.2, R + 0.6, (0.0, 0.0), PIPE_GREY, 6),
                ycyl(0.35, R - 0.2, R + 0.35, (0.0, 0.0), GALV_DK, 6),
                box(-0.5, 0.5, R + 0.1, R + 0.2, -0.5, 0.5, GALV_DK)]
    part("horizontal_vessel", "industry",
         [("Shell", shell), ("HeadFront", [head_f]), ("HeadBack", [head_b]), ("Saddle", saddle), ("Fittings", fittings)],
         about="Horizontal pressure vessel / bullet tank (LPG, process drums): white cylindrical shell (d 3.5 m) with "
               "dished heads on concrete saddles, nozzle + manhole on top.",
         frame="origin on the vessel axis (centre of the shell's length); +Z along the axis; the axis is 2.65 m above "
               "the ground (saddle feet at y -2.65)",
         dims={"diameter": 2 * R, "axis_height": R + 0.9, "head_length": 0.95, "length_range": [6.0, 40.0]},
         node_info={
             "Shell": {"stretch": "z", "unit": 1.0, "place": "position (0, 0, -L/2), scale z = L (cylinder part)"},
             "HeadFront": {"stretch": None, "place": "position (0, 0, L/2)"},
             "HeadBack": {"stretch": None, "place": "position (0, 0, -L/2)"},
             "Saddle": {"stretch": None, "place": "position (0, 0, +-0.3 L) (3 saddles for L > 25: also z 0)"},
             "Fittings": {"stretch": None, "place": "position (0, 0, z) at one or two points along the top"}},
         assembly={"L": "cylinder length", "origin_y": "ground + %.2f" % (R + 0.9),
                   "Shell": {"position": [0, 0, "-L/2"], "scale": [1, 1, "L"]},
                   "HeadFront": {"position": [0, 0, "L/2"]}, "HeadBack": {"position": [0, 0, "-L/2"]},
                   "Saddle": {"position": [0, 0, "+-0.3 L"]}, "Fittings": {"position": [0, 0, "0.2 L"]}},
         use={"tags": ["man_made=storage_tank (content=gas / lpg, or elongated footprint < 150 m2)",
                       "man_made=works / industrial=refinery / chemical"],
              "where": "in parallel rows (2-8 vessels, 2 m apart) inside refineries, chemical sites and LPG depots; "
                       "small ones on process_unit floors"})


def sphere_tank():
    R = 8.0
    cy = R + 4.0
    sph = trimesh.creation.uv_sphere(radius=R, count=[12, 16])
    sph.apply_translation((0, cy, 0))
    sphere = [kit.paint(sph, TANK_WHITE)]
    sphere.append(cyl(0.6, 0.6, "y", (0, cy + R + 0.2, 0), GALV_DK, 8))
    sphere += ring_railing(0, 0, 3.0, cy + R - 0.55, YELLOW, 8)
    sphere.append(lathe_y([(3.1, -0.1), (3.1, 0.0), (0.5, 0.0), (0.5, -0.1)], (0, cy + R - 0.55, 0), GALV_DK, 8))
    legs = []
    n = 10
    for k in range(n):
        a = 2 * math.pi * k / n
        x, z = R * math.cos(a), R * math.sin(a)
        legs.append(cyl(0.4, cy, "y", (x, cy / 2, z), TANK_WHITE, 8))
        legs.append(box(x - 0.8, x + 0.8, -0.2, 0.3, z - 0.8, z + 0.8, CONCRETE))
        a1 = 2 * math.pi * (k + 1) / n
        x1, z1 = R * math.cos(a1), R * math.sin(a1)
        legs.append(rod((x, 1.0, z), (x1, cy - 3.5, z1), 0.07, GALV_DK, 4))
        legs.append(rod((x1, 1.0, z1), (x, cy - 3.5, z), 0.07, GALV_DK, 4))
    stair = []
    # straight stair from the ground to the top platform along the sphere (spiral simplified to two flights)
    p0 = np.array((R + 2.0, 0.0, -3.0))
    p1 = np.array((R + 2.0, cy, 3.0))
    p2 = np.array((2.0, cy + R - 0.55, 3.0))
    for a, b in ((p0, p1), (p1, p2)):
        stair.append(sq(a + (0, 0, 0.5), b + (0, 0, 0.5), 0.12, YELLOW))
        stair.append(sq(a + (0, 0, -0.5), b + (0, 0, -0.5), 0.12, YELLOW))
        stair.append(sq(a + (0, 1.1, 0.55), b + (0, 1.1, 0.55), 0.03, YELLOW))
    stair.append(box(R + 1.4, R + 2.6, cy - 0.1, cy, 2.0, 4.0, GALV_DK))
    part("sphere_tank", "industry",
         [("Sphere", sphere), ("Legs", legs), ("Stair", stair)],
         about="Spherical gas tank (Horton sphere, bolvormige gastank) for LPG / butane / propylene: 16 m white sphere "
               "on 10 legs with cross bracing, top platform with railing and relief valve, stair up the side.",
         frame="origin on the ground at the sphere axis",
         dims={"diameter": 2 * R, "centre_y": cy, "height": cy + R + 0.5, "diameter_range": [10.0, 22.0]},
         node_info={"Sphere": {"stretch": "uniform", "place": "position (0, 0, 0); scale d / 16 (all three nodes)"},
                    "Legs": {"stretch": "uniform", "place": "same scale"},
                    "Stair": {"stretch": "uniform", "place": "same scale; rotate about Y towards the nearest road"}},
         assembly={"d": "sphere diameter (from the mapped circular footprint, else 16)",
                   "Sphere": {"scale": ["d/16", "d/16", "d/16"]}, "Legs": {"scale": ["d/16", "d/16", "d/16"]},
                   "Stair": {"scale": ["d/16", "d/16", "d/16"]}},
         use={"tags": ["man_made=storage_tank + content=gas / lpg / butane / propane",
                       "man_made=storage_tank + storage_tank:shape=sphere (or tank:shape / shape=sphere)",
                       "man_made=gasometer + gasometer:type=sphere"],
              "where": "groups of 2-8 spheres in refineries / petrochemical sites (Pernis, Botlek, Europoort); "
                       "a circular footprint of 10-22 m with these tags; ordinary cylindrical tanks stay with the "
                       "building generator's B_TANK"})


# =====================================================================================================
# Quay details + profiles
# =====================================================================================================
QUAY_WALL_DEPTH = 9.0


def bollard():
    p = [box(-0.55, 0.55, -0.05, 0.08, -0.55, 0.55, BOLLARD),
         lathe_y([(0.32, 0.08), (0.28, 0.5), (0.25, 0.62), (0.45, 0.7), (0.45, 0.82), (0.3, 0.9), (0.01, 0.92)],
                 (0, 0, 0), BOLLARD, 10)]
    p.append(hull([(x, y, z) for x in (0.2, 0.62) for y in (0.55, 0.75) for z in (-0.18, 0.18)], BOLLARD))   # horn
    band = [lathe_y([(0.455, 0.7), (0.455, 0.82)], (0, 0, 0), YELLOW, 10)]
    part("bollard", "quay",
         [("Bollard", p), ("Band", band)],
         about="Cast-iron mooring bollard (bolder) with a horn towards the water and a yellow band, on a base plate.",
         frame="edge frame (quay): X = out (towards the water), Y up, Z along the quay; origin on the quay surface at "
               "the bollard axis",
         dims={"height": 0.92, "base": 1.1},
         node_info={"Bollard": {"stretch": None, "place": "position (0, 0, 0)"},
                    "Band": {"stretch": None, "optional": True, "place": "position (0, 0, 0)"}},
         place={"profile": "quay_edge", "at": [-0.9, 0.0], "spacing": 20.0},
         use={"tags": ["seamark:type=mooring + seamark:mooring:category=bollard", "man_made=quay",
                       "mooring=* (berth ways)"],
              "where": "along every quay edge of sea berths (repeat of quay_edge), mapped bollards where present"})


def fender():
    panel = [bbox(1.8, 2.25, -3.6, -0.6, -1.6, 1.6, HULL_BLACK, r=0.06)]
    for y in (-3.3, -2.1, -0.9):
        panel.append(box(2.25, 2.3, y - 0.2, y + 0.2, -1.5, 1.5, (0.10, 0.20, 0.45)))                  # UHMW pads
    panel.append(box(2.25, 2.31, -0.75, -0.62, -1.6, 1.6, YELLOW))
    cell = [kit.lathe_x([(0.9, 0.05), (1.05, 0.25), (1.05, 1.55), (0.9, 1.8)], (0, -2.1, 0), RUBBER, 12)]
    cell.append(xcyl(1.2, 0.0, 0.08, -2.1, 0.0, GALV_DK, 10))
    chains = [rod((0.05, -0.8, s * 1.2), (1.8, -0.9, s * 1.3), 0.03, GALV_DK, 4) for s in (1, -1)]
    chains.append(rod((0.05, -3.5, 0.0), (1.8, -3.3, 0.0), 0.03, GALV_DK, 4))
    part("fender", "quay",
         [("Panel", panel), ("Cell", cell), ("Chains", chains)],
         about="Cell fender with a steel front panel (frontpaneel) and blue UHMW pads, rubber cell bolted to the quay "
               "wall below the coping, restraint chains; for container and tanker berths.",
         frame="edge frame (quay): origin on the quay wall face at quay-surface height; X out (towards the water), "
               "Y up, Z along the quay; the fender hangs from y -0.6 to -3.6 and sticks out 2.3 m",
         dims={"depth": 2.3, "panel": [3.2, 3.0], "top_y": -0.6, "bottom_y": -3.6},
         node_info={"Panel": {"stretch": None, "place": "position (0, 0, 0)"},
                    "Cell": {"stretch": None, "place": "position (0, 0, 0)"},
                    "Chains": {"stretch": None, "optional": True, "place": "position (0, 0, 0)"}},
         place={"profile": "quay_edge", "at": [0.0, 0.0], "spacing": 18.0},
         use={"tags": ["man_made=quay", "seamark:type=berth", "industrial=container_terminal", "industrial=refinery"],
              "where": "sea-going berths (container, tanker, bulk): every ~18 m along the quay face; barge quays get "
                       "only the wooden rubbing strip of the quay_edge profile"})


def quay_ladder():
    p = []
    for z in (-0.25, 0.25):
        p.append(sq((-0.05, 1.0, z), (-0.05, -5.5, z), 0.03, YELLOW))
        p.append(sq((-0.05, 1.0, z), (-0.35, 1.0, z), 0.03, YELLOW))                                    # grab bars
    for y in np.arange(-5.2, 0.0, 0.6):
        p.append(sq((-0.05, y, -0.25), (-0.05, y, 0.25), 0.02, YELLOW))
    p.append(box(-0.12, -0.0, -5.6, 0.0, -0.45, 0.45, CONCRETE_DK))                                       # recess shadow
    part("quay_ladder", "repeat",
         [("Ladder", p)],
         about="Yellow safety ladder (kadetrap) in a shallow recess of the quay wall, from 1 m above the quay down to "
               "below the water line.",
         frame="edge frame (quay): origin on the quay wall face at quay-surface height",
         dims={"top_y": 1.0, "bottom_y": -5.5},
         place={"profile": "quay_edge", "at": [0.0, 0.0], "spacing": 50.0},
         use={"where": "every ~50 m along quays (between fenders)"})


def profiles():
    P = KIT["profiles"]
    P["about"] = ("2D cross-sections to sweep along a polyline, same rules as infra_kit.json profiles: point (x, y) "
                  "goes to edge + out * x + UP * y ('out' = horizontal unit vector towards the water / away from the "
                  "traffic), polygons are counter-clockwise, 'normals' per edge i (points[i] -> points[i+1]) map to "
                  "out * nx + UP * ny. 'repeat' lists glb pieces placed along the sweep (start half a spacing in).")
    D = QUAY_WALL_DEPTH
    P["quay_edge"] = {
        "reference": "quay edge (top of the wall face) at quay-surface height; out = towards the water",
        "about": "Dutch harbour quay wall (kademuur): concrete coping beam 2 m wide with a steel-capped kerb (kesp) on "
                 "the edge, the wall face down to y -%.0f (below any water level; quay surfaces in Rotterdam are "
                 "+3.5..+5.5 NAP, water ~0 NAP), darker below the splash zone (y < -3.6). Bollards every 20 m, "
                 "fenders every 18 m on sea berths, ladders every 50 m." % D,
        "parts": [
            prof_part("kerb", (0.30, 0.31, 0.32), [(-0.35, 0.0), (0.0, 0.0), (0.0, 0.22), (-0.05, 0.27), (-0.35, 0.27)]),
            prof_part("coping", CONCRETE_LT, [(-2.0, 0.0), (-0.35, 0.0), (-0.35, 0.02), (0.0, 0.02), (0.0, -1.2),
                                              (-2.0, -1.2)]),
            prof_part("wall", CONCRETE, [(0.0, -1.2), (0.0, -3.6), (-1.2, -3.6), (-1.2, -1.2)]),
            prof_part("wall_wet", STONE_DK, [(0.0, -3.6), (0.0, -D), (-1.2, -D), (-1.2, -3.6)]),
        ],
        "height_above_ref": 0.27, "depth_below_ref": D, "width": 2.0,
        "repeat": [{"part": "bollard", "at": [-0.9, 0.0], "spacing": 20.0},
                   {"part": "fender", "at": [0.0, 0.0], "spacing": 18.0, "optional": True, "note": "sea berths only"},
                   {"part": "quay_ladder", "at": [0.0, 0.0], "spacing": 50.0}],
        "use": {"tags": ["man_made=quay", "the land / water boundary inside landuse=port / industrial=port / "
                         "industrial=container_terminal / industrial=refinery"],
                "note": "replaces the generator's bank quads (section 3) along port basins: the quay surface is the "
                        "ground height there, the profile hides the bank drop"},
    }
    P["crane_rail"] = {
        "reference": "rail centre line at pavement height",
        "about": "Crane rail (A120 / MRS) on a concrete rail beam set flush in the terminal pavement: the light beam "
                 "strip reads on the asphalt, the rail head sticks out 2 cm. Symmetric (out only orients it).",
        "parts": [
            prof_part("rail_beam", CONCRETE_LT, rect(-0.6, 0.6, -0.4, 0.005)),
            prof_part("rail", GALV_DK, [(-0.06, 0.005), (0.06, 0.005), (0.06, 0.02), (0.05, 0.03), (-0.05, 0.03),
                                        (-0.06, 0.02)]),
        ],
        "height_above_ref": 0.03, "width": 1.2,
        "use": {"where": "STS crane rails (attach waterside_rail_x 0 and landside_rail_x -30.48 of sts_crane) along "
                         "container berths; RMG rails at +-S/2 along stack blocks",
                "tags": ["railway=rail + service=crane / railway=crane (where mapped)", "industrial=container_terminal"]},
    }


# =====================================================================================================

def main():
    os.makedirs(OUT, exist_ok=True)
    KIT["about"] = ("Written by tools/models/build_port.py: Rotterdam port + industry kit for the map generator "
                    "(container terminals, ships, refineries, quays), in the conventions of data/infra_kit.json. "
                    "parts = glb models (nodes with identity transforms; 'assembly' says where each node goes and how "
                    "it scales), profiles = 2D sections to sweep along quay edges / crane rails. Do not hand-edit: "
                    "change the script and re-run it.")
    KIT["frames"] = {
        "point": "cranes over stacks, vehicles, containers, ships, industry: +Y up, +Z along the main axis (rails, "
                 "driving direction, bow, rack), +X across (= the left / port side when facing +Z)",
        "edge": "quay pieces (sts_crane, bollard, fender, quay_ladder) and profiles: X = out (towards the water), "
                "Y = up, Z = X x Y; Godot: Basis(out, Vector3.UP, out.cross(Vector3.UP)) - the same as infra_kit "
                "edge pieces with the water in place of the off-road side",
        "units": "metres; 'unit' on a node = the modelled length along its stretch axis",
        "water": "ships: y 0 = waterline at the design draught; quay parts: y 0 = quay surface",
    }
    KIT["palette"] = {k.lower(): [round(c, 3) for c in v] for k, v in (
        ("CRANE_BLUE", CRANE_BLUE), ("CRANE_BLUE_DK", CRANE_BLUE_DK), ("YELLOW", YELLOW), ("HULL_NAVY", HULL_NAVY),
        ("HULL_BLACK", HULL_BLACK), ("HULL_RED", HULL_RED), ("ANTIFOUL", ANTIFOUL), ("DECK_GREEN", DECK_GREEN),
        ("HOUSE_WHITE", HOUSE_WHITE), ("STRUCT_GREY", STRUCT_GREY), ("INSUL", INSUL), ("TANK_WHITE", TANK_WHITE),
        ("CONCRETE", CONCRETE), ("CONCRETE_LT", CONCRETE_LT), ("GALV_DK", GALV_DK))}
    KIT["container_colours"] = {k: {"rgb": [round(c, 3) for c in v[0]], "weight": v[1]}
                                for k, v in CONTAINER_COLOURS.items()}
    containers()
    container_stack()
    sts_crane()
    stacking_crane()
    straddle_carrier()
    container_ship()
    tanker()
    barge()
    pipe_rack()
    distillation_column()
    flare_stack()
    chimney()
    process_unit()
    horizontal_vessel()
    sphere_tank()
    bollard()
    fender()
    quay_ladder()
    profiles()
    path = os.path.join(ROOT, "data", "port_kit.json")
    with open(path, "w") as f:
        json.dump(KIT, f, indent=1)
    print("wrote data/port_kit.json")
    print("total tris per part:", ", ".join(f"{k} {v[0]}" for k, v in TRIS.items()))


if __name__ == "__main__":
    main()
