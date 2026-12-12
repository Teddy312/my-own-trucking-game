class_name GeoGrid
extends RefCounted
## The game grid (ETRS89 Transverse Mercator, lon_0 5.5 E, k 1, x_0 500000, GRS80; see terrain.GRID_CRS)
## back to longitude / latitude, for links to real-world maps (Street View, aerial photos).
## Snyder's series (USGS PP 1395, p. 63): well under a millimetre within a few degrees of the meridian.
## GDScript floats are 64-bit; never pass these through Vector2/Vector3 (32-bit).

const A := 6378137.0
const F := 1.0 / 298.257222101
const LON_0 := 5.5
const X_0 := 500000.0
const K_0 := 1.0


## [lat, lon] in degrees for grid E / N.
static func to_lat_lon(e: float, n: float) -> Array:
	var e2 := F * (2.0 - F)
	var ep2 := e2 / (1.0 - e2)
	var mu := (n / K_0) / (A * (1.0 - e2 / 4.0 - 3.0 * e2 * e2 / 64.0 - 5.0 * e2 * e2 * e2 / 256.0))
	var s := sqrt(1.0 - e2)
	var e1 := (1.0 - s) / (1.0 + s)
	var phi1 := mu + (1.5 * e1 - 27.0 / 32.0 * pow(e1, 3)) * sin(2.0 * mu) \
		+ (21.0 / 16.0 * e1 * e1 - 55.0 / 32.0 * pow(e1, 4)) * sin(4.0 * mu) \
		+ (151.0 / 96.0 * pow(e1, 3)) * sin(6.0 * mu) \
		+ (1097.0 / 512.0 * pow(e1, 4)) * sin(8.0 * mu)
	var sp := sin(phi1)
	var cp := cos(phi1)
	var c1 := ep2 * cp * cp
	var t1 := tan(phi1) * tan(phi1)
	var w := 1.0 - e2 * sp * sp
	var n1 := A / sqrt(w)
	var r1 := A * (1.0 - e2) / pow(w, 1.5)
	var d := (e - X_0) / (n1 * K_0)
	var phi := phi1 - (n1 * tan(phi1) / r1) * (d * d / 2.0
		- (5.0 + 3.0 * t1 + 10.0 * c1 - 4.0 * c1 * c1 - 9.0 * ep2) * pow(d, 4) / 24.0
		+ (61.0 + 90.0 * t1 + 298.0 * c1 + 45.0 * t1 * t1 - 252.0 * ep2 - 3.0 * c1 * c1) * pow(d, 6) / 720.0)
	var lam := (d - (1.0 + 2.0 * t1 + c1) * pow(d, 3) / 6.0
		+ (5.0 - 2.0 * c1 + 28.0 * t1 - 3.0 * c1 * c1 + 8.0 * ep2 + 24.0 * t1 * t1) * pow(d, 5) / 120.0) / cp
	return [rad_to_deg(phi), LON_0 + rad_to_deg(lam)]


## Angle (degrees, clockwise) from true north to grid north at E / N: true bearing = grid bearing + this.
## About -0.9 deg around Rotterdam (west of the 5.5 E meridian).
static func convergence_deg(e: float, n: float) -> float:
	var ll := to_lat_lon(e, n)
	return rad_to_deg(atan(tan(deg_to_rad(float(ll[1]) - LON_0)) * sin(deg_to_rad(float(ll[0])))))


## Compass bearing (true north) of a direction given as a bearing on the game grid.
static func true_bearing(e: float, n: float, grid_bearing_deg: float) -> float:
	return fposmod(grid_bearing_deg + convergence_deg(e, n), 360.0)
