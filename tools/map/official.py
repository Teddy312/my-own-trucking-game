"""
Official Dutch road data (Rijkswaterstaat NWB-Wegen + Wegkenmerkendatabase WKD) for the map
generator. Input: data/official_rotterdam.ndjson.gz from tools/map/extract_official.py (RD New).

Conflation: every drivable OSM road is sampled every SAMPLE m along its line; each sample is
matched to the nearest NWB road section (wegvak) within MATCH_DIST m whose direction agrees (one-way
roads must also agree with the NWB driving direction) and, when both have one, a similar street
name. WKD features are stored per wegvak with VAN/TOT = metres along the wegvak, so a matched sample
(wegvak, offset, same/opposite direction) reads every feature directly.

Applied in the order of trust (map_patches.json > official > OSM > rulebook): runs right after the
OSM load and before the patches. Per road (length-weighted over its matched samples):
  maxspeed (+ maxspeed:conditional for day/night motorway limits), "nl:kom" (inside a built-up area),
  maxheight / maxweight / maxlength (signed C19 / C21 / C17 limits), lit (street lighting),
  "toll:hgv" (truck toll network), r["official"] = {width, lanes, cover} (checked, not applied),
  r["official_rails"] = [(f0, f1, side)] guardrails (fraction along the OSM line, side +1 left / -1 right).
R.hectopunten = [(e, n, value_hm, side, road index or -1)] from NWB (real hectometre posts).
"""
import gzip
import json
import math
from collections import Counter, defaultdict

import numpy as np
import shapely
from shapely import wkb as _wkb
from pyproj import Transformer

from terrain import GRID_CRS

SAMPLE = 10.0
MATCH_DIST = 12.0
MAX_ANGLE = 35.0
MOTOR_BST = {"RB", "HR", "PAR", "OPR", "AFR", "ERF", "NRB", "PST", "VBD", "VBI", "VBK", "VBR", "VBS", "VBW",
             "VWG", "CADO", "MRB", "ST", "TN", "RP", "PP"}
MOTOR_CLS = {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary",
             "secondary_link", "tertiary", "tertiary_link", "unclassified", "residential", "living_street",
             "service", "road"}

# RD New -> lon/lat -> game grid, the same path as the AHN resample (terrain.py). A direct
# 28992 -> GRID_CRS transformer has no datum (GRID_CRS is a bare GRS80 proj string), so pyproj falls
# back to a "ballpark" transform without the Amersfoort datum shift: everything ~56 m off.
_rd_ll = Transformer.from_crs(28992, 4326, always_xy=True)
_ll_g = Transformer.from_crs(4326, GRID_CRS, always_xy=True)


def _to_grid(g):
    c = shapely.get_coordinates(g)
    lon, lat = _rd_ll.transform(c[:, 0], c[:, 1])
    x, y = _ll_g.transform(lon, lat)
    return shapely.set_coordinates(g, np.column_stack([x, y]))


def _num(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _norm(s):
    return "".join(ch for ch in (s or "").lower() if ch.isalnum())


def load(path):
    """Reads the extract: wegvakken (grid geometry + props) and the WKD records per wegvak."""
    wv_ids, wv_geoms, wv_props = [], [], []
    by_wvk = defaultdict(lambda: defaultdict(list))   # wvk -> dataset -> [props]
    hecto = []
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            ds = d.get("ds")
            if not ds:
                continue
            p = d["p"]
            if ds == "Wegvakken":
                if p.get("BST_CODE") not in MOTOR_BST:
                    continue
                wv_ids.append(p["WVK_ID"])
                wv_geoms.append(_wkb.loads(bytes.fromhex(d["g"])))
                wv_props.append(p)
            elif ds == "Hectopunten":
                g = _wkb.loads(bytes.fromhex(d["g"]))
                hecto.append((g, p))
            elif "WVK_ID" in p:
                by_wvk[p["WVK_ID"]][ds].append(p)
    geoms = np.array(wv_geoms, dtype=object)
    if len(geoms):
        geoms = _to_grid(geoms)
    hg = _to_grid(np.array([h[0] for h in hecto], dtype=object)) if hecto else []
    hecto = [(g, p) for g, (_, p) in zip(hg, hecto)]
    print(f"  official: {len(wv_ids):,} road sections, {len(by_wvk):,} with features, {len(hecto):,} hectometre points",
          flush=True)
    return {"ids": wv_ids, "geoms": geoms, "props": wv_props, "by_wvk": by_wvk, "hecto": hecto,
            "index": {w: k for k, w in enumerate(wv_ids)}}


def _roadnum(v):
    """'A15' / 'N218' / '015' / 'N 218' -> '15' / '218' (first number only)."""
    if not v:
        return ""
    v = str(v).split(";")[0]
    digits = "".join(ch for ch in v if ch.isdigit())
    return digits.lstrip("0")


def _tangent(line, s):
    L = line.length
    a = line.interpolate(max(0.0, s - 2.0))
    b = line.interpolate(min(L, s + 2.0))
    d = np.array([b.x - a.x, b.y - a.y])
    n = np.hypot(*d)
    return d / n if n > 1e-9 else np.array([1.0, 0.0])


def match(R, O):
    """Per drivable road: list of samples (fraction along the OSM line, wegvak index, offset along it,
    +1 same direction / -1 opposite). Also returns per wegvak the roads matched to it."""
    geoms = O["geoms"]
    tree = shapely.STRtree(geoms)
    props = O["props"]
    names = [_norm(p.get("STT_NAAM")) for p in props]
    nums = [_roadnum(p.get("WEGNUMMER")) for p in props]
    local = [p.get("WEGBEHSRT") in ("G", "W", "T") and not p.get("WEGNUMMER") for p in props]
    out = {}
    by_wv = defaultdict(list)
    n_s = n_m = 0
    for i, r in enumerate(R.roads):
        if r["cls"] not in MOTOR_CLS:
            continue
        line = r["line"]
        L = line.length
        if L < 1.0:
            continue
        ss = np.arange(SAMPLE / 2, L, SAMPLE) if L > SAMPLE else np.array([L / 2])
        pts = shapely.line_interpolate_point(line, ss)
        pi, gi = tree.query(pts, predicate="dwithin", distance=MATCH_DIST)
        cand = defaultdict(list)
        for a, b in zip(pi, gi):
            cand[a].append(b)
        rname = _norm(r["tags"].get("name"))
        rnum = _roadnum(r["tags"].get("ref"))
        major = r["cls"] in ("motorway", "motorway_link", "trunk", "trunk_link")
        oneway = r["oneway"]
        res = []
        for k, s in enumerate(ss):
            n_s += 1
            if k not in cand:
                continue
            t_osm = _tangent(line, s)
            if r["tags"].get("oneway") == "-1":
                t_osm = -t_osm
            p = pts[k]
            best = None
            for g in cand[k]:
                wl = geoms[g]
                off = wl.project(p)
                q = wl.interpolate(off)
                dist = math.hypot(q.x - p.x, q.y - p.y)
                t_w = _tangent(wl, off)
                cosv = float(t_osm @ t_w)
                ang = math.degrees(math.acos(min(1.0, abs(cosv))))
                if ang > MAX_ANGLE:
                    continue
                sign = 1 if cosv >= 0 else -1
                rr = props[g].get("RIJRICHTNG")
                if oneway and rr in ("H", "T"):
                    drive = 1 if rr == "H" else -1
                    if drive != sign:
                        continue                     # the other carriageway
                score = dist + 0.15 * ang
                if rname and names[g]:
                    score += -3.0 if rname == names[g] else 2.0
                if rnum and nums[g]:
                    score += -4.0 if rnum == nums[g] else 4.0
                elif major and local[g]:
                    score += 6.0                     # a motorway is not a municipal street
                if best is None or score < best[0]:
                    best = (score, g, off, sign)
            if best:
                n_m += 1
                res.append((s / L, best[1], best[2], best[3]))
                by_wv[best[1]].append(i)
        if res:
            out[i] = res
    print(f"  official: matched {n_m:,} of {n_s:,} road samples ({100.0 * n_m / max(n_s, 1):.0f} %)", flush=True)
    return out, by_wv


def _in(p, off, lo="VAN", hi="TOT"):
    a = _num(p.get(lo))
    b = _num(p.get(hi))
    if a is None or b is None:
        return True
    return a - 0.5 <= off <= b + 0.5


def _dir_ok(p, sign):
    k = p.get("KENM_RICHT")
    return k in (None, "B") or (k == "H" and sign > 0) or (k == "T" and sign < 0)


def apply(R, path, rules=None):
    O = load(path)
    M, by_wv = match(R, O)
    W = O["by_wvk"]
    ids = O["ids"]
    stats = Counter()
    for i, samples in M.items():
        r = R.roads[i]
        t = dict(r["tags"])
        n = len(samples)
        speed, kom, lit, toll, width, lanes = Counter(), 0, Counter(), Counter(), [], Counter()
        kom_name = Counter()
        limits = {"WKD_HOOGTEBPV2": [], "WKD_LASTBPV2": [], "WKD_LENGTEBPV2": []}
        cond = Counter()
        rails = []
        for f, g, off, sign in samples:
            recs = W.get(ids[g], {})
            for p in recs.get("Snelheden", []):
                if not (_in(p, off, "VAN", "NAAR") and _dir_ok(p, sign)):
                    continue
                v = _num(p.get("MAXSHD"))
                if v:
                    speed[int(v)] += 1
                    alt = _num(p.get("MAXSHD_ALT"))
                    if alt and p.get("BEGINTIJD") is not None and p.get("EINDTIJD") is not None:
                        cond[(int(alt), int(p["BEGINTIJD"]), int(p["EINDTIJD"]))] += 1
                    break
            for p in recs.get("WKD_KOM_BORDEN", []):
                if _in(p, off, "KOM_VAN", "KOM_TOT"):
                    kom += 1
                    if p.get("KOM_PLAATS"):
                        kom_name[(p["KOM_PLAATS"], p.get("KOM_GMNAAM") or "")] += 1
                    break
            for p in recs.get("WKD_verlichtin", []):
                if p.get("KWALITEIT_KOPPELING") not in (None, "-") and p.get("VERLICHTING") in ("Ja", "Nee", "Beperkt"):
                    lit[p["VERLICHTING"]] += 1
            for p in recs.get("WKD_HEFNETWERK", []):
                toll[p.get("HEFNETWERK")] += 1
            for p in recs.get("WKD_WEGBRDTV2", []):
                if _in(p, off):
                    v = _num(p.get("BREEDTE"))
                    if v:
                        width.append(v)
                    break
            for p in recs.get("WKD_RIJ_DG_STR", []):
                if _in(p, off) and p.get("RIJSTRKN"):
                    # through lanes + merge / exit / weaving / peak-hour lanes (OSM counts those too)
                    lanes[sum(int(p.get(k) or 0) for k in ("RIJSTRKN", "INVGSTRKN", "UITVGSTRKN", "WEEFSTRKN",
                                                            "SSTRKNR", "SSTRKNL"))] += 1
                    break
            for ds, L in limits.items():
                for p in recs.get(ds, []):
                    if _in(p, off):
                        v = _num(p.get("BEP_WAARDE"))
                        if v:
                            L.append(v)
            for p in recs.get("WKD_GLDRAILSv2", []):
                if _in(p, off):
                    kc = p.get("KANTCODE")
                    if kc in ("L", "R"):
                        side = (1 if kc == "L" else -1) * sign
                        rails.append((f * r["line"].length, side))
        cover = n / max(1, int(r["line"].length / SAMPLE))
        r["official"] = {"cover": round(min(cover, 1.0), 2)}
        # woonerven: WKD notes its 30/woonerf data deviates a lot, keep OSM's walking pace there
        if speed and sum(speed.values()) >= max(1, 0.4 * n) and not (r["cls"] == "living_street" and t.get("maxspeed")):
            v = speed.most_common(1)[0][0]
            osm = t.get("maxspeed")
            if osm != str(v):
                if osm:
                    t["osm:maxspeed"] = osm
                    stats["speed changed"] += 1
                else:
                    stats["speed added"] += 1
                t["maxspeed"] = str(v)
            else:
                stats["speed confirmed"] += 1
            if rules is not None:
                rules.log_counts[(r["cls"], "speed", "official")] += 1
            if cond:
                alt, b, e = cond.most_common(1)[0][0]
                t["maxspeed:conditional"] = f"{alt} @ ({e:02d}:00-{b:02d}:00)"
                stats["day/night limits"] += 1
        if kom >= 0.5 * n:
            t["nl:kom"] = "yes"
            stats["inside built-up area"] += 1
            if kom_name:
                # the place on the H1 sign (woonplaats) and its municipality (small text when different)
                (pl, gm), _ = kom_name.most_common(1)[0]
                t["nl:kom:place"] = pl
                if gm and gm != pl:
                    t["nl:kom:municipality"] = gm
        if lit:
            v = lit.most_common(1)[0][0]
            t["lit"] = {"Ja": "yes", "Nee": "no", "Beperkt": "limited"}[v]
            stats[f"lit {t['lit']}"] += 1
        if toll.get("Ja", 0) > toll.get("Nee", 0):
            t["toll:hgv"] = "yes"
            stats["truck toll"] += 1
        for ds, key in (("WKD_HOOGTEBPV2", "maxheight"), ("WKD_LASTBPV2", "maxweight"), ("WKD_LENGTEBPV2", "maxlength")):
            if limits[ds]:
                v = min(limits[ds])
                if t.get(key) != f"{v:g}":
                    if t.get(key):
                        t[f"osm:{key}"] = t[key]
                    t[key] = f"{v:g}"
                    stats[key] += 1
        if width:
            r["official"]["width"] = float(np.median(width))
        if lanes:
            r["official"]["lanes"] = lanes.most_common(1)[0][0]
        if rails:
            L = r["line"].length
            r["official_rails"] = [(a / L, b / L, sd) for a, b, sd in _runs(rails, L)]
            stats["roads with guardrails"] += 1
        r["tags"] = t
    # hectometre posts: snap each NWB point onto the OSM road matched to its wegvak (else -1)
    hm = []
    idx = O["index"]
    for g, p in O["hecto"]:
        v = p.get("HECTOMTRNG")
        if v is None:
            continue
        side = {"Re": -1, "Li": 1}.get(p.get("ZIJDE"), 0)
        road = -1
        k = idx.get(p.get("WVK_ID"))
        if k is not None and by_wv.get(k):
            best = None
            for ri in set(by_wv[k]):
                dd = R.roads[ri]["line"].distance(g)
                if best is None or dd < best[0]:
                    best = (dd, ri)
            if best and best[0] < 40.0:
                road = best[1]
        hm.append((float(g.x), float(g.y), float(v), side, road))
    R.hectopunten = hm
    stats["hectometre points"] = len(hm)
    stats["hectometre points on a road"] = sum(1 for h in hm if h[4] >= 0)
    print("  official: " + ", ".join(f"{k} {v:,}" for k, v in sorted(stats.items())), flush=True)
    return stats


def _runs(rails, L):
    """[(metres, side)] samples -> [(s0, s1, side)] runs in metres (samples are SAMPLE m apart)."""
    out = []
    pad = SAMPLE / 2
    for side in (1, -1):
        fs = sorted(f for f, s in rails if s == side)
        if not fs:
            continue
        a = b = fs[0]
        for f in fs[1:]:
            if f - b > SAMPLE * 1.6:
                out.append((max(0.0, a - pad), min(L, b + pad), side))
                a = f
            b = f
        out.append((max(0.0, a - pad), min(L, b + pad), side))
    return out
