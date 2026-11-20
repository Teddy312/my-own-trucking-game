"""
Company yards: for every company in data/companies.json a flat, paved yard with a warehouse
and loading docks is carved into the map next to a truck-legal road.

Placement (automatic, unless the company has a "yard" entry with e, n, heading_deg):
  candidate spots every 10 m along at-grade, truck-legal roads of the main network within
  500 m of the company point, on both sides of the road. The yard (W x D) starts GAP metres
  beyond the road edge, the warehouse (WAREHOUSE_D deep) stands behind it. A spot is rejected
  when it touches another drivable road, a rail line, water, an elevated road or another yard,
  or when the ground there is far from the road height. The cheapest spot wins:
  distance to the company point + area of buildings that have to make way.

Effects on the map: buildings and trees inside the yard are removed, the yard is paved and
flat at the road height where the entrance meets the road (terrain blends back over BLEND m),
and the warehouse is added as a building. The game gets each yard's frame in the manifest
("yards") and builds the dock doors, bay markings and parked trailers itself.
Yard frame: origin = middle of the yard's front edge, u = along the road, v = into the yard.
"""
import math

import numpy as np
import shapely
from shapely import LineString, Polygon

YARD_W = 72.0          # along the road
YARD_D = 56.0          # from the front edge to the warehouse wall
WAREHOUSE_D = 24.0
WAREHOUSE_H = 10.0
ENTRY_W = 16.0         # driveway from the road into the yard
GAP = 4.0              # road edge -> yard front edge
BLEND = 15.0           # terrain blends from the yard height back to the ground over this width
SEARCH = 500.0
ENTRY_CLASSES = {"primary", "secondary", "tertiary", "unclassified", "service", "road", "residential",
                 "primary_link", "secondary_link", "tertiary_link"}
C_YARD = (0.62, 0.61, 0.58, 1.0)
C_WAREHOUSE = (0.74, 0.76, 0.78, 1.0)


def main_network(B, drivable, truck_allowed):
    """Road indices that belong to the largest connected truck network (as in road_graph)."""
    roads = B.R.roads
    sel = [i for i, r in enumerate(roads) if r["cls"] in drivable and len(r["c"]) >= 2 and truck_allowed(r["tags"])]
    key = lambda p: (round(p[0], 2), round(p[1], 2))
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for i in sel:
        co = roads[i]["line"].coords
        a = find(("r", i))
        for p in co:
            b = find(key(p))
            if a != b:
                parent[b] = a
    roots = {i: find(("r", i)) for i in sel}
    count = {}
    for r in roots.values():
        count[r] = count.get(r, 0) + 1
    big = max(count, key=count.get) if count else None
    return {i for i, r in roots.items() if r == big}


def _frame_polys(o, u, v, half_road):
    """Polygons of one candidate yard: (yard incl. driveway, yard core, warehouse, full)."""
    def rect(u0, u1, v0, v1):
        return Polygon([o + u * u0 + v * v0, o + u * u1 + v * v0, o + u * u1 + v * v1, o + u * u0 + v * v1])
    core = rect(-YARD_W / 2, YARD_W / 2, 0.0, YARD_D)
    drive = rect(-ENTRY_W / 2, ENTRY_W / 2, -(GAP + 0.6), 0.5)
    wh = rect(-YARD_W / 2, YARD_W / 2, YARD_D, YARD_D + WAREHOUSE_D)
    yard = shapely.union(core, drive)
    full = rect(-YARD_W / 2, YARD_W / 2, -GAP + 0.5, YARD_D + WAREHOUSE_D)
    return yard, core, wh, full


def place_yards(B, companies, connected, road_class):
    """Returns a list of yard dicts (see module docstring)."""
    roads = B.R.roads
    T = B.T
    entry = [i for i in connected if roads[i]["cls"] in ENTRY_CLASSES and not roads[i]["elev"]
             and roads[i].get("H", 0) == 0 and len(roads[i]["c"]) >= 2 and len(roads[i]["s"]) >= 2]
    entry_lines = [LineString(np.asarray(roads[i]["c"])[:, :2]) for i in entry]
    entry_tree = shapely.STRtree(entry_lines)
    # obstacles: other drivable roads, any elevated road, rails, water
    obst = []
    obst_road = []
    for i, r in enumerate(roads):
        # private / unconnected service roads inside a site may be paved over
        if r["elev"] or r.get("H", 0) != 0 or (road_class(r["cls"]) != "path" and i in connected):
            obst.append(B.road_polys[i])
            obst_road.append(i)
    n_roads = len(obst)
    obst += list(B.rail_polys) + list(B.water_geoms)
    obst_tree = shapely.STRtree(obst)
    bld_polys = [b[0] for b in B.R.buildings]
    bld_tree = shapely.STRtree(bld_polys) if bld_polys else None
    yards = []
    for c in companies:
        fixed = c.get("yard")
        best = None
        cp = np.array([c["e"], c["n"]], float)
        if fixed:
            hd = math.radians(fixed.get("heading_deg", 0.0))
            v = np.array([math.sin(hd), math.cos(hd)])
            u = np.array([v[1], -v[0]])
            o = np.array([fixed["e"], fixed["n"]], float)
            h = float(fixed.get("h", T.raster(np.array([o[0]]), np.array([o[1]]))[0]))
            best = (0.0, o, u, v, h, None)
        else:
            near = entry_tree.query(shapely.Point(cp).buffer(SEARCH), predicate="intersects")
            for k in near:
                i = entry[k]
                r = roads[i]
                c2 = np.asarray(r["c"])[:, :2]
                s = r["s"]
                L = s[-1]
                half = r["width"] / 2.0
                for d in np.arange(25.0, L - 25.0, 10.0):
                    p = np.array([np.interp(d, s, c2[:, 0]), np.interp(d, s, c2[:, 1])])
                    p2 = np.array([np.interp(d + 2, s, c2[:, 0]), np.interp(d + 2, s, c2[:, 1])])
                    t = p2 - p
                    nt = np.hypot(*t)
                    if nt < 1e-6:
                        continue
                    t /= nt
                    hr = float(np.interp(d, s, r["h"]))
                    for side in (1.0, -1.0):
                        v = np.array([-t[1], t[0]]) * side
                        u = np.array([v[1], -v[0]])
                        o = p + v * (half + GAP)
                        yard, core, wh, full = _frame_polys(o, u, v, half)
                        dist = float(np.hypot(*(o + v * YARD_D / 2 - cp)))
                        if dist > SEARCH:
                            continue
                        cost = dist
                        if best is not None and cost >= best[0]:
                            continue
                        hits = obst_tree.query(full.buffer(1.0), predicate="intersects")
                        bad = False
                        for j in hits:
                            if j < n_roads and obst_road[j] == i:
                                # our own road: only the driveway may touch it
                                if obst[j].intersects(full.buffer(-1.0)):
                                    bad = True
                                    break
                                continue
                            bad = True
                            break
                        if bad or any(y["full"].buffer(5.0).intersects(full) for y in yards):
                            continue
                        # ground close to the road height (no yards up a dike or down a ditch)
                        gx, gy = np.meshgrid(np.linspace(-0.45, 0.45, 5), np.linspace(0.1, 0.95, 5))
                        pts = o + np.outer(gx.ravel() * YARD_W, u) + np.outer(gy.ravel() * (YARD_D + WAREHOUSE_D), v)
                        hg = T.raster(pts[:, 0], pts[:, 1])
                        if np.abs(np.median(hg) - hr) > 2.0 or np.ptp(hg) > 4.0:
                            continue
                        if bld_tree is not None:
                            bi = bld_tree.query(full, predicate="intersects")
                            cost += sum(bld_polys[b].intersection(full).area for b in bi) * 0.05
                        if best is None or cost < best[0]:
                            best = (cost, o, u, v, hr, i)
        if best is None:
            print(f"  yard: no room found near {c['id']}", flush=True)
            continue
        _, o, u, v, h, ri = best
        yard, core, wh, full = _frame_polys(o, u, v, 0.0)
        yards.append({"id": c["id"], "o": o, "u": u, "v": v, "h": h, "road": ri,
                      "yard": yard, "core": core, "warehouse": wh, "full": full})
        print(f"  yard {c['id']}: {np.hypot(*(o - cp)):.0f} m from the company point, h {h:.2f}", flush=True)
    return yards


def apply_yards(B, yards, tile_of):
    """Carve the yards into the prepared builder (buildings, trees, cover, heights)."""
    if not yards:
        B.yards = []
        return
    clear = shapely.union_all([y["full"].buffer(3.0) for y in yards])
    shapely.prepare(clear)
    # buildings: drop the ones in the way, add the warehouses
    removed = 0
    for key in list(B.bld_by_tile.keys()):
        keep = [b for b in B.bld_by_tile[key] if not clear.intersects(b[0])]
        removed += len(B.bld_by_tile[key]) - len(keep)
        B.bld_by_tile[key] = keep
    for y in yards:
        wh = shapely.orient_polygons(y["warehouse"])
        c = wh.centroid
        rect = np.asarray(wh.minimum_rotated_rectangle.exterior.coords)[:4]
        e1, e2 = rect[1] - rect[0], rect[2] - rect[1]
        ax = e1 if np.hypot(*e1) >= np.hypot(*e2) else e2
        style = (3, 0, 3, 0.0, c.x, c.y, max(np.hypot(*e1), np.hypot(*e2)) / 2,
                 min(np.hypot(*e1), np.hypot(*e2)) / 2, float(np.arctan2(ax[1], ax[0])))   # industrial, flat
        B.bld_by_tile[tile_of(c.x, c.y)].append((wh, y["h"] + WAREHOUSE_H, C_WAREHOUSE, y["h"] - 0.5, style))
    # trees
    B.R.trees_src = [g.difference(clear) for g in B.R.trees_src]
    B.R.trees_src = [g for g in B.R.trees_src if not g.is_empty]
    B.trees_tree = shapely.STRtree(B.R.trees_src) if B.R.trees_src else None
    # paved cover (drawn before roads, see Builder.build_tile)
    polys = [y["yard"] for y in yards]
    B.R.landuse["yard"] = polys
    B.lu_trees["yard"] = (polys, shapely.STRtree(polys))
    B.yards = [{"poly": y["yard"].union(y["warehouse"]), "h": y["h"]} for y in yards]
    print(f"  yards: {len(yards)} carved, {removed} buildings removed", flush=True)


def yard_heights(yards, pts, h, on_road):
    """Flatten the terrain inside yards and blend it back outside (not on roads)."""
    if not yards or not len(pts):
        return
    pp = shapely.points(pts)
    for y in yards:
        poly = y["poly"]
        near = shapely.dwithin(poly, pp, BLEND)
        if not near.any():
            continue
        idx = np.nonzero(near)[0]
        d = shapely.distance(poly, pp[idx])
        inside = d <= 1e-6
        h[idx[inside]] = y["h"]
        out = idx[~inside & ~on_road[idx]]
        if len(out):
            f = np.clip(shapely.distance(poly, pp[out]) / BLEND, 0.0, 1.0)
            f = f * f * (3 - 2 * f)
            h[out] = y["h"] + (h[out] - y["h"]) * f


def manifest_entries(yards):
    out = []
    for y in yards:
        o, u, v = y["o"], y["u"], y["v"]
        out.append({"id": y["id"], "e": round(float(o[0]), 2), "n": round(float(o[1]), 2), "h": round(float(y["h"]), 2),
                    "u": [round(float(u[0]), 5), round(float(u[1]), 5)], "v": [round(float(v[0]), 5), round(float(v[1]), 5)],
                    "w": YARD_W, "d": YARD_D, "warehouse_d": WAREHOUSE_D, "warehouse_h": WAREHOUSE_H})
    return out
