class_name Props
extends RefCounted
## Shared low-poly prop meshes (built once, cached): tree species, street lamp, hectometre post,
## wind turbine. Vertex-coloured, drawn with LowPoly.material().

const C_TRUNK := Color(0.33, 0.26, 0.20)
const C_BARK_LIGHT := Color(0.52, 0.48, 0.42)
const C_LEAF: Array[Color] = [Color(0.22, 0.42, 0.18), Color(0.26, 0.48, 0.20), Color(0.20, 0.38, 0.17),
	Color(0.29, 0.50, 0.22)]
const C_CONIFER: Array[Color] = [Color(0.13, 0.30, 0.18), Color(0.16, 0.34, 0.20)]
const C_WILLOW: Array[Color] = [Color(0.40, 0.52, 0.30), Color(0.45, 0.56, 0.33)]
const C_WHITE := Color(0.92, 0.92, 0.90)
const C_POLE := Color(0.55, 0.57, 0.58)

## Tree species for the map (chosen per tree from its position, see MapStreamer._trees).
const TREES := ["oak", "lime", "poplar", "conifer", "willow", "birch"]
const TREE_WEIGHTS := [0.30, 0.26, 0.10, 0.12, 0.10, 0.12]

static var _cache := {}


static func tree(kind: String) -> ArrayMesh:
	if not _cache.has(kind):
		var m := LowPoly.new()
		match kind:
			"oak":
				_trunk(m, 0.32, 3.0, C_TRUNK)
				_blob(m, Vector3(0, 5.6, 0), Vector3(3.6, 3.0, 3.6), 7, 4, C_LEAF, 11)
				_blob(m, Vector3(1.2, 7.4, -0.6), Vector3(2.4, 2.0, 2.4), 6, 3, C_LEAF, 23)
				_blob(m, Vector3(-1.4, 6.8, 1.0), Vector3(2.2, 1.8, 2.2), 6, 3, C_LEAF, 37)
			"lime":
				_trunk(m, 0.28, 3.4, C_TRUNK)
				_blob(m, Vector3(0, 7.0, 0), Vector3(3.0, 4.4, 3.0), 7, 5, C_LEAF, 5)
			"poplar":
				_trunk(m, 0.24, 2.6, C_BARK_LIGHT)
				_blob(m, Vector3(0, 9.0, 0), Vector3(1.6, 7.2, 1.6), 6, 6, C_LEAF, 17)
			"conifer":
				_trunk(m, 0.22, 1.6, C_TRUNK)
				for k in 4:
					var y := 1.4 + k * 2.3
					var r := 2.9 - k * 0.6
					m.prism(Vector3(0, y, 0), r, 0.0, 3.4, 7, C_CONIFER[k % 2], true)
			"willow":
				# pollard willow (knotwilg) along ditches: short fat trunk, a ball of shoots
				m.prism(Vector3.ZERO, 0.42, 0.50, 2.2, 6, C_TRUNK, false)
				_blob(m, Vector3(0, 3.4, 0), Vector3(2.1, 1.7, 2.1), 6, 4, C_WILLOW, 3)
			"birch":
				_trunk(m, 0.18, 4.0, Color(0.85, 0.84, 0.80))
				_blob(m, Vector3(0, 6.6, 0), Vector3(2.0, 3.2, 2.0), 6, 4, [Color(0.36, 0.55, 0.24), Color(0.40, 0.58, 0.26)], 29)
		_cache[kind] = m.commit()
	return _cache[kind]


## Old names, kept for callers.
static func broadleaf() -> ArrayMesh:
	return tree("oak")


static func poplar() -> ArrayMesh:
	return tree("poplar")


static func _trunk(m: LowPoly, r: float, h: float, col: Color) -> void:
	m.prism(Vector3.ZERO, r, r * 0.75, h + 0.6, 5, col, false)


## Faceted ellipsoid crown: `seg` around, `rings` up, radii jittered per vertex (seeded) so the
## facets look natural; face colours alternate between the palette entries.
static func _blob(m: LowPoly, c: Vector3, r: Vector3, seg: int, rings: int, cols: Array, seed: int) -> void:
	var rows := []
	for j in rings + 1:
		var phi := PI * float(j) / float(rings)            # 0 top .. PI bottom
		var row := []
		for i in seg:
			var th := TAU * (float(i) + (0.5 if j % 2 == 1 else 0.0)) / float(seg)
			var h := absi(hash(seed * 1000 + j * 31 + i)) % 1000
			var jit := 0.85 + float(h) / 1000.0 * 0.3
			if j == 0 or j == rings:
				jit = 1.0
			var v := Vector3(sin(phi) * cos(th) * r.x * jit, cos(phi) * r.y * (0.95 + jit * 0.05), sin(phi) * sin(th) * r.z * jit)
			row.append(c + v)
		rows.append(row)
	var k := 0
	for j in rings:
		var a: Array = rows[j]
		var b: Array = rows[j + 1]
		for i in seg:
			var i1 := (i + 1) % seg
			var col: Color = cols[(k + j) % cols.size()]
			k += 1
			var shade := 1.0 - 0.18 * float(j) / float(rings)   # darker underneath
			col = col * Color(shade, shade, shade)
			if j == 0:
				m.tri(a[i], b[i], b[i1], col)
			elif j == rings - 1:
				m.tri(a[i], b[i], a[i1], col)
			else:
				m.quad(a[i], b[i], b[i1], a[i1], col)


## Street lamp: 8 m grey pole with an arm and a flat head reaching over the road (+Z).
static func lamp() -> ArrayMesh:
	if not _cache.has("lamp"):
		var m := LowPoly.new()
		m.prism(Vector3.ZERO, 0.16, 0.16, 0.5, 6, C_POLE.darkened(0.2), true)
		m.prism(Vector3(0, 0.5, 0), 0.09, 0.06, 7.5, 6, C_POLE, false)
		# arm: two segments bending over the road
		var a0 := Vector3(0, 7.7, 0)
		var a1 := Vector3(0, 8.15, 0.7)
		var a2 := Vector3(0, 8.25, 1.6)
		_bar(m, a0, a1, 0.05, C_POLE)
		_bar(m, a1, a2, 0.05, C_POLE)
		m.box(Vector3(0, 8.2, 1.85), Vector3(0.32, 0.12, 0.65), Color(0.30, 0.31, 0.32))
		m.box(Vector3(0, 8.135, 1.85), Vector3(0.24, 0.01, 0.5), Color(0.98, 0.95, 0.80))
		_cache.lamp = m.commit()
	return _cache.lamp


## Hectometre post along motorways: short post with a green sign facing the road (+Z).
static func hm_post() -> ArrayMesh:
	if not _cache.has("hm"):
		var m := LowPoly.new()
		m.box(Vector3(0, 0.55, 0), Vector3(0.07, 1.1, 0.07), C_POLE)
		m.box(Vector3(0, 1.15, 0.05), Vector3(0.42, 0.30, 0.03), Color(0.10, 0.45, 0.30))
		m.box(Vector3(0, 1.15, 0.067), Vector3(0.30, 0.06, 0.004), C_WHITE)
		m.box(Vector3(0, 1.06, 0.067), Vector3(0.18, 0.05, 0.004), C_WHITE)
		_cache.hm = m.commit()
	return _cache.hm


static func _bar(m: LowPoly, a: Vector3, b: Vector3, r: float, col: Color) -> void:
	var d := (b - a)
	var side := d.cross(Vector3.RIGHT).normalized() * r
	var x := Vector3.RIGHT * r
	var pts := [side + x, side - x, -side - x, -side + x]
	for k in 4:
		var p0: Vector3 = pts[k]
		var p1: Vector3 = pts[(k + 1) % 4]
		m.quad(a + p0, a + p1, b + p1, b + p0, col)


## Wind turbine. Returns [root, rotor] so the caller can spin the rotor.
static func turbine(hub_height := 95.0) -> Array:
	var root := Node3D.new()
	root.name = "Turbine"
	var s := hub_height / 95.0
	if not _cache.has("turbine_tower"):
		var t := LowPoly.new()
		t.prism(Vector3.ZERO, 3.2, 3.2, 1.0, 14, Color(0.70, 0.70, 0.68), true)          # foundation
		t.prism(Vector3(0, 1.0, 0), 2.3, 1.9, 40.0, 14, C_WHITE, false)
		t.prism(Vector3(0, 41.0, 0), 1.9, 1.35, 54.0, 14, C_WHITE, false)
		t.prism(Vector3(0, 1.0, 0), 2.32, 2.32, 6.0, 14, Color(0.35, 0.55, 0.40), false)   # green base band
		t.box(Vector3(0, 3.0, 2.25), Vector3(1.0, 2.2, 0.1), Color(0.55, 0.57, 0.58))       # door
		# nacelle (rounded box) on top, facing +Z
		t.box(Vector3(0, 96.5, 1.6), Vector3(3.6, 3.4, 10.5), C_WHITE)
		t.box(Vector3(0, 96.5, 1.6), Vector3(3.9, 2.6, 9.8), C_WHITE)
		t.box(Vector3(0, 96.5, 1.6), Vector3(2.8, 3.9, 9.6), C_WHITE)
		_cache.turbine_tower = t.commit()
		var h := LowPoly.new()
		h.prism(Vector3(0, 0, -0.4), 1.6, 0.0, 2.8, 10, C_WHITE, true)                       # spinner (along +y)
		_cache.turbine_hub = h.commit()
		var bl := LowPoly.new()
		# blade along +y: root fairing, wide chord near the root, tapering to the tip, slight twist
		var sec := [[1.5, 0.0, 0.9, 0.9], [4.0, 0.0, 3.0, 0.7], [12.0, 0.08, 2.6, 0.45],
			[28.0, 0.18, 1.7, 0.30], [44.0, 0.28, 0.6, 0.12]]
		for k in sec.size() - 1:
			var s0: Array = sec[k]
			var s1: Array = sec[k + 1]
			var r0 := _blade_ring(s0[0], s0[1], s0[2], s0[3])
			var r1 := _blade_ring(s1[0], s1[1], s1[2], s1[3])
			for i in 4:
				var i1 := (i + 1) % 4
				bl.quad(r0[i], r0[i1], r1[i1], r1[i], C_WHITE if k < 3 else C_WHITE.darkened(0.02))
		_cache.turbine_blade = bl.commit()
	var tower := MeshInstance3D.new()
	tower.name = "Tower"
	tower.mesh = _cache.turbine_tower
	tower.scale = Vector3.ONE * s
	root.add_child(tower)
	var rotor := Node3D.new()
	rotor.position = Vector3(0, 96.5 * s, 7.4 * s)
	root.add_child(rotor)
	var hub := MeshInstance3D.new()
	hub.mesh = _cache.turbine_hub
	hub.rotation.x = PI / 2.0
	hub.scale = Vector3.ONE * s
	rotor.add_child(hub)
	for i in 3:
		var blade := MeshInstance3D.new()
		blade.mesh = _cache.turbine_blade
		blade.scale = Vector3.ONE * s
		blade.rotation.z = TAU * i / 3.0
		rotor.add_child(blade)
	return [root, rotor]


## Blade cross-section at distance r along +y: a flat diamond (chord c, thickness t), twisted by tw rad.
static func _blade_ring(r: float, tw: float, c: float, t: float) -> Array:
	var pts := [Vector2(c * 0.35, 0), Vector2(0, t * 0.5), Vector2(-c * 0.65, 0), Vector2(0, -t * 0.5)]
	var out := []
	for q in pts:
		var x: float = q.x * cos(tw) - q.y * sin(tw)
		var z: float = q.x * sin(tw) + q.y * cos(tw)
		out.append(Vector3(x, r, z))
	return out
