"""One answer to "how high is the road surface here?" (audit 2026-11-21, rebuild A).

Where road surfaces overlap in plan (junctions, merges, side roads running into a main road) every road
used to keep its own height profile: the draped ground took the most important road, while markings,
signs, the road graph (AI traffic, GPS) and the checks used each road's own profile. Result: steps in
the driven surface that the quick checks never saw, floating / buried markings, vehicles hovering.

    resolve()   the rule itself: which draped road owns a point, and its height there
                (most important road first, then the nearest centre line). Builder._heights uses it for
                the terrain, lane_sweep() and the checks use it for the finished surface.
    conform()   makes every draped road agree with the surface: where its centre line lies on a more
                important draped road's surface it takes that road's height, and the difference fades
                out along the road beyond the overlap. After it, "own profile" == "surface" for
                everything that follows a road (markings, signs, graph, drive space).
    lane_sweep() drives every lane of the draped roads over the resolved surface (2 m steps) and reports
                steps, like the Godot lane sweep but inside the build (seconds, no tiles needed).
"""
import numpy as np
import shapely
from shapely import LineString

PAR_DELTA = 1.0        # m: the same for two parallel one-way carriageways of one class
EXT_DELTA = 0.6        # m: a road only touching a bigger one with its edge follows it up to this difference
MERGE_CLS = {"motorway", "trunk", "primary", "secondary", "tertiary", "motorway_link", "trunk_link", "primary_link",
             "secondary_link", "tertiary_link"}
MAX_DELTA = 2.0        # m: bigger differences between overlapping roads are real levels / data errors
FADE_MIN, FADE_MAX = 15.0, 60.0
FADE_GRADE = 0.02      # the leftover difference fades out at about this extra grade
SHARED_DELTA = 1.6     # m: ... up to this where the BGT has the two roads on one continuous pavement
END_GRADE = 0.05       # a road leaves its own profile at this extra grade at most, counted from a held end


def resolve(roads, lines, prio, idx, polys, pts, tree=None, tol=0.05):
    """Owner road and surface height at points, among the draped candidates idx (road indices) with
    their surfaces polys. Returns (h, owner): h NaN and owner -1 where no candidate covers the point."""
    idx = np.asarray(idx, dtype=np.int64)
    h = np.full(len(pts), np.nan)
    owner = np.full(len(pts), -1, dtype=np.int64)
    if not len(idx) or not len(pts):
        return h, owner
    pp = shapely.points(pts)
    if tree is None:
        tree = shapely.STRtree(np.asarray(polys, dtype=object))
    pi, ti = tree.query(pp, predicate="dwithin", distance=tol)
    if not len(pi):
        return h, owner
    ln = lines[idx]
    dist = shapely.distance(ln[ti], pp[pi])
    pr = prio[idx][ti]
    order = np.lexsort((dist, -pr, pi))                  # per point: best candidate first
    pi, ti, pr = pi[order], ti[order], pr[order]
    first = np.r_[True, pi[1:] != pi[:-1]]
    # height of every candidate of the top class at its point (grouped by road)
    grp = np.cumsum(first) - 1
    peer = pr == pr[first][grp]
    pi, ti, first = pi[peer], ti[peer], first[peer]
    s = shapely.line_locate_point(ln[ti], pp[pi])
    hc = np.full(len(pi), np.nan)
    o2 = np.argsort(ti, kind="stable")
    cut = np.r_[0, np.nonzero(np.diff(ti[o2]))[0] + 1, len(ti)]
    for a, b in zip(cut[:-1], cut[1:]):
        m = o2[a:b]
        r = roads[idx[ti[m[0]]]]
        if len(r["s"]) >= 2:
            hc[m] = np.interp(s[m], r["s"], r["h"])
    fi = np.nonzero(first)[0]
    h[pi[fi]] = hc[fi]
    owner[pi[fi]] = np.where(np.isfinite(hc[fi]), idx[ti[fi]], -1)
    # equal roads sharing the spot (parallel carriageways, merges, crossings of one class): one smooth
    # surface instead of a step where the owner changes - each road's height weighted by how deep the
    # point lies inside its surface (0 at its edge), so the blend is continuous. Roads more than
    # BLEND_MAX apart are not one surface (the owner keeps the spot).
    if len(pi) > len(fi):
        grp = np.cumsum(first) - 1
        multi = np.bincount(grp, minlength=len(fi))[grp] > 1
        own_h = hc[fi][grp]
        use = multi & np.isfinite(hc) & (np.abs(hc - own_h) <= BLEND_MAX)
        if use.any():
            geoms = tree.geometries
            w = np.zeros(len(pi))
            w[use] = shapely.distance(shapely.boundary(geoms[ti[use]]), pp[pi[use]])
            sw = np.bincount(grp, weights=w, minlength=len(fi))
            swh = np.bincount(grp, weights=np.where(use, w * np.where(np.isfinite(hc), hc, 0.0), 0.0), minlength=len(fi))
            n_use = np.bincount(grp, weights=use.astype(float), minlength=len(fi))
            ok = (sw > 1e-6) & (n_use > 1)
            h[pi[fi[ok]]] = swh[ok] / sw[ok]
    return h, owner


BLEND_MAX = 1.0


def _order_key(prio, roads, i):
    r = roads[i]
    return (int(prio[i]), int(r.get("lanes", 1)), float(r.get("width", 0.0)), -i)


def _end_dirs(c):
    a = c[min(len(c) - 1, 2)] - c[0]
    b = c[-1] - c[max(0, len(c) - 3)]
    na, nb = np.hypot(*a), np.hypot(*b)
    return a / max(na, 1e-9), b / max(nb, 1e-9)


def conform(roads, polys, lines, prio, draped=None, log=print, equal=False):
    """Draped roads take the height of the more important draped road whose surface their centre line
    lies on (see the module docstring). Roads are handled from the most to the least important, so an
    owner is final before the roads that follow it. Not touched: built roads (ribbons), the straight-on
    continuation of the same road (pieces of one road overlap at their joint), differences over
    MAX_DELTA. Returns the indices of the roads whose heights changed."""
    if draped is None:
        draped = [i for i, r in enumerate(roads) if len(r.get("c", ())) >= 2 and not r.get("elev")
                  and r.get("H", 0) == 0 and polys[i] is not None and not polys[i].is_empty]
    draped = np.asarray(draped, dtype=np.int64)
    if not len(draped):
        return []
    pos = {int(i): k for k, i in enumerate(draped)}
    tree = shapely.STRtree(np.asarray([polys[i] for i in draped], dtype=object))
    # all centre-line vertices of all draped roads against all draped surfaces, in one query
    counts = np.array([len(roads[i]["c"]) for i in draped])
    start = np.r_[0, np.cumsum(counts)]
    allc = np.concatenate([np.asarray(roads[i]["c"], float) for i in draped])
    pi, ti = tree.query(shapely.points(allc), predicate="within")
    # + merges / diverges (2026-11-28, report 2026-11-28_14-10-31 "sharp height differences in road"): a
    # one-way main road or slip road running alongside a bigger main road with their surfaces touching
    # (an exit lane beside the carriageway, before the gore) has its centre line OUTSIDE that surface, so
    # it kept its own profile and the two surfaces met with a fold. Such vertices (within their own half
    # width of the other surface) follow the bigger road too, when they are within EXT_DELTA of it.
    is_m = np.array([roads[i].get("cls") in MERGE_CLS for i in draped])
    one = np.array([bool(roads[i].get("oneway")) for i in draped]) & is_m
    pt_road = np.repeat(np.arange(len(draped)), counts)
    sel = np.nonzero(one[pt_road])[0] if not equal else np.zeros(0, dtype=np.int64)     # (ground roads only)
    ext_pairs = set()
    if len(sel):
        reach = np.array([float(roads[i].get("width") or 6.0) / 2.0 + 0.3 for i in draped])[pt_road[sel]]
        qi, tj = tree.query(shapely.points(allc[sel]), predicate="dwithin", distance=reach)
        ok = is_m[tj] & (pt_road[sel[qi]] != tj)
        qi, tj = sel[qi[ok]], tj[ok]
        have = set(zip(pi.tolist(), ti.tolist()))
        new = [(a, b) for a, b in zip(qi.tolist(), tj.tolist()) if (a, b) not in have]
        if new:
            ext_pairs = set(new)
            pi = np.r_[pi, np.array([a for a, _ in new], dtype=pi.dtype)]
            ti = np.r_[ti, np.array([b for _, b in new], dtype=ti.dtype)]
    # + pavement the BGT has as ONE surface under two parallel roads (bgtroads.fit, r["bgt_shared"]: per
    # vertex the road it shares the real pavement with): a continuous pavement has one height across, so
    # the smaller road follows the bigger one there up to SHARED_DELTA
    shared_pairs = set()
    if True:        # (structures too: two roads on one deck / in one tube, equal=True)
        extra = []
        for k, i in enumerate(draped):
            sh = roads[i].get("bgt_shared")
            if sh is None or len(sh) != counts[k]:
                continue
            for q in np.nonzero(sh >= 0)[0]:
                t = pos.get(int(sh[q]))
                if t is not None and t != k:
                    extra.append((int(start[k] + q), int(t)))
        if extra:
            shared_pairs = set(extra)
            have = set(zip(pi.tolist(), ti.tolist()))
            new = [p_ for p_ in extra if p_ not in have]
            if new:
                ext_pairs |= set(new)
                pi = np.r_[pi, np.array([a for a, _ in new], dtype=pi.dtype)]
                ti = np.r_[ti, np.array([b for _, b in new], dtype=ti.dtype)]
    rid = np.searchsorted(start, pi, side="right") - 1          # which road (position in draped) each point is of
    keep = rid != ti
    pi, ti, rid = pi[keep], ti[keep], rid[keep]
    by_road = {}
    o = np.argsort(rid, kind="stable")
    pi, ti, rid = pi[o], ti[o], rid[o]
    cut = np.r_[0, np.nonzero(np.diff(rid))[0] + 1, len(rid)]
    for a, b in zip(cut[:-1], cut[1:]):
        if b > a:
            by_road[int(rid[a])] = (pi[a:b] - start[rid[a]], ti[a:b])
    keys = {int(i): _order_key(prio, roads, int(i)) for i in draped}
    ends = {}
    for i in draped:
        co = roads[i]["line"].coords
        for p in (co[0], co[-1]):
            ends.setdefault((round(p[0], 1), round(p[1], 1)), []).append(int(i))
    changed, n_vert, n_skip_big, n_ext, n_par = [], 0, 0, 0, 0
    for k in sorted(by_road, key=lambda k: keys[int(draped[k])], reverse=True):
        i = int(draped[k])
        r = roads[i]
        vk, tk = by_road[k]
        c, s = np.asarray(r["c"], float), np.asarray(r["s"], float)
        h = np.asarray(r["h"], float).copy()
        d0, d1 = _end_dirs(c)
        co = r["line"].coords
        tgt = np.full(len(c), np.nan)
        best = np.full(len(c), None, dtype=object)
        for t in np.unique(tk):
            j = int(draped[t])
            par = False
            if not equal and prio[j] == prio[i] and keys[j] > keys[i] and one[k] and one[t] \
                    and roads[j].get("cls") == r.get("cls"):
                # two one-way carriageways of one class side by side (a carriageway splitting towards an
                # exit, report 2026-11-28_14-10-31): the smaller follows the bigger where they run
                # parallel and are within PAR_DELTA - crossings of equal roads are still left alone
                par = True
            if not par and ((keys[j] <= keys[i]) if equal else (prio[j] <= prio[i])):
                # only follow a road of a higher class (equal=True, used for decks: also a bigger road
                # of the same class - a deck merging onto a wider deck; decks don't cross at one level). Equal roads crossing (parking aisles, two
                # residential streets) already share their node height and the surface rule picks the
                # nearest centre line there; forcing one flat across the other only made kinks
                continue
            oroad = roads[j]
            # the straight-on continuation of this road (pieces overlap at their joint): leave alone
            cont = False
            for end, dv in ((0, -d0), (-1, d1)):
                key = (round(co[end][0], 1), round(co[end][1], 1))
                if j in ends.get(key, ()):
                    oc = np.asarray(oroad["c"], float)
                    oco = oroad["line"].coords
                    a0, a1 = _end_dirs(oc)
                    at_start = (round(oco[0][0], 1), round(oco[0][1], 1)) == key
                    od = a0 if at_start else -a1          # direction leaving the node along o
                    if float(np.dot(dv, od)) > 0.8:       # o carries on within ~35 deg
                        cont = True
            if cont:
                continue
            vs = vk[tk == t]
            if par:
                pr_ = shapely.line_locate_point(lines[j], shapely.points(c[vs]))
                oc_, os_ = np.asarray(oroad["c"], float), np.asarray(oroad["s"], float)
                kj = np.clip(np.searchsorted(os_, pr_), 1, len(oc_) - 1)
                tj = oc_[kj] - oc_[kj - 1]
                tj = tj / np.maximum(np.hypot(tj[:, 0], tj[:, 1]), 1e-6)[:, None]
                ki = np.clip(vs, 1, len(c) - 1)
                ti_ = c[ki] - c[ki - 1]
                ti_ = ti_ / np.maximum(np.hypot(ti_[:, 0], ti_[:, 1]), 1e-6)[:, None]
                okp = ((ti_ * tj).sum(axis=1) > 0.9) & (np.abs(np.interp(pr_, os_, oroad["h"]) - h[vs]) <= PAR_DELTA)
                vs = vs[okp]
                n_par += int(okp.sum())
                if not len(vs):
                    continue
            elif ext_pairs:
                # vertices that only touch j's surface with their own edge: follow it for small differences
                gp = vs + start[k]
                only = np.array([(int(a), int(t)) in ext_pairs for a in gp])
                if only.any():
                    pr_ = shapely.line_locate_point(lines[j], shapely.points(c[vs]))
                    lim_ = np.array([SHARED_DELTA if (int(a), int(t)) in shared_pairs else EXT_DELTA for a in gp])
                    near_ = np.abs(np.interp(pr_, oroad["s"], oroad["h"]) - h[vs]) <= lim_
                    vs = vs[~only | near_]
                    n_ext += int((only & near_).sum())
                    if not len(vs):
                        continue
            # + the first vertex outside at either end of the overlap: the owner's cross-section is level,
            # so holding its height one vertex (~4 m) on keeps the two roads equal right up to its edge
            # (a line from the last inside vertex to a free outside one already differed there)
            ext = np.unique(np.clip(np.r_[vs, vs - 1, vs + 1], 0, len(c) - 1))
            # (never a free end of the road: the next piece meets it there)
            vs = ext[np.isin(ext, vs) | ((ext != 0) & (ext != len(c) - 1))]
            # a free end of the road only follows a road that really meets it at that node (not a
            # neighbour whose corner paving happens to cover the node at another height)
            for end in (0, len(c) - 1):
                if end in vs and shapely.distance(oroad["line"], shapely.Point(co[0 if end == 0 else -1])) > 0.5:
                    vs = vs[vs != end]
            if not len(vs):
                continue
            proj = shapely.line_locate_point(lines[j], shapely.points(c[vs]))
            val = np.interp(proj, oroad["s"], oroad["h"])
            if np.abs(val - h[vs]).max() > MAX_DELTA:
                n_skip_big += 1
                continue
            for q, v in zip(vs, val):
                if best[q] is None or keys[j] > best[q]:
                    best[q] = keys[j]
                    tgt[q] = v
        m = np.isfinite(tgt)
        if not m.any():
            continue
        # a held end (the next piece of the road, or a deck, meets it there and is not adjusted): the road
        # leaves its own profile at END_GRADE at most from there. A 14 m piece between a bridge end and a
        # junction took the junction's height on every vertex but the first: 0.7 m in 3.4 m at the bridge
        # (report 2026-11-28_22-34-06 "bridge not connecting properly to this end")
        for end in (0, len(c) - 1):
            if not m[end]:
                cap = END_GRADE * np.abs(s - s[end])
                tgt = np.where(m, h + np.clip(tgt - h, -cap, cap), tgt)
        delta = np.where(m, tgt - h, 0.0)
        if np.abs(delta[m]).max() < 0.02:
            continue
        # Leave each conformed stretch along a smooth vertical curve (cubic: value and slope match at both
        # ends), back to the road's own profile within L. Pins = the conformed vertices and the road's free
        # ends (the next piece of the road, or a built road, meets it there and is not adjusted).
        hn = h.copy()
        hn[m] = tgt[m]
        old_slope = np.gradient(h, s) if len(s) > 1 else np.zeros(len(s))
        pin = m.copy()
        pin[0] = pin[-1] = True
        km = np.nonzero(pin)[0]

        def herm(s0, v0, m0, s1, v1, m1, x):
            d = max(s1 - s0, 1e-6)
            u = (x - s0) / d
            return ((2 * u**3 - 3 * u**2 + 1) * v0 + (u**3 - 2 * u**2 + u) * d * m0
                    + (-2 * u**3 + 3 * u**2) * v1 + (u**3 - u**2) * d * m1)
        for a, b in zip(km[:-1], km[1:]):
            if b - a < 2:
                continue
            La = float(np.clip(abs(delta[a]) / FADE_GRADE, FADE_MIN, FADE_MAX)) if m[a] else 0.0
            Lb = float(np.clip(abs(delta[b]) / FADE_GRADE, FADE_MIN, FADE_MAX)) if m[b] else 0.0
            if La == 0.0 and Lb == 0.0:
                continue
            ma = (hn[a] - hn[a - 1]) / max(s[a] - s[a - 1], 1e-6) if (m[a] and a > 0 and m[a - 1]) else old_slope[a]
            mb = (hn[b + 1] - hn[b]) / max(s[b + 1] - s[b], 1e-6) if (m[b] and b < len(c) - 1 and m[b + 1]) else old_slope[b]
            ii = np.arange(a + 1, b)
            D = s[b] - s[a]
            if La + Lb >= D:
                hn[ii] = herm(s[a], hn[a], ma, s[b], hn[b], mb, s[ii])
            else:
                if La > 0.0:
                    q = ii[s[ii] <= s[a] + La]
                    se = s[a] + La
                    hn[q] = herm(s[a], hn[a], ma, se, np.interp(se, s, h), np.interp(se, s, old_slope), s[q])
                if Lb > 0.0:
                    q = ii[s[ii] >= s[b] - Lb]
                    se = s[b] - Lb
                    hn[q] = herm(se, np.interp(se, s, h), np.interp(se, s, old_slope), s[b], hn[b], mb, s[q])
        out = hn - h
        r["h"] = h + out
        if "g" in r and len(r["g"]) == len(r["h"]):
            r["rel"] = r["h"] - r["g"]                     # stays draped (elev unchanged)
        changed.append(i)
        n_vert += int(m.sum())
    log(f"  surface: {len(changed)} draped roads take the height of the road they run onto "
        f"({n_vert} vertices, {n_ext} beside a merge / diverge, {n_par} beside a parallel carriageway; {n_skip_big} overlaps over {MAX_DELTA:.0f} m left alone)")
    return changed


def lane_sweep(roads, polys, lines, prio, half_of, step=2.0, window=4.0, log=print):
    """Every lane of every draped drivable road over the resolved surface. Returns a list of
    (road, e, n, surface h, heading deg, kind, value): kind "step" = the surface changes more than
    0.45 m within 4 m along the lane (what the Godot lane sweep calls a surface step); kind "off" =
    the surface is more than 0.25 m away from the road's own profile (markings / traffic float)."""
    draped = [i for i, r in enumerate(roads) if len(r.get("c", ())) >= 2 and not r.get("elev")
              and r.get("H", 0) == 0 and polys[i] is not None and not polys[i].is_empty]
    if not draped:
        return [], 0
    idx = np.asarray(draped, dtype=np.int64)
    tree = shapely.STRtree(np.asarray([polys[i] for i in idx], dtype=object))
    out = []
    k = max(1, int(round(window / step)))
    n_pts = n_st = n_off = 0
    P, OWN, RID, SS, HD = [], [], [], [], []
    held = 0

    def flush():
        nonlocal P, OWN, RID, SS, HD, held, n_pts, n_st, n_off
        if not P:
            return
        Pa = np.concatenate(P)
        OWNa, RIDa, SSa, HDa = map(np.concatenate, (OWN, RID, SS, HD))
        P, OWN, RID, SS, HD, held = [], [], [], [], [], 0
        h, _owner = resolve(roads, lines, prio, idx, None, Pa, tree=tree)
        ok = np.isfinite(h)
        same = (RIDa[k:] == RIDa[:-k]) & (np.abs(SSa[k:] - SSa[:-k] - window) < 1e-6) & ok[k:] & ok[:-k]
        dz = np.abs(h[k:] - h[:-k])
        st = np.nonzero(same & (dz > 0.45))[0]
        for q in st:
            out.append((int(RIDa[q]), float(Pa[q, 0]), float(Pa[q, 1]), float(h[q]), float(HDa[q]), "step", float(dz[q])))
        off = np.nonzero(ok & (np.abs(h - OWNa) > 0.25))[0]
        for q in off:
            out.append((int(RIDa[q]), float(Pa[q, 0]), float(Pa[q, 1]), float(h[q]), float(HDa[q]), "off",
                        float(h[q] - OWNa[q])))
        n_pts += len(Pa)
        n_st += len(st)
        n_off += len(off)

    for i in draped:
        r = roads[i]
        hw = half_of(i, r)
        if hw is None:
            continue
        c, s = np.asarray(r["c"], float), np.asarray(r["s"], float)
        if s[-1] < 8.0:
            continue
        u = np.arange(0.0, s[-1], step)
        x, y = np.interp(u, s, c[:, 0]), np.interp(u, s, c[:, 1])
        tx, ty = np.gradient(x), np.gradient(y)
        nrm = np.hypot(tx, ty)
        nrm[nrm < 1e-9] = 1.0
        tx, ty = tx / nrm, ty / nrm
        own = np.interp(u, s, r["h"])
        hd = np.degrees(np.arctan2(tx, ty)) % 360.0
        for off_ in hw:                                  # lane centre offsets (m left of the centre line)
            P.append(np.c_[x - ty * off_, y + tx * off_])
            OWN.append(own)
            RID.append(np.full(len(u), i))
            SS.append(u)
            HD.append(hd)
            held += len(u)
        if held > 250_000:                               # in batches: the whole map is millions of points
            flush()
    flush()
    log(f"  surface sweep: {n_pts:,} lane points, {n_st} steps > 0.45 m / 4 m, "
        f"{n_off} points > 0.25 m off the road's own profile")
    return out, n_pts
