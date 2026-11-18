"""
Terrain from AHN (Actueel Hoogtebestand Nederland) 5 m rasters.

- DTM ("maaiveld", ground without buildings/bridges/water): holes are filled from the
  nearest valid cell and the result is lightly smoothed.
- The game terrain is a regular grid of GRID-metre cells in RD New, each split into two
  triangles along the SW-NE diagonal. T(E, N) is the planar height on those triangles, so
  anything draped with T (land, fields, roads) is exactly coplanar with the terrain mesh.
- DSM (top surface incl. bridge decks) is kept raw for reading bridge deck heights.

Heights are metres relative to NAP (Dutch sea level), which is also the game's y = 0.
"""
import glob
import os
import re
import time

import numpy as np

GRID = 20.0
RES = 5.0
NODATA_ABOVE = 1e6


def _read_tif(path):
    import logging
    import tifffile
    logging.getLogger("tifffile").setLevel(logging.ERROR)
    with tifffile.TiffFile(path) as t:
        a = t.asarray().astype(np.float32)
    a[~np.isfinite(a) | (np.abs(a) > NODATA_ABOVE)] = np.nan
    return a


class Terrain:
    def __init__(self, ahn_dir, cache_dir=None):
        t0 = time.time()
        files = glob.glob(os.path.join(ahn_dir, "dtm_*.tif"))
        if not files:
            raise SystemExit(f"No AHN files in {ahn_dir}")
        blocks = []
        for f in files:
            m = re.search(r"dtm_(\d+)_(\d+)\.tif$", f)
            blocks.append((int(m.group(1)), int(m.group(2))))
        bs = 2000
        self.x0 = min(b[0] for b in blocks)
        self.y0 = min(b[1] for b in blocks)
        x1 = max(b[0] for b in blocks) + bs
        y1 = max(b[1] for b in blocks) + bs
        self.y1 = y1
        nx = int((x1 - self.x0) / RES)
        ny = int((y1 - self.y0) / RES)
        cache = os.path.join(cache_dir or ahn_dir, "terrain_cache.npz")
        z = None
        if os.path.exists(cache) and os.path.getmtime(cache) > max(os.path.getmtime(f) for f in files):
            z = np.load(cache)
            if "valid" not in z:
                z = None
        if z is not None:
            self.dtm, self.dsm, self.valid = z["dtm"], z["dsm"], z["valid"]
            print(f"  terrain: cached {self.dtm.shape} ({time.time() - t0:.0f}s)", flush=True)
        else:
            dtm = np.full((ny, nx), np.nan, np.float32)
            dsm = np.full((ny, nx), np.nan, np.float32)
            px = int(bs / RES)
            for (bx, by) in blocks:
                col = int((bx - self.x0) / RES)
                row = int((y1 - (by + bs)) / RES)      # row 0 = north edge
                for kind, arr in (("dtm", dtm), ("dsm", dsm)):
                    p = os.path.join(ahn_dir, f"{kind}_{bx}_{by}.tif")
                    if os.path.exists(p):
                        a = _read_tif(p)
                        if a.shape == (px, px):
                            arr[row:row + px, col:col + px] = a
            valid = np.isfinite(dtm)
            self.valid = valid
            print(f"  terrain: {valid.mean() * 100:.0f}% of DTM cells measured, filling the rest...", flush=True)
            from scipy import ndimage
            if valid.any():
                idx = ndimage.distance_transform_edt(~valid, return_distances=False, return_indices=True)
                dtm = dtm[tuple(idx)]
            else:
                dtm[:] = 0.0
            dtm = ndimage.gaussian_filter(dtm, sigma=1.0).astype(np.float32)
            self.dtm, self.dsm = dtm, dsm
            np.savez(cache, dtm=dtm, dsm=dsm, valid=valid)
            print(f"  terrain: {dtm.shape[1]}x{dtm.shape[0]} cells, {np.nanmin(dtm):.1f}..{np.nanmax(dtm):.1f} m NAP "
                  f"({time.time() - t0:.0f}s)", flush=True)
        self._grid_cache = {}

    def crop(self, e0, n0, e1, n1):
        """A small Terrain covering [e0,e1] x [n0,n1] (DTM only), cheap to send to a worker."""
        import math
        ny, nx = self.dtm.shape
        c0 = max(0, int((e0 - self.x0) / RES))
        c1 = min(nx, int(math.ceil((e1 - self.x0) / RES)) + 1)
        r0 = max(0, int((self.y1 - n1) / RES))
        r1 = min(ny, int(math.ceil((self.y1 - n0) / RES)) + 1)
        # outside the AHN coverage: keep the nearest edge cells, like raster() clamps to them
        c0 = min(max(c0, 0), nx - 2)
        c1 = min(max(c1, c0 + 2), nx)
        r0 = min(max(r0, 0), ny - 2)
        r1 = min(max(r1, r0 + 2), ny)
        t = Terrain.__new__(Terrain)
        t.dtm = np.ascontiguousarray(self.dtm[r0:r1, c0:c1])
        t.x0 = self.x0 + c0 * RES
        t.y1 = self.y1 - r0 * RES
        t.y0 = t.y1 - t.dtm.shape[0] * RES
        t.dsm = np.ascontiguousarray(self.dsm[r0:r1, c0:c1])
        t.valid = np.ascontiguousarray(self.valid[r0:r1, c0:c1])
        t._grid_cache = {}
        return t

    # ---- raster sampling -----------------------------------------------------------
    def raster(self, e, n):
        """Bilinear sample of the filled DTM."""
        e = np.asarray(e, np.float64)
        n = np.asarray(n, np.float64)
        fx = (e - self.x0) / RES - 0.5
        fy = (self.y1 - n) / RES - 0.5
        ny, nx = self.dtm.shape
        fx = np.clip(fx, 0, nx - 1.001)
        fy = np.clip(fy, 0, ny - 1.001)
        ix = np.floor(fx).astype(np.int64)
        iy = np.floor(fy).astype(np.int64)
        ux = fx - ix
        uy = fy - iy
        d = self.dtm
        return ((d[iy, ix] * (1 - ux) + d[iy, ix + 1] * ux) * (1 - uy)
                + (d[iy + 1, ix] * (1 - ux) + d[iy + 1, ix + 1] * ux) * uy)

    def measured(self, e, n):
        """True where the DTM cell holds a real ground measurement (not a filled hole:
        water, buildings, under bridges)."""
        e = np.asarray(e, np.float64)
        n = np.asarray(n, np.float64)
        ix = ((e - self.x0) / RES).astype(np.int64)
        iy = ((self.y1 - n) / RES).astype(np.int64)
        ny, nx = self.valid.shape
        ok = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
        out = np.zeros(e.shape, bool)
        out[ok] = self.valid[iy[ok], ix[ok]]
        return out

    def dsm_range(self, e, n):
        """max - min of the DSM in the 3x3 cells around each point (NaN where not all measured):
        small on roads and embankments, large at trees, roof edges and vehicles."""
        e = np.asarray(e, np.float64)
        n = np.asarray(n, np.float64)
        ny, nx = self.dsm.shape
        ix = np.clip(((e - self.x0) / RES).astype(np.int64), 1, nx - 2)
        iy = np.clip(((self.y1 - n) / RES).astype(np.int64), 1, ny - 2)
        vals = np.stack([self.dsm[iy + dy, ix + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)])
        return vals.max(axis=0) - vals.min(axis=0)

    def dsm_at(self, e, n):
        """Nearest DSM value (NaN where nothing was measured, e.g. water)."""
        e = np.asarray(e, np.float64)
        n = np.asarray(n, np.float64)
        ix = ((e - self.x0) / RES).astype(np.int64)
        iy = ((self.y1 - n) / RES).astype(np.int64)
        ny, nx = self.dsm.shape
        ok = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
        out = np.full(e.shape, np.nan)
        out[ok] = self.dsm[iy[ok], ix[ok]]
        return out

    # ---- triangle-grid terrain ----------------------------------------------------
    def vertex_heights(self, i, j):
        """Heights at grid vertices (i*GRID, j*GRID)."""
        return self.raster(np.asarray(i) * GRID, np.asarray(j) * GRID)

    def T(self, e, n):
        """Planar height on the terrain triangle containing each point."""
        e = np.asarray(e, np.float64)
        n = np.asarray(n, np.float64)
        fi = e / GRID
        fj = n / GRID
        i = np.floor(fi)
        j = np.floor(fj)
        u = fi - i
        v = fj - j
        h00 = self.vertex_heights(i, j)
        h10 = self.vertex_heights(i + 1, j)
        h01 = self.vertex_heights(i, j + 1)
        h11 = self.vertex_heights(i + 1, j + 1)
        lower = v <= u      # triangle SW-SE-NE
        return np.where(lower,
                        h00 + u * (h10 - h00) + v * (h11 - h10),
                        h00 + v * (h01 - h00) + u * (h11 - h01))

    def grid_triangles(self, e0, n0, size):
        """Shapely triangles of the terrain grid covering [e0, e0+size] x [n0, n0+size]."""
        import shapely
        key = (e0, n0, size)
        if key in self._grid_cache:
            return self._grid_cache[key]
        k = int(round(size / GRID))
        xs = e0 + np.arange(k) * GRID
        ys = n0 + np.arange(k) * GRID
        gx, gy = np.meshgrid(xs, ys)
        gx = gx.ravel()
        gy = gy.ravel()
        sw = np.column_stack([gx, gy])
        se = sw + [GRID, 0]
        ne = sw + [GRID, GRID]
        nw = sw + [0, GRID]
        lower = np.stack([sw, se, ne, sw], axis=1)
        upper = np.stack([sw, ne, nw, sw], axis=1)
        rings = np.concatenate([lower, upper])
        tris = shapely.polygons(rings)
        tree = shapely.STRtree(tris)
        self._grid_cache = {key: (tris, tree)}   # keep only the current tile
        return tris, tree
