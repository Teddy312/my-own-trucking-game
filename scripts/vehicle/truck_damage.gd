class_name TruckDamage
extends RefCounted
## Basic damage: collisions dent the cab mesh and wear three parts.
##   cab      - looks only
##   engine   - less power (up to -30 %), also from over-revving
##   chassis  - the truck pulls to one side (bent steering)
## State is plain numbers plus a list of dents, so it can be saved and sent over the network;
## the mesh is rebuilt from the dents.

const MIN_DV := 1.2          # m/s change in speed before anything gets damaged
const MAX_PUSH := 0.35       # m, deepest dent
const MAX_DENTS := 64

var cab := 0.0
var engine := 0.0
var chassis := 0.0
var pull := 0.0              # steering pull, rad (+ = left)
## [{p: Vector3, d: Vector3, s: float}] in truck space
var dents: Array = []

var _meshes: Array = []      # [{mi: MeshInstance3D, mesh: ArrayMesh, base: Array}]
var _dirty := false
var _new: Array = []


func total() -> float:
	return clampf((cab + engine + chassis) / 3.0, 0.0, 1.0)


## Collect the exterior meshes once, keeping their undamaged vertex positions.
func attach(exterior: Node, body: Node3D) -> void:
	_meshes.clear()
	var stack: Array = [exterior]
	while not stack.is_empty():
		var n: Node = stack.pop_back()
		stack.append_array(n.get_children())
		if n is MeshInstance3D and (n as MeshInstance3D).mesh is ArrayMesh:
			var mi := n as MeshInstance3D
			var src: ArrayMesh = mi.mesh
			var to_truck: Transform3D = body.global_transform.affine_inverse() * mi.global_transform
			var surfaces := []
			for i in src.get_surface_count():
				surfaces.append(src.surface_get_arrays(i))
			var copy := ArrayMesh.new()
			for arr in surfaces:
				copy.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arr)
			mi.mesh = copy
			_meshes.append({"mi": mi, "mesh": copy, "base": surfaces, "xf": to_truck})


## A hit at point p (truck space) pushing along d (truck space, unit) with a change in speed dv.
## Returns how much damage it did (0..1), for rumble and messages.
func hit(p: Vector3, d: Vector3, dv: float) -> float:
	if dv < MIN_DV:
		return 0.0
	var amount := clampf((dv - MIN_DV) / 12.0, 0.0, 0.5)
	cab = minf(1.0, cab + amount)
	if p.z > 1.5:                        # front: radiator and engine
		engine = minf(1.0, engine + amount * 0.8)
	if absf(p.x) > 0.9 or p.z > 2.5 or p.z < -1.0:
		chassis = minf(1.0, chassis + amount * 0.6)
		pull = clampf(pull + signf(p.x if absf(p.x) > 0.3 else 1.0) * amount * 0.03, -0.04, 0.04)
	if dents.size() >= MAX_DENTS:
		dents.pop_front()
	var dent := {"p": p, "d": d, "s": clampf((dv - MIN_DV) * 0.05, 0.03, MAX_PUSH)}
	dents.append(dent)
	_new.append(dent)
	return amount


func add_engine_wear(amount: float) -> void:
	engine = minf(1.0, engine + amount)


func power_factor() -> float:
	return 1.0 - 0.3 * engine


func repair() -> void:
	cab = 0.0
	engine = 0.0
	chassis = 0.0
	pull = 0.0
	dents.clear()
	_dirty = true


func to_dict() -> Dictionary:
	var ds := []
	for d in dents:
		ds.append([d.p.x, d.p.y, d.p.z, d.d.x, d.d.y, d.d.z, d.s])
	return {"cab": cab, "engine": engine, "chassis": chassis, "pull": pull, "dents": ds}


func from_dict(v: Dictionary) -> void:
	cab = float(v.get("cab", 0.0))
	engine = float(v.get("engine", 0.0))
	chassis = float(v.get("chassis", 0.0))
	pull = float(v.get("pull", 0.0))
	dents.clear()
	for a in v.get("dents", []):
		dents.append({"p": Vector3(a[0], a[1], a[2]), "d": Vector3(a[3], a[4], a[5]), "s": float(a[6])})
	_dirty = true


## Apply new dents to the meshes. Incremental (one pass over the vertices per new dent);
## a repair or a load rebuilds from the undamaged shape.
func update_meshes() -> void:
	if not _dirty and _new.is_empty():
		return
	var rebuild := _dirty
	var todo: Array = dents if rebuild else _new
	_dirty = false
	_new = []
	for m in _meshes:
		var mesh: ArrayMesh = m.mesh
		var xf: Transform3D = m.xf
		var inv := xf.affine_inverse()
		if rebuild or not m.has("cur"):
			m.cur = []
			for base in m.base:
				m.cur.append((base[Mesh.ARRAY_VERTEX] as PackedVector3Array).duplicate())
		mesh.clear_surfaces()
		for si in m.base.size():
			var base: Array = m.base[si]
			var orig: PackedVector3Array = base[Mesh.ARRAY_VERTEX]
			var verts: PackedVector3Array = m.cur[si]
			for d in todo:
				var r: float = 0.45 + d.s * 2.0
				var p: Vector3 = inv * d.p
				var dir: Vector3 = (inv.basis * d.d).normalized()
				for i in verts.size():
					var dist := verts[i].distance_to(p)
					if dist < r:
						var f := 1.0 - dist / r
						verts[i] = orig[i] + (verts[i] + dir * (d.s * f * f) - orig[i]).limit_length(MAX_PUSH)
			m.cur[si] = verts
			var arr: Array = base.duplicate()
			arr[Mesh.ARRAY_VERTEX] = verts
			arr[Mesh.ARRAY_NORMAL] = _flat_normals(verts, base[Mesh.ARRAY_INDEX], base[Mesh.ARRAY_NORMAL])
			mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arr)


## One normal per triangle, oriented like the original normals (keeps the import's winding).
static func _flat_normals(verts: PackedVector3Array, idx, old) -> PackedVector3Array:
	var n := PackedVector3Array()
	n.resize(verts.size())
	if idx == null or (idx as PackedInt32Array).is_empty():
		for t in range(0, verts.size() - 2, 3):
			var fn := (verts[t + 2] - verts[t]).cross(verts[t + 1] - verts[t]).normalized()
			if old != null and fn.dot((old as PackedVector3Array)[t]) < 0.0:
				fn = -fn
			n[t] = fn; n[t + 1] = fn; n[t + 2] = fn
		return n
	var ix: PackedInt32Array = idx
	for t in range(0, ix.size() - 2, 3):
		var a := ix[t]; var b := ix[t + 1]; var c := ix[t + 2]
		var fn := (verts[c] - verts[a]).cross(verts[b] - verts[a]).normalized()
		if old != null and fn.dot((old as PackedVector3Array)[a]) < 0.0:
			fn = -fn
		n[a] = fn; n[b] = fn; n[c] = fn
	return n
