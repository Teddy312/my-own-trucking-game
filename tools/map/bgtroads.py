"""
Road surfaces from the BGT (reliability plan step 2, 2026-11-28).

The BGT "wegdeel" layer holds the real outline of every paved surface. OpenStreetMap keeps what it is good
at (which roads connect, lanes, names, routing); where the BGT knows the carriageway, the generator stops
guessing its shape:

  fit(B)       in Builder._link_roads, after the carriageways were separated: per centre-line vertex a
               chord across the real carriageway (left / right distance to the pavement edge; a surface
               shared with a parallel road is split between them). The centre line is moved so the lanes
               sit inside the real pavement, one-way main carriageways take the real left / right edges
               (r["bgt_lr"], used by Builder._shoulder_profile), other roads the real width.
  surfaces(B)  right after road_polys: a ground road's surface = the BGT pavement along it (real kerbs,
               junction corners, bus bays, islands as holes) instead of a buffered centre line. Pavement
               no road claimed goes to the nearest road; r["bgt_surf"] = True, and the junction templates
               (rounded corners, splitter widening, swept-path paving) leave those roads alone.

R.bgt["roads"] = (polygons in the grid, fn, lvl) from bgt.load. A TRIAL: only with build_map --bgt-roads
(2026-11-28: better on ordinary roads, still worse at tunnels / decks / interchanges; see CLAUDE.md).
"""
import time

import numpy as np
import shapely
from shapely import LineString, Polygon

import rules

MOTOR_FN = ("rijbaan autosnelweg", "rijbaan autoweg", "rijbaan regionale weg", "rijbaan lokale weg", "woonerf")
# (not "OV-baan": tram / bus beds beside the carriageway would count as its width)
MIN_LANE = 2.6         # m: a real carriageway narrower than lanes x this carries fewer lanes than mapped
APPROACH = 250.0     # m along the network from a tunnel mouth that keeps the generator's shape
APPROACH_MAIN = 800.0   # ... along motorways / trunk roads (long troughs down to river tunnels)
FADE = 60.0
EDGE = 0.3             # m of pavement kept free on each side of the lanes
HALF = 35.0            # m: half length of the chord across the road
NEAR = 3.0             # a centre line this far outside the pavement still belongs to it
MAX_SHIFT_MAIN = 4.0
MAX_SHIFT = 3.0
MARGIN = 0.6           # corridor beyond the measured edge (kerb wobble between the 4 m vertices)
stats = {}


def _level(r, eff_layer):
    t = r["tags"]
    if t.get("tunnel") not in (None, "no"):
        return None
    if t.get("bridge") not in (None, "no") or eff_layer(t) > 0:
        return None         # decks: not fitted yet (see fit)
    if eff_layer(t) < 0:
        return None
    return "g"


def _clean(g):
    """Polygons only, valid (make_valid / unions of touching pieces can leave lines and bow-ties)."""
    g = shapely.make_valid(g)
    parts = shapely.get_parts(g)
    if len(parts) and shapely.get_type_id(parts).max() > 6:           # nested collections
        parts = shapely.get_parts(parts)
    parts = parts[np.isin(shapely.get_type_id(parts), (3, 6))]
    if not len(parts):
        return Polygon()
    out = shapely.union_all(parts) if len(parts) > 1 else parts[0]
    # no slivers / spikes thinner than 0.1 m (pieces cut along shared edges): GEOS buffers of such
    # outlines came out invalid and broke later steps
    out = out.buffer(-0.05, quad_segs=1, join_style="mitre").buffer(0.05, quad_segs=1, join_style="mitre")
    out = shapely.simplify(out, 0.02)
    if not out.is_valid:
        out = out.buffer(0)
    if not out.is_valid:
        out = out.buffer(0.01, quad_segs=1).buffer(-0.01, quad_segs=1)
    return out


class Surface:
    """Dissolved carriageway surface of one level + its boundary in short pieces."""

    def __init__(self, polys):
        self.polys = np.array(polys, dtype=object)
        self.tree = shapely.STRtree(self.polys)
        u = shapely.union_all(self.polys)
        self.parts = shapely.get_parts(u)
        self.parts = self.parts[shapely.get_type_id(self.parts) == 3]
        rings = shapely.get_rings(self.parts)
        chunks = []
        for ring in rings:
            co = shapely.get_coordinates(ring)
            for a in range(0, len(co) - 1, 24):
                chunks.append(co[a:a + 25])
        self.chunks = np.array([LineString(c) for c in chunks if len(c) >= 2], dtype=object)
        self.chunk_tree = shapely.STRtree(self.chunks)

    def chords(self, P, N):
        """Per point: (left, right) distance along +-N to the pavement edge of the surface piece the
        point lies in (or within NEAR of). NaN where there is none. right may be negative (the point
        lies outside, left of... the piece starts beyond it)."""
        n = len(P)
        el = np.full(n, np.nan)
        er = np.full(n, np.nan)
        if not n or not len(self.chunks):
            return el, er
        lines = shapely.linestrings(np.stack([P - N * HALF, P + N * HALF], axis=1))
        li, ki = self.chunk_tree.query(lines, predicate="intersects")
        if not len(li):
            return el, er
        inter = shapely.intersection(lines[li], self.chunks[ki])
        co, idx = shapely.get_coordinates(inter, return_index=True)
        ch = li[idx]
        t = ((co - P[ch]) * N[ch]).sum(axis=1)
        order = np.lexsort((t, ch))
        ch, t = ch[order], t[order]
        same = ch[1:] == ch[:-1]
        a, b, c = t[:-1][same], t[1:][same], ch[:-1][same]
        keep = b - a > 0.3
        a, b, c = a[keep], b[keep], c[keep]
        if not len(a):
            return el, er
        mid = P[c] + N[c] * ((a + b) / 2)[:, None]
        inside = np.zeros(len(a), bool)
        # (against the small BGT pieces: a point-in-polygon test on the dissolved surface - one polygon
        # with 100k+ vertices for a whole motorway - took minutes per thousand points)
        inside[self.tree.query(shapely.points(mid), predicate="intersects")[0]] = True
        dist = np.where((a <= 0) & (b >= 0), 0.0, np.minimum(np.abs(a), np.abs(b)))
        ok = inside & (dist <= NEAR) & (b - a >= 2.2)
        a, b, c, dist = a[ok], b[ok], c[ok], dist[ok]
        order = np.lexsort((dist, c))
        a, b, c = a[order], b[order], c[order]
        first = np.r_[True, c[1:] != c[:-1]]
        el[c[first]] = b[first]
        er[c[first]] = -a[first]
        return el, er


def _runmed(v, size=11):
    from scipy.ndimage import median_filter
    ok = np.isfinite(v)
    if ok.sum() < 3:
        return v
    x = np.arange(len(v))
    f = np.interp(x, x[ok], v[ok])
    return median_filter(f, size=min(size, len(v) | 1), mode="nearest")


def fit(B, eff_layer, rank, slow):
    t0 = time.time()
    R = B.R
    W = (getattr(R, "bgt", None) or {}).get("roads")
    stats.clear()
    if not W:
        return
    polys, fn, lvl = W
    fn = np.asarray(fn)
    lvl = np.asarray(lvl)
    motor = np.isin(fn, MOTOR_FN)
    B.bgt_surf = {}
    for key, sel in (("g", motor & (lvl == 0)), ("u", motor & (lvl > 0))):
        ps = [polys[i] for i in np.nonzero(sel)[0]]
        if ps:
            B.bgt_surf[key] = Surface(ps)
    roads = R.roads
    main = lambda r: r["cls"] in rank and r["oneway"]
    nominal_half = lambda r: B._drive_half(r) if main(r) else r["width"] / 2
    # tunnel approaches (open troughs within APPROACH m of a tunnel mouth, along the network) keep the
    # generator's shape for now: the pavement there lies on several levels and the BGT levels of troughs
    # and the streets over them don't map onto OSM's simply
    nkey = lambda p: (round(p[0], 1), round(p[1], 1))
    at = {}
    for i, r in enumerate(roads):
        if r["cls"] in slow or len(r.get("c", ())) < 2:
            continue
        co = r["line"].coords
        for p in (co[0], co[-1]):
            at.setdefault(nkey(p), []).append(i)
    near_tunnel = set()
    front = []
    for i, r in enumerate(roads):
        if r["cls"] not in slow and r["tags"].get("tunnel") not in (None, "no", "building_passage") and len(
                r.get("c", ())) >= 2:
            co = r["line"].coords
            front += [(nkey(co[0]), 0.0), (nkey(co[-1]), 0.0)]
    seen = {}
    big = ("motorway", "trunk", "motorway_link", "trunk_link")
    while front:
        k, d = front.pop()
        if seen.get(k, 1e9) <= d:
            continue
        seen[k] = d
        for j in at.get(k, ()):
            rj = roads[j]
            if rj["tags"].get("tunnel") not in (None, "no"):
                continue
            if d >= APPROACH and rj["cls"] not in big:
                continue
            near_tunnel.add(j)
            d2 = d + rj["line"].length
            if d2 < (APPROACH_MAIN if rj["cls"] in big else APPROACH):
                co = rj["line"].coords
                o = nkey(co[-1]) if nkey(co[0]) == k else nkey(co[0])
                front.append((o, d2))
    ids = []
    for i, r in enumerate(roads):
        if r["cls"] in slow or len(r.get("c", ())) < 3 or i in near_tunnel:
            continue
        lv = _level(r, eff_layer)
        if lv is not None:
            ids.append(i)
            r["_blv"] = lv
    n_fit = n_shift = n_width = 0
    shifts = []
    cand = {"all": ids}
    for key in ("all",):
        if not ids:
            continue
        P = np.concatenate([roads[i]["c"] for i in ids])
        N = np.concatenate([roads[i]["n"] for i in ids])
        own = np.concatenate([np.full(len(roads[i]["c"]), i) for i in ids])
        pref_u = np.concatenate([np.full(len(roads[i]["c"]), roads[i]["_blv"] == "u") for i in ids])
        # per vertex the level whose pavement it lies on: a ramp the BGT has on a deck is often not
        # bridge-tagged in OSM (and the other way round); tags decide only where both levels have pavement
        ch = {k: (B.bgt_surf[k].chords(P, N) if k in B.bgt_surf else (np.full(len(P), np.nan),) * 2) for k in ("g", "u")}
        ins = {k: np.isfinite(ch[k][0]) & (ch[k][0] >= 0) & (ch[k][1] >= 0) for k in ch}
        fin = {k: np.isfinite(ch[k][0]) for k in ch}
        use_u = np.where(ins["u"] & ins["g"], pref_u,
                         np.where(ins["u"], True, np.where(ins["g"], False,
                                                           np.where(fin["u"] & fin["g"], pref_u, fin["u"]))))
        # decks are not fitted yet: one BGT deck often carries several roads and crossing decks are one
        # surface here, so vertices on deck pavement keep the generator's shape (ribbons from the lanes)
        print(f"    BGT roads: pavement dissolved + {len(P):,} chords ({time.time() - t0:.0f}s)", flush=True)
        el = np.where(use_u, np.nan, ch["g"][0])
        er = np.where(use_u, np.nan, ch["g"][1])
        lev_u = use_u
        # a surface shared with a parallel road (slip lane beside the carriageway, two carriageways
        # with only paint between them): split it between the two centre lines by their lane widths
        ok = np.isfinite(el)
        vi = np.nonzero(ok)[0]
        if len(vi):
            lines = np.array([LineString(roads[i]["c"]) for i in ids], dtype=object)
            ltree = shapely.STRtree(lines)
            segs = shapely.linestrings(np.stack([P[vi] - N[vi] * er[vi][:, None], P[vi] + N[vi] * el[vi][:, None]], axis=1))
            qi, rj = ltree.query(segs, predicate="intersects")
            other = np.array(ids)[rj]
            m = other != own[vi[qi]]
            qi, rj, other = qi[m], rj[m], other[m]
            if len(qi):
                inter = shapely.intersection(segs[qi], lines[rj])
                co, idx = shapely.get_coordinates(inter, return_index=True)
                v = vi[qi[idx]]
                oj = other[idx]
                t = ((co - P[v]) * N[v]).sum(axis=1)
                # parallel only: the other road's direction where it crosses the chord
                sj = shapely.line_locate_point(lines[rj[idx]], shapely.points(co))
                par = np.zeros(len(v), bool)
                wj = np.zeros(len(v))
                start = np.cumsum([0] + [len(roads[i]["c"]) for i in ids])
                first = dict(zip(ids, start[:-1]))
                grp = np.argsort(oj, kind="stable")
                cuts = np.nonzero(np.r_[True, oj[grp][1:] != oj[grp][:-1], True])[0]
                for a_, b_ in zip(cuts[:-1], cuts[1:]):
                    mm = grp[a_:b_]
                    j = int(oj[mm[0]])
                    rj_ = roads[j]
                    k = np.clip(np.searchsorted(rj_["s"], sj[mm]), 0, len(rj_["s"]) - 1)
                    # (the other road must be on this level there too)
                    par[mm] = (np.abs((rj_["n"][k] * N[v[mm]]).sum(axis=1)) > 0.87) & (
                        lev_u[first[j] + k] == lev_u[v[mm]])
                    wj[mm] = nominal_half(rj_)
                nh = {i: nominal_half(roads[i]) for i in ids}
                wi = np.array([nh[i] for i in own[v]])
                use = par & (np.abs(t) > wi + 0.5 * wj)
                bound = np.abs(t) * wi / np.maximum(wi + wj, 1e-6)
                for sgn, arr in ((1, el), (-1, er)):
                    mm = use & (np.sign(t) == sgn)
                    if mm.any():
                        np.minimum.at(arr, v[mm], bound[mm])
        from scipy.ndimage import gaussian_filter1d
        pos = 0
        for i in ids:
            r = roads[i]
            n = len(r["c"])
            L, Rr = el[pos:pos + n].copy(), er[pos:pos + n].copy()
            pos += n
            hh = r["half"] * r.get("fade", 1.0) if main(r) else np.full(n, r["width"] / 2)
            if main(r):
                sl, sr = B._shoulders(r)
            else:
                sl = sr = 0.0
            nom = 2 * hh + sl + sr
            # junction mouths, bus bays: the chord runs into the side road - not this road's width
            L = np.minimum(L, _runmed(L) + 1.0)
            Rr = np.minimum(Rr, _runmed(Rr) + 1.0)
            w = L + Rr
            valid = np.isfinite(w) & (w >= 0.45 * nom) & (w <= 2.2 * nom + 3.0)
            if valid.sum() < 4 or valid.mean() < 0.6:
                continue
            x = np.arange(n)
            L = np.interp(x, x[valid], L[valid])
            Rr = np.interp(x, x[valid], Rr[valid])
            sig = 1.5 if n >= 6 else 0.0
            if sig:
                L = gaussian_filter1d(L, sig, mode="nearest")
                Rr = gaussian_filter1d(Rr, sig, mode="nearest")
            r["_bf"] = (L, Rr, valid)
    print(f"    BGT roads: shared surfaces split, edges smoothed ({time.time() - t0:.0f}s)", flush=True)
    # the lanes must fit the real pavement: narrower lanes than the rulebook's (old tunnels, town
    # streets), and fewer lanes than mapped where even those don't fit
    from build_map import ROAD
    n_lw = n_ln = 0
    for i in ids:
        r = roads[i]
        if "_bf" not in r or not main(r):
            continue
        L, Rr, valid = r["_bf"]
        wq = float(np.percentile((L + Rr)[valid], 25)) - 2 * EDGE
        lw0 = ROAD[r["cls"]][1]
        if wq < r["lanes"] * MIN_LANE and r["lanes"] > 1:
            r["lanes_osm"] = r["lanes"]
            r["lanes"] = max(1, int(wq // 2.75))
            n_ln += 1
        if wq < r["lanes"] * lw0:
            r["lane_w"] = round(max(MIN_LANE, wq / r["lanes"]), 2)
            n_lw += 1
    for i in ids:
        r = roads[i]
        if main(r):
            r["half"] = B._drive_half_profile(r)
    for i in ids:
        r = roads[i]
        if "_bf" not in r:
            continue
        L, Rr, valid = r.pop("_bf")
        n = len(r["c"])
        hh = r["half"] * r.get("fade", 1.0) if main(r) else np.full(n, r["width"] / 2)
        if main(r):
            sl, sr = B._shoulders(r)
        else:
            sl = sr = 0.0
        if True:
            w = L + Rr
            # where the centre line belongs inside the real pavement
            if main(r):
                spare = w - 2 * hh
                frac = sl / (sl + sr) if sl + sr > 0 else 0.5
                target = np.where(spare >= 0, L - spare * frac - hh, (L - Rr) / 2)
                lim = MAX_SHIFT_MAIN
            else:
                target = (L - Rr) / 2
                lim = MAX_SHIFT
            # a line that would have to move further than that lies beside this pavement, not on it
            far = np.abs(target) > lim + 1.0
            if far.mean() > 0.4:
                continue
            target = _runmed(np.where(far, np.nan, target), 9 if main(r) else 15)
            sh = np.clip(target, -lim, lim)
            if n >= 6:
                sh = gaussian_filter1d(sh, 3.0 if main(r) else 4.0, mode="nearest")
            valid = valid & ~far
            if np.abs(sh).max() < 0.15:
                sh = np.zeros(n)
            r["bgt_fit"] = (L - sh, Rr + sh, valid, sh)
            n_fit += 1
    stats.update(lane_w=n_lw, lanes=n_ln)
    # where a fitted road carries straight on into one that is not fitted (a tunnel, a deck, a trough near
    # a tunnel, a road the BGT doesn't know) it comes back to the generator's line and width over FADE m:
    # the unfitted piece stays where OSM has it, and a sideways step at the joint is worse than either
    def into(rr, k):
        co = rr["line"].coords
        c = rr["c"]
        if nkey(co[0]) == k:
            v = c[min(3, len(c) - 1)] - c[0]
        else:
            v = c[max(0, len(c) - 4)] - c[-1]
        nv = float(np.hypot(*v))
        return v / nv if nv > 1e-6 else np.zeros(2)
    n_fade = 0
    for i in ids:
        r = roads[i]
        f = r.get("bgt_fit")
        if f is None:
            continue
        co = r["line"].coords
        L, Rr, valid, sh = f
        n = len(r["c"])
        s_ = r["s"]
        keep = np.ones(n)
        for at_end, k in ((False, nkey(co[0])), (True, nkey(co[-1]))):
            me = into(r, k)
            for j in at.get(k, ()):
                if j == i or roads[j].get("bgt_fit") is not None or len(roads[j].get("c", ())) < 2:
                    continue
                if float(np.dot(me, into(roads[j], k))) < -0.8:
                    d = (s_[-1] - s_) if at_end else s_
                    x = np.clip(d / FADE, 0.0, 1.0)
                    keep = np.minimum(keep, x * x * (3 - 2 * x))
                    break
        if keep.min() < 1.0:
            hh = r["half"] * r.get("fade", 1.0) if main(r) else np.full(n, r["width"] / 2)
            sl, sr = B._shoulders(r) if main(r) else (0.0, 0.0)
            L0, R0 = L + sh, Rr - sh                 # edges from the unshifted line
            sh2 = sh * keep
            r["bgt_fit"] = ((hh + sl) + (L0 - sh2 - (hh + sl)) * keep, (hh + sr) + (R0 + sh2 - (hh + sr)) * keep,
                            valid, sh2)
            n_fade += 1
    stats["faded"] = n_fade
    # continuity: joined one-way pieces (pred / succ) share the shift at their joint
    for i, r in enumerate(roads):
        f = r.get("bgt_fit")
        j = r.get("succ")
        if f is None or j is None or roads[j].get("bgt_fit") is None:
            continue
        g = roads[j]["bgt_fit"]
        d = (g[3][0] - f[3][-1]) / 2
        if abs(d) < 0.05:
            continue
        for rr, ff, at_end, dd in ((r, f, True, d), (roads[j], g, False, -d)):
            s = rr["s"]
            ramp = np.clip(1.0 - ((s[-1] - s) if at_end else s) / 30.0, 0.0, 1.0)
            add = dd * ramp
            rr["bgt_fit"] = (ff[0] - add, ff[1] + add, ff[2], ff[3] + add)
    for r in roads:
        f = r.get("bgt_fit")
        if f is None:
            continue
        L, Rr, valid, sh = f
        if np.abs(sh).max() >= 0.15:
            r["c"] = r["c"] + r["n"] * sh[:, None]
            from build_map import vertex_normals, cumdist
            r["n"] = vertex_normals(r["c"])
            r["s"] = cumdist(r["c"])
            n_shift += 1
            shifts.append(float(np.abs(sh).max()))
        r["bgt_lr"] = (L, Rr)
        r["bgt_valid"] = valid
        del r["bgt_fit"]
        if not main(r):
            w = float(np.percentile((L + Rr)[valid], 25))       # (edge lines stay on the narrower stretches)
            new = float(np.clip(w, 0.75 * r["width"], 1.4 * r["width"]))
            if abs(new - r["width"]) > 0.2:
                r["width"] = round(new, 2)
                r["half"] = B._drive_half_profile(r)
                n_width += 1
    stats.update(fit=n_fit, shifted=n_shift, width=n_width)
    sh_ = np.array(shifts) if shifts else np.zeros(1)
    print(f"  BGT roads: {n_fit:,} of {sum(len(v) for v in cand.values()):,} motor roads fitted to the real "
          f"pavement; {n_shift:,} centre lines moved (median {np.median(sh_):.1f} m, {int((sh_ > 2).sum())} over 2 m), "
          f"{n_width:,} widths taken from the pavement; lanes narrowed to fit on {n_lw:,} carriageways, "
          f"fewer lanes than mapped on {n_ln:,}; {stats.get('faded', 0):,} come back to the mapped line where they "
          f"join an unfitted road, {len(near_tunnel):,} near tunnels left alone ({time.time() - t0:.0f}s)", flush=True)


def surfaces(B, slow):
    """Ground roads fitted to the BGT take the real pavement along them as their surface."""
    t0 = time.time()
    S = (getattr(B, "bgt_surf", None) or {}).get("g")
    if S is None:
        return
    roads = B.R.roads
    todo = []
    corr = []
    for i, r in enumerate(roads):
        if "bgt_lr" not in r or r.get("elev") or r["cls"] in slow:
            continue
        t = r["tags"]
        if t.get("bridge") not in (None, "no") and r.get("H", 0) > 0:
            continue
        L, Rr = r["bgt_lr"]
        c, n = r["c"], r["n"]
        left = c + n * (L + MARGIN)[:, None]
        right = c - n * (Rr + MARGIN)[:, None]
        try:
            g = shapely.make_valid(Polygon(np.vstack([left, right[::-1]])))
        except (ValueError, shapely.errors.GEOSException):
            continue
        todo.append(i)
        corr.append(g)
    if not todo:
        return
    corr = np.array(corr, dtype=object)
    ci, pi = S.tree.query(corr, predicate="intersects")
    pieces = shapely.intersection(corr[ci], S.polys[pi])
    order = np.argsort(ci, kind="stable")
    ci, pieces = ci[order], pieces[order]
    starts = np.searchsorted(ci, np.arange(len(todo)))
    ends = np.searchsorted(ci, np.arange(len(todo)), side="right")
    n_real = n_mixed = 0
    done = []
    for k, i in enumerate(todo):
        r = roads[i]
        if ends[k] == starts[k]:
            continue
        real = shapely.union_all(pieces[starts[k]:ends[k]])
        real = shapely.make_valid(real)
        gen = B.road_polys[i]
        if real.is_empty or real.area < 0.4 * gen.area:
            continue
        cover = float(r["bgt_valid"].mean())
        strip = LineString(r["c"]).buffer(min(1.5, r["width"] / 4), quad_segs=1, cap_style="flat")
        if cover >= 0.9:
            B.road_polys[i] = shapely.make_valid(shapely.union_all([real, strip]))
            n_real += 1
        else:
            B.road_polys[i] = shapely.make_valid(shapely.union_all([real, gen]))
            n_mixed += 1
        r["bgt_surf"] = True
        done.append(i)
    # pavement nobody claimed (junction interiors, corner flares, bays): to the nearest fitted road
    done = np.array(done, dtype=int)
    n_left = 0
    left_area = 0.0
    spare = []
    if len(done):
        dp = np.array([B.road_polys[i] for i in done], dtype=object)
        dtree = shapely.STRtree(dp)
        lines = np.array([LineString(roads[i]["c"]) for i in done], dtype=object)
        # what is already some road's surface: every motor road, fitted or not (pavement of a road that
        # was left alone - a trough beside a tunnel, a deck's ground part - must not go to its neighbour:
        # the neighbour's height would be drawn there)
        allm = [i for i, r in enumerate(roads) if r["cls"] not in slow and len(r.get("c", ())) >= 2
                and r["tags"].get("tunnel") in (None, "no") and not B.road_polys[i].is_empty]
        ap = np.array([B.road_polys[i] for i in allm], dtype=object)
        atree = shapely.STRtree(ap)
        bi, ai = atree.query(S.polys, predicate="intersects")
        order = np.argsort(bi, kind="stable")
        bi, ai = bi[order], ai[order]
        add = {}
        ub = np.unique(bi)
        st = np.searchsorted(bi, ub)
        en = np.searchsorted(bi, ub, side="right")
        touched = np.zeros(len(S.polys), bool)
        touched[ub] = True
        for b, a_, e_ in zip(ub, st, en):
            try:
                rest = shapely.difference(S.polys[b], shapely.union_all(ap[ai[a_:e_]]), grid_size=0.01)
            except shapely.errors.GEOSException:
                continue
            for piece in shapely.get_parts(rest):
                if piece.geom_type != "Polygon" or piece.area < 3.0:
                    continue
                # to a fitted road whose surface it touches (the nearest centre line among those)
                near = dtree.query(piece, predicate="dwithin", distance=0.3) if piece.area < 1500.0 else ()
                if len(near):                  # (bigger = a paved yard / square: drawn as plain asphalt)
                    k = near[int(np.argmin(shapely.distance(lines[near], piece)))]
                    add.setdefault(int(done[k]), []).append(piece)
                    n_left += 1
                    left_area += piece.area
                else:
                    spare.append(piece)
        for i, ps in add.items():
            B.road_polys[i] = shapely.make_valid(shapely.union_all([B.road_polys[i]] + ps))
        # carriageway no road touches at all (car park aisles, yards OSM has no road for)
        for b in np.nonzero(~touched)[0]:
            if S.polys[b].area > 20.0:
                spare.append(S.polys[b])
    for i in done:
        B.road_polys[i] = _clean(B.road_polys[i])
    spare = [g for g in (_clean(p) for p in spare) if not g.is_empty]
    B.bgt_spare = spare
    stats.update(real=n_real, mixed=n_mixed, leftover=n_left)
    print(f"  BGT roads: {n_real:,} road surfaces are the real pavement, {n_mixed:,} partly; {n_left:,} unclaimed "
          f"pieces ({left_area:,.0f} m2: junction interiors, corner flares) went to the nearest road, "
          f"{len(spare):,} paved areas without a road ({time.time() - t0:.0f}s)", flush=True)
