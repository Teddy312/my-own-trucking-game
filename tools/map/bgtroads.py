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
APPROACH = 0.0         # m along the network from a tunnel mouth that keeps the generator's shape. 0 since 2026-12-09
                       # (pavement per level, tunnels fitted): the approaches are fitted like any road ...
APPROACH_MAIN = 800.0  # ... except along motorways (long troughs down to river tunnels, interchanges right behind
                       # them): fitting those helped at three tunnels but broke the Beneluxplein (see CLAUDE.md).
                       # NLMAP_BGT_APPROACH="a,b" sets both for a trial
FADE = 60.0
EDGE = 0.3             # m of pavement kept free on each side of the lanes
HALF = 35.0            # m: half length of the chord across the road
NEAR = 3.0             # a centre line this far outside the pavement still belongs to it
MAX_SHIFT_MAIN = 4.0
MAX_SHIFT = 3.0
SQUEEZE = 0.72         # lanes are never squeezed below this share of their width to stay on the pavement
REACH = 8.0            # m beyond a road's own edge that unclaimed pavement may still go to it
CELL = 5.0             # m: unclaimed pavement is handed out in cells of this size
LEVEL_GAP = 1.0        # m: no unclaimed pavement edge to edge with another road's surface this much higher / lower
LEVEL_W = 3.0          # m of distance that 1 m of height misfit (road vs measured ground) counts for
END_ZONE = 12.0        # m of a ground road's own outline kept where it meets a deck / tunnel piece
STRUCT_VALID = 0.85    # share of a deck's / tunnel's vertices that need a real chord for it to be fitted
MARGIN = 0.6           # corridor beyond the measured edge (kerb wobble between the 4 m vertices)
stats = {}


def _approach():
    """(APPROACH, APPROACH_MAIN), or the trial values from the environment NLMAP_BGT_APPROACH="a,b"."""
    import os
    v = os.environ.get("NLMAP_BGT_APPROACH")
    if v:
        a, b = (float(x) for x in v.split(","))
        return a, b
    return APPROACH, APPROACH_MAIN


def _level(r, eff_layer):
    """The BGT level (relatieve hoogteligging) a road is expected on: 0 = ground, > 0 decks, < 0 tunnels.
    Only a preference: per vertex the pavement the line really lies on decides (fit)."""
    t = r["tags"]
    lay = int(eff_layer(t))
    if t.get("tunnel") not in (None, "no", "building_passage"):
        return min(-1, lay)
    if t.get("bridge") not in (None, "no"):
        return max(1, lay)
    return int(np.clip(lay, -1, 1))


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
    # one 1 mm grid for every surface: edges of neighbouring roads cut from the same BGT pieces were a hair
    # apart, and unions of them threw "non-noded intersection" (two full builds stopped on it, 11 Dec)
    try:
        snapped = shapely.set_precision(out, 0.001)
        ps = shapely.get_parts(snapped)
        ps = ps[np.isin(shapely.get_type_id(ps), (3, 6))]
        if len(ps):
            out = shapely.union_all(ps) if len(ps) > 1 else ps[0]
    except shapely.errors.GEOSException:
        pass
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

    def chords(self, P, N, every=None):
        """Per point: (left, right) distance along +-N to the pavement edge of the surface piece the
        point lies in (or within NEAR of). NaN where there is none. right may be negative (the point
        lies outside, left of... the piece starts beyond it). every = a list: gets (point index, from, to)
        of every stretch of pavement along the chords."""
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
        if every is not None:
            every.append((c[inside], a[inside], b[inside]))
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
    for l in sorted(set(lvl[motor].tolist())):
        # one surface per level: a deck and the road under it, a tunnel and the street over it never
        # dissolve into one pavement (key "g" = the ground level, for surfaces())
        B.bgt_surf[int(l)] = Surface([polys[i] for i in np.nonzero(motor & (lvl == l))[0]])
    if 0 in B.bgt_surf:
        B.bgt_surf["g"] = B.bgt_surf[0]
    levels = [l for l in B.bgt_surf if l != "g"]
    roads = R.roads
    main = lambda r: r["cls"] in rank and r["oneway"]
    nominal_half = lambda r: B._drive_half(r) if main(r) else r["width"] / 2
    # tunnel approaches (open troughs within APPROACH m of a tunnel mouth, along the network) used to keep
    # the generator's shape: with one dissolved pavement for all levels the troughs and the streets over them
    # got mixed up. APPROACH is 0 now (pavement per level); motorways keep APPROACH_MAIN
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
    app, app_main = _approach()
    for i, r in enumerate(roads):
        if app_main <= 0:
            break
        if r["cls"] not in slow and r["tags"].get("tunnel") not in (None, "no", "building_passage") and len(
                r.get("c", ())) >= 2:
            co = r["line"].coords
            front += [(nkey(co[0]), 0.0), (nkey(co[-1]), 0.0)]
    seen = {}
    big = ("motorway", "motorway_link")
    while front:
        k, d = front.pop()
        if seen.get(k, 1e9) <= d:
            continue
        seen[k] = d
        for j in at.get(k, ()):
            rj = roads[j]
            if rj["tags"].get("tunnel") not in (None, "no"):
                continue
            if d >= app and rj["cls"] not in big:
                continue
            near_tunnel.add(j)
            d2 = d + rj["line"].length
            if d2 < (app_main if rj["cls"] in big else app):
                co = rj["line"].coords
                o = nkey(co[-1]) if nkey(co[0]) == k else nkey(co[0])
                front.append((o, d2))
    ids = []
    for i, r in enumerate(roads):
        if r["cls"] in slow or len(r.get("c", ())) < 3:
            continue
        if i in near_tunnel:
            r["bgt_why"] = "near a tunnel"
            continue
        if r.get("hand_moved"):
            r["bgt_why"] = "moved in the map editor"      # the hand-set line wins over the measured pavement
            continue
        ids.append(i)
        r["_blv"] = _level(r, eff_layer)
    n_fit = n_shift = n_width = n_sq = 0
    squeeze = []
    shifts = []
    cand = {"all": ids}
    for key in ("all",):
        if not ids:
            continue
        P = np.concatenate([roads[i]["c"] for i in ids])
        N = np.concatenate([roads[i]["n"] for i in ids])
        own = np.concatenate([np.full(len(roads[i]["c"]), i) for i in ids])
        want = np.concatenate([np.full(len(roads[i]["c"]), roads[i]["_blv"]) for i in ids])
        start = np.cumsum([0] + [len(roads[i]["c"]) for i in ids])
        # per vertex the level whose pavement it lies on: decks (lvl > 0), tunnels (< 0) and the ground are
        # separate surfaces. A ramp the BGT has on a deck is often not bridge-tagged in OSM (and the other
        # way round), so the pavement under the vertex decides; the tags only where several levels have
        # pavement there (a viaduct and the road below it), and a road stays on the level most of it is on
        NOLEV = 99
        el = np.full(len(P), np.nan)
        er = np.full(len(P), np.nan)
        lev = np.full(len(P), NOLEV, dtype=np.int64)
        score = np.full(len(P), np.inf)
        pts = None
        chs = {}
        allint = {}
        for l in levels:
            S_ = B.bgt_surf[l]
            if l == 0:
                sel = np.arange(len(P))
            else:
                if pts is None:
                    pts = shapely.points(P)
                sel = np.unique(S_.tree.query(pts, predicate="dwithin", distance=NEAR + 1.0)[0])
            if not len(sel):
                continue
            ev = []
            a_, b_ = S_.chords(P[sel], N[sel], ev)
            chs[l] = (sel, a_, b_)
            if ev:
                allint[l] = (sel[ev[0][0]], ev[0][1], ev[0][2])
        # a chord is plausible when it is about as wide as the road: the pavement of a road crossing under /
        # over the line is cut lengthways there (far too wide, or no edges at all within reach)
        nomr = np.array([2 * nominal_half(roads[i]) + sum(B._shoulders(roads[i]) if main(roads[i]) else (0.0, 0.0))
                         for i in ids])
        nomv = np.repeat(nomr, np.diff(start))

        def plaus(sel, a_, b_):
            w_ = a_ + b_
            return np.isfinite(w_) & (a_ >= 0) & (b_ >= 0) & (w_ >= 0.45 * nomv[sel]) & (w_ <= 2.2 * nomv[sel] + 3.0)
        # the level most of each road lies on (plausibly), preferring the tagged side (deck / tunnel / ground)
        home = np.full(len(P), NOLEV, dtype=np.int64)
        if len(chs) > 1:
            cnt = {}
            for l, (sel, a_, b_) in chs.items():
                rid = np.searchsorted(start, sel[plaus(sel, a_, b_)], side="right") - 1
                cnt[l] = np.bincount(rid, minlength=len(ids))
            ls = sorted(cnt)
            M = np.stack([cnt[l] for l in ls]).astype(float)
            wr = np.array([roads[i]["_blv"] for i in ids])
            la = np.array(ls)[:, None]
            M = M * np.where(np.sign(la) == np.sign(wr)[None, :], 1.0, 0.7) - 0.01 * np.abs(la - wr[None, :])
            hb = np.array(ls)[np.argmax(M, axis=0)]
            hb = np.where(M.max(axis=0) > 0, hb, NOLEV)
            home = np.repeat(hb, np.diff(start))
        for l, (sel, a_, b_) in chs.items():
            fin_ = np.isfinite(a_)
            ins_ = fin_ & (a_ >= 0) & (b_ >= 0)
            # inside beats near; a plausible width beats none; then the road's home level; then the tags
            sc = (np.where(ins_, 0.0, 10.0) + np.where(plaus(sel, a_, b_), 0.0, 3.0)
                  + np.where(home[sel] == l, 0.0, 1.0) + 0.1 * np.abs(l - want[sel]))
            sc = np.where(fin_, sc, np.inf)
            better = sc < score[sel]
            v_ = sel[better]
            el[v_], er[v_], lev[v_], score[v_] = a_[better], b_[better], l, sc[better]
        # pavement carries on across a level boundary: where a deck (or tunnel) piece and a ground piece lie
        # edge to edge along the chord - a skew bridge joint - the two stretches are one carriageway there
        # (stacked pavement overlaps instead and is never joined)
        n_join = 0
        for _ in range(2):
            for l, (c2, a2, b2) in allint.items():
                m = (lev[c2] != l) & np.isfinite(el[c2]) & (np.abs(l - lev[c2]) == 1)
                if not m.any():
                    continue
                c3, a3, b3 = c2[m], a2[m], b2[m]
                lt = (np.abs(a3 - el[c3]) < 0.5) & (b3 > el[c3] + 0.3)
                rt = (np.abs(b3 + er[c3]) < 0.5) & (-a3 > er[c3] + 0.3)
                if lt.any():
                    np.maximum.at(el, c3[lt], b3[lt])
                if rt.any():
                    np.maximum.at(er, c3[rt], -a3[rt])
                n_join += int(lt.sum() + rt.sum())
        stats["joined"] = n_join
        del chs, pts, allint
        print(f"    BGT roads: pavement dissolved per level {sorted(levels)} + {len(P):,} chords "
              f"({time.time() - t0:.0f}s)", flush=True)
        lev_u = lev
        # a surface shared with a parallel road (slip lane beside the carriageway, two carriageways
        # with only paint between them): split it between the two centre lines by their lane widths
        ok = np.isfinite(el)
        vi = np.nonzero(ok)[0]
        shared = np.full(len(P), -1, dtype=np.int64)
        open_l = np.zeros(len(P), bool)        # the pavement carries on to a parallel road on this side:
        open_r = np.zeros(len(P), bool)        # no parapet / tunnel wall between the two (decks, tubes)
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
                # (who shares the pavement with whom: one continuous pavement has one height - surface.conform)
                su = np.nonzero(use)[0]
                su = su[np.argsort(-np.abs(t[su]), kind="stable")]         # the nearest one wins (written last)
                shared[v[su]] = oj[su]
                bound = np.abs(t) * wi / np.maximum(wi + wj, 1e-6)
                for sgn, arr, op in ((1, el, open_l), (-1, er, open_r)):
                    mm = use & (np.sign(t) == sgn)
                    if mm.any():
                        np.minimum.at(arr, v[mm], bound[mm])
                        op[v[mm]] = True
        from scipy.ndimage import gaussian_filter1d
        pos = 0
        for i in ids:
            r = roads[i]
            n = len(r["c"])
            L, Rr = el[pos:pos + n].copy(), er[pos:pos + n].copy()
            if (shared[pos:pos + n] >= 0).any():
                r["bgt_shared"] = shared[pos:pos + n].copy()
                r["bgt_open"] = (open_l[pos:pos + n].copy(), open_r[pos:pos + n].copy())
            r["_blev"] = lev[pos:pos + n].copy()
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
            # decks and tunnels are drawn from these edges alone (a ground road's surface is the pavement
            # itself, patched with the generator's where the fit has gaps): they need nearly all of it
            lv_ = r["_blev"]
            struct = r["_blv"] != 0 or float((lv_[valid] != 0).mean() if valid.any() else 0.0) > 0.3
            if valid.sum() < 4 or valid.mean() < (STRUCT_VALID if struct else 0.6):
                fin_ = np.isfinite(w)
                r["bgt_why"] = (f"valid {valid.mean():.2f} of {n}: no pavement {1 - fin_.mean():.2f}, narrow "
                                f"{(fin_ & (w < 0.45 * nom)).mean():.2f}, wide {(fin_ & (w > 2.2 * nom + 3.0)).mean():.2f}"
                                f" (nominal {np.median(nom):.1f}, median {np.nanmedian(w) if fin_.any() else -1:.1f})")
                continue
            x = np.arange(n)
            # (the chords as measured, for the lane squeeze below: smoothing hides a notch in the kerb)
            r["_braw"] = (np.where(valid, L, np.nan), np.where(valid, Rr, np.nan))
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
                r["bgt_why"] = f"beside the pavement: {far.mean():.2f} of the line would move over {lim + 1:.0f} m"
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
            r["bgt_keep"] = keep
    stats["faded"] = n_fade
    # continuity: road pieces that carry straight on into each other (pred / succ, the two sides of a node on
    # one road, a carriageway and the branch it splits into) leave the node with ONE sideways shift - the
    # mean of what each measured, by road size - and come back to their own within 30 m (or their length).
    # Ribbons (decks, tunnels) show every sideways jog between two pieces as a notch in the deck edge.
    corr = {}
    n_cont = 0
    for k, lst in at.items():
        fl = [j for j in lst if roads[j].get("bgt_fit") is not None]
        if len(fl) < 2:
            continue
        ends_ = []
        for j in fl:
            rj = roads[j]
            e_ = -1 if nkey(rj["line"].coords[0]) != k else 0
            if e_ == 0 and nkey(rj["line"].coords[-1]) == k and len(rj["c"]) > 2:
                continue                      # (a loop: both ends here)
            ends_.append((j, e_, into(rj, k), rj["n"][e_] * rj["bgt_fit"][3][e_], nominal_half(rj)))
        if len(ends_) < 2:
            continue
        big = max(range(len(ends_)), key=lambda q: ends_[q][4])
        grp = [q for q in range(len(ends_)) if q == big or float(np.dot(ends_[q][2], ends_[big][2])) < -0.8
               or roads[ends_[big][0]].get("pred") == ends_[q][0] or roads[ends_[big][0]].get("succ") == ends_[q][0]]
        if len(grp) < 2:
            continue
        wsum = sum(ends_[q][4] for q in grp)
        D = sum(ends_[q][3] * ends_[q][4] for q in grp) / max(wsum, 1e-6)
        for q in grp:
            j, e_, _, _, _ = ends_[q]
            rj = roads[j]
            d = float(np.dot(D, rj["n"][e_])) - float(rj["bgt_fit"][3][e_])
            if abs(d) >= 0.03:
                corr.setdefault(j, {})[e_] = d
                n_cont += 1
    for j, dd in corr.items():
        rj = roads[j]
        ff = rj["bgt_fit"]
        s_ = rj["s"]
        Lr = max(min(30.0, float(s_[-1])), 1e-3)
        add = np.zeros(len(s_))
        if 0 in dd:
            add += dd[0] * np.clip(1.0 - s_ / Lr, 0.0, 1.0)
        if -1 in dd:
            add += dd[-1] * np.clip(1.0 - (s_[-1] - s_) / Lr, 0.0, 1.0)
        rj["bgt_fit"] = (ff[0] - add, ff[1] + add, ff[2], ff[3] + add)
    stats["continuity"] = n_cont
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
        raw = r.pop("_braw", None)
        if raw is not None:
            r["_braw2"] = np.fmin(raw[0] - sh, raw[1] + sh)       # (NaN-safe: the nearer real edge as measured)
        r["bgt_lev"] = r["_blev"]
        del r["bgt_fit"]
        squeeze.append(r)
        if not main(r):
            w = float(np.percentile((L + Rr)[valid], 25))       # (edge lines stay on the narrower stretches)
            new = float(np.clip(w, min(r["width"], max(2.8, 0.6 * r["width"])), 1.4 * r["width"]))
            if abs(new - r["width"]) > 0.2:
                r["width"] = round(new, 2)
                r["half"] = B._drive_half_profile(r)
                n_width += 1
    # the lanes stay on the real pavement: where it is locally narrower than the lane block (a lane that
    # really ends earlier than mapped, a narrowing, a line that could not be centred) the lanes are squeezed
    # like at a lane drop, to SQUEEZE of their width at most (r["fade"]: markings, road graph, AI lanes)
    for r in squeeze:
        L, Rr = r["bgt_lr"]
        valid = r["bgt_valid"]
        fade = np.asarray(r["fade"], float) if "fade" in r else np.ones(len(L))
        blk = np.maximum(np.broadcast_to(np.asarray(r["half"], float), L.shape) * fade, 0.5)
        low = np.minimum(L, Rr)
        raw = r.pop("_braw2", None)
        if raw is not None and len(raw) == len(low):
            # a notch between the smoothed edges (the kerb steps in after a bay): in a trough the wall or
            # bank stands right at that kerb, so the lanes must clear the edge as measured
            low = np.where(np.isfinite(raw), np.minimum(low, raw), low)
        # (only where the lanes would overhang the pavement by more than 0.3 m: kerb wobble is not a narrowing)
        f2 = np.where(valid & (blk - low > 0.3), np.clip((low + 0.1) / blk, SQUEEZE, 1.0), 1.0)
        if f2.min() < 0.97:
            if len(f2) >= 5:
                from scipy.ndimage import minimum_filter1d
                f2 = np.minimum(1.0, gaussian_filter1d(minimum_filter1d(f2, 3, mode="nearest"), 1.0, mode="nearest"))
            r["fade"] = fade * f2
            r["sq"] = f2          # (lanes.py: a squeeze narrows every lane, a taper / gore ends one)
            n_sq += 1
    n_deck = n_tun = 0
    for i in ids:
        r = roads[i]
        lv_ = r.pop("_blev", None)
        r.pop("_blv", None)
        r.pop("_braw", None)
        r.pop("_braw2", None)
        if "bgt_lr" in r and lv_ is not None:
            on = lv_[r["bgt_valid"]]
            n_deck += bool((on > 0).mean() > 0.5) if len(on) else 0
            n_tun += bool((on < 0).mean() > 0.5) if len(on) else 0
    stats.update(fit=n_fit, shifted=n_shift, width=n_width, decks=n_deck, tunnels=n_tun)
    sh_ = np.array(shifts) if shifts else np.zeros(1)
    print(f"  BGT roads: {n_fit:,} of {sum(len(v) for v in cand.values()):,} motor roads fitted to the real "
          f"pavement; {n_shift:,} centre lines moved (median {np.median(sh_):.1f} m, {int((sh_ > 2).sum())} over 2 m), "
          f"{n_width:,} widths taken from the pavement; {n_deck:,} of them on deck pavement, {n_tun:,} in tunnels; lanes narrowed to fit on {n_lw:,} carriageways, "
          f"fewer lanes than mapped on {n_ln:,}, squeezed locally on {n_sq:,}; {stats.get('faded', 0):,} come back to the mapped line where they "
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
    # + the pavement of another level where a ground road's line lies on it (a road the BGT has on a deck
    # or in an underpass that the generator draws on the ground: without it the surface had a hole there)
    for l, S2 in B.bgt_surf.items():
        if l in ("g", 0):
            continue
        use = np.array([k for k, i in enumerate(todo) if "bgt_lev" in roads[i]
                        and int(((roads[i]["bgt_lev"] == l) & roads[i]["bgt_valid"]).sum()) >= 2], dtype=np.int64)
        if not len(use):
            continue
        cj, pj = S2.tree.query(corr[use], predicate="intersects")
        if len(cj):
            ci = np.r_[ci, use[cj]]
            pieces = np.r_[pieces, shapely.intersection(corr[use[cj]], S2.polys[pj])]
    order = np.argsort(ci, kind="stable")
    ci, pieces = ci[order], pieces[order]
    starts = np.searchsorted(ci, np.arange(len(todo)))
    ends = np.searchsorted(ci, np.arange(len(todo)), side="right")
    n_real = n_mixed = 0
    done = []
    # ends that meet a structure (a deck, a tunnel, a road with built parts): the BGT cuts the pavement at the
    # real bridge joint, often skew and some metres from the OSM node where the ribbon starts
    nk = lambda p: (round(p[0], 1), round(p[1], 1))
    struct_at = set()
    for r in roads:
        if r["cls"] in slow or len(r.get("c", ())) < 2:
            continue
        if r.get("elev") or r["tags"].get("tunnel") not in (None, "no"):
            co = r["line"].coords
            struct_at.add(nk(co[0]))
            struct_at.add(nk(co[-1]))
    n_ends = 0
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
        gen = shapely.make_valid(gen)
        ends_gen = []
        co_ = r["line"].coords
        for e_, key_ in ((0, nk(co_[0])), (-1, nk(co_[-1]))):
            if key_ in struct_at:
                # ... so the last metres up to the node are the road's own outline too (no gap at the joint)
                c_ = r["c"]
                seg = LineString([c_[e_], c_[e_] + (c_[1] - c_[0] if e_ == 0 else c_[-2] - c_[-1])
                                  / max(float(np.hypot(*(c_[1] - c_[0] if e_ == 0 else c_[-2] - c_[-1]))), 1e-6) * END_ZONE])
                ends_gen.append(shapely.intersection(gen, seg.buffer(r["width"] + 10.0, quad_segs=1, cap_style="flat")))
                n_ends += 1
        if cover >= 0.9:
            parts = [real, strip] + ends_gen
            keep = r.get("bgt_keep")
            if keep is not None and keep.min() < 0.999:
                # where the road comes back to the generator's line and edges (it joins an unfitted road)
                # its surface is the generator's too
                m = np.r_[False, keep < 0.999, False]
                for a_, b_ in zip(np.nonzero(m[1:] & ~m[:-1])[0], np.nonzero(~m[1:] & m[:-1])[0]):
                    a_, b_ = max(0, a_ - 1), min(len(keep), b_ + 1)
                    if b_ - a_ >= 2:
                        zone = LineString(r["c"][a_:b_]).buffer(r["width"] + 10.0, quad_segs=1, cap_style="flat")
                        parts.append(shapely.intersection(gen, zone))
            B.road_polys[i] = shapely.make_valid(shapely.union_all(parts))
            n_real += 1
        else:
            B.road_polys[i] = shapely.make_valid(shapely.union_all([real, gen]))
            n_mixed += 1
        r["bgt_surf"] = True
        done.append(i)
    # pavement nobody claimed (junction interiors, corner flares, bays, paved medians, the real carriageway
    # of a road that could not be fitted): each part goes to a ground road RIGHT THERE - the nearest centre
    # lines first, and only what lies within that road's own reach. (A whole piece used to go to one fitted
    # road it touched anywhere: a 300 m median strip took the height of a road 180 m away, 4 m higher, and
    # the carriageway beside it was drawn climbing onto it - Jessie's "terrain through the road" reports.)
    done = np.array(done, dtype=int)
    n_left = n_gap = n_fail = 0
    left_area = 0.0
    spare = []
    got = set()
    if len(done):
        # what is already some road's surface: every motor road, fitted or not (pavement of a road that
        # was left alone - a trough beside a tunnel, a deck's ground part - must not go to its neighbour:
        # the neighbour's height would be drawn there)
        allm = [i for i, r in enumerate(roads) if r["cls"] not in slow and len(r.get("c", ())) >= 2
                and r["tags"].get("tunnel") in (None, "no") and not B.road_polys[i].is_empty]
        ap = np.array([B.road_polys[i] for i in allm], dtype=object)
        atree = shapely.STRtree(ap)
        # who may take a part: pure ground roads (their surface is drawn from road_polys)
        rec = np.array([i for i in allm if not roads[i].get("elev")], dtype=int)
        rp = np.array([B.road_polys[i] for i in rec], dtype=object)
        rtree = shapely.STRtree(rp)
        rlines = np.array([LineString(roads[i]["c"]) for i in rec], dtype=object)

        ecache = {}

        def edge(i):
            if i in ecache:
                return ecache[i]
            ecache[i] = v_ = _edge(i)
            return v_

        def _edge(i):
            r = roads[i]
            lr = r.get("bgt_lr")
            h = float(max(np.max(lr[0]), np.max(lr[1]))) if lr is not None else r["width"] / 2 + 1.0
            return min(h, r["width"] + 4.0)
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
                near = rtree.query(piece, predicate="dwithin", distance=0.3)
                if len(near):
                    near = near[np.argsort(shapely.distance(rlines[near], piece), kind="stable")]
                if not len(near):
                    if piece.area >= 20.0:
                        spare.append(piece)
                    continue
                try:
                    near = near[:10]
                    # in cells of CELL m: each cell to the road it lies nearest to (beyond that road's own edge)
                    # whose height fits the measured ground there best - a strip along one road never goes to
                    # another road that merely comes close somewhere, or that lies on another level
                    x0, y0, x1, y1 = piece.bounds
                    if max(x1 - x0, y1 - y0) > 1.6 * CELL:
                        gx = np.arange(np.floor(x0 / CELL), np.ceil(x1 / CELL)) * CELL
                        gy = np.arange(np.floor(y0 / CELL), np.ceil(y1 / CELL)) * CELL
                        GX, GY = np.meshgrid(gx, gy)
                        boxes = shapely.box(GX.ravel(), GY.ravel(), GX.ravel() + CELL, GY.ravel() + CELL)
                        boxes = boxes[shapely.intersects(boxes, piece)]
                        try:
                            cells = shapely.intersection(boxes, piece, grid_size=0.01)
                        except shapely.errors.GEOSException:
                            cells = np.array([piece], dtype=object)
                        cells = shapely.get_parts(cells)
                        cells = cells[(shapely.get_type_id(cells) == 3) & (shapely.area(cells) >= 0.05)]
                    else:
                        cells = np.array([piece], dtype=object)
                    if not len(cells):
                        continue
                    reps = shapely.point_on_surface(cells)
                    xy = shapely.get_coordinates(reps)
                    za = B.T.raster(xy[:, 0], xy[:, 1])
                    cost = np.full((len(near), len(cells)), np.inf)
                    for a2, k in enumerate(near):
                        i = int(rec[k])
                        d = shapely.distance(rlines[k], reps) - edge(i)
                        sk = shapely.line_locate_point(rlines[k], reps)
                        hk = np.interp(sk, roads[i]["s"], roads[i]["h"])
                        cost[a2] = np.where(d <= REACH, np.maximum(d, 0.0) + LEVEL_W * np.abs(za - hk), np.inf)
                        # (not past the road's own end: that is the next piece's, the junction's - or a tunnel's,
                        # where the pavement of the approach ran on into the portal)
                        past = ((sk <= 0.01) | (sk >= rlines[k].length - 0.01)) & (d + edge(i) > 3.0)
                        cost[a2][past] = np.inf
                    # pavement lying against a road's own surface continues it, cell after cell outwards from
                    # each road (the measured ground is too coarse to tell a 5 m wide trough from the embankment
                    # beside it); only cells touching several roads' parts are decided by distance and level
                    best = np.full(len(cells), -1)
                    region = [rp[k] for k in near]
                    for _ in range(6):
                        todo_ = np.nonzero(best < 0)[0]
                        if not len(todo_):
                            break
                        c2 = np.full((len(near), len(todo_)), np.inf)
                        for a2 in range(len(near)):
                            t_ = shapely.dwithin(cells[todo_], region[a2], 0.3) & np.isfinite(cost[a2, todo_])
                            c2[a2, t_] = cost[a2, todo_][t_]
                        bb = np.argmin(c2, axis=0)
                        hit = np.isfinite(c2[bb, np.arange(len(todo_))])
                        if not hit.any():
                            break
                        best[todo_[hit]] = bb[hit]
                        for a2 in np.unique(bb[hit]):
                            region[a2] = shapely.union_all(cells[todo_[hit & (bb == a2)]])    # the new front
                    okc = best >= 0
                    # ... but never edge to edge with another road's surface on another level (a strip between
                    # a slip road in a cutting and one on the embankment beside it): the lower road's surface
                    # would be drawn climbing onto it. Such cells are left to the earthworks (bank / wall).
                    ci_, tj_ = rtree.query(cells, predicate="dwithin", distance=0.5)
                    for c_, t_ in zip(ci_.tolist(), tj_.tolist()):
                        if not okc[c_] or t_ == near[best[c_]]:
                            continue
                        io, ik = int(rec[t_]), int(rec[near[best[c_]]])
                        ho = np.interp(rlines[t_].project(reps[c_]), roads[io]["s"], roads[io]["h"])
                        hk = np.interp(rlines[near[best[c_]]].project(reps[c_]), roads[ik]["s"], roads[ik]["h"])
                        if abs(ho - hk) > LEVEL_GAP:
                            okc[c_] = False
                            best[c_] = -2
                            n_gap += 1
                    for a2 in np.unique(best[okc]):
                        ps = list(cells[okc & (best == a2)])
                        add.setdefault(int(rec[near[a2]]), []).extend(ps)
                        n_left += 1
                        left_area += float(sum(q.area for q in ps))
                    if (best == -1).any():    # (beyond every road's reach = a paved yard / square: plain asphalt)
                        rest_ = shapely.union_all(cells[best == -1])
                        spare += [q for q in shapely.get_parts(rest_) if q.geom_type == "Polygon" and q.area >= 20.0]
                except (shapely.errors.GEOSException, ValueError, IndexError) as ex:
                    n_fail += 1
                    if piece.area >= 20.0:
                        spare.append(piece)
        for i, ps in add.items():
            B.road_polys[i] = shapely.make_valid(shapely.union_all([B.road_polys[i]] + ps))
            got.add(i)
        # carriageway no road touches at all (car park aisles, yards OSM has no road for)
        for b in np.nonzero(~touched)[0]:
            if S.polys[b].area > 20.0:
                spare.append(S.polys[b])
    for i in got - set(done.tolist()):
        B.road_polys[i] = _clean(B.road_polys[i])
    for i in done:
        B.road_polys[i] = _clean(B.road_polys[i])
    spare = [g for g in (_clean(p) for p in spare) if not g.is_empty]
    B.bgt_spare = spare
    stats.update(real=n_real, mixed=n_mixed, leftover=n_left)
    print(f"  BGT roads: {n_real:,} road surfaces are the real pavement, {n_mixed:,} partly; {n_left:,} unclaimed "
          f"pieces ({left_area:,.0f} m2: junction interiors, corner flares) went to the road beside them, {n_gap:,} cells "
          f"left out between two levels, " + (f"{n_fail} pieces skipped (geometry errors), " if n_fail else "") +
          f"{len(spare):,} paved areas without a road ({time.time() - t0:.0f}s)", flush=True)
