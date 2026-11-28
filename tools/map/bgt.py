"""
BGT (official large-scale base map) for the map builder: reads the compact files written by
tools/map/extract_bgt.py (bgt_<layer>.ndjson.gz, RD New) and returns their geometry in the game grid.

Used so far (2026-11-28): bridge decks ("overbruggingsdeel", class dek) - a bridge-tagged road inside a
real deck outline over water is a deck even when it is low (Builder._compute_heights). Loaded but not
used yet: piers (class pijler), abutments (landhoofd). Road surfaces (wegdeel) are a later step.
"""
import gzip
import json
import os

import numpy as np
import shapely

from official import _to_grid


def _polys(path, want):
    out, meta = [], []
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            o = json.loads(line)
            if o["t"] != "p" or not want(o):
                continue
            try:
                g = shapely.Polygon(o["g"][0], o["g"][1:])
            except (ValueError, shapely.errors.GEOSException):
                continue
            if g.is_empty:
                continue
            out.append(g)
            meta.append((o.get("cls"), o.get("kind"), o.get("lvl", 0), bool(o.get("mov"))))
    if not out:
        return [], []
    arr = np.array(out, dtype=object)
    arr = _to_grid(arr)
    arr = shapely.make_valid(arr)
    return list(arr), meta


def load(folder, roads=True, bounds=None):
    """{"decks": [polygons], "deck_meta": [(cls, kind, lvl, movable)], "piers": [...], "abutments": [...]}
    in grid coordinates, or None when the folder has no extract."""
    p = os.path.join(folder, "bgt_overbruggingsdeel.ndjson.gz")
    if not os.path.exists(p):
        return None
    decks, dm = _polys(p, lambda o: o.get("cls") == "dek")
    piers, _ = _polys(p, lambda o: o.get("cls") == "pijler")
    abut, _ = _polys(p, lambda o: o.get("cls") == "landhoofd")
    print(f"  BGT: {len(decks):,} bridge decks, {len(piers):,} piers, {len(abut):,} abutments", flush=True)
    out = {"decks": decks, "deck_meta": dm, "piers": piers, "abutments": abut}
    pw = os.path.join(folder, "bgt_wegdeel.ndjson.gz")
    if roads and os.path.exists(pw):
        out["roads"] = load_roads(pw, bounds)
    return out


def load_roads(path, bounds=None):
    """(polygons in the grid, fn, lvl) of the motor carriageway surfaces (bgtroads.py). bounds = grid
    (e0, n0, e1, n1): only what touches it."""
    from bgtroads import MOTOR_FN
    rings, fn, lvl = [], [], []
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            if '"rijbaan' not in line and '"OV-baan' not in line and '"woonerf' not in line:
                continue
            o = json.loads(line)
            if o["t"] != "p" or o.get("fn") not in MOTOR_FN:
                continue
            try:
                g = shapely.Polygon(o["g"][0], o["g"][1:])
            except (ValueError, shapely.errors.GEOSException):
                continue
            if g.is_empty:
                continue
            rings.append(g)
            fn.append(o["fn"])
            lvl.append(int(o.get("lvl") or 0))
    if not rings:
        return None
    arr = shapely.make_valid(_to_grid(np.array(rings, dtype=object)))
    keep = shapely.get_type_id(arr) == 3
    if bounds is not None:
        keep &= shapely.intersects(arr, shapely.box(*bounds))
    k = np.nonzero(keep)[0]
    print(f"  BGT: {len(k):,} carriageway surfaces (of {len(rings):,})", flush=True)
    return (list(arr[k]), [fn[i] for i in k], [lvl[i] for i in k])
