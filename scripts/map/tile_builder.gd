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
	for s in count:
		var typ := blob.decode_u32(o)
		var length := blob.decode_u32(o + 4)
		var p := blob.slice(o + 8, o + 8 + length)
		o += 8 + length
		match typ:
			1: out.flat = _flat(p)
			2: out.ground_indices = p.decode_u32(0)
			3: out.walls = _walls(p)
			4: out.buildings = _buildings(p)
			5: out.trees = p.slice(4).to_float32_array()
			6: out.turbines = p.slice(4).to_float32_array()
			7: out.structures = _lit(p)
			8: out.road_collision = p.slice(4).to_vector3_array()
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


## Extruded buildings: walls + flat roof, flat shaded. Also wall collision faces.
static func _buildings(p: PackedByteArray) -> Dictionary:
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
	var b := _Buf.new()
	var coll := PackedVector3Array()
	for i in n:
		var a := offs[i]
		var e := offs[i + 1]
		var h := heights[i]
		var base := bases[i]
		var col := cols[i]
		var wall := col
		var poly := pts.slice(a, e)
		var cnt := poly.size()
		# Walls. Footprints are CCW in E/N, i.e. outside is to the right of each edge.
		for k in cnt:
			var p0 := poly[k]
			var p1 := poly[(k + 1) % cnt]
			var d := p1 - p0
			if d.length_squared() < 0.0001:
				continue
			var nrm := Vector3(-d.y, 0.0, d.x).normalized()
			var shade := 0.82 + 0.18 * absf(nrm.dot(Vector3(0.6, 0.0, 0.8)))
			var top0 := Vector3(p0.x, h, p0.y)
			var top1 := Vector3(p1.x, h, p1.y)
			var bot0 := Vector3(p0.x, base, p0.y)
			var bot1 := Vector3(p1.x, base, p1.y)
			b.quad(top0, top1, bot1, bot0, nrm, wall * Color(shade, shade, shade))
			coll.append_array([top0, top1, bot1, top0, bot1, bot0])
		# Roof
		var tri := Geometry2D.triangulate_polygon(poly)
		var roof := col.lerp(ROOF_TINT, 0.55)
		for k in range(0, tri.size(), 3):
			var r0 := poly[tri[k]]
			var r1 := poly[tri[k + 1]]
			var r2 := poly[tri[k + 2]]
			b.tri(Vector3(r0.x, h, r0.y), Vector3(r1.x, h, r1.y), Vector3(r2.x, h, r2.y), Vector3.UP, roof)
	return {"mesh": b.arrays(), "collision": coll}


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
