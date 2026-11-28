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


def load(folder):
    """{"decks": [polygons], "deck_meta": [(cls, kind, lvl, movable)], "piers": [...], "abutments": [...]}
    in grid coordinates, or None when the folder has no extract."""
    p = os.path.join(folder, "bgt_overbruggingsdeel.ndjson.gz")
    if not os.path.exists(p):
        return None
    decks, dm = _polys(p, lambda o: o.get("cls") == "dek")
    piers, _ = _polys(p, lambda o: o.get("cls") == "pijler")
    abut, _ = _polys(p, lambda o: o.get("cls") == "landhoofd")
    print(f"  BGT: {len(decks):,} bridge decks, {len(piers):,} piers, {len(abut):,} abutments", flush=True)
    return {"decks": decks, "deck_meta": dm, "piers": piers, "abutments": abut}
