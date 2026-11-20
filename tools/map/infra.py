"""
Places the infrastructure kit (data/infra_kit.json, models from tools/models/build_infra.py) for the map
generator: piers, abutments, tunnel portals and repeat pieces become part instances (tile section 11
KIT, drawn as MultiMeshes in the game); swept profiles (deck edge beam + railing, W-beam guardrail)
become structure quads in the LIT section. Collision stays with the generator.

Instance = (name "part/Node", e, n, y, yaw, sx, sy, sz): position of the node origin in grid metres /
NAP, yaw in the game's convention (rotation about +Y; local +Z points along dir (de, dn) when
yaw = atan2(de, -dn)), scale per axis (assembly from the json).
"""
import json
import math
import os

import numpy as np

_KITS = {}


def kit(name="infra_kit"):
    """A kit json from data/ (infra_kit, port_kit, ...), loaded once."""
    if name not in _KITS:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", name + ".json")
        with open(path) as f:
            _KITS[name] = json.load(f)
    return _KITS[name]


def yaw_of(d):
    """Game yaw so that a part's local +Z points along the grid direction d = (de, dn)."""
    return math.atan2(float(d[0]), -float(d[1]))


def _place(out, name, base, ax, az, x, y, z, yaw, s=(1.0, 1.0, 1.0), colour=None):
    """Node origin at base + across * x + along * z, height base_y + y. colour = (r, g, b) 0..1 for
    nodes drawn with a per-instance colour (container bodies)."""
    p = base[:2] + ax * x + az * z
    inst = (name, float(p[0]), float(p[1]), float(base[2] + y), yaw, float(s[0]), float(s[1]), float(s[2]))
    if colour is not None:
        inst = inst + (rgb24(colour),)
    out.append(inst)


def rgb24(c):
    """(r, g, b) 0..1 -> one float holding r*65536 + g*256 + b (exact in float32); -1 = no colour."""
    r, g, b = (int(round(max(0.0, min(1.0, v)) * 255)) for v in c[:3])
    return float(r * 65536 + g * 256 + b)


def pier_kind(cls, width, in_water, slow):
    if slow:
        return "pier_slender"
    if in_water:
        return "pier_wall"
    if cls in ("motorway", "trunk", "motorway_link", "trunk_link", "primary") and width >= 7.0:
        return "pier_hammerhead"
    return "pier_bent"


def pier(out, kind, pc, ground, deck_under, along, width):
    """Pier standing on the ground at pc (e, n), deck underside at deck_under, road axis along."""
    p = kit()["parts"][kind]
    seat = p["dims"]["deck_seat_above_cap_origin"]
    H = deck_under - ground
    if H < p["dims"].get("min_height", seat + 0.5):
        return False
    az = np.asarray(along, float) / max(np.hypot(*along), 1e-9)
    ax = np.array([-az[1], az[0]])
    yaw = yaw_of(az)
    sx = 1.0
    if kind == "pier_wall":
        sx = float(np.clip(width / 10.0, 0.75, 1.6))
    if kind == "pier_hammerhead":
        sx = float(np.clip((width + 1.2) / p["dims"]["cap_width_x"], 0.7, 1.5))
    base = np.array([pc[0], pc[1], ground])
    _place(out, f"{kind}/Footing", base, ax, az, 0, 0, 0, yaw, (sx if kind == "pier_wall" else 1.0, 1, 1))
    _place(out, f"{kind}/Shaft", base, ax, az, 0, 0, 0, yaw, (sx if kind == "pier_wall" else 1.0, H - seat, 1))
    _place(out, f"{kind}/Cap", base, ax, az, 0, H - seat, 0, yaw, (sx, 1, 1))
    return True


def abutment(out, joint, face, W, H, full=True):
    """Abutment at the expansion joint (e, n, road height), +Z = face (over the span).
    full=False: seat + wings only (low abutment or something passes in front of it)."""
    d = kit()["parts"]["abutment"]["dims"]
    az = np.asarray(face, float) / max(np.hypot(*face), 1e-9)
    ax = np.array([-az[1], az[0]])
    yaw = yaw_of(az)
    base = np.asarray(joint, float)
    _place(out, "abutment/Seat", base, ax, az, 0, 0, 0, yaw, (W, 1, 1))
    nb = max(2, int(W / 2.5))
    for k in range(nb):
        _place(out, "abutment/Bearing", base, ax, az, -W / 2 + (k + 0.5) * W / nb, 0, 0, yaw)
    _place(out, "abutment/WingL", base, ax, az, W / 2, 0, 0, yaw)
    _place(out, "abutment/WingR", base, ax, az, -W / 2, 0, 0, yaw)
    if not full:
        return
    so = d["slope_origin_z"]
    _place(out, "abutment/Slope", base, ax, az, 0, 0, so, yaw, (W + 0.9, H, H))
    _place(out, "abutment/ConeL", base, ax, az, W / 2 + 0.45, 0, so, yaw, (H, H, H))
    _place(out, "abutment/ConeR", base, ax, az, -W / 2 - 0.45, 0, so, yaw, (H, H, H))
    _place(out, "abutment/Toe", base, ax, az, 0, -H, so + 1.5 * H, yaw, (W + 0.9, 1, 1))


def abutment_footprint(joint, face, W, H):
    """Ground footprint (4 corners e, n) of the abutment's front slope + toe."""
    d = kit()["parts"]["abutment"]["dims"]
    az = np.asarray(face, float) / max(np.hypot(*face), 1e-9)
    ax = np.array([-az[1], az[0]])
    p = np.asarray(joint[:2], float)
    z0, z1 = d["slope_origin_z"], d["slope_origin_z"] + 1.5 * H + 0.5
    hw = W / 2 + 0.45 + H * 0.5
    return [p + ax * x + az * z for x, z in ((-hw, z0), (hw, z0), (hw, z1), (-hw, z1))]


def portal(out, centre, out_dir, width):
    """Tunnel portal at the tube centre line in the portal face (road height), +Z = out of the tunnel."""
    d = kit()["parts"]["tunnel_portal"]["dims"]
    az = np.asarray(out_dir, float) / max(np.hypot(*out_dir), 1e-9)
    ax = np.array([-az[1], az[0]])
    yaw = yaw_of(az)
    sx = float(np.clip((width + 0.4) / d["opening_width"], 0.6, 2.2))
    base = np.asarray(centre, float)
    for node in ("Frame", "SignBand", "Liner"):
        _place(out, f"tunnel_portal/{node}", base, ax, az, 0, 0, 0, yaw, (sx, 1, 1))
    return d["top"]


def sweep(profile, P, z, out_dir, colour_override=None):
    """Swept profile quads along an edge polyline: P (k, 2) e/n, z (k,) road height, out_dir (k, 2)
    unit horizontal normals pointing away from the traffic. Returns LIT entries
    (quad (4, 3) [e, n, y], normal (e, up, n), colour rgba)."""
    pr = kit()["profiles"][profile]
    lit = []
    P = np.asarray(P, float)
    z = np.asarray(z, float)
    o = np.asarray(out_dir, float)
    for part in pr["parts"]:
        pts = np.asarray(part["points"], float)
        nrm = np.asarray(part["normals"], float)
        col = tuple(part["colour"][:3]) + (1.0,)
        if colour_override:
            col = colour_override
        m = len(pts)
        edges = range(m) if part.get("closed", True) else range(m - 1)
        for k in range(len(P) - 1):
            ok = (o[k] + o[k + 1]) / 2
            for a in edges:
                b = (a + 1) % m
                qa0 = np.array([*(P[k] + o[k] * pts[a, 0]), z[k] + pts[a, 1]])
                qa1 = np.array([*(P[k + 1] + o[k + 1] * pts[a, 0]), z[k + 1] + pts[a, 1]])
                qb1 = np.array([*(P[k + 1] + o[k + 1] * pts[b, 0]), z[k + 1] + pts[b, 1]])
                qb0 = np.array([*(P[k] + o[k] * pts[b, 0]), z[k] + pts[b, 1]])
                n2 = nrm[a]
                lit.append((np.array([qa0, qa1, qb1, qb0]), (float(ok[0] * n2[0]), float(n2[1]), float(ok[1] * n2[0])), col))
    return lit


def repeats(out, profile, P, z, out_dir, start=0.0):
    """Repeat pieces of a profile (railing posts, guardrail posts) along the edge, the first half a
    spacing in. Returns the distance carried over (pass back as start for a continuing edge)."""
    pr = kit()["profiles"][profile]
    P = np.asarray(P, float)
    seg = np.hypot(*np.diff(P, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    for rep in pr.get("repeat", []):
        if rep.get("optional"):
            continue
        node = next(iter(kit()["parts"][rep["part"]]["nodes"]))
        sp = float(rep["spacing"])
        at = rep["at"]
        first = (sp / 2 - start) % sp
        for d in np.arange(first, s[-1], sp):
            k = int(np.clip(np.searchsorted(s, d) - 1, 0, len(P) - 2))
            t = (d - s[k]) / max(seg[k], 1e-9)
            p = P[k] + (P[k + 1] - P[k]) * t
            ok = out_dir[k] + (out_dir[k + 1] - out_dir[k]) * t
            ok = ok / max(np.hypot(*ok), 1e-9)
            zz = z[k] + (z[k + 1] - z[k]) * t
            # edge frame: X = out, Y = up, Z = X x Y = (out_n * ..): in grid terms Z points along
            # ok rotated by -90 deg (to the right when facing out)
            alongz = np.array([ok[1], -ok[0]])
            pos = p + ok * at[0]
            out.append((rep["part"] + "/" + node, float(pos[0]), float(pos[1]),
                        float(zz + at[1]), yaw_of(alongz), 1.0, 1.0, 1.0))
    return float(s[-1] + start)
