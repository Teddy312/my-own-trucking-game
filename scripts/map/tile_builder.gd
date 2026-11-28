class_name TileBuilder
extends RefCounted
## Parses a tile blob into ready-to-use mesh/collision arrays.
## build() is pure and runs on a worker thread; it touches no scene nodes.

const QUAY_COLOR := Color(0.55, 0.53, 0.50)
const BANK_COLOR := Color(0.36, 0.40, 0.25)
const ROOF_TINT := Color(0.32, 0.31, 0.30)
const COLLIDE_BUILDINGS_ABOVE := 0.0


static func build(blob: PackedByteArray) -> Dictionary:
	var out := {}
	if blob.size() < 8 or blob.slice(0, 4).get_string_from_ascii() != "NLT2":
		out.error = "bad tile blob (old map format? rebuild the map)"
		return out
	var count := blob.decode_u32(4)
	var o := 8
	var bld := PackedByteArray()
	var bstyle := PackedByteArray()
	for s in count:
		var typ := blob.decode_u32(o)
		var length := blob.decode_u32(o + 4)
		var p := blob.slice(o + 8, o + 8 + length)
		o += 8 + length
		match typ:
			1: out.flat = _flat(p)
			2: out.ground_indices = p.decode_u32(0)
			3: out.walls = _walls(p)
			4: bld = p
			5: out.trees = p.slice(4).to_float32_array()
			6: out.turbines = p.slice(4).to_float32_array()
			7: out.structures = _lit(p)
			8: out.road_collision = p.slice(4).to_vector3_array()
			9: bstyle = p
			11: out.kit = _kit(p)
			12: out.texts = _texts(p)
			10:
				out.props = p.slice(4).to_float32_array()
				var np_ := p.decode_u32(0)
				out.props_stride = 6 if np_ > 0 and out.props.size() == np_ * 6 else 5
	if not bld.is_empty():
		out.buildings = BuildingGen.build(bld, bstyle)
	var faces := PackedVector3Array()
	if out.has("flat") and out.has("ground_indices"):
		faces.append_array(_ground_faces(out.flat, out.ground_indices))
	if out.has("buildings"):
		faces.append_array(out.buildings.collision)
	if out.has("road_collision"):
		faces.append_array(out.road_collision)
	out.collision = faces
	return out


static func _flat(p: PackedByteArray) -> Array:
	var nv := p.decode_u32(0)
	var o := 4
	var pos := p.slice(o, o + nv * 12).to_vector3_array()
	o += nv * 12
	var col := p.slice(o, o + nv * 16).to_color_array()
	o += nv * 16
	var ni := p.decode_u32(o)
	var idx := p.slice(o + 4, o + 4 + ni * 4).to_int32_array()
	var nrm := PackedVector3Array()
	nrm.resize(nv)
	nrm.fill(Vector3.UP)
	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = pos
	arrays[Mesh.ARRAY_NORMAL] = nrm
	arrays[Mesh.ARRAY_COLOR] = col
	arrays[Mesh.ARRAY_INDEX] = idx
	return arrays


## Bridge decks, walls, pillars, tunnels: non-indexed with normals.
static func _lit(p: PackedByteArray) -> Array:
	var nv := p.decode_u32(0)
	var o := 4
	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = p.slice(o, o + nv * 12).to_vector3_array()
	o += nv * 12
	arrays[Mesh.ARRAY_NORMAL] = p.slice(o, o + nv * 12).to_vector3_array()
	o += nv * 12
	arrays[Mesh.ARRAY_COLOR] = p.slice(o, o + nv * 16).to_color_array()
	return arrays


## The terrain surface (first n indices of the ground mesh) as collision faces.
static func _ground_faces(arrays: Array, n: int) -> PackedVector3Array:
	var pos: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
	var idx: PackedInt32Array = arrays[Mesh.ARRAY_INDEX]
	var faces := PackedVector3Array()
	faces.resize(n)
	for i in n:
		faces[i] = pos[idx[i]]
	return faces


## Water banks: vertical quads from the bank down below the water line.
## kind 0 = quay wall, 1 = earth bank.
static func _walls(p: PackedByteArray) -> Array:
	var w := p.slice(4).to_float32_array()
	var b := _Buf.new()
	for i in range(0, w.size(), 8):
		var a := Vector2(w[i], w[i + 1])
		var c := Vector2(w[i + 3], w[i + 4])
		var d := c - a
		if d.length_squared() < 0.0001:
			continue
		var n := Vector3(-d.y, 0.0, d.x).normalized()   # water side
		var t0 := Vector3(a.x, w[i + 2], a.y)
		var t1 := Vector3(c.x, w[i + 5], c.y)
		var b0 := Vector3(a.x, w[i + 6], a.y)
		var b1 := Vector3(c.x, w[i + 6], c.y)
		b.quad(t0, t1, b1, b0, n, QUAY_COLOR if w[i + 7] < 0.5 else BANK_COLOR)
	return b.arrays()


## Kit part instances: {"names", "stride" (9), "data": f32 (name, x, z, y, yaw, sx, sy, sz, rgb24 or -1) x n}.
static func _kit(p: PackedByteArray) -> Dictionary:
	var nn := p.decode_u32(0)
	var o := 4
	var names := PackedStringArray()
	for k in nn:
		var ln := p[o]
		names.append(p.slice(o + 1, o + 1 + ln).get_string_from_utf8())
		o += 1 + ln
	var n := p.decode_u32(o)
	# Since 2026-11-20 a u32 stride follows n (9: + rgb24 colour). Older packs went straight to
	# 8 floats per instance; their first float (a name index >= 0) never reads as a u32 < 64.
	var stride := p.decode_u32(o + 4) if p.size() >= o + 8 else 8
	if stride >= 8 and stride < 64:
		o += 8
	else:
		stride = 8
		o += 4
	return {"names": names, "stride": stride, "data": p.slice(o, o + n * stride * 4).to_float32_array()}


## Sign text (section 12, 2026-11-28): u32 string count, strings (u16 length + utf-8), u32 n, u32 stride (10),
## then n x f32 rows (string idx, x, z, y, yaw, cap height, max width (0 = any), rgb24, align, flags).
## Anchor = on the baseline; the text faces local -Z after Basis(UP, yaw), reading towards -X (SignText).
static func _texts(p: PackedByteArray) -> Dictionary:
	var ns := p.decode_u32(0)
	var o := 4
	var strs := PackedStringArray()
	for k in ns:
		var ln := p.decode_u16(o)
		strs.append(p.slice(o + 2, o + 2 + ln).get_string_from_utf8())
		o += 2 + ln
	var n := p.decode_u32(o)
	var stride := p.decode_u32(o + 4)
	o += 8
	return {"strings": strs, "stride": stride, "data": p.slice(o, o + n * stride * 4).to_float32_array()}


## Non-indexed, flat-shaded triangle buffer.
class _Buf:
	var v := PackedVector3Array()
	var nrm := PackedVector3Array()
	var c := PackedColorArray()

	## Adds a triangle facing `n` (fixes winding for Godot's clockwise front faces).
	func tri(a: Vector3, b: Vector3, d: Vector3, n: Vector3, col: Color) -> void:
		if (b - a).cross(d - a).dot(n) > 0.0:
			v.append_array([a, d, b])
		else:
			v.append_array([a, b, d])
		nrm.append_array([n, n, n])
		c.append_array([col, col, col])

	func quad(a: Vector3, b: Vector3, d: Vector3, e: Vector3, n: Vector3, col: Color) -> void:
		tri(a, b, d, n, col)
		tri(a, d, e, n, col)

	func arrays() -> Array:
		var arr := []
		arr.resize(Mesh.ARRAY_MAX)
		arr[Mesh.ARRAY_VERTEX] = v
		arr[Mesh.ARRAY_NORMAL] = nrm
		arr[Mesh.ARRAY_COLOR] = c
		return arr
