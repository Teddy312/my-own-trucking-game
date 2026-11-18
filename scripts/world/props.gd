class_name Props
extends RefCounted
## Shared low-poly prop meshes (built once, cached).

const C_TRUNK := Color(0.35, 0.27, 0.20)
const C_LEAF: Array[Color] = [Color(0.22, 0.42, 0.18), Color(0.26, 0.48, 0.20), Color(0.20, 0.38, 0.17)]
const C_WHITE := Color(0.92, 0.92, 0.90)

static var _cache := {}


static func poplar() -> ArrayMesh:
	if not _cache.has("poplar"):
		var m := LowPoly.new()
		m.prism(Vector3.ZERO, 0.22, 0.18, 3.0, 5, C_TRUNK, false)
		m.prism(Vector3(0, 2.5, 0), 1.0, 1.7, 4.0, 6, C_LEAF[0], false)
		m.prism(Vector3(0, 6.5, 0), 1.7, 0.0, 9.0, 6, C_LEAF[1], false)
		m.prism(Vector3(0, 2.5, 0), 1.0, 0.0, 0.01, 6, C_LEAF[2], true)
		_cache.poplar = m.commit()
	return _cache.poplar


## Broadleaf tree for woods: trunk + two stacked frustums.
static func broadleaf() -> ArrayMesh:
	if not _cache.has("broadleaf"):
		var m := LowPoly.new()
		m.prism(Vector3.ZERO, 0.25, 0.2, 3.2, 5, C_TRUNK, false)
		m.prism(Vector3(0, 2.6, 0), 1.6, 3.0, 2.6, 7, C_LEAF[1], true)
		m.prism(Vector3(0, 5.2, 0), 3.0, 1.2, 3.4, 7, C_LEAF[0], true)
		_cache.broadleaf = m.commit()
	return _cache.broadleaf


## Wind turbine. Returns [root, rotor] so the caller can spin the rotor.
static func turbine(hub_height := 95.0) -> Array:
	var root := Node3D.new()
	root.name = "Turbine"
	var s := hub_height / 95.0
	var t := LowPoly.new()
	t.prism(Vector3.ZERO, 2.4 * s, 1.4 * s, hub_height, 10, C_WHITE)
	t.box(Vector3(0, hub_height + 1.5 * s, 1.5 * s), Vector3(3.2, 3.2, 9.0) * s, C_WHITE)
	root.add_child(t.instance("Tower"))
	var rotor := Node3D.new()
	rotor.position = Vector3(0, hub_height + 1.5 * s, 6.4 * s)
	root.add_child(rotor)
	var hub := LowPoly.new()
	hub.box(Vector3(0, 0, 0.5 * s), Vector3(2.0, 2.0, 2.4) * s, C_WHITE)
	rotor.add_child(hub.instance("Hub"))
	if not _cache.has("blade"):
		var bl := LowPoly.new()
		bl.box(Vector3(0, 22.0, 0), Vector3(2.2, 42.0, 0.4), C_WHITE)
		_cache.blade = bl.commit()
	for i in 3:
		var blade := MeshInstance3D.new()
		blade.mesh = _cache.blade
		blade.scale = Vector3.ONE * s
		blade.rotation.z = TAU * i / 3.0
		rotor.add_child(blade)
	return [root, rotor]
