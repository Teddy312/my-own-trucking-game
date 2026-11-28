"""
Builds the "lived-in" scenery kit: livestock (Holstein cow, black-and-white / brown cow, sheep), street
furniture (park bench, waste bin, underground waste container column, post box, flagpole, picnic table)
and points the map generator at the AI traffic car models for parked cars.

Same style as tools/models/build_roadkit.py (reuses its helpers and palette): flat-shaded, vertex-coloured,
flat normals, identity node transforms. Writes assets/models/scenery/*.glb + data/scenery_kit.json (same
format as data/road_kit.json).

Frame: point frame, +Y up, +Z = the way the animal / bench faces (front), +X = its left.

Parked cars are not modelled here: the json parts car_hatch, car_estate, car_suv, car_city, van point to
assets/models/traffic/<name>.glb (nodes Paint = white body, tinted per instance; Fixed = glass, tyres, lamps).

Run:  python tools/models/build_scenery.py
"""
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from kit import bbox, box  # noqa: E402
import build_roadkit as rk  # noqa: E402
from build_roadkit import post, bar, blob, plate, ngon, xform, rot_y  # noqa: E402,F401
from build_infra import GALV, GALV_DK, ANTHRACITE, CONCRETE  # noqa: E402

ROOT = rk.ROOT
OUT = os.path.join(ROOT, "assets", "models", "scenery")
RES = "res://assets/models/scenery/"
rk.OUT = OUT
rk.RES = RES
KIT = {"about": "", "frames": {}, "palette": {}, "materials": {}, "parts": {}}
rk.KIT = KIT

WHITE = (0.93, 0.92, 0.88)
BLACK = (0.08, 0.08, 0.08)
BROWN = (0.42, 0.25, 0.13)
PINK = (0.86, 0.62, 0.58)
HOOF = (0.18, 0.15, 0.13)
WOOL = (0.86, 0.84, 0.76)
WOOL_DK = (0.78, 0.76, 0.68)
FACE_DK = (0.16, 0.14, 0.13)
BENCH_WOOD = (0.55, 0.36, 0.19)
BIN_GREEN = (0.17, 0.33, 0.24)
POST_ORANGE = (0.95, 0.45, 0.06)
PAINT_WHITE = (0.96, 0.96, 0.95)


def cow(name, body, patch, seed):
    """~2.4 m long, 1.45 m to the back; patches = a few darker/lighter faces."""
    parts = []
    parts.append(blob((0, 1.08, -0.05), (0.42, 0.40, 0.95), [body, patch, body], seed, subdiv=1, jitter=0.05))
    parts.append(blob((0, 1.20, 0.72), (0.34, 0.34, 0.30), [body, patch], seed + 1, subdiv=1, jitter=0.05))
    parts.append(blob((0, 1.15, 1.18), (0.16, 0.20, 0.26), [patch, body], seed + 2, subdiv=1, jitter=0.04))   # head
    parts.append(box(-0.09, 0.09, 0.95, 1.10, 1.38, 1.46, PINK))                                       # muzzle
    parts.append(box(-0.22, -0.14, 1.30, 1.34, 1.08, 1.14, body))
    parts.append(box(0.14, 0.22, 1.30, 1.34, 1.08, 1.14, body))                                        # ears
    for x in (-0.24, 0.24):
        for z in (-0.72, 0.62):
            parts.append(post(0.06, 0.82, 0.075, 0.09, 5, body, x, z))
            parts.append(post(0.0, 0.08, 0.08, 0.08, 5, HOOF, x, z))
    parts.append(post(0.80, 0.95, 0.12, 0.08, 5, PINK, 0, -0.45))                                      # udder
    parts.append(bar((0, 1.30, -0.98), (0, 0.65, -1.08), 0.03, body, 4))                               # tail
    return parts


def sheep(seed):
    parts = [blob((0, 0.62, 0), (0.30, 0.28, 0.55), [WOOL, WOOL_DK], seed, subdiv=1, jitter=0.10),
             blob((0, 0.80, 0.55), (0.11, 0.13, 0.17), [FACE_DK], seed + 1, subdiv=0, jitter=0.03),
             box(-0.17, -0.10, 0.80, 0.84, 0.50, 0.56, FACE_DK), box(0.10, 0.17, 0.80, 0.84, 0.50, 0.56, FACE_DK)]
    for x in (-0.14, 0.14):
        for z in (-0.35, 0.35):
            parts.append(post(0.0, 0.42, 0.04, 0.045, 4, FACE_DK, x, z))
    return parts


def bench():
    p = []
    for x in (-0.75, 0.75):
        p.append(box(x - 0.04, x + 0.04, 0.0, 0.45, -0.22, 0.18, ANTHRACITE))
        p.append(box(x - 0.04, x + 0.04, 0.45, 0.85, -0.26, -0.20, ANTHRACITE))
    for k in range(3):
        z = 0.12 - k * 0.13
        p.append(box(-0.95, 0.95, 0.44, 0.48, z - 0.05, z + 0.05, BENCH_WOOD))
    for k in range(2):
        y = 0.6 + k * 0.17
        p.append(box(-0.95, 0.95, y - 0.05, y + 0.05, -0.27, -0.23, BENCH_WOOD))
    return p


def waste_bin():
    return [post(0.0, 0.75, 0.24, 0.26, 8, BIN_GREEN, caps=(False, True)),
            post(0.75, 0.82, 0.28, 0.27, 8, ANTHRACITE), post(0.82, 1.0, 0.04, 0.04, 4, GALV, 0, -0.18)]


def underground_container():
    """Inlet column of an underground waste container (ondergrondse container) on its platform."""
    return [box(-0.85, 0.85, 0.0, 0.05, -0.85, 0.85, GALV_DK),
            bbox(-0.33, 0.33, 0.05, 1.30, -0.33, 0.33, GALV, r=0.06),
            bbox(-0.36, 0.36, 1.30, 1.42, -0.36, 0.36, ANTHRACITE, r=0.04),
            box(-0.18, 0.18, 0.85, 1.05, 0.33, 0.37, ANTHRACITE)]


def post_box():
    return [post(0.0, 0.75, 0.06, 0.06, 6, ANTHRACITE),
            bbox(-0.22, 0.22, 0.75, 1.45, -0.2, 0.2, POST_ORANGE, r=0.04),
            box(-0.14, 0.14, 1.25, 1.29, 0.2, 0.215, ANTHRACITE)]


def flagpole():
    return [post(0.0, 0.4, 0.12, 0.12, 6, CONCRETE), post(0.4, 8.0, 0.06, 0.035, 6, PAINT_WHITE),
            post(8.0, 8.08, 0.06, 0.06, 6, PAINT_WHITE)]


def picnic_table():
    p = []
    for z in (-0.6, 0.6):
        p.append(box(-0.9, 0.9, 0.42, 0.47, z - 0.13, z + 0.13, BENCH_WOOD))
    p.append(box(-0.9, 0.9, 0.72, 0.77, -0.38, 0.38, BENCH_WOOD))
    for x in (-0.7, 0.7):
        p.append(bar((x, 0.0, -0.7), (x, 0.74, 0.0), 0.04, BENCH_WOOD, 4))
        p.append(bar((x, 0.0, 0.7), (x, 0.74, 0.0), 0.04, BENCH_WOOD, 4))
    return p


def main():
    os.makedirs(OUT, exist_ok=True)
    KIT["about"] = ("Written by tools/models/build_scenery.py: livestock, street furniture and parked-car parts "
                    "(pointing at the traffic models) for the map generator. Same format as data/road_kit.json. "
                    "Do not hand-edit: change the script and re-run it.")
    KIT["frames"] = {"point": "+Y up, origin on the ground, +Z = front of the animal / object, +X its left"}
    rk.part("cow_holstein", "animal", [("Body", cow("cow_holstein", WHITE, BLACK, 3))],
            about="Holstein-Friesian (zwartbont) cow, ~2.4 m long", use={"data": "landuse=meadow herds"})
    rk.part("cow_brown", "animal", [("Body", cow("cow_brown", BROWN, WHITE, 7))],
            about="Brown-and-white (roodbont / MRIJ) cow", use={"data": "landuse=meadow herds"})
    rk.part("sheep", "animal", [("Body", sheep(11))], about="Sheep (Texelaar), ~1.1 m long",
            use={"data": "dikes, meadows near water"})
    rk.part("bench", "furniture", [("Body", bench())], about="Park bench, seat facing +Z",
            use={"data": "amenity=bench"})
    rk.part("waste_bin", "furniture", [("Body", waste_bin())], use={"data": "amenity=waste_basket"})
    rk.part("underground_container", "furniture", [("Body", underground_container())],
            use={"data": "amenity=recycling + recycling_type=container"})
    rk.part("post_box", "furniture", [("Body", post_box())], about="Post box (orange, generic)",
            use={"data": "amenity=post_box"})
    rk.part("flagpole", "furniture", [("Body", flagpole())], use={"data": "man_made=flagpole"})
    rk.part("picnic_table", "furniture", [("Body", picnic_table())], use={"data": "leisure=picnic_table"})
    rk.part("plate", "sign", [("Body", [box(-0.5, 0.5, 0.0, 1.0, -0.012, 0.0, PAINT_WHITE)])],
            about="Unit sign plate (1 x 1 m, face at z -0.012 looking -Z), tinted per instance: route-number boxes "
                  "(A red, N yellow, S/E), exit-number boxes on direction panels",
            assembly={"Body": {"scale": ["w", "h", 1]}})
    for car, length in (("car_hatch", 4.2), ("car_estate", 4.7), ("car_suv", 4.6), ("car_city", 3.6), ("van", 5.6)):
        KIT["parts"][car] = {"file": f"res://assets/models/traffic/{car}.glb", "kind": "parked_car",
                             "nodes": {"Paint": {"tint": "per-instance body colour"}, "Fixed": {}},
                             "dims": {"length": length},
                             "about": "AI traffic model (tools/models/build_traffic.py) used as a parked car"}
    path = os.path.join(ROOT, "data", "scenery_kit.json")
    with open(path, "w") as f:
        json.dump(KIT, f, indent=1)
    print("wrote data/scenery_kit.json")


if __name__ == "__main__":
    main()
