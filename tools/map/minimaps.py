"""Small hand-made test maps for the map generator (audit 2026-11-21, step 2: the safety net).

Each map is a few OSM ways in grid metres plus a synthetic height model (ground, and optionally a
surface model that sees a bridge deck). The whole generator runs on it (load_region, Builder, the
checking pass, one tile, the road graph) in seconds instead of a 20-35 minute Rotterdam build, and the
result is compared with what the map must look like.

    python3 tools/map/minimaps.py [name ...] [--keep DIR] [--list]

Exit code 0 when every map passes. Add a map for every class of generator bug that gets fixed, so it
can't come back unnoticed. Expectations:
    errors      {problem kind: max count of errors}; kinds not listed must have 0 errors
    checks      list of (description, function(B, problems) -> bool)
"""
import gzip
import json
import math
import os
import sys
import tempfile
import time
import traceback

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_map as bm  # noqa: E402
import checks  # noqa: E402
import terrain as tm  # noqa: E402
from pyproj import Transformer  # noqa: E402

E0, N0 = 500_000.0, 5_750_000.0          # map origin (grid metres; lon 5.5 E, NL latitude)
SIZE = 2000.0                            # synthetic height model extent
_g2ll = Transformer.from_crs(tm.GRID_CRS, 4326, always_xy=True)


# ---------------------------------------------------------------- synthetic input
class SynthTerrain(tm.Terrain):
    """Terrain with a ground function and optional surface-model additions (decks), no AHN files."""

    def __init__(self, ground=lambda e, n: np.zeros_like(e), dsm_extra=None, unmeasured=None):
        self.x0, self.y1 = E0 - 200.0, N0 + SIZE - 200.0
        self.y0 = self.y1 - SIZE
        nx = ny = int(SIZE / tm.RES)
        cx = self.x0 + (np.arange(nx) + 0.5) * tm.RES
        cy = self.y1 - (np.arange(ny) + 0.5) * tm.RES
        E, N = np.meshgrid(cx, cy)
        self.dtm = np.asarray(ground(E - E0, N - N0), np.float64)
        self.dsm = self.dtm.copy()
        self.valid = np.ones_like(self.dtm, bool)
        if dsm_extra is not None:
            add = np.asarray(dsm_extra(E - E0, N - N0), np.float64)
            seen = add > 0
            self.dsm[seen] = self.dtm[seen] + add[seen]
            self.valid[seen] = False          # AHN has no ground measurement under a deck
        if unmeasured is not None:
            self.valid &= ~np.asarray(unmeasured(E - E0, N - N0), bool)
        self._grid_cache = {}


def _ll(pts):
    pts = np.asarray(pts, float)
    lon, lat = _g2ll.transform(pts[:, 0] + E0, pts[:, 1] + N0)
    return [[float(a), float(b)] for a, b in zip(lon, lat)]


class Osm:
    """Collects OSM-like objects (way coordinates in metres relative to the map origin)."""

    def __init__(self):
        self.objs = []
        self.nid = 1000

    def way(self, pts, **tags):
        self.nid += 1
        self.objs.append({"t": "w", "id": self.nid, "oid": self.nid, "tags": {k.replace("__", ":"): str(v)
                                                                             for k, v in tags.items()},
                          "c": _ll(pts)})
        return self.nid

    def node(self, p, **tags):
        self.nid += 1
        self.objs.append({"t": "n", "id": self.nid, "oid": self.nid, "tags": dict(tags), "c": _ll([p])[0]})

    def area(self, ring, **tags):
        self.nid += 1
        ring = list(ring) + [ring[0]]
        self.objs.append({"t": "a", "id": self.nid, "oid": self.nid, "tags": {k.replace("__", ":"): str(v)
                                                                             for k, v in tags.items()},
                          "rings": [{"o": True, "c": _ll(ring)}]})

    def write(self, path):
        with gzip.open(path, "wt", encoding="utf-8") as f:
            for o in self.objs:
                f.write(json.dumps(o) + "\n")


def line(*pts, step=None):
    return [tuple(p) for p in pts]


def arc(cx, cy, r, a0, a1, n=24):
    return [(cx + r * math.cos(a), cy + r * math.sin(a)) for a in np.linspace(math.radians(a0), math.radians(a1), n)]


# ---------------------------------------------------------------- helpers for expectations
def road(B, osm_id_or_pred):
    for r in B.R.roads:
        if (callable(osm_id_or_pred) and osm_id_or_pred(r)) or r.get("id") == osm_id_or_pred:
            return r
    raise KeyError(osm_id_or_pred)


def roads_where(B, pred):
    return [r for r in B.R.roads if pred(r)]


def h_at(r, e, n):
    """Height of road r at its point nearest (e, n) (map-relative metres)."""
    import shapely
    ln = shapely.LineString(r["c"])
    s = ln.project(shapely.Point(e + E0, n + N0))
    return float(np.interp(s, r["s"], r["h"]))


def max_grade(r, base=20.0):
    s, h = np.asarray(r["s"]), np.asarray(r["h"])
    if s[-1] < base:
        return 0.0
    u = np.arange(0.0, s[-1], 2.0)
    hu = np.interp(u, s, h)
    k = int(base / 2)
    return float(np.max(np.abs(hu[k:] - hu[:-k]) / (u[k:] - u[:-k])))


# ---------------------------------------------------------------- the maps
MAPS = {}


def minimap(fn):
    MAPS[fn.__name__] = fn
    return fn


@minimap
def t_junction():
    """Flat T-junction of a two-way tertiary road and a residential street."""
    o = Osm()
    o.way(line((-300, 0), (0, 0), (300, 0)), highway="tertiary", name="Hoofdweg")
    o.way(line((0, 0), (0, -250)), highway="residential", name="Zijstraat")
    exp = {"errors": {},
           "checks": [("one at-grade junction", lambda B, P: len(B.junctions) == 1),
                      ("no built (ribbon) roads on flat ground", lambda B, P: not any(r["elev"] for r in B.R.roads))]}
    return o, SynthTerrain(), exp


@minimap
def corner_edge_lines():
    """A priority T-junction: primary main road, secondary side road (both with edge lines), rounded corners.
    The side road's edge lines stop where the kerb turns into the corner; the main road's edge line on the side
    road's side is dashed across the mouth (onderbroken kantstreep), on the far side it runs on solid
    (Builder._corner_runs; Jessie 2026-12-12 "markings go past the start of the rounded part")."""
    o = Osm()
    o.way(line((-300, 0), (0, 0), (300, 0)), highway="primary", name="Hoofdweg", width=7)
    o.way(line((0, 0), (0, -250)), highway="secondary", name="Zijweg", width=6.5)

    def edges_of(B, name):
        out = []
        for chunks, metas in zip(B.marks_by_tile.values(), B.marks_meta.values()):
            for q, m in zip(chunks, metas):
                if m[0] == "line" and B.R.roads[m[1]]["tags"].get("name") == name:
                    e = np.asarray(m[2])
                    out.append((np.asarray(q)[:, :, :2].mean(axis=1), e))
        cen = np.concatenate([c for c, _ in out]) if out else np.zeros((0, 2))
        kind = np.concatenate([e for _, e in out]) if out else np.zeros(0)
        return cen - [E0, N0], kind

    def side_stops(B, P):
        c, k = edges_of(B, "Zijweg")
        e = c[k >= 1]
        # the corners (radius ~8 m) start ~8 + 3.5 m from the main road's edge: no edge line closer than that
        return bool(len(e) and e[:, 1].max() < -(3.5 + 6.0) and e[:, 1].max() > -25.0)

    def main_mouth(B, P):
        c, k = edges_of(B, "Hoofdweg")
        south = (c[:, 1] < 0) & (np.abs(c[:, 0]) < 4)
        north = (c[:, 1] > 0) & (np.abs(c[:, 0]) < 4)
        far = (c[:, 1] < 0) & (np.abs(c[:, 0]) > 60)
        return bool((k[south] == 2).any() and not (k[south] == 1).any() and (k[north] == 1).any()
                    and (k[far] == 1).any())
    exp = {"errors": {}, "checks": [("side road edge lines stop at the start of the rounded corners", side_stops),
                                    ("main road edge line dashed across the mouth, solid elsewhere", main_mouth)]}
    return o, SynthTerrain(), exp


@minimap
def kinked_bend():
    """A hand-drawn two-way road with a coarse, angular bend: asphalt, markings and the centre line the
    graph uses must stay together (audit finding 1: the asphalt followed the raw OSM line)."""
    o = Osm()
    pts = [(-400, 0), (-100, 0), (-20, 10), (30, 45), (60, 110), (70, 400)]
    o.way(line(*pts), highway="secondary", name="Dijkweg")

    def asphalt_on_centreline(B, P):
        import shapely
        r = B.R.roads[0]
        poly = B.road_polys[0]
        half = r["width"] / 2
        c = np.asarray(r["c"])
        # every centre-line point at least half a width inside the asphalt (15 cm for the polygonal
        # round caps at the ends; before the 2026-11-21 fix this bend was 1.1 m off)
        d = shapely.distance(shapely.points(c), poly.exterior)
        return bool(np.all(d > half - 0.15))
    exp = {"errors": {},
           "checks": [("asphalt follows the smoothed centre line", asphalt_on_centreline),
                      ("no marking off the pavement", lambda B, P: not any(
                          p["kind"] == "marking" and "off the pavement" in p["msg"] for p in P))]}
    return o, SynthTerrain(), exp


def _dual(o, y0, ref, x0=-600, x1=600, layer=None, bridge=None, gap=9.0, **extra):
    t = dict(highway="motorway", ref=ref, lanes=2, oneway="yes")
    t.update(extra)
    if layer is not None:
        t["layer"] = layer
    if bridge:
        t["bridge"] = bridge
    a = o.way(line((x0, y0 - gap / 2), (x1, y0 - gap / 2)), **t)          # eastbound (right-hand traffic)
    b = o.way(line((x1, y0 + gap / 2), (x0, y0 + gap / 2)), **t)          # westbound
    return a, b


def _viaduct(deck_seen):
    o = Osm()
    # secondary road below, along north-south
    lo = o.way(line((0, -500), (0, 500)), highway="secondary", name="Onderweg")
    # motorway: ramps on the ground, a bridge piece over the secondary
    for y, d in ((-4.5, 1), (4.5, -1)):
        xs = [-700, -60, 60, 700][::d]
        t = dict(highway="motorway", ref="A99", lanes=2, oneway="yes")
        o.way(line((xs[0], y), (xs[1], y)), **t)
        o.way(line((xs[1], y), (xs[2], y)), bridge="yes", layer=1, **t)
        o.way(line((xs[2], y), (xs[3], y)), **t)

    def deck(e, n):
        # the surface model sees the deck 7.5 m up over the span (and a ramp-shaped embankment isn't
        # in the ground model: the generator has to build the ramps)
        on = (np.abs(n) < 12) & (np.abs(e) < 60)
        return np.where(on, 7.5, 0.0) if deck_seen else np.zeros_like(e)
    exp = {"errors": {},
           "checks": [("deck clears the road below (>= 5 m surface to surface)",
                       lambda B, P: min(h_at(r, 0, r_y) for r, r_y in
                                        ((road(B, lambda r: r["tags"].get("bridge") == "yes" and r["c"][0][1] < N0), -4.5),
                                         (road(B, lambda r: r["tags"].get("bridge") == "yes" and r["c"][0][1] > N0), 4.5)))
                       - h_at(road(B, lo), 0, 0) >= 5.0),
                      ("motorway ramps within the rulebook grade (+0.5 %)",
                       lambda B, P: max(max_grade(r) for r in roads_where(B, lambda r: r["cls"] == "motorway"))
                       <= (bm.rules.rule("motorway", "max_grade") or (0, 0, 0.045))[2] + 0.005),
                      ("road below stays on the ground", lambda B, P: abs(h_at(road(B, lo), 0, 0)) < 0.3),
                      ("ramps lie on the ground with banks, no retaining walls in open land",
                       lambda B, P: B.earth_stats["bank_km"] > 0.2 and B.earth_stats["wall_km"] == 0.0
                       and not any(r["elev"] for r in roads_where(B, lambda r: "bridge" not in r["tags"]
                                                                  and np.max(r["rel"]) < bm.DEEP_BRIDGE))),
                      ("terrain beside a ramp is fitted to it (1:2 bank)", _bank_fitted)]}
    return o, SynthTerrain(dsm_extra=deck), exp


def _bank_fitted(B, P):
    """2 m outside the north edge of the westbound ramp, where it is 1.5-3 m up: the ground is the bank
    (road height - 0.5 x 2 m), not the flat land."""
    import shapely
    r = road(B, lambda r: r["cls"] == "motorway" and "bridge" not in r["tags"] and r["c"][0][1] > N0
             and r["c"][:, 0].min() > E0)
    left, right, z = B._edges(r)
    edge = left if left[:, 1].mean() > right[:, 1].mean() else right
    k = int(np.argmin(np.abs(z - 2.2)))
    if not 1.5 < z[k] < 3.0:
        return False
    p = np.array([[edge[k][0], edge[k][1] + 2.0]])
    h = np.zeros(1)
    B._fit_terrain(p, shapely.points(p), h, np.ones(1, bool))
    return abs(h[0] - (z[k] - 1.0)) < 0.2


@minimap
def viaduct_measured():
    """Motorway viaduct over a secondary road, deck seen by the surface model."""
    return _viaduct(True)


@minimap
def viaduct_new():
    """The same viaduct built after the height survey: the surface model sees only the road below,
    so the deck height must come from the rules (A24 Blankenburg, new A16)."""
    return _viaduct(False)


@minimap
def slip_road_merge():
    """An on-ramp joining a motorway carriageway: the pieces meet without a step, and the slip road
    sits at the motorway's height where they share pavement."""
    o = Osm()
    t = dict(highway="motorway", ref="A98", oneway="yes")
    o.way(line((-800, 0), (0, 0)), lanes=2, **t)
    o.way(line((0, 0), (300, 0)), lanes=3, **t)
    o.way(line((300, 0), (900, 0)), lanes=2, **t)
    o.way(line((-500, -60), (-200, -25), (-60, -6), (0, 0)), highway="motorway_link", oneway="yes", lanes=1)
    exp = {"errors": {}, "checks": [("no joint step > 0.3 m", lambda B, P: not any(p["kind"] == "joint" for p in P))]}

    def meets(B, P):
        """OSM ends the slip road ON the motorway's centre line; its line is moved (lat_refs in _link_roads,
        lanes._meet) so that its lane arrives on the motorway's right-hand lane (the third lane beyond the merge)."""
        ln = road(B, lambda r: r["cls"] == "motorway_link")
        mw = road(B, lambda r: r["cls"] == "motorway" and r["lanes"] == 3)
        end = ln["c"][-1] + ln["n"][-1] * float(np.mean(ln["lb"][-1]))          # middle of the slip road's lane
        right = mw["c"][0] + mw["n"][0] * float(np.mean(mw["lb"][0][-2:]))      # middle of the right lane
        return bool(abs(end[1] - right[1]) < 0.3 and abs(ln["c"][-1][1] - N0) > 2.0
                    and not any(p["kind"] == "lane" for p in P))
    exp["checks"].append(("the slip road's line ends on the motorway's right lane, not on its centre line", meets))

    def ground(e, n):           # a gentle 1 m rise across the map, so the profiles aren't trivially flat
        return 0.5 + 0.5 * np.tanh(e / 300.0)
    return o, SynthTerrain(ground=ground), exp


@minimap
def lamps_beside_slip_road():
    """A lit motorway with a slip road running alongside each carriageway on the right before it merges
    (A15 Rozenburg, report 2026-12-12_16-39-54 "street lights in the middle of the highway"): the lamps
    stand outside the whole same-direction cross-section, not in the strip between carriageway and slip
    road, and not on the merged pavement."""
    o = Osm()
    mw = dict(highway="motorway", ref="A98", oneway="yes", lanes=2, lit="yes")
    o.way(line((-900, -6), (330, -6)), **mw)               # eastbound, the slip road joins at x 330
    o.way(line((330, -6), (900, -6)), **mw)
    o.way(line((900, 6), (-330, 6)), **mw)                 # westbound, the slip road leaves at x -330
    o.way(line((-330, 6), (-900, 6)), **mw)
    lk = dict(highway="motorway_link", oneway="yes", lanes=1)
    # eastbound carriageway at y -6 (right side = south): entry slip road at y -22, merging near x 250
    o.way(line((-900, -22), (0, -22), (150, -18), (250, -11), (330, -6)), **lk)
    # westbound at y +6 (right side = north): entry slip road at y +22, merging near x -250
    o.way(line((900, 22), (0, 22), (-150, 18), (-250, 11), (-330, 6)), **lk)

    def lamps(B):
        return np.array([(p[0] - E0, p[1] - N0) for lst in B.props_by_tile.values() for p in lst
                         if p[4] == bm.P_LAMP_MW])

    def none_between(B, P):
        L = lamps(B)
        # where both run side by side (x -800..0 / 0..800) nothing between |y| 8 and 19
        bad = L[(np.abs(L[:, 1]) > 8.0) & (np.abs(L[:, 1]) < 19.0)
                & (((L[:, 1] < 0) & (L[:, 0] < 0)) | ((L[:, 1] > 0) & (L[:, 0] > 0)))]
        return len(L) > 0 and len(bad) == 0

    def outside(B, P):
        L = lamps(B)
        south = L[(L[:, 1] < 0) & (L[:, 0] > -800) & (L[:, 0] < 0)]
        north = L[(L[:, 1] > 0) & (L[:, 0] > 0) & (L[:, 0] < 800)]
        return len(south) >= 10 and len(north) >= 10 and (south[:, 1] < -24).all() and (north[:, 1] > 24).all()
    exp = {"errors": {}, "checks": [("no lamps between a carriageway and its slip road", none_between),
                                    ("lamps beyond the slip roads", outside)]}
    return o, SynthTerrain(ground=lambda e, n: 0.5 + 0 * e), exp


@minimap
def motorway_exit():
    """A motorway exit with OSM destinations and an exit number: a direction panel with the destinations and
    the number stands ~300 m before the diverge, the number also on the gore, and the carriageway gets
    matrix gantries (signage.py, sign text = tile section 12)."""
    o = Osm()
    t = dict(highway="motorway", ref="A98", oneway="yes")
    o.way(line((-1400, 0), (0, 0)), lanes=2, **t)
    o.way(line((0, 0), (1400, 0)), lanes=2, **t)
    o.way(line((0, 0), (60, -6), (200, -30), (500, -60)), highway="motorway_link", oneway="yes", lanes=1,
          destination="Testdorp;Proefstad", **{"junction:ref": "12a", "destination:ref": "N999"})

    def texts(B):
        return [row[0] for lst in B.texts_by_tile.values() for row in lst]
    exp = {"errors": {}, "checks": [
        ("the panel shows both destinations", lambda B, P: {"Testdorp", "Proefstad"} <= set(texts(B))),
        ("the exit number is shown (panel + gore)", lambda B, P: texts(B).count("12a") >= 2),
        ("the route number box", lambda B, P: "N999" in texts(B))]}
    return o, SynthTerrain(ground=lambda e, n: 0.5 + 0 * e), exp


@minimap
def motorway_fork():
    """A 4-lane carriageway splitting into two 2-lane carriageways (A15 before the Botlek, report
    2026-11-28_13-57-33): the branches start side by side - left branch left, right branch right - instead
    of both on the centre line of the road they split from."""
    o = Osm()
    t = dict(highway="motorway", ref="A98", oneway="yes")
    o.way(line((-800, 0), (0, 0)), lanes=4, **t)
    lf = o.way(line((0, 0), (150, 4), (300, 14), (700, 60)), lanes=2, **t)
    rt = o.way(line((0, 0), (150, -4), (300, -14), (700, -60)), lanes=2, **t)
    # the opposite carriageway, drawn too close (9 m): the pieces above are moved right to make room
    o.way(line((700, 69), (300, 23), (150, 13), (0, 9), (-500, 9), (-600, 14), (-800, 40)), lanes=2, **t)

    def no_s_bend(B, P):
        # the parent keeps its sideways shift right up to the fork (it used to fade out there and back
        # in on the branches: an S-bend in every lane line)
        p_ = road(B, lambda r: r["lanes"] == 4)
        y = p_["c"][:, 1] - N0
        return abs(y[-1] - y[len(y) // 2]) < 0.3 and y[len(y) // 2] < -0.5

    def side_by_side(B, P):
        a, b = road(B, lf), road(B, rt)
        need = B._drive_half(a) + B._drive_half(b)
        gap = a["c"][0][1] - b["c"][0][1]
        return abs(gap - need) < 0.4 and a["c"][0][1] > N0 and b["c"][0][1] < N0
    exp = {"errors": {}, "checks": [("the branches start side by side", side_by_side),
                                    ("no S-bend at the fork", no_s_bend)]}
    return o, SynthTerrain(ground=lambda e, n: 0.5 + 0 * e), exp


@minimap
def dual_split():
    """A two-way main road splitting into a dual carriageway (Jessie's reports 2026-11-22_21-26-42 /
    21-28-48): each half starts in its own half of the two-way road, right edges in line, instead of both
    starting on the centre line (overlapping, edge lines diagonally across the lanes)."""
    o = Osm()
    t = dict(highway="secondary", name="Splitweg")
    o.way(line((-400, 0), (0, 0)), lanes=2, **t)
    o.way(line((0, 0), (60, -4), (400, -4)), oneway="yes", lanes=1, **t)       # eastbound half (right)
    o.way(line((400, 4), (60, 4), (0, 0)), oneway="yes", lanes=1, **t)        # westbound half
    exp = {"errors": {}, "checks": []}

    def starts_beside(B, P):
        east = road(B, lambda r: r["oneway"] and r["c"][0][0] < r["c"][-1][0])
        west = road(B, lambda r: r["oneway"] and r["c"][0][0] > r["c"][-1][0])
        two = road(B, lambda r: not r["oneway"])
        h2 = float(np.min(two["half"]))
        ok_e = abs((east["c"][0][1] - N0) - (-(h2 - float(np.max(east["half"]))))) < 0.25
        ok_w = abs((west["c"][-1][1] - N0) - (h2 - float(np.max(west["half"])))) < 0.25
        return ok_e and ok_w
    exp["checks"].append(("each half starts in its own half of the two-way road", starts_beside))
    return o, SynthTerrain(ground=lambda e, n: 0.5 + 0 * e), exp


@minimap
def lane_joins():
    """Junction lanes step 2 (lanes.py): lane boundaries carry on across the join of two road pieces. A
    two-way road whose pieces have different widths: the edges and the centre divider meet. A one-way road
    gaining a left-turn lane (turn:lanes left|through|through): the two through lanes run straight on and
    the new lane opens on the left with no width at the join."""
    o = Osm()
    t = dict(highway="secondary", name="Breedweg")
    o.way(line((-300, 0), (0, 0)), lanes=2, width=7, **t)
    o.way(line((0, 0), (300, 0)), lanes=2, width=10, **t)
    t = dict(highway="primary", name="Voorsorteerweg", oneway="yes")
    o.way(line((-300, 200), (0, 200)), lanes=2, **t)
    o.way(line((0, 200), (300, 200)), lanes=3, turn__lanes="left|through|through", **t)
    # a left-turn lane on the approach of a junction: it keeps its width up to the junction (it turns off,
    # it does not end), the two through lanes line up with the road beyond
    t = dict(highway="primary", name="Kruisweg", oneway="yes")
    o.way(line((-300, 400), (0, 400)), lanes=3, turn__lanes="left|through|through", **t)
    o.way(line((0, 400), (300, 400)), lanes=2, **t)
    o.way(line((0, 400), (0, 600)), highway="tertiary", name="Zijweg")
    # a road that bends 50 degrees at the node where its width changes: still one road (the only two ends
    # there), the lane edges keep their distance from the centre line round the bend
    t = dict(highway="secondary", name="Bochtweg")
    o.way(line((-300, -300), (0, -300)), lanes=2, width=7, **t)
    o.way(line((0, -300), (190, -530)), lanes=2, width=10, **t)
    # a two-lane one-way street splitting into two one-lane streets: OSM starts both branches on the parent's
    # centre line; lanes._meet starts each on the parent's lane on its side
    t = dict(highway="residential", oneway="yes")
    o.way(line((-300, -700), (0, -700)), lanes=2, name="Splitsing", **t)
    o.way(line((0, -700), (120, -690), (300, -650)), lanes=1, name="Links", **t)
    o.way(line((0, -700), (120, -710), (300, -750)), lanes=1, name="Rechts", **t)
    exp = {"errors": {}, "checks": []}

    def split(B, P):
        a = road(B, lambda r: r["tags"].get("name") == "Links")
        b = road(B, lambda r: r["tags"].get("name") == "Rechts")
        p = road(B, lambda r: r["tags"].get("name") == "Splitsing")
        w = float(p["lb"][-1][0] - p["lb"][-1][1])
        return bool(abs((a["c"][0][1] - b["c"][0][1]) - w) < 0.4 and w > 2.0
                    and not any(q["kind"] == "lane" and ("Links" in q["msg"] or "Rechts" in q["msg"]) for q in P))
    exp["checks"].append(("fork: both branches start on the parent's lane on their side", split))

    def bend(B, P):
        a = road(B, lambda r: r["tags"].get("name") == "Bochtweg" and r["c"][0][0] < E0 - 100)
        b = road(B, lambda r: r["tags"].get("name") == "Bochtweg" and r["c"][-1][0] > E0 + 100)
        return bool(np.abs(a["lb"][-1] - b["lb"][0]).max() < 0.05
                    and not any(p["kind"] == "lane" and "Bochtweg" in p["msg"] for p in P))
    exp["checks"].append(("a road bending at the node: lane edges carry on round the bend", bend))

    def ends(B, name):
        a = road(B, lambda r: r["tags"].get("name") == name and r["c"][0][0] < E0 - 100)
        b = road(B, lambda r: r["tags"].get("name") == name and r["c"][-1][0] > E0 + 100)
        return a, b, a["c"][-1][1] + a["n"][-1][1] * a["lb"][-1], b["c"][0][1] + b["n"][0][1] * b["lb"][0]

    def two_way(B, P):
        a, b, ya, yb = ends(B, "Breedweg")
        mid = len(b["c"]) // 2
        return bool(np.abs(ya - yb).max() < 0.05 and (b["lb"][mid, 0] - b["lb"][mid, -1]) > (a["lb"][0, 0] - a["lb"][0, -1]) + 0.5)

    def turn_lane(B, P):
        a, b, ya, yb = ends(B, "Voorsorteerweg")
        mid = len(b["c"]) // 2
        wl = b["lb"][:, 0] - b["lb"][:, 1]                 # the new left lane
        return bool(len(yb) == 4 and np.abs(yb[1:] - ya).max() < 0.05 and wl[0] < 0.05 and wl[mid] > 2.5
                    and np.abs(b["lb"][mid, 1:] - b["lb"][0, 1:]).max() < 1.8)   # (half a lane: the block stays centred)
    def junction_lane(B, P):
        a, b, ya, yb = ends(B, "Kruisweg")
        return bool(len(ya) == 4 and np.abs(ya[1:] - yb).max() < 0.05 and (ya[0] - ya[1]) > 2.5
                    and float(np.min(a["half"])) > 4.5)
    exp["checks"].append(("left-turn lane keeps its width at the junction, through lanes line up", junction_lane))
    exp["checks"].append(("two-way pieces of different width: lane boundaries meet", two_way))
    exp["checks"].append(("left-turn lane opens on the left, through lanes carry straight on", turn_lane))
    return o, SynthTerrain(ground=lambda e, n: 0.5 + 0 * e), exp


@minimap
def side_road_on_slope():
    """A side street coming down from higher ground onto a main road: inside the main road's surface the
    side street takes the main road's height (one surface per place), so nothing floats or steps."""
    o = Osm()
    o.way(line((-300, 0), (0, 0), (120, 0), (300, 0)), highway="secondary", name="Hoofdweg")
    side = o.way(line((0, 0), (0, -14)), highway="residential", name="Dijkstraat")     # two pieces: the
    o.way(line((0, -14), (0, -200)), highway="residential", name="Dijkstraat")           # joint must stay closed
    o.way(line((120, 0), (160, 60), (160, 250)), highway="tertiary", name="Schuinweg")

    def ground(e, n):
        return 0.02 * e + 0.9 * (1.0 - np.tanh((n + 5.0) / 3.0)) + 0.6 * (1.0 + np.tanh((n - 6.0) / 4.0))
    exp = {"errors": {}, "checks": [
        ("no surface problems (drawn surface = road heights)", lambda B, P: not any(p["kind"] == "surface" for p in P)),
        ("road pieces still meet (no joint problems, warnings included)", lambda B, P: not any(p["kind"] == "joint" for p in P)),
        ("the side street is at the main road's height at its edge", lambda B, P: abs(
            h_at(road(B, side), 0, -2.5) - h_at(road(B, lambda r: r["tags"].get("name") == "Hoofdweg"), 0, 0)) < 0.05)]}
    return o, SynthTerrain(ground=ground), exp


@minimap
def stacked_roads():
    """A viaduct running along above a service road for 80 m, never crossing it (audit finding 5): the
    deck still has to clear the road underneath."""
    o = Osm()
    lo = o.way(line((-300, 0), (300, 0)), highway="tertiary", name="Onderlangs")
    o.way(line((-600, 50), (-260, 16)), highway="secondary", oneway="yes", name="Viaduct")
    o.way(line((-260, 16), (-60, 1), (60, 1), (260, 16)), highway="secondary", oneway="yes", name="Viaduct",
          bridge="yes", layer=1)
    o.way(line((260, 16), (600, 50)), highway="secondary", oneway="yes", name="Viaduct")
    exp = {"errors": {}, "checks": [
        ("the deck clears the road it runs above (>= 4.5 m)", lambda B, P: h_at(
            road(B, lambda r: r["tags"].get("bridge") == "yes"), 0, 1) - h_at(road(B, lo), 0, 0) >= 4.5)]}
    return o, SynthTerrain(), exp


@minimap
def roundabout():
    """A single-lane roundabout with four two-way legs: made circular, legs meet it at one height."""
    o = Osm()
    ring = arc(0, 0, 18, 0, 360, 33)
    ring = [(round(x, 2), round(y, 2)) for x, y in ring]
    q = len(ring) // 4
    for k in range(4):
        part = ring[k * q:(k + 1) * q + 1] if k < 3 else ring[3 * q:]
        o.way(line(*part), highway="tertiary", junction="roundabout", oneway="yes")
    for k, (dx, dy) in enumerate(((1, 0), (0, 1), (-1, 0), (0, -1))):
        p = ring[k * q]
        o.way(line((dx * 300 + p[0] * 0, dy * 300 + p[1] * 0), p), highway="tertiary", name=f"Arm {k}")
    exp = {"errors": {}, "checks": [("roundabout made circular", lambda B, P: len(B.rings) == 1)]}
    return o, SynthTerrain(), exp


@minimap
def footbridge_over_road():
    """A cycle bridge (layer 1) over a two-way road, with ramps up and down: path clearance, ramps at the
    cycle grade, and the road below untouched."""
    o = Osm()
    lo = o.way(line((-400, 0), (400, 0)), highway="secondary", name="Rijweg")
    o.way(line((0, -150), (0, -12)), highway="cycleway")
    o.way(line((0, -12), (0, 12)), highway="cycleway", bridge="yes", layer=1)
    o.way(line((0, 12), (0, 150)), highway="cycleway")

    def deck(e, n):
        return np.where((np.abs(e) < 2) & (np.abs(n) < 12), 5.2, 0.0)
    exp = {"errors": {},
           "checks": [("road below stays on the ground", lambda B, P: abs(h_at(road(B, lo), 0, 0)) < 0.3)]}
    return o, SynthTerrain(dsm_extra=deck), exp


@minimap
def tunnel_under_canal():
    """A two-way road in a tunnel under a 60 m canal: deep enough, ramps at the road grade."""
    o = Osm()
    o.way(line((0, -500), (0, -60)), highway="primary", name="Tunnelweg")
    o.way(line((0, -60), (0, 60)), highway="primary", name="Tunnelweg", tunnel="yes", layer=-1)
    o.way(line((0, 60), (0, 500)), highway="primary", name="Tunnelweg")
    o.area([(-400, -30), (400, -30), (400, 30), (-400, 30)], natural="water", water="canal")
    exp = {"errors": {},
           "checks": [("tunnel floor >= 8 m under the water", lambda B, P: h_at(
               road(B, lambda r: r["tags"].get("tunnel") == "yes"), 0, 0) <= 0.3 - 8.0),
                      ("ramps within the rulebook grade (+0.5 %)", lambda B, P: max(
                          max_grade(r) for r in roads_where(B, lambda r: r["cls"] == "primary"))
                       <= (bm.rules.rule("primary", "max_grade") or (0, 0, 0.06))[2] + 0.005),
                      ("the approaches lie on the ground and stop at the tunnel mouths", lambda B, P: len(B.cover_clip) == 2
                       and not any(r["elev"] for r in roads_where(B, lambda r: "tunnel" not in r["tags"])))]}
    return o, SynthTerrain(ground=lambda e, n: np.full_like(e, 1.0)), exp


@minimap
def twin_tubes_rolling_land():
    """A motorway tunnel with two tubes 16 m apart, 900 m long, under land that rolls +-0.8 m (and not the
    same over both tubes). With the one height calculation a long tube rides "the land - cover": it followed
    every wave, and the two tubes of one tunnel came out 1 m apart (new A16, whole-map run of 2026-12-12).
    The cover rule uses the smoothed land 25 m to both sides, so the floor is smooth and the tubes agree."""
    import os
    o = Osm()
    t = dict(highway="motorway", ref="A98", lanes=2, oneway="yes")
    tubes = []
    for x, d in ((-8, 1), (8, -1)):
        o.way(line((x, -900 * d), (x, -450 * d)), **t)
        tubes.append(o.way(line((x, -450 * d), (x, 0), (x, 450 * d)), tunnel="yes", layer=-1, **t))
        o.way(line((x, 450 * d), (x, 900 * d)), **t)
    new = os.environ.get("NLMAP_HEIGHTS", "new") == "new"

    def ground(e, n):
        return 1.0 + 0.8 * np.sin(n / 13.0 + e / 6.0)

    def kink(r):
        m = np.minimum(r["s"], r["s"][-1] - r["s"]) > 100.0          # (not the vertical curves at the mouths)
        h = r["h"][m]
        return float(np.abs(h[2:] - 2 * h[1:-1] + h[:-2]).max()) if len(h) > 2 else 0.0

    def apart(B):
        a, b = road(B, tubes[0]), road(B, tubes[1])
        n = np.linspace(-400, 400, 60)
        ha = np.interp(n, a["c"][:, 1] - N0, a["h"]) if a["c"][0, 1] < a["c"][-1, 1] else np.interp(n, a["c"][::-1, 1] - N0, a["h"][::-1])
        hb = np.interp(n, b["c"][:, 1] - N0, b["h"]) if b["c"][0, 1] < b["c"][-1, 1] else np.interp(n, b["c"][::-1, 1] - N0, b["h"][::-1])
        return float(np.abs(ha - hb).max())
    exp = {"errors": {}, "allow": ("rule",), "checks": [
        ("the tube floors are smooth (no wave of the land in them)", lambda B, P: not new or max(
            kink(road(B, w)) for w in tubes) < 0.03),
        ("the two tubes lie at one height (0.3 m)", lambda B, P: not new or apart(B) < 0.3)]}
    return o, SynthTerrain(ground=ground), exp


@minimap
def tunnel_short_piece():
    """The canal tunnel again, with its first 20 m mapped as a separate way (a change of asphalt just inside
    the portal: Ketheltunnel A4). Nothing is mapped over that piece and it is short, so it used to get no
    tunnel depth and was drawn as an open pit in front of the tube. It is part of the tunnel it joins."""
    o = Osm()
    o.way(line((0, -500), (0, -80)), highway="primary", name="Tunnelweg")
    o.way(line((0, -80), (0, -60)), highway="primary", name="Tunnelweg", tunnel="yes", layer=-1, surface="concrete")
    o.way(line((0, -60), (0, 60)), highway="primary", name="Tunnelweg", tunnel="yes", layer=-1)
    o.way(line((0, 60), (0, 500)), highway="primary", name="Tunnelweg")
    o.area([(-400, -30), (400, -30), (400, 30), (-400, 30)], natural="water", water="canal")

    def all_tunnel(B, P):
        ts = roads_where(B, lambda r: r["tags"].get("tunnel") == "yes")
        return len(ts) == 2 and all(r["H"] < 0 and r["built"].all() for r in ts)
    exp = {"errors": {}, "allow": ("slope", "rule"),
           "checks": [("both tunnel pieces are built as tunnel", all_tunnel),
                      ("no step where the pieces meet", lambda B, P: not any(p["kind"] == "joint" for p in P))]}
    return o, SynthTerrain(ground=lambda e, n: np.full_like(e, 1.0)), exp


@minimap
def land_tunnel():
    """A motorway through a tunnel built ON the land and covered with a 7 m mound (Ketheltunnel A4): the road
    stays at ground level. The tunnel used to be put 8 m under the lowest ground over it, with 180 m troughs
    dug down to it at both ends. The floor now runs between the measured road heights at the two mouths."""
    o = Osm()
    t = dict(highway="motorway", ref="A98", lanes=2, oneway="yes")
    o.way(line((0, -600), (0, -150)), **t)
    o.way(line((0, -150), (0, -130)), tunnel="yes", layer=-1, surface="concrete", **t)
    tu = o.way(line((0, -130), (0, 0), (0, 150)), tunnel="yes", layer=-1, **t)
    o.way(line((0, 150), (0, 600)), **t)
    mound = lambda e, n: np.where((np.abs(n) < 150) & (np.abs(e) < 25), 7.0, 0.0)
    exp = {"errors": {}, "allow": ("rule",),
           "checks": [("tunnel floor at the level of the road outside (not 8 m under the mound)",
                       lambda B, P: all(np.abs(r["h"]).max() < 0.6 for r in roads_where(B, lambda r: "tunnel" in r["tags"]))),
                      ("no troughs dug at the mouths",
                       lambda B, P: min(float(r["h"].min()) for r in roads_where(B, lambda r: "tunnel" not in r["tags"])) > -0.6),
                      ("both tunnel pieces are tunnel", lambda B, P: all(
                          r["H"] < 0 and r["built"].all() for r in roads_where(B, lambda r: "tunnel" in r["tags"])))]}
    return o, SynthTerrain(ground=mound), exp


@minimap
def viaduct_over_cutting():
    """A motorway viaduct, hardly above the land around it, over a road and a tram line in a 6 m deep
    cutting (A20 over the Churchillweg). Under the deck the height survey has no ground: the hole is filled
    from the land beside it (0 m here), not from the cutting floor. So (1) the tram "at 0 m" pushed the
    measured decks 4 m up - the track height now comes from the measured ground along the rail; (2) "air
    below" came out under 2 m, and the bridge was drawn as a solid embankment across the road below - the
    BGT has deck pavement there (level 1), so it is a deck from joint to joint."""
    from shapely import box
    o = Osm()
    lo = o.way(line((0, -500), (0, 500)), highway="secondary", name="Onderweg")
    o.way(line((7, -500), (7, 500)), railway="tram")
    for y, d in ((-4.5, 1), (4.5, -1)):
        xs = [-700, -30, 30, 700][::d]
        t = dict(highway="motorway", ref="A99", lanes=2, oneway="yes")
        o.way(line((xs[0], y), (xs[1], y)), **t)
        o.way(line((xs[1], y), (xs[2], y)), bridge="yes", layer=1, **t)
        o.way(line((xs[2], y), (xs[3], y)), **t)
    under = lambda e, n: (np.abs(n) < 14) & (np.abs(e) < 30)

    def ground(e, n):
        cut = -6.0 * np.clip((24.0 - np.abs(e)) / 12.0, 0.0, 1.0)
        return np.where(under(e, n), 0.0, cut)
    pave, lv = [box(E0 - 3.5, N0 - 520, E0 + 3.5, N0 + 520)], [0]
    for yc in (-4.5, 4.5):
        for x0, x1, l in ((-720, -30, 0), (-30, 30, 1), (30, 720, 0)):
            pave.append(box(E0 + x0, N0 + yc - 4.3, E0 + x1, N0 + yc + 4.3))
            lv.append(l)

    def region(R):
        R.bgt = {"decks": [], "deck_meta": [], "piers": [], "abutments": [],
                 "roads": (pave, ["rijbaan autosnelweg"] * len(pave), lv)}
    decks = lambda B: roads_where(B, lambda r: r["tags"].get("bridge") == "yes")
    exp = {"errors": {}, "region": region, "allow": ("slope", "rule", "swept"),
           "checks": [("the measured decks keep their height (not raised over the tram)",
                       lambda B, P: all(abs(float(np.median(r["h"])) - 1.5) < 0.5 for r in decks(B))),
                      ("the bridge is a deck from joint to joint (BGT deck pavement)",
                       lambda B, P: len(decks(B)) == 2 and all(r["built"][1:-1].all() for r in decks(B))),
                      ("the road below runs through on the cutting floor",
                       lambda B, P: abs(h_at(road(B, lo), 0, 0) + 6.0) < 0.4 and not road(B, lo)["elev"])]}
    return o, SynthTerrain(ground=ground, dsm_extra=lambda e, n: np.where(under(e, n), 1.5, 0.0)), exp


@minimap
def low_bridge_over_water():
    """A road bridge 1.6 m above a 40 m wide canal (Jessie's reports 2026-11-22_21-24-12 / 21-25-06: a low
    bridge drawn as a causeway without railings): the part over the water is a deck (ribbon with edges),
    the approaches lie on the ground."""
    o = Osm()
    o.way(line((-300, 0), (-30, 0)), highway="secondary", name="Brugweg")
    br = o.way(line((-30, 0), (-10, 0), (10, 0), (30, 0)), highway="secondary", name="Brugweg", bridge="yes", layer=1)
    o.way(line((30, 0), (300, 0)), highway="secondary", name="Brugweg")
    o.area([(-20, -300), (20, -300), (20, 300), (-20, 300)], natural="water", water="canal")

    def deck(e, n):          # the surface model sees the deck 0.6 m above the banks, over the water
        return np.where((np.abs(e) < 30) & (np.abs(n) < 5), 0.6, 0.0)
    exp = {"errors": {}, "checks": [
        ("the bridge is a deck over the water", lambda B, P: bool(
            road(B, br)["built"][np.abs(road(B, br)["c"][:, 0] - E0) < 20].all())),
        ("the approaches lie on the ground", lambda B, P: not any(
            r["elev"] for r in roads_where(B, lambda r: "bridge" not in r["tags"])))]}
    return o, SynthTerrain(ground=lambda e, n: np.full_like(e, 1.0), dsm_extra=deck), exp


@minimap
def tram_on_bridge():
    """A tram track on the same bridge as the road, crossing the road's centre line on the deck (whole-map run
    of 2026-12-11: 25 "road over railway: 0-1.5 m" clearance errors at Zaagmolenbrug, Mathenesserbrug ...):
    a track on the road's own layer is not a crossing below it."""
    o = Osm()
    o.way(line((-300, 0), (-30, 0)), highway="secondary", name="Brugweg")
    o.way(line((-30, 0), (-10, 0), (10, 0), (30, 0)), highway="secondary", name="Brugweg", bridge="yes", layer=1)
    o.way(line((30, 0), (300, 0)), highway="secondary", name="Brugweg")
    o.way(line((-300, 3), (-30, 3)), railway="tram")
    o.way(line((-30, 3), (-5, 2), (5, -2), (30, -3)), railway="tram", bridge="yes", layer=1)
    o.way(line((30, -3), (300, -3)), railway="tram")
    o.area([(-20, -300), (20, -300), (20, 300), (-20, 300)], natural="water", water="canal")

    def deck(e, n):
        return np.where((np.abs(e) < 30) & (np.abs(n) < 6), 0.6, 0.0)
    exp = {"errors": {}, "checks": [
        ("no clearance problem with the tram on the deck", lambda B, P: not any(p["kind"] == "clearance" for p in P)),
        ("the track on the deck is no level crossing", lambda B, P: not any(c[1] < 0 for c in B._crossings))]}
    return o, SynthTerrain(ground=lambda e, n: np.full_like(e, 1.0), dsm_extra=deck), exp


@minimap
def building_beside_road():
    """Buildings drawn into the road surface are trimmed back (the road wins at ground level); a
    skybridge (layer 1) over the street is lifted, not trimmed."""
    o = Osm()
    o.way(line((-300, 0), (300, 0)), highway="residential", name="Winkelstraat")
    o.area([(-40, 2), (-10, 2), (-10, 20), (-40, 20)], building="yes")          # 1-2 m into the street
    o.area([(20, -6), (30, -6), (30, 6), (20, 6)], building="yes", layer=1)       # skybridge across it
    exp = {"errors": {}, "checks": [
        ("no building on the road", lambda B, P: not any(p["kind"] == "building" for p in P)),
        ("skybridge kept and lifted >= 4 m over the street", lambda B, P: any(
            len(b) > 4 and float(b[3]) >= 4.0 and int(b[4][1]) & bm.R_LIFTED for b in B.R.buildings)),
        ("the building drawn into the street is trimmed to the kerb", lambda B, P: min(
            b[0].bounds[1] for b in B.R.buildings if b[0].bounds[0] < E0) - N0 >= 3.0)]}
    return o, SynthTerrain(), exp


@minimap
def editor_patches():
    """The map editor's patch types (data/map_patches.json, tools/map/patches.py): height points the height
    calculation holds, a stretch built as a bridge, a road moved sideways (the road ending on it follows), a
    removed building and a removed wall stretch."""
    o = Osm()
    w_h = o.way(line((-300, -60), (300, -60)), highway="residential", name="Hoogstraat")
    w_b = o.way(line((-300, 0), (300, 0)), highway="tertiary", name="Brugweg")
    w_m = o.way(line((-300, 60), (0, 60), (300, 60)), highway="residential", name="Schuifweg")
    o.way(line((0, 60), (0, 160)), highway="residential", name="Zijstraat")
    o.area([(-40, -54), (-10, -54), (-10, -40), (-40, -40)], building="yes")
    b_rm = o.nid
    o.area([(40, -54), (70, -54), (70, -40), (40, -40)], building="yes")
    P = {"ways": {w_h: {"heights": [[150, 1.0], [450, 1.0]]},
                  w_b: {"kind": [[250, 350, "bridge"]]},
                  w_m: {"move": [[100, 0], [200, 4], [400, 4], [500, 0]]}},
         "ignore": [], "terrain": [], "remove": [{"kind": "building", "id": b_rm}]}

    def heights_held(B, P_):
        r = road(B, w_h)
        s, h = np.asarray(r["s"]), np.asarray(r["h"])
        m = (s > 160) & (s < 440)
        return bool(m.any() and np.abs(h[m] - 1.0).max() < 0.1 and abs(h[0]) < 0.3)

    def bridge_piece(B, P_):
        ps = [r for r in B.R.roads if r["id"] == w_b]
        mid = [r for r in ps if r["tags"].get("bridge") == "yes"]
        return len(ps) == 3 and len(mid) == 1 and abs(mid[0]["line"].length - 100) < 1.0 \
            and abs(mid[0].get("s0", 0) - 250) < 1.0

    def moved(B, P_):
        r = road(B, w_m)
        z = road(B, lambda r: r["tags"].get("name") == "Zijstraat")
        co = np.asarray(r["line"].coords)
        y_at = lambda x: float(np.interp(E0 + x, co[:, 0], co[:, 1]))
        return abs(y_at(-100) - (N0 + 64)) < 0.3 and abs(y_at(0) - (N0 + 64)) < 0.3 \
            and abs(y_at(-280) - (N0 + 60)) < 0.3 and abs(z["line"].coords[0][1] - (N0 + 64)) < 0.01

    def building_gone(B, P_):
        xs = [b[0].centroid.x - E0 for b in B.R.buildings]
        return not any(-45 < x < -5 for x in xs) and any(35 < x < 75 for x in xs)

    def wall_cut(B, P_):
        import patches as pt
        iv = pt.subtract([(0.0, 1.0)], pt.cut_intervals([(5.0, 0.0, 2.0)], (0.0, 0.0), (10.0, 0.0)))
        return len(iv) == 2 and abs(iv[0][1] - 0.3) < 1e-6 and abs(iv[1][0] - 0.7) < 1e-6

    exp = {"errors": {}, "patches": P, "allow": ("slope", "bump"),
           "checks": [("height points held between 150 and 450 m", heights_held),
                      ("the patched stretch is its own bridge piece (100 m, starting at 250 m)", bridge_piece),
                      ("the moved road is 4 m to the left, the side road's end moved with it", moved),
                      ("the removed building is gone, the other one stays", building_gone),
                      ("a wall stretch inside a removal circle is cut out", wall_cut)]}
    return o, SynthTerrain(), exp


# ---------------------------------------------------------------- runner
@minimap
def signal_junction():
    """A dual carriageway with turn lanes crossing a two-way road at traffic lights: two OSM nodes, one
    junction box; the road graph (v4) marks both nodes with the box and carries the turn lanes."""
    o = Osm()
    main = dict(highway="primary", oneway="yes", name="Laan", maxspeed=50)
    o.way(line((-400, -6), (-90, -6)), lanes=2, **main)
    o.way(line((-90, -6), (0, -6)), lanes=3, turn__lanes="left|through|through;right", **main)
    o.way(line((0, -6), (400, -6)), lanes=2, **main)
    o.way(line((400, 6), (90, 6)), lanes=2, **main)
    o.way(line((90, 6), (0, 6)), lanes=3, turn__lanes="left|through|through;right", **main)
    o.way(line((0, 6), (-400, 6)), lanes=2, **main)
    o.way(line((0, -250), (0, -6), (0, 6), (0, 250)), highway="secondary", name="Dwarsweg", maxspeed=50)
    o.node((0, -6), highway="traffic_signals")
    o.node((0, 6), highway="traffic_signals")

    def graph_boxes(B, P):
        from road_graph import read
        G = read(B.roads_path)
        nb = G["node_box"]
        tl = [G["names"][i] for i in G["turn_f"]]
        return G["version"] >= 4 and int((nb >= 0).sum()) == 2 and len(set(nb[nb >= 0])) == 1 \
            and tl.count("left|through|through;right") == 2
    exp = {"errors": {},
           "checks": [("one junction box of two nodes", lambda B, P: len(B.jareas) == 1 and len(B.jareas[0]["members"]) == 2),
                      ("road graph: both nodes in the box, turn lanes kept", graph_boxes),
                      ("stop lines on the four approaches", lambda B, P: sum(
                          1 for s in B.sign_spots if s["kind"] == "signals") == 4),
                      ("lane arrows on both turn-lane approaches, every lane", approach_arrows),
                      ("lane lines solid before the stop line, dashed further back", approach_solid),
                      ("wear: one value per marking quad, worn paint and repair patches on this busy road", wear_ok)]}
    return o, SynthTerrain(), exp


def _turn_pieces(B):
    return [i for i, r in enumerate(B.R.roads) if r["tags"].get("turn:lanes") and r["tags"].get("name") == "Laan"]


def approach_arrows(B, P):
    """lanemarks.arrows: each of the 3 lanes of both approaches carries arrows (points in each lane's strip)."""
    import lanemarks
    ok = 0
    for i in _turn_pieces(B):
        r = B.R.roads[i]
        tris = []
        for chunks, metas in zip(B.marks_by_tile.values(), B.marks_meta.values()):
            for q, m in zip(chunks, metas):
                if m[0] == "arrow":
                    tris.append(np.asarray(q)[np.asarray(m[1]) == i])
        if not tris:
            return False
        cen = np.concatenate(tris)[:, :3, :2].mean(axis=1)
        k = len(r["c"]) // 2
        off = (cen - r["c"][k]) @ r["n"][k]                     # left of the drawing direction
        cols = lanemarks.lanes_in_travel(r, True)
        mids = (r["lb"][k][:-1] + r["lb"][k][1:]) / 2
        if all(np.any(np.abs(off - mids[c]) < 0.9) for c in cols):
            ok += 1
    return ok == 2


def wear_ok(B, P):
    import lanemarks
    paint, patch = [], 0
    for k, chunks in B.marks_by_tile.items():
        ws = B.marks_wear.get(k, [])
        if len(ws) != len(chunks):
            return False
        for q, w in zip(chunks, ws):
            if len(q) != len(w):
                return False
            w = np.asarray(w)
            patch += int((w < 0).sum())
            if (w >= 0).any():
                paint.append(lanemarks.paint_level(np.asarray(q)[w >= 0], w[w >= 0]))
    lv = np.concatenate(paint) if paint else np.zeros(0)
    return patch > 0 and len(set(lv.tolist())) >= 3


def approach_solid(B, P):
    import lanemarks
    for i in _turn_pieces(B):
        r = B.R.roads[i]
        m = lanemarks.solid_mask(B, r, i, B._approaches)
        st = [a for a in B._approaches.get(i, [])]
        if not st:
            return False
        s_stop = st[0][0]
        near = (r["s"] > s_stop - 25) & (r["s"] < s_stop - 2)
        far = r["s"] < s_stop - 40
        if not (m[near][:, 1:-1].all() and not m[far][:, 1:-1].any()):
            return False
    return True


@minimap
def double_left_turn():
    """Two dual carriageways crossing at traffic lights; the eastbound approach has two left-turn lanes
    (turn:lanes left|left|through|through). lanemarks.guides draws dashed guide lines through the box for the
    double left turn: three boundaries (left edge, divider, right edge) from the approach to the northbound exit."""
    o = Osm()
    ew = dict(highway="primary", oneway="yes", name="Oostweg", maxspeed=50)
    o.way(line((-400, -7), (-90, -7)), lanes=2, **ew)
    o.way(line((-90, -7), (-7, -7)), lanes=4, turn__lanes="left|left|through|through", **ew)
    o.way(line((-7, -7), (7, -7)), lanes=2, **ew)
    o.way(line((7, -7), (400, -7)), lanes=2, **ew)
    o.way(line((400, 7), (7, 7)), lanes=2, **ew)
    o.way(line((7, 7), (-7, 7)), lanes=2, **ew)
    o.way(line((-7, 7), (-400, 7)), lanes=2, **ew)
    ns = dict(highway="primary", oneway="yes", name="Noordweg", maxspeed=50)
    o.way(line((7, -400), (7, -7)), lanes=2, **ns)
    o.way(line((7, -7), (7, 7)), lanes=2, **ns)
    o.way(line((7, 7), (7, 400)), lanes=2, **ns)
    o.way(line((-7, 400), (-7, 7)), lanes=2, **ns)
    o.way(line((-7, 7), (-7, -7)), lanes=2, **ns)
    o.way(line((-7, -7), (-7, -400)), lanes=2, **ns)
    for x, y in ((-7, -7), (7, -7), (7, 7), (-7, 7)):
        o.node((x, y), highway="traffic_signals")

    def guide_lines(B, P):
        pts = []
        for chunks, metas in zip(B.marks_by_tile.values(), B.marks_meta.values()):
            for q, m in zip(chunks, metas):
                if m[0] == "guide":
                    pts.append(np.asarray(q)[:, :, :2].mean(axis=1))
        if not pts:
            return False
        p = np.concatenate(pts) - np.array([E0, N0])
        # inside the junction, between the approach (west) and the exit (north)
        return bool(len(p) >= 12 and (p[:, 0] > -40).all() and (p[:, 0] < 30).all() and (p[:, 1] > -20).all()
                    and (p[:, 1] < 45).all() and p[:, 1].max() > 5)
    def arrows_point_left(B, P):
        """The two left-turn lanes' arrows bend to the driver's left (north of the eastbound approach)."""
        import lanemarks
        sh = lanemarks.shape({"left"}, 5.0)
        x = np.asarray(sh.exterior.coords)[:, 0]
        return bool(x.max() > 0.6 and x.min() > -0.8)       # local x = left of the travel direction; inside the lane
    exp = {"errors": {}, "allow": ("swept",),
           "checks": [("guide lines for the double left turn, inside the junction", guide_lines),
                      ("left-turn arrows bend to the left", arrows_point_left)]}
    return o, SynthTerrain(), exp


@minimap
def trough_beside_street():
    """A tunnel approach with a street 9 m beside it at ground level: the approach is a concrete trough
    (retaining walls on both sides, rulebook earthworks.trough) and the street keeps its own height."""
    o = Osm()
    o.way(line((40, -500), (40, -60)), highway="primary", name="Tunnelweg")
    o.way(line((40, -60), (40, 60)), highway="primary", name="Tunnelweg", tunnel="yes", layer=-1)
    o.way(line((40, 60), (40, 500)), highway="primary", name="Tunnelweg")
    o.way(line((52, 62), (52, 400)), highway="residential", name="Kadestraat")
    o.area([(-400, -30), (400, -30), (400, 30), (-400, 30)], natural="water", water="canal")

    def street_flat(B, P):
        s = road(B, lambda r: r["cls"] == "residential")
        return float(np.abs(s["h"] - 1.0).max()) < 0.3 and not s["elev"]
    exp = {"errors": {},
           "checks": [("the tunnel approach is a walled trough (both sides)",
                       lambda B, P: B.earth_stats["trough_km"] > 0.5),
                      ("the street stays on the ground", street_flat),
                      ("the trough is a ground road (no ribbon)", lambda B, P: not any(
                          r["elev"] for r in roads_where(B, lambda r: r["cls"] == "primary" and "tunnel" not in r["tags"])))]}
    return o, SynthTerrain(ground=lambda e, n: np.full_like(e, 1.0)), exp


@minimap
def street_over_trough():
    """A street crossing a tunnel approach (open trough, ~5 m down) without a bridge tag or a shared
    node: two roads can't share the ground 2 m or more apart, so the street is a deck there and both
    keep their own height."""
    o = Osm()
    o.way(line((40, -500), (40, -60)), highway="primary", name="Tunnelweg")
    o.way(line((40, -60), (40, 60)), highway="primary", name="Tunnelweg", tunnel="yes", layer=-1)
    o.way(line((40, 60), (40, 500)), highway="primary", name="Tunnelweg")
    o.way(line((-200, 95), (300, 95)), highway="residential", name="Overstraat")
    o.area([(-400, -30), (400, -30), (400, 30), (-400, 30)], natural="water", water="canal")

    def deck_there(B, P):
        s = road(B, lambda r: r["cls"] == "residential")
        k = int(np.argmin(np.abs(s["c"][:, 0] - (E0 + 40))))
        tr = road(B, lambda r: r["cls"] == "primary" and "tunnel" not in r["tags"] and r["c"][:, 1].min() > N0)
        return bool(s["built"][k]) and not s["built"][0] and abs(s["h"][k] - 1.0) < 0.3 \
            and h_at(tr, 40, 95) < -2.0 and not tr["elev"]
    exp = {"errors": {}, "checks": [("the street is a deck over the trough, both keep their height", deck_there)]}
    return o, SynthTerrain(ground=lambda e, n: np.full_like(e, 1.0)), exp


@minimap
def equal_roads_blend():
    """The surface rule on two equal roads sharing ground 0.5 m apart in height (parallel carriageways,
    merges; given to surface.resolve directly, the generator itself keeps carriageways apart): one smooth
    surface between the two heights instead of a step where the owner changes."""
    o = Osm()
    o.way(line((-100, 0), (100, 0)), highway="residential", name="Straat")

    def blended(B, P):
        import shapely
        import surface
        mk = lambda y, h: dict(c=np.array([[0.0, y], [200.0, y]]), s=np.array([0.0, 200.0]), h=np.array([h, h]))
        roads = [mk(0.0, 0.0), mk(5.0, 0.5), mk(40.0, 3.0)]
        lines = np.array([shapely.LineString(r["c"]) for r in roads])
        polys = [l.buffer(4.5, cap_style="flat") for l in lines]
        pts = np.array([[100.0, y] for y in (0.0, 1.0, 2.5, 4.0, 5.0)])
        h, own = surface.resolve(roads, lines, np.array([5, 5, 5]), np.arange(3), polys, pts)
        return abs(h[2] - 0.25) < 0.02 and np.all(np.diff(h) > -1e-6) and np.abs(np.diff(h)).max() < 0.2 \
            and own[0] == 0 and own[4] == 1 and h[0] < 0.1 and h[4] > 0.4
    exp = {"errors": {}, "checks": [("shared ground is one smooth surface between the two heights", blended)]}
    return o, SynthTerrain(), exp


@minimap
def bgt_pavement():
    """The real pavement (BGT) lies 2 m beside the mapped centre line and is 6 m wide; the side street's
    is 4 m wide: centre lines move onto it, widths follow it, the drawn surface is the pavement."""
    from shapely import box
    o = Osm()
    o.way(line((-300, 0), (0, 0), (300, 0)), highway="tertiary", name="Hoofdweg")
    o.way(line((0, 0), (0, -250)), highway="residential", name="Zijstraat")
    pave = [box(E0 - 320, N0 - 1.0, E0 + 320, N0 + 5.0), box(E0 - 1.0, N0 - 260, E0 + 3.0, N0 - 1.0)]

    def region(R):
        R.bgt = {"decks": [], "deck_meta": [], "piers": [], "abutments": [],
                 "roads": (pave, ["rijbaan lokale weg"] * 2, [0, 0])}

    def main_on_pavement(B, P):
        r = road(B, lambda r: r["tags"].get("name") == "Hoofdweg")
        mid = r["c"][len(r["c"]) // 4: -len(r["c"]) // 4]
        return abs(float(np.mean(mid[:, 1])) - (N0 + 2.0)) < 0.3 and 5.5 < r["width"] < 6.5

    def surface_is_pavement(B, P):
        from shapely import union_all
        U = union_all(pave).buffer(0.2)
        for i, r in enumerate(B.R.roads):
            if not r.get("bgt_surf") or B.road_polys[i].difference(U).area > 6.0:
                return False
        return abs(union_all(B.road_polys).area - union_all(pave).area) < 0.05 * union_all(pave).area
    exp = {"errors": {}, "region": region,
           "checks": [("centre line on the real pavement, real width", main_on_pavement),
                      ("drawn road surface = the real pavement", surface_is_pavement),
                      ("side street 4 m wide", lambda B, P: 3.6 < road(B, lambda r: r["tags"].get("name") == "Zijstraat")["width"] < 4.4)]}
    return o, SynthTerrain(), exp


@minimap
def bgt_deck():
    """The viaduct again, now with the real pavement (BGT): the ground carriageways on level 0, the decks on
    level 1 (over the road below, also level 0), everything 1.5 m north of the mapped lines, 8.4 m wide, with
    skew bridge joints. The deck pieces are fitted like the ground pieces (same shift, real edges), the
    pavement of the road below is not mistaken for the deck's, and the pieces meet without a sideways jog."""
    from shapely import Polygon, box
    o, T, exp = _viaduct(True)
    pave, lv = [box(E0 - 4.0, N0 - 520, E0 + 4.0, N0 + 520)], [0]
    for yc in (-3.0, 6.0):
        a, b = yc - 4.2, yc + 4.2
        xs = [(-720, -720), (-66, -54), (54, 66), (720, 720)]          # (x at the south edge, x at the north edge)
        for k in range(3):
            (x0s, x0n), (x1s, x1n) = xs[k], xs[k + 1]
            pave.append(Polygon([(E0 + x0s, N0 + a), (E0 + x1s, N0 + a), (E0 + x1n, N0 + b), (E0 + x0n, N0 + b)]))
            lv.append(1 if k == 1 else 0)

    def region(R):
        R.bgt = {"decks": [], "deck_meta": [], "piers": [], "abutments": [],
                 "roads": (pave, ["rijbaan autosnelweg"] * len(pave), lv)}

    def decks_fitted(B, P):
        ds = roads_where(B, lambda r: r["tags"].get("bridge") == "yes")
        for r in ds:
            if "bgt_lr" not in r or (r["bgt_lev"] == 1).mean() < 0.8:
                return False
            w = r["bgt_lr"][0] + r["bgt_lr"][1]
            yc = -3.0 if r["c"][0][1] < N0 + 1.0 else 6.0
            if np.abs(w - 8.4).max() > 0.6:              # (also at the skew joints: the chord runs on into level 0)
                return False
            mid = r["c"][len(r["c"]) // 2]
            if abs(mid[1] - (N0 + yc)) > 2.0:
                return False
        return len(ds) == 2

    def no_jog(B, P):
        ends = {}
        for r in roads_where(B, lambda r: r["cls"] == "motorway"):
            for p_, q_ in ((r["line"].coords[0], r["c"][0]), (r["line"].coords[-1], r["c"][-1])):
                ends.setdefault((round(p_[0], 1), round(p_[1], 1)), []).append(q_)
        return all(np.ptp(np.array(v), axis=0).max() < 0.16 for v in ends.values() if len(v) > 1)
    exp = dict(exp, region=region)
    exp["checks"] = [exp["checks"][0], exp["checks"][2],
                     ("deck pieces fitted to the level-1 pavement, full width at the skew joints", decks_fitted),
                     ("deck and ground pieces meet without a sideways jog", no_jog)]
    return o, T, exp


@minimap
def bgt_narrowing():
    """The real pavement (BGT) of a two-way main street is 7 m wide but narrows to 5 m over 40 m (a
    pinch point). The edge lines follow the real kerb there (they ran straight on at the mapped width,
    0.7 m beside the pavement: "edge line off the pavement" on the trial map)."""
    from shapely import box, union_all, points, contains_xy
    o = Osm()
    o.way(line((-300, 0), (300, 0)), highway="secondary", name="Hoofdweg")
    pave = [box(E0 - 320, N0 - 3.5, E0 - 20, N0 + 3.5), box(E0 - 20, N0 - 2.5, E0 + 20, N0 + 2.5),
            box(E0 + 20, N0 - 3.5, E0 + 320, N0 + 3.5)]

    def region(R):
        R.bgt = {"decks": [], "deck_meta": [], "piers": [], "abutments": [],
                 "roads": (pave, ["rijbaan lokale weg"] * 3, [0, 0, 0])}

    def edges_on_pavement(B, P):
        i = next(k for k, r in enumerate(B.R.roads) if r["tags"].get("name") == "Hoofdweg")
        U = union_all(pave)
        n = 0
        for chunks, metas in zip(B.marks_by_tile.values(), B.marks_meta.values()):
            for q, m in zip(chunks, metas):
                if m[0] != "line" or m[1] != i:
                    continue
                cen = np.asarray(q)[:, :, :2].mean(axis=1)[np.asarray(m[2], bool)]
                cen = cen[np.abs(cen[:, 0] - E0) < 15]          # (the pinch itself)
                n += len(cen)
                if len(cen) and not contains_xy(U.buffer(-0.1), cen[:, 0], cen[:, 1]).all():
                    return False
        return n > 0
    exp = {"errors": {}, "region": region, "allow": ("rule", "swept"),
           "checks": [("edge lines stay on the real pavement through the pinch", edges_on_pavement)]}
    return o, SynthTerrain(), exp


@minimap
def bgt_loose_strip():
    """Pavement the BGT has beside a road but no road claims (a paved median, a bay, the wider real
    carriageway): it belongs to the road right beside it. Here a 600 m strip lies along the low main road
    and reaches, through a short spur at its far end, a street on a 3 m high dike 26 m away. The strip must
    be drawn at the main road's height (it used to take the dike street's: a 3 m ridge along the lanes)."""
    from shapely import box, union_all, Point
    o = Osm()
    o.way(line((-300, 0), (300, 0)), highway="tertiary", name="Hoofdweg")
    o.way(line((-300, 30), (300, 30)), highway="residential", name="Dijkstraat")
    strip = union_all([box(E0 - 300, N0 + 3.1, E0 + 300, N0 + 6.5), box(E0 + 250, N0 + 6.5, E0 + 254, N0 + 27.5)])
    pave = [box(E0 - 320, N0 - 3.0, E0 + 320, N0 + 3.0), box(E0 - 320, N0 + 27.3, E0 + 320, N0 + 32.7), strip]

    def region(R):
        R.bgt = {"decks": [], "deck_meta": [], "piers": [], "abutments": [],
                 "roads": (pave, ["rijbaan lokale weg"] * 3, [0, 0, 0])}

    def strip_with_its_road(B, P):
        main = next(i for i, r in enumerate(B.R.roads) if r["tags"].get("name") == "Hoofdweg")
        dike = next(i for i, r in enumerate(B.R.roads) if r["tags"].get("name") == "Dijkstraat")
        pts = [Point(E0 + x, N0 + 5.0) for x in (-250, -100, 0, 100, 200)]
        return all(B.road_polys[main].contains(q) and not B.road_polys[dike].contains(q) for q in pts) \
            and B.R.roads[dike]["h"].min() > 2.0 and abs(float(np.mean(B.R.roads[main]["h"]))) < 0.5
    exp = {"errors": {}, "region": region, "allow": ("surface", "swept", "marking", "rule", "slope", "bump"),
           "checks": [("the loose strip belongs to the road beside it", strip_with_its_road)]}
    return o, SynthTerrain(ground=lambda e, n: np.where(np.abs(n - 30.0) < 8.0, 3.0, 0.0)), exp


@minimap
def cliff_between_levels():
    """A street on a 1.5 m dike whose real pavement lies edge to edge with the pavement of the road at its
    foot (only a wall between them in reality). One-coloured road surfaces are drawn as one polygon, so the
    low road's triangles climbed onto the dike street ("terrain through the road"). A thin strip along the
    contact is drawn on its own: the two road surfaces no longer touch, each keeps its height to its edge."""
    from shapely import box, Point
    o = Osm()
    o.way(line((-300, 0), (300, 0)), highway="residential", name="Laagweg")
    o.way(line((-300, 8), (300, 8)), highway="residential", name="Dijkweg")
    pave = [box(E0 - 320, N0 - 3.0, E0 + 320, N0 + 3.5), box(E0 - 320, N0 + 3.5, E0 + 320, N0 + 11.0)]

    def region(R):
        R.bgt = {"decks": [], "deck_meta": [], "piers": [], "abutments": [],
                 "roads": (pave, ["rijbaan lokale weg"] * 2, [0, 0])}

    def face_between(B, P):
        import shapely
        gi, cp = B._last_cover
        lo = next(k for k, i in enumerate(gi) if B.R.roads[i]["tags"].get("name") == "Laagweg")
        hi = next(k for k, i in enumerate(gi) if B.R.roads[i]["tags"].get("name") == "Dijkweg")
        cl = B._cliff
        mid = box(E0 + 20, N0 - 20, E0 + 250, N0 + 30)          # (inside the one tile that is built)
        a, b = cp[lo].intersection(mid), cp[hi].intersection(mid)
        y_lo, y_hi = a.bounds[3], b.bounds[1]              # top of the low surface, foot of the high one
        return cl is not None and y_hi - y_lo > 0.15 and cl.contains(Point(E0 + 50, (y_lo + y_hi) / 2)) \
            and a.contains(Point(E0 + 50, N0 + 2.0)) and b.contains(Point(E0 + 50, N0 + 7.0)) \
            and B.R.roads[gi[hi]]["h"].min() > 1.2 and abs(B.R.roads[gi[lo]]["h"]).max() < 0.3
    exp = {"errors": {}, "region": region, "allow": ("surface", "swept", "marking", "rule", "slope", "bump"),
           "checks": [("a thin face separates the two road surfaces, each keeps its level", face_between)]}
    return o, SynthTerrain(ground=lambda e, n: np.where(n > 4.5, 1.5, 0.0)), exp


def run(name, keep=None):
    o, T, exp = MAPS[name]()
    tmp = keep or tempfile.mkdtemp(prefix=f"minimap_{name}_")
    os.makedirs(tmp, exist_ok=True)
    src = os.path.join(tmp, name + ".ndjson.gz")
    o.write(src)
    t0 = time.time()
    import contextlib
    import io
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        R = bm.load_region(src)
        R.patches = {"ways": {}, "ignore": [], "terrain": [], "remove": []}
        if "patches" in exp:
            import patches as _pt
            R.patches = exp["patches"]
            _pt.apply_ways(R, R.patches, bm.road_geometry)
        if "region" in exp:
            exp["region"](R)                    # extra inputs (BGT pavement, ...)
        B = bm.Builder(R, T)
        ppath = os.path.join(tmp, name + ".problems.json")
        checks.run(B, ppath)
        tx, ty = bm.tile_of(E0, N0)
        bm._B = B
        B.keep_cover = True
        B.build_tile(tx, ty)                    # one tile: catches crashes in the mesh stage
        from road_graph import export as export_roads
        export_roads(B, os.path.join(tmp, name + ".roads"), tx * bm.TILE, ty * bm.TILE)
        B.roads_path = os.path.join(tmp, name + ".roads")
        import editdata
        editdata.export(B, os.path.join(tmp, name + ".edit"), tx * bm.TILE, ty * bm.TILE)
        editdata.read(os.path.join(tmp, name + ".edit"))
    with open(os.path.join(tmp, name + ".log"), "w") as f:
        f.write(log.getvalue())
    P = json.load(open(ppath))["problems"]
    fails = []
    errs = {}
    for p in P:
        if p["sev"] == "error":
            errs[p["kind"]] = errs.get(p["kind"], 0) + 1
    for k, n in errs.items():
        if n > exp["errors"].get(k, 0):
            first = next(p for p in P if p["kind"] == k and p["sev"] == "error")
            fails.append(f"{n} {k} error(s), allowed {exp['errors'].get(k, 0)}: {first['msg']} "
                         f"@ {first['e'] - E0:.0f},{first['n'] - N0:.0f}")
    for desc, fn in exp["checks"]:
        try:
            ok = fn(B, P)
        except Exception as ex:                  # noqa: BLE001
            ok = False
            desc += f" ({type(ex).__name__}: {ex})"
        if not ok:
            fails.append(desc)
    return fails, time.time() - t0, tmp


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    keep = sys.argv[sys.argv.index("--keep") + 1] if "--keep" in sys.argv else None
    if keep in args:
        args.remove(keep)
    if "--list" in sys.argv:
        for k, f in MAPS.items():
            print(f"{k:24s} {f.__doc__.strip().splitlines()[0]}")
        return 0
    names = args or list(MAPS)
    bad = 0
    for n in names:
        try:
            fails, dt, where = run(n, os.path.join(keep, n) if keep else None)
        except Exception:                        # noqa: BLE001
            print(f"CRASH {n}\n{traceback.format_exc()}")
            bad += 1
            continue
        print(f"{'ok  ' if not fails else 'FAIL'} {n:24s} {dt:5.1f}s" + ("" if not fails else "  (" + where + ")"))
        for f in fails:
            print(f"       - {f}")
        bad += bool(fails)
    print(f"RESULT {'ok' if not bad else 'FAIL'} {len(names) - bad} of {len(names)} maps")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
