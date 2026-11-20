"""
Builds the low-poly tractor unit and wheel as flat-shaded .glb files.

Conventions (match Godot VehicleBody3D):
  +Y up, +Z forward, +X = left side of the truck (driver side in NL).
  Origin = ground level, midway between the axles.
Colours are stored as vertex colours (COLOR_0); the game renders them with a
single shared unshaded-ish material, so no textures are needed.

Run:  python tools/models/build_truck.py
"""
import os
import numpy as np
import trimesh

OUT = os.path.join(os.path.dirname(__file__), "..", "..", "assets", "models")

PALETTE = {
    "cab":      (0.86, 0.16, 0.12),   # signal red
    "cab_dark": (0.62, 0.10, 0.08),
    "chassis":  (0.12, 0.12, 0.13),
    "glass":    (0.10, 0.16, 0.22),
    "grille":   (0.20, 0.20, 0.22),
    "chrome":   (0.75, 0.76, 0.78),
    "light":    (1.00, 0.96, 0.80),
    "amber":    (1.00, 0.60, 0.10),
    "tail":     (0.80, 0.05, 0.05),
    "tyre":     (0.08, 0.08, 0.08),
    "rim":      (0.80, 0.80, 0.82),
    "hub":      (0.35, 0.35, 0.37),
    "tank":     (0.70, 0.71, 0.73),
}


def colored(mesh, colour):
    mesh = mesh.copy()
    mesh.unmerge_vertices()                     # hard edges -> flat shading
    rgba = np.array([*colour, 1.0]) * 255
    mesh.visual = trimesh.visual.ColorVisuals(mesh, vertex_colors=np.tile(rgba, (len(mesh.vertices), 1)).astype(np.uint8))
    return mesh


# Body panels that can be dented are split into small triangles (max edge DENT_EDGE m), so
# the game can push vertices in on a collision. Flat shading hides the extra triangles until then.
DENT_EDGE = 0.30
DENTABLE = {"cab", "cab_dark", "grille", "glass"}


def box(x0, x1, y0, y1, z0, z1, colour):
    ext = (x1 - x0, y1 - y0, z1 - z0)
    m = trimesh.creation.box(extents=ext)
    m.apply_translation(((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2))
    if colour in DENTABLE and max(ext) > DENT_EDGE:
        v, f = trimesh.remesh.subdivide_to_size(m.vertices, m.faces, max_edge=DENT_EDGE)
        m = trimesh.Trimesh(v, f, process=False)
    return colored(m, PALETTE[colour])


def cyl(radius, length, axis, centre, colour, sections=10):
    m = trimesh.creation.cylinder(radius=radius, height=length, sections=sections)
    if axis == "x":
        m.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (0, 1, 0)))
    elif axis == "z":
        pass
    elif axis == "y":
        m.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (1, 0, 0)))
    m.apply_translation(centre)
    return colored(m, PALETTE[colour])


def tractor():
    p = []
    # --- chassis frame -------------------------------------------------
    p.append(box(0.38, 0.50, 0.72, 1.02, -3.05, 2.95, "chassis"))
    p.append(box(-0.50, -0.38, 0.72, 1.02, -3.05, 2.95, "chassis"))
    for z in (-2.9, -1.2, 0.6, 2.6):
        p.append(box(-0.38, 0.38, 0.80, 0.95, z - 0.06, z + 0.06, "chassis"))
    # fifth wheel (coupling plate)
    p.append(box(-0.60, 0.60, 1.02, 1.14, -1.80, -0.65, "chassis"))
    p.append(box(-0.12, 0.12, 1.08, 1.16, -1.80, -1.30, "grille"))  # slot
    # rear mudguard bracket + light bar
    p.append(box(-1.15, 1.15, 0.80, 0.95, -3.12, -3.00, "chassis"))
    p.append(box(0.80, 1.10, 0.82, 0.93, -3.14, -3.11, "tail"))
    p.append(box(-1.10, -0.80, 0.82, 0.93, -3.14, -3.11, "tail"))

    # --- cab -------------------------------------------------------------
    cz0, cz1 = 0.85, 3.10          # rear / front of cab (rear >= 2.1 m from the kingpin: trailer swing)
    p.append(box(-1.25, 1.25, 1.05, 3.20, cz0, cz1, "cab"))          # main body
    p.append(box(-1.22, 1.22, 3.20, 3.80, cz0, cz1 - 0.15, "cab"))   # high roof
    p.append(box(-1.10, 1.10, 3.25, 3.70, cz1 - 0.15, cz1 - 0.05, "cab_dark"))  # roof front lip
    p.append(box(-1.27, 1.27, 3.10, 3.20, cz1 - 0.05, cz1 + 0.12, "cab_dark"))  # sun visor
    # windscreen + side windows
    p.append(box(-1.12, 1.12, 2.20, 3.05, cz1, cz1 + 0.02, "glass"))
    for sx in (1, -1):
        p.append(box(sx * 1.25 - 0.01, sx * 1.25 + 0.01, 2.25, 3.00, 2.05, 2.95, "glass"))
    # grille + bumper + lights
    p.append(box(-0.95, 0.95, 1.20, 2.05, cz1, cz1 + 0.04, "grille"))
    for y in (1.35, 1.55, 1.75, 1.95):
        p.append(box(-0.90, 0.90, y, y + 0.05, cz1 + 0.04, cz1 + 0.06, "chrome"))
    p.append(box(-1.25, 1.25, 0.45, 1.05, cz1 - 0.10, cz1 + 0.15, "cab_dark"))    # bumper
    for sx in (1, -1):
        p.append(box(sx * 0.85 - 0.30, sx * 0.85 + 0.30, 0.75, 0.95, cz1 + 0.15, cz1 + 0.17, "light"))
        p.append(box(sx * 1.13 - 0.10, sx * 1.13 + 0.10, 0.75, 0.95, cz1 + 0.15, cz1 + 0.17, "amber"))
    # steps + side fairings
    for sx in (1, -1):
        p.append(box(sx * 1.10 - 0.15, sx * 1.10 + 0.15, 0.55, 1.05, 0.90, 1.35, "cab_dark"))
    # mirrors
    for sx in (1, -1):
        p.append(box(sx * 1.25, sx * 1.55, 2.60, 2.65, 2.75, 2.80, "chassis"))
        p.append(box(sx * 1.50 - 0.05, sx * 1.50 + 0.05, 2.20, 2.95, 2.70, 2.85, "chassis"))
    # roof marker lights
    for x in (-0.6, -0.2, 0.2, 0.6):
        p.append(box(x - 0.06, x + 0.06, 3.70, 3.76, cz1 - 0.12, cz1 - 0.06, "amber"))

    # --- tanks, mudguards, exhaust --------------------------------------
    p.append(cyl(0.33, 1.20, "z", (0.85, 0.75, -0.30), "tank", sections=8))
    p.append(box(-1.15, -0.60, 0.50, 1.00, -0.85, 0.25, "chassis"))  # battery box / AdBlue
    for sx in (1, -1):
        # front wheel arches are part of cab; rear mudguards:
        p.append(box(sx * 1.05 - 0.30, sx * 1.05 + 0.30, 1.10, 1.16, -2.55, -1.25, "chassis"))
    p.append(cyl(0.09, 1.3, "y", (-1.05, 3.4, 0.62), "chrome", sections=8))   # exhaust stack

    m = trimesh.util.concatenate(p)
    return m


def wheel(radius=0.52, width=0.34):
    p = [
        cyl(radius, width, "x", (0, 0, 0), "tyre", sections=12),
        cyl(radius * 0.62, width + 0.02, "x", (0, 0, 0), "rim", sections=12),
        cyl(radius * 0.22, width + 0.06, "x", (0, 0, 0), "hub", sections=8),
    ]
    return trimesh.util.concatenate(p)


def main():
    os.makedirs(OUT, exist_ok=True)
    for name, mesh in (("tractor", tractor()), ("wheel", wheel())):
        path = os.path.join(OUT, f"{name}.glb")
        mesh.export(path)
        print(f"wrote {os.path.normpath(path)}  ({len(mesh.faces)} tris)")


if __name__ == "__main__":
    main()
