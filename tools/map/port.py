"""
Places the port + industry kit (data/port_kit.json, models from tools/models/build_port.py) from OSM:

  man_made=crane (crane:type=gantry_crane areas / points)
     near a big water area (quay within 45 m)  -> ship-to-shore crane on the quay (edge frame, X = out
                                                  to the water), grouped cranes along one quay get a moored
                                                  container ship
     inland                                    -> stacking crane (span = the area's short side, 20-40 m)
                                                  with a block of containers under it
  man_made=chimney (points / areas)            -> chimney (height=* or 100 m)
  man_made=flare                               -> flare stack (height=* or 90 m)

Instances go to B.kit_by_tile like tools/map/infra.py (tile section 11; container bodies carry a colour).
"""
import math
import random

import numpy as np
import shapely
from shapely import Point, Polygon

import drivespace
import infra
import report

QUAY_DIST = 45.0
BIG_WATER = 20000.0


def _ground(B, e, n):
    return float(B.T.raster(np.array([e]), np.array([n]))[0])


def _colour(rng, K):
    cols = K["container_colours"]
    names = list(cols)
    w = np.array([cols[c]["weight"] for c in names], float)
    c = cols[names[rng.choice(len(names), p=w / w.sum())]]["rgb"]
    j = rng.uniform(-0.04, 0.04)
    return tuple(min(1.0, max(0.0, v + j)) for v in c)


def _rect(poly):
    rc = np.asarray(poly.minimum_rotated_rectangle.exterior.coords)[:4]
    e1, e2 = rc[1] - rc[0], rc[2] - rc[1]
    l1, l2 = float(np.hypot(*e1)), float(np.hypot(*e2))
    if l1 >= l2:
        return rc.mean(axis=0), e1 / max(l1, 1e-9), l1, l2
    return rc.mean(axis=0), e2 / max(l2, 1e-9), l2, l1


def build(B):
    R = B.R
    feats = getattr(R, "features", [])
    if not feats:
        return
    K = infra.kit("port_kit")
    rng = np.random.default_rng(12345)
    big = [k for k, g in enumerate(B.water_geoms) if g.area > BIG_WATER]
    wtree = shapely.STRtree([B.water_geoms[k] for k in big]) if big else None
    bpolys = np.array([b[0] for b in R.buildings], dtype=object)
    btree = shapely.STRtree(bpolys) if len(bpolys) else None
    out_by = B.kit_by_tile
    from build_map import tile_of
    ds = drivespace.get(B)

    def in_road(pts, r, y0, h, service=True):
        """True when any of the points (+ r) meets a motor road's drive space between y0 and y0 + h
        (service=False: terminal service ways don't count - OSM draws them loosely under the cranes)."""
        g = shapely.buffer(shapely.points(np.asarray(pts, float).reshape(-1, 2)), r, quad_segs=2)
        rj = ds.clash_many(g, y0, y0 + h, kinds=(drivespace.MOTOR,))[1]
        return any(service or B.R.roads[j]["cls"] != "service" for j in rj)
    stats = {"sts": 0, "stacking": 0, "containers": 0, "ships": 0, "chimneys": 0, "flares": 0}
    sts = []          # (origin e, n, y, out (2,), along (2,), water level)

    def put(name, base, ax, az, x, y, z, yaw, s=(1, 1, 1), colour=None):
        tmp = []
        infra._place(tmp, name, base, ax, az, x, y, z, yaw, s, colour)
        for inst in tmp:
            out_by[tile_of(inst[1], inst[2])].append(inst)

    for f in feats:
        kind, g, t = f["kind"], f["geom"], f["tags"]
        c = g.centroid
        if kind == "crane":
            if t.get("crane:type") not in (None, "gantry_crane", "portal_crane"):
                report.skip("port cranes", "crane:type " + str(t.get("crane:type")) + " (no kit part)", (c.x, c.y))
                continue
            near = None
            if wtree is not None:
                wi = wtree.query(c, predicate="dwithin", distance=QUAY_DIST)
                best = None
                from shapely.ops import nearest_points
                for w in wi:
                    wg = B.water_geoms[big[w]]
                    q = nearest_points(c, wg.boundary)[1]
                    d = c.distance(q)
                    if best is None or d < best[0]:
                        best = (d, q, big[w])
                near = best
            if near is not None:
                # ship-to-shore crane: origin on the waterside rail, 3 m in from the quay edge
                _, q, wk = near
                out = np.array([q.x - c.x, q.y - c.y])
                if np.hypot(*out) < 1.0:
                    report.skip("port cranes", "on the quay edge (no direction to the water)", (c.x, c.y))
                    continue
                out = out / np.hypot(*out)
                along = np.array([out[1], -out[0]])            # edge frame: Z = X x Y
                p = np.array([q.x, q.y]) - out * 3.0
                y = _ground(B, *p)
                lv = float(np.asarray(B.water_level)[wk])
                if in_road([p, p - out * 30.48], 1.5, y, 12.0, service=False):
                    drivespace.count("port cranes", "dropped")
                    continue
                sts.append((p, y, out, along, lv))
                base = np.array([p[0], p[1], y])
                yaw = infra.yaw_of(along)
                t_ = float(rng.uniform(-30.0, 55.0))
                s_ = float(rng.uniform(14.0, 38.0))
                for node in ("Portal", "Girder", "Boom", "Apex", "Forestays", "MachineHouse"):
                    put(f"sts_crane/{node}", base, out, along, 0, 0, 0, yaw)
                put("sts_crane/Trolley", base, out, along, t_, 0, 0, yaw)
                put("sts_crane/Ropes", base, out, along, t_, 45.4, 0, yaw, (1, 45.4 - s_, 1))
                put("sts_crane/Spreader", base, out, along, t_, s_, 0, yaw)
                stats["sts"] += 1
                continue
            # stacking crane over a container block
            if g.geom_type in ("Polygon", "MultiPolygon") and g.area > 50:
                cen, az, L, W = _rect(g)
            else:
                cen, az, L, W = np.array([c.x, c.y]), np.array([1.0, 0.0]), 15.0, 26.0
            S = float(np.clip(W, 20.0, 40.0))
            ax = np.array([-az[1], az[0]])
            y = _ground(B, *cen)
            base = np.array([cen[0], cen[1], y])
            yaw = infra.yaw_of(az)
            if in_road([cen + ax * S / 2, cen - ax * S / 2], 1.5, y, 12.0, service=False):
                drivespace.count("port cranes", "dropped")
                continue
            for sx in (S / 2, -S / 2):
                put("stacking_crane/Leg", base, ax, az, sx, 0, 0, yaw)
                put("stacking_crane/RailBogies", base, ax, az, sx, 0, 0, yaw)
            put("stacking_crane/Girder", base, ax, az, 0, 0, 0, yaw, (S / 30.0, 1, 1))
            put("stacking_crane/EHouse", base, ax, az, -S / 2, 0, 0, yaw)
            t_ = float(rng.uniform(-S / 2 + 3, S / 2 - 3))
            s_ = float(rng.uniform(6.0, 16.0))
            put("stacking_crane/Trolley", base, ax, az, t_, 0, 0, yaw)
            put("stacking_crane/Ropes", base, ax, az, t_, 20.4, 0, yaw, (1, 20.4 - s_, 1))
            put("stacking_crane/Spreader", base, ax, az, t_, s_, 0, yaw)
            stats["stacking"] += 1
            # the block: rows across the span, 40 ft bays along the rails (+- 32 m around the crane)
            rows = int((S - 4.5) / 2.788)
            d40 = K["parts"]["container_40"]["dims"]
            x0 = -(rows - 1) * d40["row_pitch_x"] / 2
            for bz in np.arange(-32.0, 32.1, d40["bay_pitch_z"]):
                pts = [cen + ax * (x0 + r * d40["row_pitch_x"]) + az * bz for r in range(rows)]
                pp = shapely.points(np.array(pts))
                bad = set(B.road_tree.query(pp, predicate="within")[0].tolist())
                if btree is not None:
                    bad |= set(btree.query(pp, predicate="within")[0].tolist())
                for r, pt in enumerate(pts):
                    if r in bad or rng.random() < 0.08:
                        continue
                    tiers = int(rng.choice([1, 2, 3, 4, 4, 5]))
                    yy = _ground(B, *pt)
                    foot = shapely.buffer(Polygon([pt + ax * 1.22 + az * 6.1, pt - ax * 1.22 + az * 6.1,
                                                   pt - ax * 1.22 - az * 6.1, pt + ax * 1.22 - az * 6.1]), 0.3)
                    if ds.clash(foot, yy, yy + tiers * 2.6, kinds=(drivespace.MOTOR,)):
                        drivespace.count("containers", "dropped")
                        continue
                    b2 = np.array([pt[0], pt[1], yy])
                    for tier in range(tiers):
                        hc = 1.118 if rng.random() < 0.33 else 1.0
                        col = _colour(rng, K)
                        put("container_40/Body", b2, ax, az, 0, tier * 2.591, 0, yaw, (1, hc, 1), col)
                        put("container_40/Fixed", b2, ax, az, 0, tier * 2.591, 0, yaw, (1, hc, 1))
                        stats["containers"] += 1
        elif kind == "chimney":
            h = float(np.clip(_num(t.get("height")) or 100.0, 40.0, 220.0))
            p = np.array([c.x, c.y])
            base = np.array([c.x, c.y, _ground(B, *p)])
            if in_road([p], 3.0, base[2], 20.0):
                drivespace.count("chimneys", "dropped")
                continue
            ax, az = np.array([1.0, 0.0]), np.array([0.0, 1.0])
            put("chimney/Base", base, ax, az, 0, 0, 0, 0.0)
            put("chimney/Shaft", base, ax, az, 0, 3.0, 0, 0.0, (1, h - 18.6, 1))
            put("chimney/Top", base, ax, az, 0, h - 15.6, 0, 0.0)
            put("chimney/Ladder", base, ax, az, 0, 0.6, 0, 0.0, (1, h - 0.6, 1))
            stats["chimneys"] += 1
        elif kind == "flare":
            h = float(np.clip(_num(t.get("height")) or 90.0, 50.0, 140.0))
            base = np.array([c.x, c.y, _ground(B, c.x, c.y)])
            if in_road([[c.x, c.y]], 3.0, base[2], 20.0):
                drivespace.count("flares", "dropped")
                continue
            ax, az = np.array([1.0, 0.0]), np.array([0.0, 1.0])
            k = h / 90.0
            put("flare_stack/Derrick", base, ax, az, 0, 0, 0, 0.0, (k, k, k))
            put("flare_stack/Flame", base, ax, az, 0, 0, 0, 0.0, (k, k, k))
            put("flare_stack/KnockOutDrum", base, ax, az, 0, 0, 0, 0.0)
            stats["flares"] += 1

    # container ships along rows of quay cranes (cranes within 130 m along the same quay)
    used = set()
    d = K["parts"]["container_ship"]["dims"]
    for a in range(len(sts)):
        if a in used:
            continue
        pa, ya, oa, za, lv = sts[a]
        group = [a]
        for b in range(a + 1, len(sts)):
            if b in used:
                continue
            pb, yb, ob, zb, _ = sts[b]
            if float(oa @ ob) > 0.95 and np.hypot(*(pb - pa)) < 130.0 * len(group):
                group.append(b)
        if len(group) < 2:
            continue
        used.update(group)
        s_along = [float((sts[g][0] - pa) @ za) for g in group]
        mid = pa + za * (min(s_along) + max(s_along)) / 2
        n_bays = int(np.clip(round((max(s_along) - min(s_along) + 120.0) / d["mid_unit"]), 12, 22))
        length = d["stern_length"] + n_bays * d["mid_unit"] + d["bow_length"]
        centre = mid + oa * (3.0 + 2.0 + d["beam"] / 2)
        # the whole hull must be in water
        hull = Polygon([centre + za * (-length / 2) + oa * (-d["beam"] / 2), centre + za * (length / 2) + oa * (-d["beam"] / 2),
                        centre + za * (length / 2) + oa * (d["beam"] / 2), centre + za * (-length / 2) + oa * (d["beam"] / 2)])
        wet = sum(B.water_geoms[k].intersection(hull).area for k in big
                  if B.water_geoms[k].intersects(hull)) if big else 0.0
        if wet < 0.9 * hull.area or len(B.road_tree.query(hull, predicate="intersects")):
            # (the lane sweep found a bow lying over the S101: the dry 10 % was a quay road)
            continue
        bow_dir = za if rng.random() < 0.5 else -za
        stern = centre - bow_dir * (length / 2 - d["stern_length"])
        sx_ = np.array([-bow_dir[1], bow_dir[0]])
        yaw = infra.yaw_of(bow_dir)
        dy = float(rng.uniform(-3.0, 2.0))
        base = np.array([stern[0], stern[1], lv])
        put("container_ship/Stern", base, sx_, bow_dir, 0, dy, 0, yaw)
        kh = int(round(0.65 * n_bays))
        for k in range(n_bays):
            put("container_ship/Mid", base, sx_, bow_dir, 0, dy, k * 13.0, yaw)
            if k not in (kh, kh - 1) and rng.random() < 0.85:
                put("container_ship/" + ("CargoA" if rng.random() < 0.5 else "CargoB"), base, sx_, bow_dir, 0, dy, k * 13.0, yaw)
        put("container_ship/Bow", base, sx_, bow_dir, 0, dy, n_bays * 13.0, yaw)
        put("container_ship/Deckhouse", base, sx_, bow_dir, 0, dy, kh * 13.0, yaw)
        put("container_ship/Funnel", base, sx_, bow_dir, 0, dy, (kh - 1) * 13.0 + 6.5, yaw)
        stats["ships"] += 1
    print("  port kit: " + ", ".join(f"{k} {v:,}" for k, v in stats.items()), flush=True)


def _num(v):
    try:
        return float(str(v).split()[0].replace(",", "."))
    except (TypeError, ValueError, IndexError):
        return None
