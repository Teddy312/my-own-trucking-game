"""
Road rulebook (data/road_rules.json): Dutch design values per OSM road class as {normal, min, max}.

  resolve(cls, key, osm_value)  -> value to use, following the order of trust:
      map_patches.json (already applied to the tags) > official data (later) > OSM inside the range >
      the rulebook's normal value > built-in fallback.
      OSM outside the range is clamped; missing data gets the normal value. Clamps and defaults are
      counted, and clamps are kept with their place so the checking pass can list them.

Used by build_map.py (lane widths, shoulders, road width tags, ramp grades, clearance under bridges)
and checks.py (one test per rule).
"""
import json
import os
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_PATH = os.path.join(ROOT, "data", "road_rules.json")

_R = None
log_counts = Counter()          # (class, key, "clamped" | "defaulted" | "osm") -> n
clamps = []                     # (class, key, osm value, used value, where) where = (e, n) or None
notes = []                      # (class, key, where (e, n), message, way id): other overrides worth a look



# non-motor road classes (cycle / foot / path / track): one list for the whole generator
SLOW = ("cycleway", "footway", "path", "steps", "pedestrian", "bridleway", "track")

def load(path=None):
    global _R
    with open(path or DEFAULT_PATH, encoding="utf-8") as f:
        _R = json.load(f)
    return _R


def data():
    if _R is None:
        load()
    return _R


def attr(cls, key, default=None):
    """A plain (non-range) class setting such as "curve" or "deck"."""
    return data()["classes"].get(cls, {}).get(key, default)


def rule(cls, key):
    """(normal, min, max) of a class rule, or None."""
    c = data()["classes"].get(cls)
    if not c or key not in c or isinstance(c[key], str):
        return None
    v = c[key]
    if isinstance(v, dict):
        return float(v["normal"]), float(v.get("min", v["normal"])), float(v.get("max", v["normal"]))
    return float(v), float(v), float(v)


def normal(cls, key, fallback=0.0):
    r = rule(cls, key)
    return r[0] if r else fallback


def resolve(cls, key, osm_value=None, where=None, lo=None, hi=None):
    """The value to use for `key` on a road of class `cls` (see module docstring). lo/hi replace the
    rule's range when the range depends on the road (e.g. total width = lanes x lane width)."""
    r = rule(cls, key)
    if r is None:
        return osm_value
    n, mn, mx = r
    if lo is not None:
        mn = lo
    if hi is not None:
        mx = hi
    if osm_value is None:
        log_counts[(cls, key, "defaulted")] += 1
        return n
    if osm_value < mn or osm_value > mx:
        used = min(max(osm_value, mn), mx)
        log_counts[(cls, key, "clamped")] += 1
        if len(clamps) < 20000:
            clamps.append((cls, key, osm_value, used, where))
        return used
    log_counts[(cls, key, "osm")] += 1
    return osm_value


def free_height(lower_cls):
    """(normal, min) free height needed by a road class (or 'rail') passing underneath."""
    fh = data()["free_height"]
    v = fh.get(lower_cls) or fh["default"]
    return float(v["normal"]), float(v["min"])


def deck_thickness(upper_cls):
    """(normal, min) structure depth of a bridge carrying a road of this class."""
    kind = data()["classes"].get(upper_cls, {}).get("deck", "viaduct")
    v = data()["deck_thickness"][kind]
    return float(v["normal"]), float(v["min"])


def clearance(upper_cls, lower_cls, maxheight=None):
    """(normal, min) surface-to-surface clearance between two crossing roads:
    free height for the road below (a signed maxheight wins) + deck thickness of the one above."""
    fn, fm = free_height(lower_cls)
    if maxheight:
        fn = fm = float(maxheight)
    dn, dm = deck_thickness(upper_cls)
    return fn + dn, fm + dm


def note(cls, key, action, where=None, msg="", way=None):
    """Log an override that isn't a simple clamp (bend smoothed, deck raised, ...)."""
    log_counts[(cls, key, action)] += 1
    if where is not None and msg and len(notes) < 20000:
        notes.append((cls, key, where, msg, way))


def min_radius_for(cls, speed_kmh):
    """Smallest bend radius the rulebook wants on this class, or None (no curve rule: town streets)."""
    kind = attr(cls, "curve")
    if kind == "link":
        return float(data()["link_curve_radius"].get(cls, 25))
    if kind == "speed" and speed_kmh >= data().get("curve_rule_from_kmh", 70):
        return min_radius(speed_kmh)          # town-speed roads turn at junction corners
    return None


def min_radius(speed_kmh):
    tab = {int(k): float(v) for k, v in data()["min_curve_radius"].items() if k.isdigit()}
    best = None
    for s in sorted(tab):
        if s <= speed_kmh:
            best = tab[s]
    return best if best is not None else min(tab.values())


def summary():
    """Lines describing what the rulebook changed in this build."""
    by = Counter()
    for (cls, key, what), n in log_counts.items():
        by[(key, what)] += n
    out = []
    for key in sorted({k for k, _ in by}):
        parts = [f"{n} {what}" for (k, what), n in sorted(by.items()) if k == key]
        out.append(f"{key}: " + ", ".join(parts))
    return out
