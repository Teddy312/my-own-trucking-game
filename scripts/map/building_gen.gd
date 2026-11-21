class_name BuildingGen
extends RefCounted
## Building meshes from the tile's footprints (section 4) and styles (section 9, optional):
## walls with a darker plinth, flat roofs with a parapet and rooftop units, gabled / hipped /
## pyramidal roofs on the roof rectangle the map builder worked out (tools/map/build_map.py
## Builder._building_roofs), and a separate, distance-limited mesh of windows and doors.
## Pure: runs on the tile worker thread.

enum { GENERIC, HOUSE, APARTMENTS, INDUSTRIAL, OFFICE, GREENHOUSE, CHURCH, TANK, SHED, FARM, SKYBRIDGE }
## SKYBRIDGE (build_map B_SKYBRIDGE): held above the ground (skybridge over a street, min_height):
## ribbon windows, no doors, a closed underside.
enum { FLAT, GABLED, HIPPED, PYRAMIDAL }

const ROOF_GRAVEL := Color(0.435, 0.427, 0.408)
const ROOF_METAL := Color(0.424, 0.447, 0.463)      # kit GALV_DK
const ROOF_TILES: Array[Color] = [Color(0.55, 0.24, 0.16), Color(0.22, 0.23, 0.24), Color(0.62, 0.30, 0.18),
	Color(0.30, 0.28, 0.27), Color(0.45, 0.20, 0.15), Color(0.22, 0.23, 0.24)]
const ROOF_THATCH := Color(0.42, 0.36, 0.24)
const ROOF_SLATE := Color(0.24, 0.26, 0.29)
const GLASS: Array[Color] = [Color(0.16, 0.21, 0.26), Color(0.18, 0.22, 0.27), Color(0.14, 0.18, 0.23)]
const FRAME_WHITE := Color(0.90, 0.89, 0.85)
const FRAME_DARK := Color(0.22, 0.23, 0.24)        # anthracite, as the kit
const DOOR_COLOURS: Array[Color] = [Color(0.15, 0.25, 0.40), Color(0.35, 0.12, 0.10), Color(0.13, 0.30, 0.22),
	Color(0.22, 0.22, 0.24), Color(0.85, 0.85, 0.82)]
const LOADING_DOOR := Color(0.706, 0.725, 0.741)  # kit GALV
const CONCRETE_LT := Color(0.776, 0.773, 0.749)   # kit coping / light concrete
const PLINTH_BRICK := Color(0.45, 0.26, 0.20)
const PLINTH_CONCRETE := Color(0.60, 0.59, 0.56)
const MAX_WINDOW_TRIS := 300000


## Returns {"mesh": arrays, "windows": arrays, "collision": faces}.
static func build(p: PackedByteArray, style: PackedByteArray) -> Dictionary:
	var n := p.decode_u32(0)
	var o := 4
	var heights := p.slice(o, o + n * 4).to_float32_array()
	o += n * 4
	var bases := p.slice(o, o + n * 4).to_float32_array()
	o += n * 4
	var cols := p.slice(o, o + n * 16).to_color_array()
	o += n * 16
	var offs := p.slice(o, o + (n + 1) * 4).to_int32_array()
	o += (n + 1) * 4
	var pts := p.slice(o).to_vector2_array()
	var has_style := style.size() >= 4 + n * 28
	var b := TileBuilder._Buf.new()
	var w := TileBuilder._Buf.new()
	var coll := PackedVector3Array()
	for i in n:
		var poly := pts.slice(offs[i], offs[i + 1])
		var st := {"kind": GENERIC, "roof": FLAT, "levels": 0, "seed": i * 37, "rh": 0.0}
		if has_style:
			var so := 4 + i * 28
			st = {"kind": style[so], "roof": style[so + 1] & 0x7f, "lifted": (style[so + 1] & 0x80) != 0,
				"levels": style[so + 2], "seed": style[so + 3],
				"rh": style.decode_float(so + 4), "c": Vector2(style.decode_float(so + 8), style.decode_float(so + 12)),
				"hl": style.decode_float(so + 16), "hw": style.decode_float(so + 20), "ang": style.decode_float(so + 24)}
		_building(b, w, coll, poly, bases[i], heights[i], cols[i], st, has_style, i)
	return {"mesh": b.arrays(), "windows": w.arrays(), "collision": coll}


static func _building(b: TileBuilder._Buf, w: TileBuilder._Buf, coll: PackedVector3Array, poly: PackedVector2Array,
		base: float, top: float, col: Color, st: Dictionary, styled: bool, index: int) -> void:
	var cnt := poly.size()
	if cnt < 3:
		return
	var kind: int = st.kind
	var roof: int = st.roof
	var seed: int = st.seed
	var flat := roof == FLAT or not styled
	var parapet := 0.35 if flat and styled and kind in [APARTMENTS, OFFICE, GENERIC, INDUSTRIAL] and top - base > 4.0 else 0.0
	var lifted: bool = st.get("lifted", false)    # base above the ground (skybridge, store over its car park)
	var plinth := 0.55 if styled and not lifted and kind in [HOUSE, APARTMENTS, OFFICE, GENERIC, CHURCH] else 0.0
	var plinth_col := PLINTH_CONCRETE if kind in [APARTMENTS, OFFICE] else PLINTH_BRICK
	var wall_top := top + parapet
	for k in cnt:
		var p0 := poly[k]
		var p1 := poly[(k + 1) % cnt]
		var d := p1 - p0
		if d.length_squared() < 0.0001:
			continue
		var nrm := Vector3(-d.y, 0.0, d.x).normalized()
		var shade := 0.92 + 0.08 * absf(nrm.dot(Vector3(0.6, 0.0, 0.8)))
		var wc := col * Color(shade, shade, shade)
		var t0 := Vector3(p0.x, wall_top, p0.y)
		var t1 := Vector3(p1.x, wall_top, p1.y)
		var b0 := Vector3(p0.x, base, p0.y)
		var b1 := Vector3(p1.x, base, p1.y)
		if plinth > 0.0 and top - base > plinth + 1.0:
			var m0 := Vector3(p0.x, base + plinth + 0.3, p0.y)
			var m1 := Vector3(p1.x, base + plinth + 0.3, p1.y)
			b.quad(t0, t1, m1, m0, nrm, wc)
			b.quad(m0, m1, b1, b0, nrm, plinth_col * Color(shade, shade, shade))
		else:
			b.quad(t0, t1, b1, b0, nrm, wc)
		if parapet > 0.0:       # light concrete coping on the parapet: a 0.12 m band + the top
			var c0 := t0 + Vector3(0, 0.02, 0)
			var c1 := t1 + Vector3(0, 0.02, 0)
			var cs := Vector3(0, 0.14, 0)
			var o := nrm * 0.04
			b.quad(c0 + o, c1 + o, c1 + o - cs, c0 + o - cs, nrm, CONCRETE_LT * Color(shade, shade, shade))
			b.quad(c0 - nrm * 0.25, c1 - nrm * 0.25, c1 + o, c0 + o, Vector3.UP, CONCRETE_LT)
		coll.append_array([t0, t1, b1, t0, b1, b0])
		if parapet > 0.0:       # inner face of the parapet
			var r0 := Vector3(p0.x, top, p0.y)
			var r1 := Vector3(p1.x, top, p1.y)
			b.quad(t0, t1, r1, r0, -nrm, col.darkened(0.25))
		if styled and w.v.size() < MAX_WINDOW_TRIS * 3:
			_openings(w, p0, p1, nrm, base, top, kind, int(st.levels), seed + index * 13 + k)
	if lifted:              # underside, seen from the road below
		var ut := Geometry2D.triangulate_polygon(poly)
		var uc := col.darkened(0.35)
		for k in range(0, ut.size(), 3):
			var u0 := poly[ut[k]]
			var u1 := poly[ut[k + 1]]
			var u2 := poly[ut[k + 2]]
			b.tri(Vector3(u0.x, base, u0.y), Vector3(u2.x, base, u2.y), Vector3(u1.x, base, u1.y), Vector3.DOWN, uc)
			coll.append_array([Vector3(u0.x, base, u0.y), Vector3(u2.x, base, u2.y), Vector3(u1.x, base, u1.y)])
	# roof
	if flat or kind == TANK:
		var tri := Geometry2D.triangulate_polygon(poly)
		var rc := col.lerp(Color(0.32, 0.31, 0.30), 0.55)
		if styled:
			rc = ROOF_METAL if kind == INDUSTRIAL else (col.lightened(0.08) if kind == GREENHOUSE else ROOF_GRAVEL)
			rc = rc.darkened(float(seed % 5) * 0.03)
		if kind == TANK and styled:
			var cen := Vector2.ZERO
			for q in poly:
				cen += q
			cen /= cnt
			var apex := Vector3(cen.x, top + maxf(0.6, poly[0].distance_to(cen) * 0.15), cen.y)
			for k in cnt:
				var a := poly[k]
				var c := poly[(k + 1) % cnt]
				var e0 := Vector3(a.x, top, a.y)
				var e1 := Vector3(c.x, top, c.y)
				var cn := (e1 - e0).cross(apex - e0).normalized()
				if cn.y < 0.0:
					cn = -cn
				b.tri(e0, e1, apex, cn, col.lightened(0.05))
			return
		for k in range(0, tri.size(), 3):
			var r0 := poly[tri[k]]
			var r1 := poly[tri[k + 1]]
			var r2 := poly[tri[k + 2]]
			b.tri(Vector3(r0.x, top, r0.y), Vector3(r1.x, top, r1.y), Vector3(r2.x, top, r2.y), Vector3.UP, rc)
			if kind == SKYBRIDGE:      # closed underside, seen from the road below
				var u0 := Vector3(r0.x, base, r0.y)
				var u1 := Vector3(r1.x, base, r1.y)
				var u2 := Vector3(r2.x, base, r2.y)
				b.tri(u0, u2, u1, Vector3.DOWN, col.darkened(0.35))
				coll.append_array([u0, u2, u1])
		if kind == SKYBRIDGE:
			return
		if styled and kind == GREENHOUSE and st.has("c"):
			_greenhouse_roof(b, poly, top, col, st)
		elif styled:
			_rooftop(b, poly, top, kind, seed, st)
		return
	_pitched(b, top, col, st)


## Gabled / hipped / pyramidal roof on the roof rectangle (centre c, axis angle ang, half length hl
## along the ridge, half width hw), with overhangs; gable ends in the wall colour.
static func _pitched(b: TileBuilder._Buf, top: float, col: Color, st: Dictionary) -> void:
	var kind: int = st.kind
	var roof: int = st.roof
	var seed: int = st.seed
	var rh: float = st.rh
	var c2: Vector2 = st.c
	var a := Vector2(cos(st.ang), sin(st.ang))
	var pp := Vector2(-a.y, a.x)
	var hl: float = st.hl
	var hw: float = st.hw
	# the seed is per terrace (houses sharing walls, Builder._building_roofs), so a terrace has one roof colour
	var tile: Color = ROOF_TILES[seed % ROOF_TILES.size()]
	if kind == CHURCH:
		tile = ROOF_SLATE
	elif kind == FARM:
		tile = ROOF_THATCH if seed % 3 == 0 else ROOF_TILES[(seed / 3) % ROOF_TILES.size()]
	var ov := 0.35
	var slope := rh / hw
	var y_e := top - ov * slope            # eave drops with the overhang so the slope continues
	var W := hw + ov
	var L := hl + (0.25 if roof == GABLED else ov)
	var P := func(u: float, v: float, y: float) -> Vector3:
		var q := c2 + a * u + pp * v
		return Vector3(q.x, y, q.y)
	var ridge := top + rh
	var under := tile.darkened(0.45)
	if roof == GABLED:
		var r0: Vector3 = P.call(-L, 0.0, ridge)
		var r1: Vector3 = P.call(L, 0.0, ridge)
		for s in [1.0, -1.0]:
			var e0: Vector3 = P.call(-L, s * W, y_e)
			var e1: Vector3 = P.call(L, s * W, y_e)
			var n := (e1 - e0).cross(r0 - e0).normalized()
			if n.y < 0.0:
				n = -n
			b.quad(e0, e1, r1, r0, n, tile)
			b.quad(e0, e1, r1, r0, -n, under)
		# gable triangles on the rectangle's ends
		for s in [1.0, -1.0]:
			var g0: Vector3 = P.call(s * hl, -hw, top)
			var g1: Vector3 = P.call(s * hl, hw, top)
			var g2: Vector3 = P.call(s * hl, 0.0, ridge)
			var gn := Vector3(a.x * s, 0.0, a.y * s)
			var shade := 0.92 + 0.08 * absf(gn.dot(Vector3(0.6, 0.0, 0.8)))
			b.tri(g0, g1, g2, gn, col * Color(shade, shade, shade))
		return
	# hipped / pyramidal
	var rl := maxf(0.0, L - W) if roof == HIPPED else 0.0
	var r0h: Vector3 = P.call(-rl, 0.0, ridge)
	var r1h: Vector3 = P.call(rl, 0.0, ridge)
	var c00: Vector3 = P.call(-L, -W, y_e)
	var c10: Vector3 = P.call(L, -W, y_e)
	var c11: Vector3 = P.call(L, W, y_e)
	var c01: Vector3 = P.call(-L, W, y_e)
	var faces := [[c00, c10, r1h, r0h], [c11, c01, r0h, r1h]]
	for f in faces:
		var n: Vector3 = ((f[1] as Vector3) - (f[0] as Vector3)).cross((f[3] as Vector3) - (f[0] as Vector3)).normalized()
		if n.y < 0.0:
			n = -n
		b.quad(f[0], f[1], f[2], f[3], n, tile)
		b.quad(f[0], f[1], f[2], f[3], -n, under)
	for f in [[c10, c11, r1h], [c01, c00, r0h]]:
		var n: Vector3 = ((f[1] as Vector3) - (f[0] as Vector3)).cross((f[2] as Vector3) - (f[0] as Vector3)).normalized()
		if n.y < 0.0:
			n = -n
		b.tri(f[0], f[1], f[2], n, tile.darkened(0.04))
		b.tri(f[0], f[1], f[2], -n, under)


## Venlo greenhouse roof: rows of small glass gables (3.2 m wide, 0.9 m high) along the long axis of
## the roof rectangle, each row clipped to the footprint (L-shaped / notched greenhouses used to get
## glass over the roads, ditches and buildings inside their rectangle).
static func _greenhouse_roof(b: TileBuilder._Buf, poly: PackedVector2Array, top: float, col: Color, st: Dictionary) -> void:
	var c2: Vector2 = st.c
	var a := Vector2(cos(st.ang), sin(st.ang))
	var pp := Vector2(-a.y, a.x)
	var hl: float = st.hl
	var hw: float = st.hw
	var n := maxi(1, int(round(2.0 * hw / 3.2)))
	if n > 400:
		return
	var span := 2.0 * hw / float(n)
	var glass := col.lightened(0.18)
	var glass2 := col.lightened(0.05)
	var P := func(u: float, v: float, y: float) -> Vector3:
		var q := c2 + a * u + pp * v
		return Vector3(q.x, y, q.y)
	for k in n:
		var v0 := -hw + span * float(k)
		var v1 := v0 + span
		var vm := (v0 + v1) * 0.5
		# the parts of this row whose ridge line and both eaves lie inside the footprint
		var ivs := _inside_u(poly, c2, a, pp, hl, vm)
		ivs = _and_u(ivs, _inside_u(poly, c2, a, pp, hl, v0 + 0.05))
		ivs = _and_u(ivs, _inside_u(poly, c2, a, pp, hl, v1 - 0.05))
		var y1 := top + 0.9
		for iv in ivs:
			var u0: float = iv.x
			var u1: float = iv.y
			if u1 - u0 < 1.0:
				continue
			var l0: Vector3 = P.call(u0, v0, top + 0.01)
			var l1: Vector3 = P.call(u1, v0, top + 0.01)
			var m0: Vector3 = P.call(u0, vm, y1)
			var m1: Vector3 = P.call(u1, vm, y1)
			var r0: Vector3 = P.call(u0, v1, top + 0.01)
			var r1: Vector3 = P.call(u1, v1, top + 0.01)
			var n1 := (l1 - l0).cross(m0 - l0).normalized()
			if n1.y < 0.0:
				n1 = -n1
			var n2 := (r1 - r0).cross(m0 - r0).normalized()
			if n2.y < 0.0:
				n2 = -n2
			b.quad(l0, l1, m1, m0, n1, glass)
			b.quad(r0, r1, m1, m0, n2, glass2)
			b.tri(l0, r0, m0, Vector3(-a.x, 0, -a.y), glass2)
			b.tri(l1, r1, m1, Vector3(a.x, 0, a.y), glass2)


## u intervals (Vector2(u0, u1), along a from c2) where the line at offset v (along pp) is inside poly.
static func _inside_u(poly: PackedVector2Array, c2: Vector2, a: Vector2, pp: Vector2, hl: float, v: float) -> Array:
	var line := PackedVector2Array([c2 + a * (-hl - 1.0) + pp * v, c2 + a * (hl + 1.0) + pp * v])
	var out := []
	for seg in Geometry2D.intersect_polyline_with_polygon(line, poly):
		if seg.size() < 2:
			continue
		var s0 := (seg[0] - c2).dot(a)
		var s1 := (seg[seg.size() - 1] - c2).dot(a)
		out.append(Vector2(minf(s0, s1), maxf(s0, s1)))
	return out


static func _and_u(x: Array, y: Array) -> Array:
	var out := []
	for p in x:
		for q in y:
			var lo := maxf(p.x, q.x)
			var hi := minf(p.y, q.y)
			if hi > lo:
				out.append(Vector2(lo, hi))
	return out


## Air-conditioning units / stair housings on big flat roofs.
static func _rooftop(b: TileBuilder._Buf, poly: PackedVector2Array, top: float, kind: int, seed: int, st: Dictionary) -> void:
	if not st.has("c") or kind in [GREENHOUSE, SHED, TANK]:
		return
	var hl: float = st.hl
	var hw: float = st.hw
	if hl * hw < 60.0:
		return
	var c2: Vector2 = st.c
	var a := Vector2(cos(st.ang), sin(st.ang))
	var pp := Vector2(-a.y, a.x)
	var units := clampi(int(hl * hw / 250.0) + 1, 1, 4)
	for u in units:
		var r := (seed * 31 + u * 97) % 1000
		var fu := (float(r % 100) / 100.0 - 0.5) * 1.2 * hl
		var fv := (float(r / 100) / 10.0 - 0.5) * 1.2 * hw
		var q := c2 + a * fu + pp * fv
		if not Geometry2D.is_point_in_polygon(q, poly):
			continue
		var sx := 1.2 + float(r % 7) * 0.3
		var sz := 1.0 + float(r % 5) * 0.3
		var sy := 0.9 + float(r % 3) * 0.4
		var col := Color(0.62, 0.63, 0.64) if u % 2 == 0 else Color(0.48, 0.49, 0.50)
		_box(b, Vector3(q.x, top, q.y), a, pp, sx, sz, sy, col)


static func _box(b: TileBuilder._Buf, at: Vector3, a: Vector2, pp: Vector2, sx: float, sz: float, sy: float, col: Color) -> void:
	var ax := Vector3(a.x, 0, a.y) * sx * 0.5
	var az := Vector3(pp.x, 0, pp.y) * sz * 0.5
	var up := Vector3(0, sy, 0)
	var c := [at - ax - az, at + ax - az, at + ax + az, at - ax + az]
	for k in 4:
		var p0: Vector3 = c[k]
		var p1: Vector3 = c[(k + 1) % 4]
		var mid := (p0 + p1) * 0.5 - at
		var n := Vector3(mid.x, 0, mid.z).normalized()
		b.quad(p0 + up, p1 + up, p1, p0, n, col.darkened(0.08))
	b.quad(c[0] + up, c[1] + up, c[2] + up, c[3] + up, Vector3.UP, col)


## Windows (frame + glass), doors and loading doors along one wall, drawn just in front of it.
static func _openings(w: TileBuilder._Buf, p0: Vector2, p1: Vector2, nrm: Vector3, base: float, top: float,
		kind: int, levels: int, seed: int) -> void:
	var d := p1 - p0
	var length := d.length()
	if length < 1.8 or kind in [GREENHOUSE, TANK, SHED]:
		if kind == GREENHOUSE and length > 3.0:
			_greenhouse_bars(w, p0, p1, nrm, base, top)
		return
	var t := d / length
	var hgt := top - base
	var glass: Color = GLASS[seed % GLASS.size()]
	if kind == INDUSTRIAL or (kind == GENERIC and hgt > 7.0 and levels <= 2):
		# high window band + loading doors on long walls
		if length > 14.0 and hgt > 5.0:
			_rect(w, p0, t, nrm, 2.0, length - 2.0, top - 1.9, top - 1.1, glass, 0.04)
		if length > 16.0:
			var doors := mini(int(length / 17.0), 4)
			for k in doors:
				var u := (float(k) + 0.5) * length / float(doors)
				_rect(w, p0, t, nrm, u - 1.85, u + 1.85, base + 0.2, base + minf(4.6, hgt - 1.0), FRAME_DARK, 0.03)
				_rect(w, p0, t, nrm, u - 1.65, u + 1.65, base + 0.2, base + minf(4.4, hgt - 1.2), LOADING_DOOR, 0.05)
		return
	if kind == FARM:
		if length > 8.0 and seed % 2 == 0:
			_rect(w, p0, t, nrm, length * 0.5 - 1.8, length * 0.5 + 1.8, base + 0.1, base + minf(3.8, hgt - 0.5), Color(0.30, 0.20, 0.14), 0.04)
		return
	var floors := levels
	if floors <= 0 or kind == HOUSE:
		floors = clampi(int(round((hgt - 0.3) / 2.8)), 1, 3)
	if kind == CHURCH:
		floors = 1
	var fh := (hgt - 0.3) / float(floors)
	var spacing := 2.4 if kind == HOUSE else (3.0 if kind == APARTMENTS else 3.4)
	var count := int((length - 0.6) / spacing)
	if count == 0 and length > 1.8:
		count = 1
	var ribbon := (kind == OFFICE and fh < 5.0) or kind == SKYBRIDGE
	var frame := FRAME_WHITE if kind in [HOUSE, APARTMENTS] or (seed % 3 == 0) else FRAME_DARK
	var ww := 1.15 if kind == HOUSE else 1.4
	var wh := minf(1.35, fh * 0.55)
	if kind == CHURCH:
		ww = 1.3
		wh = minf(hgt * 0.6, 7.0)
	var door_k := seed % maxi(count, 1) if kind == HOUSE and length > 4.0 and seed % 2 == 0 else -1
	for f in floors:
		var sill := base + 0.3 + fh * float(f) + fh * (0.38 if f > 0 else 0.42)
		if kind == CHURCH:
			sill = base + hgt * 0.22
		if ribbon:
			_rect(w, p0, t, nrm, 0.6, length - 0.6, sill - 0.15, sill + fh * 0.5, frame, 0.03)
			for k in count:
				var u := (float(k) + 0.5) * length / float(count)
				_rect(w, p0, t, nrm, u - length / float(count) * 0.5 + 0.08, u + length / float(count) * 0.5 - 0.08,
					sill - 0.08, sill + fh * 0.5 - 0.07, glass, 0.05)
			continue
		for k in count:
			var u := (float(k) + 0.5) * length / float(count)
			if f == 0 and k == door_k:
				var dc: Color = DOOR_COLOURS[(seed / 7) % DOOR_COLOURS.size()]
				_rect(w, p0, t, nrm, u - 0.6, u + 0.6, base + 0.15, base + 2.35, frame, 0.03)
				_rect(w, p0, t, nrm, u - 0.5, u + 0.5, base + 0.2, base + 2.25, dc, 0.05)
				continue
			_rect(w, p0, t, nrm, u - ww * 0.5 - 0.07, u + ww * 0.5 + 0.07, sill - 0.07, sill + wh + 0.07, frame, 0.03)
			_rect(w, p0, t, nrm, u - ww * 0.5, u + ww * 0.5, sill, sill + wh, glass, 0.05)


static func _greenhouse_bars(w: TileBuilder._Buf, p0: Vector2, p1: Vector2, nrm: Vector3, base: float, top: float) -> void:
	var d := p1 - p0
	var length := d.length()
	var t := d / length
	var n := int(length / 4.0)
	for k in range(1, n):
		var u := float(k) * length / float(n)
		_rect(w, p0, t, nrm, u - 0.06, u + 0.06, base, top, Color(0.85, 0.87, 0.86), 0.03)
	_rect(w, p0, t, nrm, 0.0, length, top - 0.12, top, Color(0.85, 0.87, 0.86), 0.03)


## Quad on a wall: from u0 to u1 along it, y0 to y1, `out` in front of it.
static func _rect(w: TileBuilder._Buf, p0: Vector2, t: Vector2, nrm: Vector3, u0: float, u1: float,
		y0: float, y1: float, col: Color, out: float) -> void:
	if u1 <= u0 or y1 <= y0:
		return
	var o := Vector2(nrm.x, nrm.z) * out
	var a := p0 + t * u0 + o
	var c := p0 + t * u1 + o
	w.quad(Vector3(a.x, y1, a.y), Vector3(c.x, y1, c.y), Vector3(c.x, y0, c.y), Vector3(a.x, y0, a.y), nrm, col)
