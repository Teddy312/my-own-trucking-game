"""
Places the road furniture kit (data/road_kit.json, models from tools/models/build_roadkit.py):

  junction approaches (junctions.marks -> B.sign_spots)
     priority junction, minor leg   -> give-way sign B6 (stop sign B7 where OSM has highway=stop)
     roundabout entry                -> give-way sign B6
     traffic signals                 -> traffic light on the right beyond the stop line; a mast with
                                        an arm over the lanes on approaches with >= 2 inbound lanes
                                        or >= 70 km/h
  road ends (where drivable roads meet)
     maxspeed changes                -> speed sign A1 for the traffic entering the road
     nl:kom no -> yes                -> place-name sign H1 (the back is H2)
     maxheight / maxweight starts    -> C19 / C21 with the value
  OSM ways / nodes (R.furniture, R.power_nodes)
     barrier=noise_barrier           -> noise barrier bays (glass when material=glass), traffic face
                                        towards the nearest road
     barrier=fence / hedge           -> farm, mesh or wooden fence / hedge segments
     power=line / minor_line         -> pylons (Donau, Wintrack or MV poles) at the vertices + sagging
                                        wires (thin tubes in the tile's lit mesh)
     man_made=windmill               -> Dutch windmill (the building footprint there is removed)
     highway=bus_stop                -> bus shelter (shelter=yes) or just the stop sign
     barrier=cattle_grid             -> cattle grid across the road
  hectometre posts (props)           -> the hectometre number on the plate (white digits)

Numbers on signs are kit glyph nodes (sign_digits/<colour><char>). Instances go to B.kit_by_tile like
tools/map/infra.py; wires to B.elev_by_tile[...]["lit"].
"""
import math
from collections import Counter, defaultdict

import numpy as np
import shapely
from shapely import Point

import drivespace
import infra
import report

TILE = 1000.0
WIRE_COLOUR = (0.30, 0.31, 0.32, 1.0)
DRIVE = {"motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
         "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link",
         "living_street", "service", "road"}


def tile_of(e, n):
    return (int(math.floor(e / TILE)), int(math.floor(n / TILE)))


def _speed(r):
    v = r["tags"].get("maxspeed")
    try:
        return int(float(str(v).split()[0]))
    except (TypeError, ValueError):
        return None


def _num(v):
    try:
        return float(str(v).replace(",", ".").split()[0])
    except (TypeError, ValueError, IndexError):
        return None


class Placer:
    def __init__(self, B):
        self.B = B
        self.K = infra.kit("road_kit")
        self.stats = Counter()

    def put(self, name, base, az, x, y, z, s=(1.0, 1.0, 1.0), yaw=None, colour=None):
        """Node `part/Node` with its origin at base + X*x + Z*z (local frame: +Z = az, +X = its left)."""
        az = np.asarray(az, float)
        ax = np.array([-az[1], az[0]])
        if yaw is None:
            yaw = infra.yaw_of(az)
        tmp = []
        infra._place(tmp, name, np.asarray(base, float), ax, az, x, y, z, yaw, s, colour)
        for inst in tmp:
            self.B.kit_by_tile[tile_of(inst[1], inst[2])].append(inst)

    def label(self, txt, base, az, x, y, z, cap, rgb=(1, 1, 1), align=0, max_w=0.0, bold=0):
        """Real text (tile section 12, game SignText): anchor on the baseline at base + X*x + Z*z, height
        base_z + y; faces local -Z like the kit sign faces, reads towards -X (the reader's right). align
        0 = centred, 1 = starts at the anchor, 2 = ends there; max_w condenses longer text to fit."""
        if not txt:
            return
        az = np.asarray(az, float)
        ax = np.array([-az[1], az[0]])
        p = np.asarray(base[:2], float) + ax * x + az * z
        row = (str(txt), float(p[0]), float(p[1]), float(base[2] + y), infra.yaw_of(az), float(cap),
               float(max_w), infra.rgb24(rgb), float(align), float(bold))
        self.B.texts_by_tile[tile_of(p[0], p[1])].append(row)
        self.stats["text"] += 1

    def text(self, base, az, centre, h, colour, txt, scale=1.0):
        """Glyphs (sign_digits) on a face looking -Z with its centre at `centre` (local x, y, z)."""
        D = self.K["parts"]["sign_digits"]["dims"]
        adv = [(D["comma_advance"] if c == "," else D["advance"]) * h for c in txt]
        u = -sum(adv) / 2
        for c, a in zip(txt, adv):
            node = {"," : "C", "t": "T", "T": "T"}.get(c, c)
            if not (node.isdigit() or node in "TC"):
                u += a
                continue
            x = centre[0] - (u + a / 2)
            self.put(f"sign_digits/{colour}{node}", base, az, x * scale, (centre[1] - h / 2) * scale,
                     (centre[2] - 0.001) * scale, (h * scale,) * 3)
            u += a

    def sign(self, part, base, az, s=1.0, Y=None, txt=None):
        P = self.K["parts"][part]
        d = P["dims"]
        Y = d.get("default_centre_y", 2.6) if Y is None else Y
        self.put(f"{part}/Pole", base, az, 0, 0, 0, (1, Y + s * d["sign_height"] / 2 - 0.05, 1))
        self.put(f"{part}/Sign", base, az, 0, Y, 0, (s, s, s))
        nf = (P.get("attach") or {}).get("number_face")
        if txt and nf:
            c = nf["centre"]
            g = nf["glyphs"]
            b = np.asarray(base, float) + np.array([0, 0, Y])
            self.text(b, az, (c[0] * s, c[1] * s, c[2] * s), nf["glyph_height"] * s, g, txt)
        self.stats[part] += 1


def _free(B, p, r_skip=None, z=None, radius=0.2, height=3.0):
    """True when p is not on any road surface (other than r_skip) and, with z, the pole + sign
    (radius, height) stay out of every other motor road's drive space (drivespace.py)."""
    pt = Point(*p)
    for k in B.road_tree.query(pt, predicate="intersects"):
        if k != r_skip:
            return False
    if z is not None:
        ds = drivespace.get(B)
        ign = ds.related(r_skip) if r_skip is not None else set()
        if ds.clash(pt.buffer(radius, quad_segs=2), z, z + height, ignore=ign, kinds=(drivespace.MOTOR,)):
            return False
    return True


def _beside(B, p, nrm, edge, r_skip, first=0.9, tries=(0.0, 0.8, 1.6, 2.6), z=None, what="signs",
            along=None, steps=(0.0,)):
    """Point beside the road edge on side nrm, moved out until it is free of road surfaces. With
    `along` (unit vector) it also tries points shifted by each of `steps` metres along it - signs at
    a junction step back along the approach when the corner rounding covers the spot beside it."""
    for st in steps:
        base = p if along is None or not st else p + along * st
        for k, extra in enumerate(tries):
            q = base + nrm * (edge + first + extra)
            if _free(B, q, r_skip, z):
                if k or st:
                    drivespace.count(what, "moved")
                return q
    drivespace.count(what, "dropped")
    return None


def _size(r):
    sp = _speed(r) or 50
    if r["cls"] in ("motorway", "trunk") or sp >= 90:
        return 1.5
    return 0.67 if sp <= 30 else 1.0


def junction_signs(B, P, stops):
    roads = B.R.roads
    stop_tree = shapely.STRtree([Point(*s) for s in stops]) if stops else None
    B.signal_heads = {}          # sign spot index -> [(E, N, y, yaw)] of each signal head (signals.export)
    for si, sp in enumerate(getattr(B, "sign_spots", [])):
        r = roads[sp["road"]]
        t = sp["t"]
        nrm = np.array([t[1], -t[0]])
        p = sp["p"]
        z = sp["z"]
        if sp["kind"] == "signals":
            q = _beside(B, p + t * 0.8, nrm, sp["hi"], sp["road"], 0.6, z=z, what="traffic lights",
                        along=-t, steps=(0.0, 1.5, 3.0, -1.5, 4.5))
            if q is None:
                report.skip("traffic lights", "no free spot beside the road", p, road=sp["road"])
                continue
            base = np.array([*q, z])
            heads = B.signal_heads.setdefault(si, [])
            ax_ = np.array([-t[1], t[0]])
            yaw_ = infra.yaw_of(t)

            def head(lx, ly):
                hp = base[:2] + ax_ * lx
                heads.append((float(hp[0]), float(hp[1]), float(z + ly), float(yaw_)))
            inbound = max(1, r["lanes"] if r["oneway"] else max(1, r["lanes"] // 2))
            sp_ = _speed(r) or 50
            if inbound >= 2 or sp_ >= 70:
                mx = float(np.dot(q - p, nrm))          # mast distance right of the centre line
                R_ = mx - sp["lo"]
                P.put("traffic_light_arm/Base", base, t, 0, 0, 0)
                P.put("traffic_light_arm/Mast", base, t, 0, 0, 0)
                P.put("traffic_light_arm/Arm", base, t, 0, 0, 0, (R_, 1, 1))
                lw = (sp["hi"] - sp["lo"]) / inbound
                for k in range(inbound):
                    lx = mx - (sp["hi"] - lw * (k + 0.5))
                    for nd in ("Housing", "LampRed", "LampAmber", "LampGreen"):
                        P.put(f"traffic_light_arm/{nd}", base, t, lx, 4.53, 0)
                    head(lx, 4.53)
                for nd in ("Housing", "LampRed", "LampAmber", "LampGreen"):
                    P.put(f"traffic_light/{nd}", base, t, 0, 2.3, 0)
                head(0, 2.3)
                P.stats["traffic_light_arm"] += 1
            else:
                P.put("traffic_light/Base", base, t, 0, 0, 0)
                P.put("traffic_light/Pole", base, t, 0, 0, 0, (1, 2.3 + 0.9, 1))
                for nd in ("Housing", "LampRed", "LampAmber", "LampGreen"):
                    P.put(f"traffic_light/{nd}", base, t, 0, 2.3, 0)
                head(0, 2.3)
                P.stats["traffic_light"] += 1
            continue
        if r["cls"] == "service" and sp["kind"] != "roundabout":
            continue
        q = _beside(B, p - t * 0.5, nrm, sp["hi"], sp["road"], z=z, along=-t,
                    steps=(0.0, 2.0, 4.0, 6.0, 8.0, 11.0, 15.0))
        if q is None:
            report.skip("give-way signs", "no free spot beside the road", p, road=sp["road"])
            continue
        part = "sign_give_way"
        if stop_tree is not None and len(stop_tree.query(Point(*sp["node"]), predicate="dwithin", distance=25.0)):
            part = "sign_stop"
        P.sign(part, np.array([*q, z]), t, _size(r))


def _ends(roads):
    """OSM node key -> [(road index, at_start)] for drivable roads."""
    by = defaultdict(list)
    for i, r in enumerate(roads):
        if r["cls"] not in DRIVE or len(r.get("c", ())) < 2:
            continue
        co = r["line"].coords
        by[(round(co[0][0], 1), round(co[0][1], 1))].append((i, True))
        by[(round(co[-1][0], 1), round(co[-1][1], 1))].append((i, False))
    return by


def _entry(r, at_start, d=12.0):
    """(point, direction of the traffic entering r at that end, height) d metres into the road."""
    c, s = r["c"], r["s"]
    L = float(s[-1])
    sp = min(d, L * 0.4) if at_start else max(L - d, L * 0.6)
    p = np.array([np.interp(sp, s, c[:, 0]), np.interp(sp, s, c[:, 1])])
    k = int(np.clip(np.searchsorted(s, sp), 1, len(c) - 1))
    t = c[k] - c[k - 1]
    t = t / max(float(np.hypot(*t)), 1e-6)
    if not at_start:
        t = -t
    return p, t, float(np.interp(sp, s, r["h"]))


def _enterable(r, at_start):
    ow = r["tags"].get("oneway")
    if ow == "-1":
        return not at_start
    if r["oneway"]:
        return at_start
    return True


def road_signs(B, P):
    roads = B.R.roads
    by = _ends(roads)
    for key, lst in by.items():
        if len(lst) < 2:
            continue
        for i, at_start in lst:
            r = roads[i]
            if not _enterable(r, at_start) or r["s"][-1] < 25.0:
                continue
            others = [roads[j] for j, _ in lst if j != i]
            v = _speed(r)
            ov = [x for x in (_speed(o) for o in others) if x is not None]
            want = []
            if v is not None and ov and v not in ov and r["tags"].get("junction") not in ("roundabout", "circular"):
                want.append(("sign_speed", str(v)))
            if r["tags"].get("nl:kom") == "yes" and others and all(o["tags"].get("nl:kom") != "yes" for o in others) \
                    and r["cls"] not in ("service",):
                want.append(("sign_place", None))
            for tag, part in (("maxheight", "sign_height"), ("maxweight", "sign_weight")):
                h = _num(r["tags"].get(tag))
                if h and h < (5.0 if tag == "maxheight" else 60.0) \
                        and all(_num(o["tags"].get(tag)) != h for o in others):
                    want.append((part, (f"{h:.1f}".replace(".", ",") if tag == "maxheight"
                                        else f"{h:g}".replace(".", ",") + "t")))
            if not want:
                continue
            p, t, z = _entry(r, at_start)
            nrm = np.array([t[1], -t[0]])
            q = _beside(B, p, nrm, r["width"] / 2, i, 1.0 if r["cls"] not in ("motorway", "trunk") else 2.0, z=z)
            if q is None:
                continue
            Y = None
            for part, txt in want:
                base = np.array([*q, z])
                if part == "sign_place":
                    pb = np.array([*(q + t * 6.0), z])     # a little past the other signs
                    P.put("sign_place/Poles", pb, t, 0, 0, 0, (1, 2.0 + 0.275, 1))
                    P.put("sign_place/Sign", pb, t, 0, 2.0, 0)
                    P.stats["sign_place"] += 1
                    place_name(P, r, pb, t)
                    continue
                s = _size(r)
                if Y is None:
                    P.sign(part, base, t, s, txt=txt)
                    Y = 2.6
                else:
                    Y -= s * 0.6 + 0.1
                    P.put(f"{part}/Sign", base, t, 0, Y, 0, (s, s, s))
                    nf = P.K["parts"][part].get("attach", {}).get("number_face")
                    if nf and txt:
                        c = nf["centre"]
                        P.text(base + np.array([0, 0, Y]), t, (c[0] * s, c[1] * s, c[2] * s),
                               nf["glyph_height"] * s, nf["glyphs"], txt)
                    P.stats[part] += 1


BLACK = (0.06, 0.06, 0.07)
RED = (0.78, 0.07, 0.09)


WHITE = (0.96, 0.96, 0.96)


def place_name(P, r, pb, t):
    """H1 (blue, white letters): the place name (WKD komgrens KOM_PLAATS, else OSM addr / is_in) + 'Gem. X'
    when the municipality has another name; H2 back (leaving the place): the name with a red bar through it."""
    tg = r["tags"]
    name = tg.get("nl:kom:place") or tg.get("addr:city") or tg.get("is_in:city")
    if not name:
        return
    gm = tg.get("nl:kom:municipality")
    A = P.K["parts"]["sign_place"]["attach"]
    F = A["name_face"]
    fy = 2.0 + F["centre"][1]
    W = F["size"][0] - 0.08
    for az, zf, back in ((t, F["centre"][2] - 0.002, False), (-t, -A["name_face_back"]["centre"][2] - 0.002, True)):
        if gm and not back:
            P.label(name, pb, az, 0, fy - 0.03, zf, 0.17, WHITE, max_w=W, bold=1)
            P.label("Gem. " + gm, pb, az, 0, fy - 0.17, zf, 0.075, WHITE, max_w=W)
        else:
            P.label(name, pb, az, 0, fy - 0.1, zf, 0.2, WHITE, max_w=W, bold=1)
        if back:
            # red bar across the name (H2: end of the built-up area)
            P.put("plate/Body", pb, az, 0, fy - 0.025, zf + 0.008, (W, 0.05, 1), colour=RED)
        P.stats["place_names"] += 1


def _chords(line, step):
    """Points every `step` m along a line (including both ends)."""
    L = line.length
    if L < 0.5:
        return np.zeros((0, 2))
    n = max(1, int(round(L / step)))
    return np.array([line.interpolate(L * k / n).coords[0] for k in range(n + 1)])


def _lines(g):
    if g.geom_type == "LineString":
        return [g]
    if g.geom_type in ("Polygon", "MultiPolygon"):
        b = g.boundary
        return list(b.geoms) if hasattr(b, "geoms") else [b]
    if hasattr(g, "geoms"):
        return [x for x in g.geoms if x.geom_type == "LineString"]
    return []


def linear(B, P, feats):
    T = B.T
    lines_tree = B.road_tree
    roads = B.R.roads
    wtree = shapely.STRtree(B.water_geoms) if len(B.water_geoms) else None
    for f in feats:
        kind, t = f["kind"], f["tags"]
        if kind not in ("noise_barrier", "fence", "hedge"):
            continue
        if kind == "noise_barrier":
            part, step = "noise_barrier", 5.0
            H = float(np.clip(_num(t.get("height")) or 4.0, 2.0, 6.0))
        elif kind == "hedge":
            part, step = "hedge", 4.0
            H = float(np.clip(_num(t.get("height")) or 1.5, 0.8, 3.0))
        else:
            ft = t.get("fence_type", "")
            if ft in ("metal", "chain_link", "mesh", "metal_bars", "railing"):
                part, step, H = "fence_mesh", 2.5, float(np.clip(_num(t.get("height")) or 2.0, 1.0, 3.0))
            elif ft in ("wood", "wooden", "split_rail", "pole"):
                part, step, H = "fence_wood", 3.0, 1.27
            else:
                part, step, H = "fence_farm", 4.0, 1.15
        for line in _lines(f["geom"]):
            report.found(part + " m", line.length)
            pts = _chords(line, step)
            if len(pts) < 2:
                continue
            mids = (pts[:-1] + pts[1:]) / 2
            okr = np.ones(len(mids), bool)
            mp = shapely.points(mids)
            hit, _ = lines_tree.query(mp, predicate="intersects")
            okr[hit] = False
            if wtree is not None:
                hw, _ = wtree.query(mp, predicate="intersects")
                okr[hw] = False
            zs = T.raster(pts[:, 0], pts[:, 1])
            # drive space: the whole chord (+0.25 m) clear of motor roads / cycle paths at its height
            n0 = int(okr.sum())
            if n0:
                kk = np.nonzero(okr)[0]
                ch = shapely.buffer(shapely.linestrings(np.stack([pts[kk], pts[kk + 1]], axis=1)), 0.25, quad_segs=1)
                zlo = np.minimum(zs[kk], zs[kk + 1])
                hit = drivespace.get(B).clash_many(ch, zlo, zlo + H, kinds=(drivespace.MOTOR, drivespace.SLOW))[0]
                if len(hit):
                    bad = kk[np.unique(hit)]
                    okr[bad] = False
                    drivespace.count(kind + "s", "m cut", float(np.hypot(*(pts[bad + 1] - pts[bad]).T).sum()))
            if kind == "noise_barrier":
                # traffic face: towards the nearest drivable road
                c = line.interpolate(0.5, normalized=True)
                k = B.road_tree.query_nearest(c, max_distance=60.0)
                side = 1.0
                if len(k):
                    rc = shapely.get_coordinates(B.road_lines[k[0]].interpolate(B.road_lines[k[0]].project(c)))[0]
                    d0 = pts[-1] - pts[0]
                    left = np.array([-d0[1], d0[0]])
                    side = 1.0 if np.dot(np.array([c.x, c.y]) - rc, left) > 0 else -1.0
            for k in range(len(mids)):
                if not okr[k]:
                    report.skip(part + " m", "segment on a road or in water", mids[k], float(np.hypot(*(pts[k + 1] - pts[k]))))
                    continue
                a, b = pts[k], pts[k + 1]
                d = b - a
                L = float(np.hypot(*d))
                if L < 0.3:
                    continue
                d = d / L
                left = np.array([-d[1], d[0]])
                out = left * (side if kind == "noise_barrier" else 1.0)
                # edge frame: local X = out, Z = out x up -> along = (out_n, -out_e)
                along = np.array([out[1], -out[0]])
                start = a if np.dot(along, d) > 0 else b
                yaw = math.atan2(out[1], out[0])
                z0 = float(min(zs[k], zs[k + 1])) - 0.05
                base = np.array([*start, z0])
                put = lambda nd, x, y, zz, s=(1, 1, 1): P.put(f"{part}/{nd}", base, along, x, y, zz, s, yaw)
                if part == "noise_barrier":
                    sz = L / 5.0
                    put("Plinth", 0, 0, 0, (1, 1, sz))
                    put("Post", 0, 0, 0, (1, H, 1))
                    glass = t.get("material") == "glass"
                    put("Glass" if glass else "Panel", 0, 0.5, 0, (1, H - 0.58, sz))
                    if glass:
                        put("GlassFrame", 0, 0.5, 0, (1, H - 0.58, sz))
                    put("Cap", 0, H - 0.08, 0, (1, 1, sz))
                elif part == "hedge":
                    put("Hedge", 0, 0, 0, (1.0, H / 1.5, L / 4.0))
                elif part == "fence_mesh":
                    put("Post", 0, 0, 0, (1, H / 2.0, 1))
                    put("Panel", 0, 0, 0, (1, H / 2.0, L / 2.5))
                elif part == "fence_wood":
                    put("Post", 0, 0, 0)
                    put("Rails", 0, 0, 0, (1, 1, L / 3.0))
                else:
                    put("Post", 0, 0, 0)
                    put("Wire", 0, 0, 0, (1, 1, L / 4.0))
                P.stats[part + " m"] += L
                report.placed(part + " m", L)


def _wire(bins, a, b, sag, radius):
    """Sagging wire from a to b (E, N, z) as a 3-sided tube, in ~20 m pieces."""
    L = float(np.hypot(b[0] - a[0], b[1] - a[1]))
    n = max(2, int(L / 20.0))
    u = np.linspace(0.0, 1.0, n + 1)
    P = a[None, :] + (b - a)[None, :] * u[:, None]
    P[:, 2] -= 4.0 * sag * u * (1.0 - u)
    for k in range(n):
        p0, p1 = P[k], P[k + 1]
        d = p1 - p0
        d = d / max(np.linalg.norm(d), 1e-6)
        side = np.cross(d, [0.0, 0.0, 1.0])
        side = side / max(np.linalg.norm(side), 1e-6)
        up = np.cross(side, d)
        rim = [up * radius, side * radius * 0.87 - up * radius * 0.5, -side * radius * 0.87 - up * radius * 0.5]
        for j in range(3):
            o0, o1 = rim[j], rim[(j + 1) % 3]
            q = np.array([p0 + o0, p1 + o0, p1 + o1, p0 + o1])
            nm = (o0 + o1)
            nm = nm / max(np.linalg.norm(nm), 1e-6)
            bins[tile_of(p0[0], p0[1])]["lit"].append((q, (nm[0], nm[2], nm[1]), WIRE_COLOUR))


def power(B, P, feats, nodes):
    T = B.T
    K = P.K["parts"]
    for f in feats:
        if f["kind"] not in ("line", "minor_line"):
            continue
        t = f["tags"]
        co = np.asarray(f["geom"].coords)
        if len(co) < 2:
            continue
        volt = _num(str(t.get("voltage", "")).split(";")[0]) or 0
        minor = f["kind"] == "minor_line" or 0 < volt < 50000
        zs = T.raster(co[:, 0], co[:, 1])
        tops = []
        for k, p in enumerate(co):
            prev = co[max(k - 1, 0)]
            nxt = co[min(k + 1, len(co) - 1)]
            d = nxt - prev
            d = d / max(float(np.hypot(*d)), 1e-6)
            nt = nodes.get((round(p[0], 1), round(p[1], 1)), {})
            design = nt.get("design", t.get("design", ""))
            if minor:
                part = "mv_pole"
                nodes_ = ("Pole", "Crossarm", "Insulators")
            elif "wintrack" in design:
                part = "pylon_wintrack"
                nodes_ = ("Foundations", "Poles", "Insulators")
            else:
                part = "pylon_donau"
                nodes_ = ("Footings", "Tower", "Arms")
            base = np.array([p[0], p[1], float(zs[k]) - 0.1])
            # drive space: no pylon/pole standing in a road (the wires still span over)
            # footprint: the lattice base (Donau 8.4 m square, Wintrack poles 7.2 m apart) + 0.5 m
            foot = 0.6 if minor else float(K[part]["dims"].get("base", K[part]["dims"].get("pole_spacing", 7.2))) * 0.72 + 0.5
            if drivespace.get(B).clash(Point(*p).buffer(foot, quad_segs=2), base[2], base[2] + 20.0,
                                       kinds=(drivespace.MOTOR, drivespace.SLOW)):
                drivespace.count("pylons", "dropped")
            else:
                for nd in nodes_:
                    P.put(f"{part}/{nd}", base, d, 0, 0, 0)
                P.stats[part] += 1
            att = K[part]["attach"]
            pts = [np.asarray(c, float) for c in att["conductors"] + att.get("earth_wire", [])]
            ax = np.array([-d[1], d[0]])
            tops.append([np.array([*(p + ax * c[0] + d * c[2]), base[2] + c[1]]) for c in pts])
        rad = K["mv_pole" if minor else "pylon_donau"]["attach"]["wire"]["conductor_radius"]
        for k in range(len(tops) - 1):
            span = float(np.hypot(*(co[k + 1] - co[k])))
            if span < 5.0:
                continue
            sag = span * span / (2000.0 if minor else 1600.0)
            sag = min(sag, 15.0)
            for a, b in zip(tops[k], tops[k + 1]):
                _wire(B.elev_by_tile, a, b, sag, max(rad, 0.035) * (1.0 if minor else 1.6))
            P.stats["wire spans"] += 1


def points(B, P, feats):
    T = B.T
    roads = B.R.roads
    drop = []
    for f in feats:
        kind, t, g = f["kind"], f["tags"], f["geom"]
        c = g.centroid if g.geom_type != "Point" else g
        if kind == "windmill":
            z = float(T.raster(np.array([c.x]), np.array([c.y]))[0])
            az = np.array([0.7071, 0.7071])          # sails (-Z) to the prevailing south-west wind
            base = np.array([c.x, c.y, z - 0.1])
            for nd in ("Body", "Cap"):
                P.put(f"windmill/{nd}", base, az, 0, 0, 0)
            yaw = infra.yaw_of(az)
            # Sails pivot: put at the hub (tilt is modelled into the json rotation; drawn untilted)
            P.put("windmill/Sails", base, az, 0.0, 13.6, -4.3)
            P.stats["windmill"] += 1
            drop.append(c)
        elif kind in ("bus_stop", "cattle_grid"):
            k = B.road_tree.query_nearest(c, max_distance=25.0 if kind == "bus_stop" else 4.0)
            k = [i for i in k if roads[i]["cls"] in DRIVE]
            if not k:
                continue
            r = roads[k[0]]
            ln = B.road_lines[k[0]]
            sp = ln.project(c)
            q = np.asarray(ln.interpolate(sp).coords[0])
            s, cc = r["s"], r["c"]
            j = int(np.clip(np.searchsorted(s, sp), 1, len(cc) - 1))
            tdir = cc[j] - cc[j - 1]
            tdir = tdir / max(float(np.hypot(*tdir)), 1e-6)
            z = float(np.interp(sp, s, r["h"]))
            if kind == "cattle_grid":
                W = r["width"]
                base = np.array([*q, z + 0.005])
                P.put("cattle_grid/Frame", base, tdir, 0, 0, 0, (W, 1, 1))
                P.put("cattle_grid/Bars", base, tdir, 0, 0, 0, (W, 1, 1))
                P.stats["cattle_grid"] += 1
                continue
            right = np.array([tdir[1], -tdir[0]])
            if np.dot(np.array([c.x, c.y]) - q, right) < 0:
                tdir, right = -tdir, -right
            spot = q + right * (r["width"] / 2 + 1.5)
            if not _free(B, spot, k[0], z, 1.0):
                spot = q + right * (r["width"] / 2 + 3.0)
                if not _free(B, spot, k[0], z, 1.0):
                    drivespace.count("bus stops", "dropped")
                    continue
                drivespace.count("bus stops", "moved")
            base = np.array([*spot, z])
            shelter = t.get("shelter") == "yes"
            for nd in (("Frame", "Roof", "Glass", "Bench", "AdPanel", "Light", "Sign") if shelter else ("Sign",)):
                P.put(f"bus_stop/{nd}", base, tdir, 0, 0, -2.0)
            P.stats["bus_stop"] += 1
    if drop:
        # windmill footprints are drawn by the kit model instead
        tree = shapely.STRtree(drop)
        for key, lst in B.bld_by_tile.items():
            if not lst:
                continue
            polys = [b[0] for b in lst]
            hit, _ = tree.query(polys, predicate="intersects")
            if len(hit):
                hs = set(hit.tolist())
                B.bld_by_tile[key] = [b for i, b in enumerate(lst) if i not in hs]
                P.stats["windmill footprints removed"] += len(hs)


def hm_numbers(B, P):
    """Hectometre numbers on the hm posts (props kind 1, value = hectometre position in km)."""
    nf = P.K["parts"]["hm_post"]["attach"]["number_face"]
    for key, lst in B.props_by_tile.items():
        for e, n, y, yaw, kind, v in lst:
            if kind != 1 or not v:
                continue
            km = v / 10.0 if v > 400 else v
            txt = f"{km:.1f}".replace(".", ",")
            ky = yaw - math.pi / 2                    # MapStreamer.PROP_YAW[1]
            az = np.array([math.sin(ky), -math.cos(ky)])
            P.text(np.array([e, n, y]), az, nf["centre"], nf["glyph_height"], nf["glyphs"], txt)
            P.stats["hm numbers"] += 1


def build(B):
    R = B.R
    P = Placer(B)
    feats = getattr(R, "furniture", [])
    stops = [(f["geom"].x, f["geom"].y) for f in feats if f["kind"] == "stop"]
    junction_signs(B, P, stops)
    road_signs(B, P)
    linear(B, P, feats)
    power(B, P, feats, getattr(R, "power_nodes", {}))
    points(B, P, feats)
    hm_numbers(B, P)
    import signage
    signage.build(B, P)
    import scenery
    scenery.build(B, P, feats)
    s = P.stats
    print("  road furniture: " + ", ".join(f"{k} {int(v):,}" for k, v in sorted(s.items())), flush=True)
