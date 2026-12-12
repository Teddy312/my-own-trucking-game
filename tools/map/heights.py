"""One height calculation (reliability plan step 3, 2026-12-11).

Replaces, when switched on (build_map --heights new, or env NLMAP_HEIGHTS=new), the chain of height passes in
Builder._compute_heights + _profile_pass (heuristic deck groups, tunnel floors, the clearance loop, ramp
propagation, ceilings, end blends, the network grade pass, per-road smoothing and grade limiting) by ONE
least-squares problem over the height of every centre-line vertex, in which every rule is a term:

  data        follow what was measured: the road's ground profile g (weight 1 per metre), a deck the surface
              model saw (10 per metre), a hand-set deck (fixed). Robust (Huber): a road that has to leave its
              ground (a ramp, a dip under a viaduct) pays in proportion to the area between it and the ground,
              so it comes back to the ground as soon as the grade allows - real embankments are used as they are.
              Decks nobody measured and tunnels have no data: the rules below shape them.
  smooth      vertical curves: curvature costs (the equivalent of a ~6 m Gaussian), also across the joint of
              two road pieces that carry straight on.
  grade       |slope| <= the class's design grade, or what the measured ground / deck itself has there, never
              more than the class maximum.
  clearance   wherever roads cross on different levels: upper - lower >= free height + deck (rulebook); over a
              railway: >= the track + its free height.
  bounds      a tunnel stays TUNNEL_COVER under the land above it (deep under water), an unmeasured deck at
              least its heuristic height over what lies under its middle, a road under a structure is not dug
              in further than the rulebook allows.
  ties        road pieces that share an OSM node meet there at one height.

Inequalities are handled with an active set (violated ones become stiff springs at their bound, released when
they would pull), the robust data term by reweighting; a handful of sparse solves.
Motor roads are solved first; cycle and foot paths second with the motor roads fixed, so a footbridge or a
cycle tunnel never moves the road it ends on.
"""
import os
import time
from collections import defaultdict

import numpy as np
import scipy.sparse as sp
from scipy.ndimage import gaussian_filter1d
from scipy.sparse.linalg import splu
import shapely

import patches
import rules

W_GROUND = 1.0        # data weight per metre: the measured ground under a road
W_DECK = 300.0        # ... a deck the surface model saw
W_LOCK = 1e5          # ... a hand-set deck (patches)
HUBER_GROUND = np.inf  # m: beyond this a deviation from the data would cost linearly (off: plain least squares -
HUBER_DECK = np.inf    # with the curvature term a forced deviation already dies out within ~10 m of its cause)
MOUTH_DATA = 25.0     # m of an open road before a tunnel mouth whose ground profile is not trusted (the land over
                      # the tube leaks into it)
W_SMOOTH = 650.0      # curvature weight per metre (smoothing length ~5 m, like the old 6 m Gaussian)
W_HARD = 1e5          # stiffness of an active hard rule (grade, clearance, hard bounds, ties)
W_SOFT = 100.0        # ... of a soft bound (tunnel cover: gives way to the grade near a mouth)
PAIR_DIST = 30.0      # m between the centre lines of two carriageways of one structure
PAIR_TOL = 0.12       # m they may differ in height
TUNNEL_COVER = 6.5    # m between a road tunnel's floor and the land above it
MOUTH = 25.0          # m inside a tunnel mouth without the cover rule (the land slopes down to the trough there)
MAX_SHORT = 12.0      # a crossing short of clearance by more than this is a data problem: left to the checks
MAX_ITER = int(os.environ.get("NLMAP_HEIGHTS_ITER", 600))
TOL_STEP = float(os.environ.get("NLMAP_HEIGHTS_TOL", 2e-3))   # m: largest change of any height in one iteration


class _Stage:
    """One solve over a set of roads (all motor roads, or all paths)."""

    def __init__(self, B, ids, H, deck, locked, way_vids, way_s, G, fixed_at, slow, grade_of):
        self.B, self.ids, self.H, self.deck, self.locked = B, ids, H, deck, locked
        self.way_vids, self.way_s, self.G, self.fixed_at, self.slow = way_vids, way_s, G, fixed_at, slow
        roads = B.R.roads
        self.roads = roads
        n_tot = 0
        self.off = {}
        for i in ids:
            self.off[i] = n_tot
            n_tot += len(roads[i]["c"])
        self.nv = n_tot
        P = rules.data().get("profile", {})
        margin = float(P.get("grade_margin", 0.003))
        cap = float(P.get("max_above_ground", 2.5))
        CL = rules.data().get("clearance", {})
        tgt = np.zeros(n_tot)
        wd = np.zeros(n_tot)
        hub = np.full(n_tot, np.inf)
        lb = np.full(n_tot, -np.inf)
        ub = np.full(n_tot, np.inf)
        ub_soft = np.full(n_tot, np.inf)
        rows, cols, vals, wrow = [], [], [], []           # smoothness rows
        gi, gj, gb = [], [], []                           # grade: h[gj] - h[gi] within +- gb
        nrow = 0
        tunnel_ends = defaultdict(list)
        for i in ids:
            if H[i] < 0:
                tunnel_ends[way_vids[i][0]].append(i)
                tunnel_ends[way_vids[i][-1]].append(i)
        open_at = set()                                   # OSM vertices where an open road of this stage meets
        for i in ids:
            if H[i] >= 0:
                for v in (way_vids[i][0], way_vids[i][-1]):
                    if v in tunnel_ends:
                        open_at.add(v)
        for v in tunnel_ends:
            if v in fixed_at:                             # (a path tunnel coming out onto a road)
                open_at.add(v)
        wet_tree = getattr(B, "water_tree", None)
        for i in ids:
            r = roads[i]
            o, n = self.off[i], len(r["c"])
            s = r["s"]
            d = np.maximum(np.diff(s), 0.05)
            lenv = np.zeros(n)
            lenv[:-1] += d / 2
            lenv[1:] += d / 2
            g = np.asarray(r["g"], float)
            gn = grade_of(r["cls"])
            rr = rules.rule(r["cls"], "max_grade")
            gx = max(gn, (rr[2] - margin) if rr else gn)
            sl = slice(o, o + n)
            t = g
            if i in locked:
                t = np.asarray(deck[i], float)
                wd[sl] = W_LOCK * lenv
            elif H[i] > 0 and i in deck:
                t = np.asarray(deck[i], float)
                wd[sl] = W_DECK * lenv
                hub[sl] = HUBER_DECK
            elif H[i] == 0:
                gd = r.get("gd")
                if gd is not None and len(gd) == n and n >= 2:
                    # roof / tree spikes of the surface model in a ground profile (a street "at" 90 m)
                    chord = g[0] + (g[-1] - g[0]) * s / max(s[-1], 1e-6)
                    t = np.minimum(g, np.maximum(gd, chord) + cap)
                wd[sl] = W_GROUND * lenv
                hub[sl] = HUBER_GROUND
                for e_, v_ in ((0, way_vids[i][0]), (-1, way_vids[i][-1])):
                    if v_ in tunnel_ends:
                        # an open road running into a tunnel mouth: the land over the tube leaks into the
                        # last metres of its ground profile. A trough never climbs towards its tunnel:
                        # within MOUTH_DATA of the mouth the profile only goes down (or stays level)
                        dist = s if e_ == 0 else s[-1] - s
                        k = np.nonzero(dist < MOUTH_DATA)[0]
                        if len(k) >= 2:
                            t = t.copy()
                            order = k[np.argsort(-dist[k])]          # from MOUTH_DATA out, towards the mouth
                            t[order] = np.minimum.accumulate(t[order])
            else:
                wd[sl] = 1e-6 * lenv                     # free: an unmeasured deck or a tunnel
            hp = patches.heights_of(getattr(B, "P", None), r, s)
            if hp is not None:
                # height points set in the map editor (data/map_patches.json) hold like a hand-set deck
                t = np.array(t, float)
                t[hp[0]] = hp[1]
                wd[o + hp[0]] = W_LOCK * np.maximum(lenv[hp[0]], 1.0)
            tgt[sl] = t
            # grade bound per segment: the design grade, or the measured slope where that is steeper
            bd = np.full(n - 1, gn)
            if H[i] >= 0 and (H[i] == 0 or i in deck) and n >= 3:
                ts = gaussian_filter1d(t, max(1.0, 8.0 / max(float(np.median(d)), 0.5)), mode="nearest")
                bd = np.clip(np.abs(np.diff(ts)) / d, gn, gx)
            gi.append(o + np.arange(n - 1))
            gj.append(o + np.arange(1, n))
            gb.append(bd * d)
            if n >= 3:
                d0, d1 = d[:-1], d[1:]
                k = o + np.arange(1, n - 1)
                rid = nrow + np.arange(n - 2)
                rows += [rid, rid, rid]
                cols += [k - 1, k, k + 1]
                vals += [2.0 / (d0 * (d0 + d1)), -2.0 / (d0 * d1), 2.0 / (d1 * (d0 + d1))]
                wrow.append(W_SMOOTH * lenv[1:-1])
                nrow += n - 2
            # bounds
            if H[i] > 0 and i not in deck:
                vs = way_vids[i]
                mid = G[vs[1:-1]] if len(vs) > 2 else G[vs]
                base = max(float(np.max(mid)) + H[i], float(max(G[vs[0]], G[vs[-1]])))
                if i in getattr(B, "_h_crossed", ()):
                    # what it crosses is known: the clearance rules set its height (a bridge is built as low
                    # as they allow; "6 m per layer" put a layer-2 viaduct at 18 m and its ramps could not
                    # come down in time). It only stays clear of the ground
                    base = float(np.max(mid)) + 1.0
                m = np.minimum(s, s[-1] - s) >= min(25.0, 0.25 * s[-1])
                lb[sl][m] = base
            elif H[i] < 0:
                # (the land over a vertex: the highest within ~15 m, so a dip in it doesn't dig the tunnel deeper)
                from scipy.ndimage import maximum_filter1d
                land = maximum_filter1d(g, 2 * max(1, int(15.0 / max(float(np.median(d)), 0.5))) + 1, mode="nearest")
                is_slow = r["cls"] in slow
                if not is_slow and s[-1] > 150.0:
                    # a long tube rides this bound: it must be smooth (a tube that followed every 1 m wave of
                    # the land: new A16) and the same for the tubes of one tunnel (the land 25 m to both sides)
                    c_ = np.asarray(r["c"], float)
                    nrm = np.asarray(r["n"], float) if "n" in r and len(r["n"]) == n else np.zeros((n, 2))
                    lat = [B.T.raster(c_[:, 0] + q * nrm[:, 0], c_[:, 1] + q * nrm[:, 1]) for q in (-25.0, -12.0, 0.0, 12.0, 25.0)]
                    land = gaussian_filter1d(np.max(lat, axis=0), 40.0 / max(float(np.median(d)), 0.5), mode="nearest")
                cover = -H[i] if is_slow else TUNNEL_COVER
                u = land - cover
                if H[i] <= -14 and wet_tree is not None:
                    wet = np.zeros(n, bool)
                    wet[np.unique(wet_tree.query(shapely.points(r["c"]), predicate="within")[0])] = True
                    if not wet.any():
                        wet[:] = True
                    u = np.where(wet, np.minimum(land, 0.0) + H[i], u)
                dm = np.full(n, np.inf)
                if way_vids[i][0] in open_at:
                    dm = np.minimum(dm, s)
                if way_vids[i][-1] in open_at:
                    dm = np.minimum(dm, s[-1] - s)
                ub_soft[sl] = np.where(dm >= MOUTH, u, np.inf)
        self.tgt, self.wd, self.hub = tgt, wd, hub
        if os.environ.get("NLMAP_HEIGHTS_DBG"):
            np.set_printoptions(precision=2, suppress=True, linewidth=220)
            for i in ids:
                if H[i] != 0:
                    sl = slice(self.off[i], self.off[i] + len(roads[i]["c"]))
                    print("HDBG", i, roads[i]["cls"], H[i], "tgt", tgt[sl][::6], "wd", wd[sl][::6], "lb", lb[sl][::6], "ubs", ub_soft[sl][::6],
                          "open", way_vids[i][0] in open_at, way_vids[i][-1] in open_at, file=open("/tmp/jx/hdbg.log", "a"))
        # ---- ties: one height per shared OSM node -------------------------------------------------
        users = defaultdict(list)                         # OSM vertex -> [(road, k)]
        for i in ids:
            for k, v in enumerate(way_vids[i]):
                users[v].append((i, k))
        node_of = {}
        t_rows = []                                       # (col0, w0, col1, w1, node col or -1, fixed value)
        ends = defaultdict(list)                          # node -> [(road, end)] for joint curvature
        for v, lst in users.items():
            fixed = fixed_at.get(v)
            if len(lst) < 2 and fixed is None:
                continue
            if fixed is None:
                node_of[v] = self.nv + len(node_of)
            for i, k in lst:
                r = roads[i]
                s = r["s"]
                n = len(s)
                f = self.way_s[i][k] / max(self.way_s[i][-1], 1e-6) * s[-1]
                j = int(np.clip(np.searchsorted(s, f) - 1, 0, n - 2))
                tt = float(np.clip((f - s[j]) / max(s[j + 1] - s[j], 1e-6), 0.0, 1.0))
                o = self.off[i]
                t_rows.append((o + j, 1.0 - tt, o + j + 1, tt, node_of.get(v, -1), 0.0 if fixed is None else fixed))
                if k == 0 or k == len(self.way_vids[i]) - 1:
                    ends[v].append((i, 0 if k == 0 else -1))
        self.n = self.nv + len(node_of)
        self.node_of = node_of
        # joint curvature: two pieces that carry straight on through a node bend as one road
        for v, lst in ends.items():
            if len(lst) != 2 or len(users[v]) != 2 or v in fixed_at:
                continue
            (a, ea), (b, eb) = lst
            ra, rb = roads[a], roads[b]
            if len(ra["c"]) < 2 or len(rb["c"]) < 2 or a == b:
                continue
            ia = (0, 1) if ea == 0 else (len(ra["c"]) - 1, len(ra["c"]) - 2)
            ib = (0, 1) if eb == 0 else (len(rb["c"]) - 1, len(rb["c"]) - 2)
            va = ra["c"][ia[0]] - ra["c"][ia[1]]
            vb = rb["c"][ib[1]] - rb["c"][ib[0]]
            d0, d1 = float(np.hypot(*va)), float(np.hypot(*vb))
            if d0 < 0.05 or d1 < 0.05 or float(np.dot(va, vb)) / (d0 * d1) < 0.75:
                continue
            rows += [np.array([nrow] * 3)]
            cols += [np.array([self.off[a] + ia[1], self.off[a] + ia[0], self.off[b] + ib[1]])]
            vals += [np.array([2.0 / (d0 * (d0 + d1)), -2.0 / (d0 * d1), 2.0 / (d1 * (d0 + d1))])]
            wrow.append(np.array([W_SMOOTH * (d0 + d1) / 2]))
            nrow += 1
        # tie rows
        tb = []
        for c0, w0, c1, w1, nc, fx in t_rows:
            if nc >= 0:
                rows.append(np.array([nrow] * 3))
                cols.append(np.array([c0, c1, nc]))
                vals.append(np.array([w0, w1, -1.0]))
            else:
                rows.append(np.array([nrow] * 2))
                cols.append(np.array([c0, c1]))
                vals.append(np.array([w0, w1]))
                tb.append((nrow, fx))
            wrow.append(np.array([W_HARD]))
            nrow += 1
        A = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                          shape=(nrow, self.n)) if nrow else sp.csr_matrix((0, self.n))
        w = np.concatenate(wrow) if wrow else np.zeros(0)
        b = np.zeros(nrow)
        for rr_, fx in tb:
            b[rr_] = fx
        AW = A.T.multiply(w).tocsr()
        self.N0 = (AW @ A).tocsc()
        self.rhs0 = AW @ b
        # ---- inequalities:  lo <= Q h <= hi -------------------------------------------------------
        gi, gj, gb = np.concatenate(gi), np.concatenate(gj), np.concatenate(gb)
        ng = len(gi)
        q_r = [np.arange(ng), np.arange(ng)]
        q_c = [gj, gi]
        q_v = [np.ones(ng), -np.ones(ng)]
        lo, hi, wq = [-gb], [gb], [np.full(ng, W_HARD)]
        m = ng
        for arr, is_lo, wt in ((lb, True, W_HARD), (ub, False, W_HARD), (ub_soft, False, W_SOFT)):
            k = np.nonzero(np.isfinite(arr))[0]
            if len(k):
                q_r.append(m + np.arange(len(k)))
                q_c.append(k)
                q_v.append(np.ones(len(k)))
                lo.append(arr[k] if is_lo else np.full(len(k), -np.inf))
                hi.append(np.full(len(k), np.inf) if is_lo else arr[k])
                wq.append(np.full(len(k), wt))
                m += len(k)
        self._q = (q_r, q_c, q_v, lo, hi, wq, m)
        self.cond = []                                    # (row, road, s, need): both on the ground

    def at(self, i, s_at):
        """(col0, w0, col1, w1) of the height of road i at distance s_at along it."""
        s = self.roads[i]["s"]
        j = int(np.clip(np.searchsorted(s, s_at) - 1, 0, len(s) - 2))
        t = float(np.clip((s_at - s[j]) / max(s[j + 1] - s[j], 1e-6), 0.0, 1.0))
        o = self.off[i]
        return o + j, 1.0 - t, o + j + 1, t

    def add_rows(self, entries, lo, hi, weight=W_HARD):
        """One inequality row: entries [(col, coefficient)]; returns its row number."""
        q_r, q_c, q_v, los, his, wq, m = self._q
        q_r.append(np.full(len(entries), m))
        q_c.append(np.array([c for c, _ in entries]))
        q_v.append(np.array([x for _, x in entries], float))
        los.append(np.array([lo]))
        his.append(np.array([hi]))
        wq.append(np.array([weight]))
        self._q = (q_r, q_c, q_v, los, his, wq, m + 1)
        return m

    def bound(self, i, s_at, reach, lo=None, hi=None):
        """Bound on road i within reach of s_at (hard)."""
        r = self.roads[i]
        k = np.nonzero(np.abs(r["s"] - s_at) <= reach)[0]
        for j in k:
            self.add_rows([(self.off[i] + int(j), 1.0)], -np.inf if lo is None else float(lo[j]),
                          np.inf if hi is None else float(hi[j]))

    def solve(self, log=None):
        q_r, q_c, q_v, lo, hi, wq, m = self._q
        Q = sp.csr_matrix((np.concatenate(q_v), (np.concatenate(q_r), np.concatenate(q_c))), shape=(m, self.n))
        lo, hi, wq = np.concatenate(lo), np.concatenate(hi), np.concatenate(wq)
        lo0 = lo.copy()
        for row, *_ in self.cond:
            lo[row] = -np.inf
        wfull = np.zeros(self.n)
        wfull[:self.nv] = self.wd
        tfull = np.zeros(self.n)
        tfull[:self.nv] = self.tgt
        P = (self.N0 + sp.diags(wfull + 1e-9)).tocsc()
        q = self.rhs0 + wfull * tfull
        soft = wq < W_HARD                                # soft upper bounds (a spring beyond the bound)
        QT = Q.T.tocsr()

        def factor(rho):
            return splu((P + rho * (QT @ Q)).tocsc(), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0,
                        options=dict(SymmetricMode=True))

        def project(v, rho):
            z_ = np.clip(v, lo, hi)
            if soft.any():
                over = soft & (v > hi)
                z_[over] = (rho * v[over] + wq[over] * hi[over]) / (rho + wq[over])
            return z_
        # ADMM (the OSQP scheme): x = the least-squares solution with the rules as springs to z; z = Qx pushed
        # back inside the rules; y = the load each rule carries. One factorisation, re-done when rho changes.
        rho = 300.0
        lu = factor(rho)
        x = splu(P, permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0, options=dict(SymmetricMode=True)).solve(q)
        z = project(Q @ x, rho)
        y = np.zeros(m)
        it = n_fac = 0
        rp = rd = 0.0
        for it in range(MAX_ITER):
            if self.cond and it % 20 == 0:                # two ground roads: a rule only while the upper is lifted
                for row, iu, su, need in self.cond:
                    c0, w0, c1, w1 = self.at(iu, su)
                    lift = w0 * (x[c0] - tfull[c0]) + w1 * (x[c1] - tfull[c1])
                    if lift > 0.5:
                        lo[row] = lo0[row]
                    elif lift < 0.3:
                        lo[row] = -np.inf
            xn = lu.solve(q + QT @ (rho * z - y))
            v = Q @ xn
            zn = project(v + y / rho, rho)
            y = y + rho * (v - zn)
            rp = float(np.max(np.abs(v - zn))) if m else 0.0
            rd = float(np.max(np.abs(xn - x)))
            x, z = xn, zn
            if log and (it % 20 == 19):
                log(f"      solve: {self.n:,} unknowns, iteration {it + 1}: rules off by {rp:.4f} m, step {rd:.4f} m, "
                    f"rho {rho:g}")
            if rd < TOL_STEP and it >= 5 and (rp < 4e-3 or it >= 150):
                break                                     # (rules that contradict each other never all hold)
            if it % 25 == 24 and n_fac < 6:
                # balance: rules still broken -> stiffer springs; rules met but still moving -> softer
                dual = float(np.max(np.abs(QT @ (zn - Q @ x)))) + 1e-12
                ratio = (rp / 4e-3) / max(rd / 2e-3, 1e-3)
                if ratio > 2.5 or ratio < 0.4:
                    k_ = float(np.clip(np.sqrt(ratio), 0.2, 5.0))
                    rho *= k_
                    lu = factor(rho)
                    n_fac += 1
        h = x
        if log:
            log(f"      solve done: {self.n:,} unknowns, {it + 1} iterations, rules off by {rp:.4f} m, step {rd:.4f} m, "
                f"rho {rho:g}, {n_fac} refactorisations")
        self.h = h
        self.iters = it + 1
        val = Q @ h
        self.unmet = int(((val < lo - 0.05) | (val > hi + 0.05)).sum())
        return h


def solve(B, H, deck, locked, crossings, way_vids, way_s, G, slow, grade_of, log=print):
    """Heights of every road -> r["h"] (and r["H"]); see the module docstring."""
    t0 = time.time()
    roads = B.R.roads
    CL = rules.data().get("clearance", {})
    dig_slow, dig_road = float(CL.get("dig_slow", 2.0)), float(CL.get("dig_road", 0.0))
    measured = set(deck) - set(locked)
    rail_h = getattr(B, "_rail_h", {})
    motor = [i for i, r in enumerate(roads) if len(r["c"]) >= 2 and r["cls"] not in slow]
    paths = [i for i, r in enumerate(roads) if len(r["c"]) >= 2 and r["cls"] in slow]
    for i, r in enumerate(roads):
        r["H"] = H[i]
        if len(r["c"]) < 2:
            r["h"] = np.asarray(r["g"], float).copy()
    # measured decks that the surface model saw too low over what they cross (narrow decks, the lower envelope
    # at an end): the measurement is corrected first - a cone up to the clearance over the lower road's own
    # ground, 4 % either side - so the data and the clearance rule don't fight over it in the solve
    deck = dict(deck)
    n_cone = 0
    for (iu, jl, pt, su, sl, need_min, need_norm) in crossings:
        if iu not in measured or H[iu] <= 0:
            continue
        ru = roads[iu]
        if jl >= 0:
            if H[jl] != 0 and jl not in deck:
                continue
            rl = roads[jl]
            hl = float(np.interp(sl, rl["s"], deck[jl] if jl in deck else rl["g"]))
        else:
            hl = rail_h.get(pt)
            if hl is None:
                continue
        short = need_min - (float(np.interp(su, ru["s"], deck[iu])) - hl)
        if short <= 0.05 or short > MAX_SHORT or (jl < 0 and short > 1.5):
            continue
        cone = hl + need_min + 0.05 - 0.04 * np.maximum(0.0, np.abs(ru["s"] - su) - 12.0)
        deck[iu] = np.maximum(deck[iu], cone)
        n_cone += 1
    fixed_at = {}
    fixed_h = set()                 # roads solved in an earlier stage
    stats = {}
    for name, ids in (("motor", motor), ("paths", paths)):
        if not ids:
            continue
        inset = set(ids)
        done = name == "paths"
        B._h_crossed = {c_[0] for c_ in crossings}
        S = _Stage(B, ids, H, deck, locked, way_vids, way_s, G, fixed_at if done else {}, slow, grade_of)
        n_cl = 0
        for (iu, jl, pt, su, sl, need_min, need_norm) in crossings:
            need = need_min if iu in measured else need_norm
            u_in = iu in inset
            l_in = jl >= 0 and jl in inset
            if not u_in and not l_in:
                continue
            ru = roads[iu]
            if jl < 0:                                    # over a railway
                hl = rail_h.get(pt)
                if hl is None:
                    hl = float(B.T.raster(np.array([pt[0]]), np.array([pt[1]]))[0])
                t_u = float(np.interp(su, ru["s"], S.tgt[S.off[iu]:S.off[iu] + len(ru["s"])]))
                if H[iu] <= 0 or iu in locked:
                    continue
                if iu in measured and need - (t_u - hl) > 1.5:
                    continue                              # the surface model saw this deck: the track is the unknown
                c0, w0, c1, w1 = S.at(iu, su)
                S.add_rows([(c0, w0), (c1, w1)], hl + need, np.inf)
                n_cl += 1
                continue
            rl = roads[jl]
            if H[iu] == 0 and H[jl] == 0:
                # two ground roads on different layers: only a rule while the upper one is lifted off its ground
                if not (u_in and l_in):
                    continue
                c0, w0, c1, w1 = S.at(iu, su)
                d0, x0, d1, x1 = S.at(jl, sl)
                row = S.add_rows([(c0, w0), (c1, w1), (d0, -x0), (d1, -x1)], need, np.inf)
                S.cond.append((row, iu, su, need))
                continue
            if iu in locked and (not l_in or H[jl] > 0 and jl in locked):
                continue
            # heights known beforehand (targets), to drop nonsense data
            def tg(i_, s_):
                r_ = roads[i_]
                if i_ in deck:
                    return float(np.interp(s_, r_["s"], deck[i_]))
                return float(np.interp(s_, r_["s"], r_["g"])) if H[i_] == 0 else None
            tu, tl = tg(iu, su), tg(jl, sl)
            if tu is not None and tl is not None and need - (tu - tl) > MAX_SHORT:
                continue
            if u_in and l_in:
                c0, w0, c1, w1 = S.at(iu, su)
                d0, x0, d1, x1 = S.at(jl, sl)
                S.add_rows([(c0, w0), (c1, w1), (d0, -x0), (d1, -x1)], need, np.inf)
                if H[jl] == 0:                            # the road below is not dug in (rulebook dig_road)
                    S.bound(jl, sl, 40.0, lo=S.tgt[S.off[jl]:S.off[jl] + len(rl["c"])] - (dig_slow if rl["cls"] in slow else dig_road))
                n_cl += 1
            elif u_in:
                # the lower one is not in this solve: a road under a path structure (solved already), or a
                # path under a road structure (solved later; it may be dug in under a deck that can't move)
                if jl in fixed_h:
                    hl = float(np.interp(sl, rl["s"], roads[jl]["h"]))
                else:
                    if iu in measured or iu in locked:
                        continue
                    hl = float(np.interp(sl, rl["s"], rl["g"]))
                c0, w0, c1, w1 = S.at(iu, su)
                S.add_rows([(c0, w0), (c1, w1)], hl + need, np.inf)
                n_cl += 1
            elif l_in and iu not in fixed_h and H[iu] == 0 and H[jl] < 0:
                # a tunnel under a path that is solved later: under the path's ground
                hu = float(np.interp(su, ru["s"], ru["g"]))
                d0, x0, d1, x1 = S.at(jl, sl)
                S.add_rows([(d0, x0), (d1, x1)], -np.inf, hu - need)
                n_cl += 1
            elif l_in and iu in fixed_h:
                hu = float(np.interp(su, ru["s"], ru["h"]))
                d0, x0, d1, x1 = S.at(jl, sl)
                S.add_rows([(d0, x0), (d1, x1)], -np.inf, hu - need)
                if H[jl] == 0:
                    S.bound(jl, sl, 40.0, lo=S.tgt[S.off[jl]:S.off[jl] + len(rl["c"])] - (dig_slow if rl["cls"] in slow else dig_road))
                n_cl += 1
        # the two carriageways of one unmeasured structure (a new viaduct, the tubes of a tunnel): nothing
        # measured tells them apart, so they take one height (each was free: 0.5 m steps between the halves)
        n_pair = 0
        if not done:
            free = lambda i_: H[i_] != 0 and i_ not in deck and i_ not in locked
            for i, (dd, _w, jj, sj) in getattr(B, "_opp", {}).items():
                if i not in inset or not free(i) or len(dd) != len(roads[i]["c"]):
                    continue
                for k in range(0, len(dd), 3):
                    j = int(jj[k])
                    if j < 0 or dd[k] > PAIR_DIST or j not in inset or not free(j) or (H[i] > 0) != (H[j] > 0):
                        continue
                    d0, x0, d1, x1 = S.at(j, float(sj[k]))
                    S.add_rows([(S.off[i] + k, 1.0), (d0, -x0), (d1, -x1)], -PAIR_TOL, PAIR_TOL)
                    n_pair += 1
        stats_pair = n_pair
        lf = os.environ.get("NLMAP_HEIGHTS_LOG")          # debug: every solve into this file
        h = S.solve((lambda m: open(lf, "a").write(m + "\n")) if lf else (log if len(ids) > 20000 else None))
        for i in ids:
            r = roads[i]
            r["h"] = h[S.off[i]:S.off[i] + len(r["c"])].copy()
        stats[name] = (S.n, S.iters, n_cl, S.unmet)
        if not done:
            # the motor roads' heights at their OSM vertices: fixed for the paths
            for i in ids:
                r = roads[i]
                f = way_s[i] / max(way_s[i][-1], 1e-6) * r["s"][-1]
                hv = np.interp(f, r["s"], r["h"])
                for v, x in zip(way_vids[i], hv):
                    fixed_at[v] = float(x) if v not in fixed_at else 0.5 * (fixed_at[v] + float(x))
            fixed_h.update(ids)
    if log:
        log(f"  heights: {n_cone} measured decks corrected over what they cross")
        log("  heights (one calculation): " + "; ".join(
            f"{k}: {v[0]:,} unknowns, {v[1]} solves, {v[2]:,} clearance rules, {v[3]:,} rules not met"
            for k, v in stats.items()) + f" ({time.time() - t0:.0f}s)")
    return stats

