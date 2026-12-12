class_name MapStreamer
extends Node3D
## Streams 1 km map tiles around a target (the truck) and keeps the physics
## origin near it ("floating origin").
##
## World coordinates are game-grid metres (E, N; ETRS89 TM, 5.5 E), kept in 64-bit floats here.
## Godot position = (E - origin_e, y, -(N - origin_n)).

signal origin_shifted(delta: Vector3)

const LOAD_RADIUS := 2300.0
const UNLOAD_RADIUS := 3000.0
var shift_distance := 1500.0
const MAX_JOBS := 3
const WATER_BED_Y := -30.0    # m NAP

var pack: MapPack
var target: Node3D
## Map screen: a second point (grid E, N) to load tiles around, next to the truck; [] = none.
## The floating origin stays with the truck (the map only looks, nothing drives there).
var view_focus: Array = []
var view_radius := LOAD_RADIUS
## Map editor: tiles of a spot rebuilt in the running game come from this pack instead (until the
## next full build replaces the map). overlay_tiles: Vector2i -> true.
var overlay: MapPack = null
var overlay_tiles := {}
var origin_e := 0.0
var origin_n := 0.0

var _tiles := {}        # Vector2i -> Node3D (loaded)
var _jobs := {}         # Vector2i -> task id
var _results := {}      # Vector2i -> Dictionary (built, waiting for main thread)
var _results_mutex := Mutex.new()
var _rotors: Array[Node3D] = []
# Jolt builds a mesh shape when its body enters the world: ~35 ms for a whole city tile at
# once, a visible hitch. So tile collision is split into COLL_PART squares (worker thread)
# and the parts are added a few per frame within COLL_BUDGET_US.
var _coll_queue: Array = []   # [StaticBody3D, PackedVector3Array]: collision parts still to add
const COLL_PART := 250.0
const COLL_BUDGET_US := 3000
var _materials := {}


const WINDOW_RANGE := 450.0     # windows/doors on buildings are drawn up to this distance

func _init(map_pack: MapPack) -> void:
	pack = map_pack
	name = "Map"
	add_to_group("map_streamer")


func _ready() -> void:
	print("kit models loaded in %.0f ms" % KitMeshes.warm())
	# Below the water: something to land on if you drive into a harbour.
	var bed := StaticBody3D.new()
	bed.name = "WaterBed"
	bed.add_to_group("water_bed")
	var cs := CollisionShape3D.new()
	var plane := WorldBoundaryShape3D.new()
	plane.plane = Plane(Vector3.UP, WATER_BED_Y)   # below the deepest tunnels and harbours
	cs.shape = plane
	bed.add_child(cs)
	add_child(bed)


func _exit_tree() -> void:
	for t in _jobs.values():
		WorkerThreadPool.wait_for_task_completion(t)


## Place the origin at a grid position (call before spawning anything).
func set_origin(e: float, n: float) -> void:
	origin_e = e
	origin_n = n


func grid_to_local(e: float, n: float, y := 0.0) -> Vector3:
	return Vector3(e - origin_e, y, -(n - origin_n))


func local_to_grid(p: Vector3) -> Vector2:
	return Vector2(p.x + origin_e, -p.z + origin_n)   # note: Vector2 is 32-bit; use for display only


func local_to_grid_precise(p: Vector3) -> Array:
	return [float(p.x) + origin_e, -float(p.z) + origin_n]


func loaded_count() -> int:
	return _tiles.size()


func pending_count() -> int:
	return _jobs.size() + _results.size()


## Blocks until all tiles around the target are loaded (used at startup).
func load_around_now() -> void:
	_update_wanted()
	while not _jobs.is_empty() or not _results.is_empty():
		for t in _jobs.keys():
			WorkerThreadPool.wait_for_task_completion(_jobs[t])
			_jobs.erase(t)
		while _finish_one():
			pass
		_update_wanted()
	_add_collision(-1)


func _physics_process(_delta: float) -> void:
	if target != null:
		_maybe_shift_origin()


func _process(delta: float) -> void:
	if target == null:
		return
	_update_wanted()
	_collect_finished()
	_finish_one()
	_add_collision(COLL_BUDGET_US)
	for r in _rotors:
		r.rotate_object_local(Vector3.FORWARD, delta * 1.1)


# --- floating origin ---------------------------------------------------------

func _maybe_shift_origin() -> void:
	var p := target.global_position
	if Vector2(p.x, p.z).length() < shift_distance:
		return
	_shift(Vector3(roundf(p.x), 0.0, roundf(p.z)))


## Move the floating origin to grid (e, n) (whole metres) and tell everyone to shift, e.g.
## before teleporting the truck far away. Call load_around_now() after placing the target.
func recentre(e: float, n: float) -> void:
	_shift(Vector3(roundf(e - origin_e), 0.0, -roundf(n - origin_n)))


func _shift(delta: Vector3) -> void:
	origin_e += delta.x
	origin_n -= delta.z
	for t in _tiles.values():
		(t as Node3D).position -= delta
		(t as Node3D).reset_physics_interpolation()
	origin_shifted.emit(delta)


# --- streaming ---------------------------------------------------------------

## Map editor: show the tiles of a rebuilt spot (pack = null drops the overlay). Loaded tiles it covers are
## unloaded so they stream in again from the new pack.
func set_overlay(p: MapPack) -> void:
	for t in _jobs.values():
		WorkerThreadPool.wait_for_task_completion(t)
	_collect_finished()
	var old := overlay_tiles.keys()
	if overlay != null and overlay != p:
		overlay.close()
	overlay = p
	overlay_tiles.clear()
	if p != null:
		for t in p.tiles():
			overlay_tiles[t] = true
	for t in old + overlay_tiles.keys():
		_results_mutex.lock()
		_results.erase(t)
		_results_mutex.unlock()
		if _tiles.has(t):
			_tiles[t].queue_free()
			_tiles.erase(t)


func _target_grid() -> Array:
	return local_to_grid_precise(target.global_position)


func _update_wanted() -> void:
	var rd := _target_grid()
	var ts := pack.tile_size
	var centres: Array = [[rd, LOAD_RADIUS]]
	if view_focus.size() == 2:
		centres.append([view_focus, view_radius])
	# load, nearest first (to whichever centre is closer)
	var wanted: Array = []
	var seen := {}
	for c in centres:
		var cg: Array = c[0]
		var rad: float = c[1]
		var cx := int(floor(cg[0] / ts))
		var cy := int(floor(cg[1] / ts))
		var r := int(ceil(rad / ts))
		for y in range(cy - r, cy + r + 1):
			for x in range(cx - r, cx + r + 1):
				var t := Vector2i(x, y)
				if seen.has(t) or _tiles.has(t) or _jobs.has(t) or _results.has(t) or not pack.has_tile(t):
					continue
				var d := _tile_distance(t, cg)
				if d <= rad:
					seen[t] = true
					wanted.append([d, t])
	wanted.sort_custom(func(a, b): return a[0] < b[0])
	for w in wanted:
		if _jobs.size() >= MAX_JOBS:
			break
		var t: Vector2i = w[1]
		_jobs[t] = WorkerThreadPool.add_task(_job.bind(t), false, "tile %s" % t)
	# unload what is far from every centre
	for t in _tiles.keys():
		var keep := false
		for c in centres:
			if _tile_distance(t, c[0]) <= float(c[1]) + (UNLOAD_RADIUS - LOAD_RADIUS):
				keep = true
				break
		if not keep:
			_tiles[t].queue_free()
			_tiles.erase(t)


func _tile_distance(t: Vector2i, rd: Array) -> float:
	var ts := pack.tile_size
	var dx := maxf(0.0, maxf(t.x * ts - rd[0], rd[0] - (t.x + 1) * ts))
	var dy := maxf(0.0, maxf(t.y * ts - rd[1], rd[1] - (t.y + 1) * ts))
	return sqrt(dx * dx + dy * dy)


func _job(t: Vector2i) -> void:
	var ov := overlay
	var blob := ov.read_tile(t) if ov != null and overlay_tiles.has(t) else pack.read_tile(t)
	var data := TileBuilder.build(blob)
	if data.has("collision"):
		data.coll_parts = _split_faces(data.collision)
	_results_mutex.lock()
	_results[t] = data
	_results_mutex.unlock()


func _collect_finished() -> void:
	for t in _jobs.keys():
		if WorkerThreadPool.is_task_completed(_jobs[t]):
			WorkerThreadPool.wait_for_task_completion(_jobs[t])
			_jobs.erase(t)


## Turn one built tile into scene nodes. Returns false if nothing was waiting.
func _finish_one() -> bool:
	_results_mutex.lock()
	if _results.is_empty():
		_results_mutex.unlock()
		return false
	var t: Vector2i = _results.keys()[0]
	var data: Dictionary = _results[t]
	_results.erase(t)
	_results_mutex.unlock()
	if data.has("error"):
		push_error("Tile %s: %s" % [t, data.error])
		return true
	_tiles[t] = _make_tile_node(t, data)
	return true


func _make_tile_node(t: Vector2i, data: Dictionary) -> Node3D:
	var ts := pack.tile_size
	var node := Node3D.new()
	node.name = "Tile_%d_%d" % [t.x, t.y]
	node.position = grid_to_local(t.x * ts, t.y * ts)
	add_child(node)

	var mat := LowPoly.material()
	if data.has("flat"):
		node.add_child(_mesh_instance("Ground", data.flat, LowPoly.ground_material(), false))
	if data.has("walls"):
		node.add_child(_mesh_instance("Quays", data.walls, mat, true))
	if data.has("buildings"):
		node.add_child(_mesh_instance("Buildings", data.buildings.mesh, mat, true))
		if (data.buildings.windows[Mesh.ARRAY_VERTEX] as PackedVector3Array).size() > 0:
			var wi := _mesh_instance("Windows", data.buildings.windows, mat, false)
			wi.visibility_range_end = WINDOW_RANGE
			wi.visibility_range_end_margin = 60.0
			wi.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF
			node.add_child(wi)
	if data.has("kit"):
		for mmi in _kit_instances(data.kit):
			node.add_child(mmi)
	if data.has("texts"):
		# one mesh per 500 m cell, range measured from the cell's edge (see _kit_instances)
		for tm: ArrayMesh in SignText.tile_meshes(data.texts, 500.0):
			var ti := MeshInstance3D.new()
			ti.name = "SignText"
			ti.mesh = tm
			ti.material_override = SignText.material()
			ti.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
			ti.visibility_range_end = TEXT_RANGE + tm.get_aabb().size.length() * 0.5
			node.add_child(ti)
	if data.has("props") and data.props.size() > 0:
		for mmi in _props(data.props, data.get("props_stride", 6)):
			node.add_child(mmi)
	if data.has("structures"):
		node.add_child(_mesh_instance("Structures", data.structures, mat, true))
	if data.has("trees") and data.trees.size() > 0:
		for mmi in _trees(data.trees):
			node.add_child(mmi)
	if data.has("turbines"):
		var tb: PackedFloat32Array = data.turbines
		for i in range(0, tb.size(), 4):
			var tr: Array = kit_turbine(tb[i + 3])
			var root: Node3D = tr[0]
			root.position = Vector3(tb[i], tb[i + 2], tb[i + 1])
			root.rotation.y = -0.6
			node.add_child(root)
			_rotors.append(tr[1])
			tr[1].tree_exiting.connect(func(): _rotors.erase(tr[1]))

	var parts: Array = data.get("coll_parts", [])
	if not parts.is_empty():
		var body := StaticBody3D.new()
		body.name = "Collision"
		body.physics_material_override = _wall_material()
		node.add_child(body)
		for faces in parts:
			_coll_queue.append([body, faces])
	return node


## Worker thread: split a tile's collision triangles into COLL_PART squares (by centroid).
static func _split_faces(faces: PackedVector3Array) -> Array:
	var buckets := {}
	for i in range(0, faces.size(), 3):
		var c := (faces[i] + faces[i + 1] + faces[i + 2]) / 3.0
		var k := Vector2i(floori(c.x / COLL_PART), floori(c.z / COLL_PART))
		if not buckets.has(k):
			buckets[k] = []
		(buckets[k] as Array).append(i)
	var out: Array = []
	for k in buckets:
		var idx: Array = buckets[k]
		var part := PackedVector3Array()
		part.resize(idx.size() * 3)
		var j := 0
		for i: int in idx:
			part[j] = faces[i]
			part[j + 1] = faces[i + 1]
			part[j + 2] = faces[i + 2]
			j += 3
		out.append(part)
	return out


## Add queued collision parts until the time budget is used (-1 = all of them).
func _add_collision(budget_us: int) -> void:
	var t0 := Time.get_ticks_usec()
	while not _coll_queue.is_empty():
		var item: Array = _coll_queue.pop_front()
		var body: Variant = item[0]
		if not is_instance_valid(body):
			continue                      # tile already unloaded
		var shape := ConcavePolygonShape3D.new()
		shape.backface_collision = true
		shape.set_faces(item[1])
		var cs := CollisionShape3D.new()
		cs.shape = shape
		(body as StaticBody3D).add_child(cs)
		if budget_us >= 0 and Time.get_ticks_usec() - t0 > budget_us:
			return


func collision_pending() -> int:
	return _coll_queue.size()


## Low friction so a truck scraping a parapet or wall slides along it.
func _wall_material() -> PhysicsMaterial:
	if not _materials.has("wall"):
		var m := PhysicsMaterial.new()
		m.friction = 0.15
		_materials.wall = m
	return _materials.wall


func _mesh_instance(n: String, arrays: Array, mat: Material, shadows: bool) -> MeshInstance3D:
	var mesh := ArrayMesh.new()
	if (arrays[Mesh.ARRAY_VERTEX] as PackedVector3Array).size() > 0:
		mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
		mesh.surface_set_material(0, mat)
	var mi := MeshInstance3D.new()
	mi.name = n
	mi.mesh = mesh
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON if shadows else GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	return mi


## Wind turbine from the road kit (Props.turbine if the kit is missing). Returns [root, rotor];
## the rotor spins about its local -Z (MapStreamer rotates it about FORWARD).
static func kit_turbine(hub_height := 95.0) -> Array:
	var body := KitMeshes.merged("wind_turbine", {}, ["Foundation", "Tower", "Nacelle"], "wind_turbine_body")
	var hub := KitMeshes.merged("wind_turbine", {}, ["Hub"], "wind_turbine_hub")
	var blade := KitMeshes.merged("wind_turbine", {}, ["Blade"], "wind_turbine_blade")
	if body == null or hub == null or blade == null:
		return Props.turbine(hub_height)
	var s := hub_height / 95.0
	var root := Node3D.new()
	root.name = "Turbine"
	var mat := LowPoly.material()
	var b := MeshInstance3D.new()
	b.mesh = body
	b.material_override = mat
	b.scale = Vector3(s, s, s)
	root.add_child(b)
	var tilt := Node3D.new()
	tilt.position = Vector3(0, 95.0 * s, 5.6 * s)
	tilt.rotation.x = deg_to_rad(-5.0)
	root.add_child(tilt)
	var rotor := Node3D.new()
	rotor.scale = Vector3(s, s, s)
	rotor.rotation.z = fmod(hub_height * 7.7, TAU)
	tilt.add_child(rotor)
	var h := MeshInstance3D.new()
	h.mesh = hub
	h.material_override = mat
	rotor.add_child(h)
	for k in 3:
		var bl := MeshInstance3D.new()
		bl.mesh = blade
		bl.material_override = mat
		bl.rotation.z = k * TAU / 3.0
		rotor.add_child(bl)
	return [root, rotor]


## Trees: one MultiMesh per species (Props.TREES, picked from the position), with a slight colour
## variation per tree.
func _trees(tr: PackedFloat32Array) -> Array:
	var count := tr.size() / 4
	var by_kind := {}
	var cum: Array = []
	var acc := 0.0
	for wgt in Props.TREE_WEIGHTS:
		acc += wgt
		cum.append(acc)
	for i in count:
		var k := i * 4
		var kind := 0
		if tr[k + 3] >= 10.0:
			# since 2026-11-28 the generator picks the species: scale = 10 * (species + 1) + s
			kind = clampi(int(tr[k + 3] / 10.0) - 1, 0, Props.TREES.size() - 1)
		else:
			var h := absi(hash(Vector2i(int(tr[k] * 10.0), int(tr[k + 1] * 10.0)))) % 10000
			var r := float(h) / 10000.0 * acc
			while kind < cum.size() - 1 and r > cum[kind]:
				kind += 1
		if not by_kind.has(kind):
			by_kind[kind] = []
		by_kind[kind].append(i)
	var out := []
	for kind in by_kind:
		var ids: Array = by_kind[kind]
		var mm := MultiMesh.new()
		mm.transform_format = MultiMesh.TRANSFORM_3D
		mm.use_colors = true
		mm.mesh = _tree_mesh(Props.TREES[kind])
		mm.instance_count = ids.size()
		for j in ids.size():
			var k: int = ids[j] * 4
			var s := fmod(tr[k + 3], 10.0) if tr[k + 3] >= 10.0 else tr[k + 3]
			var yaw := fmod(tr[k] * 13.37 + tr[k + 1] * 7.1, TAU)
			var b := Basis(Vector3.UP, yaw).scaled(Vector3(s, s * (0.9 + fmod(tr[k] * 3.1, 0.2)), s))
			mm.set_instance_transform(j, Transform3D(b, Vector3(tr[k], tr[k + 2] - 0.1, tr[k + 1])))
			var v := 0.88 + fmod(absf(tr[k + 1] * 5.3 + tr[k] * 1.7), 0.24)
			mm.set_instance_color(j, Color(v, v * (0.97 + fmod(tr[k] * 0.7, 0.06)), v * 0.95))
		var mmi := MultiMeshInstance3D.new()
		mmi.name = "Trees_" + Props.TREES[kind]
		mmi.multimesh = mm
		mmi.material_override = LowPoly.material()
		mmi.visibility_range_end = 1600.0
		out.append(mmi)
	return out


## Infra kit parts (tile section 11): one MultiMesh per part node, per-instance yaw + scale.
static func _kit_instances(k: Dictionary) -> Array:
	var names: PackedStringArray = k.names
	var d: PackedFloat32Array = k.data
	var st: int = k.get("stride", 9)
	# Draw range per part. Godot measures a visibility range to the CENTRE of the instance's bounds, and
	# one MultiMesh held a part's instances of the whole 1 km tile: a sign right beside the road was
	# hidden while the centre of all the tile's signs was further away than the range (Jessie 2026-11-28:
	# "sometimes text isn't shown on road signs, hectometre poles"). Near parts are now split into
	# 500 m cells and every range is measured from the edge of the group (+ its radius).
	var vis_of := {}
	for ni in names.size():
		var nm0: String = names[ni]
		var vis0 := 2000.0
		for pre in KIT_NEAR:
			if nm0.begins_with(pre):
				vis0 = 450.0
				break
		if nm0.begins_with("sign_digits"):
			vis0 = 220.0
		elif nm0.begins_with("pylon") or nm0.begins_with("windmill"):
			vis0 = 4000.0
		vis_of[ni] = vis0
	var by := {}
	for i in range(0, d.size(), st):
		var ni := int(d[i])
		var key := Vector3i(ni, 0, 0)
		if vis_of.get(ni, 2000.0) <= 450.0:
			key = Vector3i(ni, int(floor(d[i + 1] / 500.0)) + 8, int(floor(d[i + 2] / 500.0)) + 8)
		if not by.has(key):
			by[key] = []
		by[key].append(i)
	var out := []
	for key: Vector3i in by:
		var ni: int = key.x
		var m := KitMeshes.mesh(names[ni])
		if m == null:
			continue
		var ids: Array = by[key]
		var mm := MultiMesh.new()
		mm.transform_format = MultiMesh.TRANSFORM_3D
		var coloured := st > 8 and d[ids[0] + 8] >= 0.0
		mm.use_colors = coloured
		mm.mesh = m
		mm.instance_count = ids.size()
		var lo := Vector2(INF, INF)
		var hi := Vector2(-INF, -INF)
		for j in ids.size():
			var i: int = ids[j]
			var b := Basis(Vector3.UP, d[i + 4]) * Basis.from_scale(Vector3(d[i + 5], d[i + 6], d[i + 7]))
			mm.set_instance_transform(j, Transform3D(b, Vector3(d[i + 1], d[i + 3], d[i + 2])))
			lo = lo.min(Vector2(d[i + 1], d[i + 2]))
			hi = hi.max(Vector2(d[i + 1], d[i + 2]))
			if coloured:
				var c := int(d[i + 8])
				mm.set_instance_color(j, Color8((c >> 16) & 255, (c >> 8) & 255, c & 255))
		var mmi := MultiMeshInstance3D.new()
		mmi.name = "Kit_%s_%d_%d" % [names[ni].replace("/", "_"), key.y, key.z]
		mmi.set_meta("kit", names[ni])
		mmi.multimesh = mm
		var nm: String = names[ni]
		mmi.material_override = _kit_glass() if nm.get_slice("/", 1).begins_with("Glass") else LowPoly.material()
		mmi.visibility_range_end = float(vis_of[ni]) + (hi - lo).length() * 0.5
		out.append(mmi)
	return out


## Sign text (place names, direction panels, exit numbers) is drawn within this range.
const TEXT_RANGE := 500.0

## Kit parts drawn only within 450 m (small repeat pieces, street furniture).
const KIT_NEAR := ["railing_post", "guardrail_post", "drain_spout", "bollard", "sign_", "fence_", "hedge",
	"bus_stop", "cattle_grid", "traffic_light", "mv_pole", "abutment/Bearing", "cow_", "sheep", "bench",
	"waste_bin", "underground_container", "post_box", "flagpole", "picnic_table", "car_", "van/"]
static var _glass: StandardMaterial3D


## Glass of kit parts (bus shelters, glass noise barriers): like the truck's glass.
static func _kit_glass() -> StandardMaterial3D:
	if _glass == null:
		_glass = StandardMaterial3D.new()
		_glass.albedo_color = Color(0.3, 0.4, 0.46, 0.32)
		_glass.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
		_glass.roughness = 0.1
		_glass.metallic_specular = 0.8
		_glass.cull_mode = BaseMaterial3D.CULL_DISABLED
	return _glass


## Street furniture (tile section 10): kind 0 urban lamp, 1 hectometre post, 2 motorway lamp
## (road kit models). The generator's yaw turns the old prop frame (+Z towards the road); the kit
## lamps reach over the road along -X, the hm plate looks -Z at approaching traffic.
const PROP_KIT := ["lamp_urban", "hm_post", "lamp_motorway"]
const PROP_YAW := [PI / 2.0, -PI / 2.0, PI / 2.0]
const PROP_NAMES := ["Lamps", "HmPosts", "MotorwayLamps"]


static func prop_mesh(kind: int) -> Mesh:
	var part: String = PROP_KIT[kind]
	if part.begins_with("lamp"):
		var h := 8.0 if part == "lamp_urban" else 12.0
		var top := Transform3D(Basis.IDENTITY, Vector3(0, h, 0))
		var m := KitMeshes.merged(part, {"Pole": Transform3D(Basis.from_scale(Vector3(1, h, 1)), Vector3.ZERO),
				"Arm": top, "Head": top, "Light": top})
		if m:
			return m
		return Props.lamp()
	var hm := KitMeshes.merged(part)
	return hm if hm else Props.hm_post()


static func _tree_mesh(kind: String) -> Mesh:
	var m := KitMeshes.merged("tree_" + kind)
	return m if m else Props.tree(kind)


func _props(pr: PackedFloat32Array, stride := 6) -> Array:
	var by_kind := {}
	for i in range(0, pr.size(), stride):
		var kind := int(pr[i + 4])
		if kind < 0 or kind >= PROP_KIT.size():
			continue
		if not by_kind.has(kind):
			by_kind[kind] = []
		by_kind[kind].append(i)
	var out := []
	for kind in by_kind:
		var ids: Array = by_kind[kind]
		var mm := MultiMesh.new()
		mm.transform_format = MultiMesh.TRANSFORM_3D
		mm.mesh = prop_mesh(kind)
		mm.instance_count = ids.size()
		var lo := Vector2(INF, INF)
		var hi := Vector2(-INF, -INF)
		for j in ids.size():
			var i: int = ids[j]
			mm.set_instance_transform(j, Transform3D(Basis(Vector3.UP, pr[i + 3] + PROP_YAW[kind]),
					Vector3(pr[i], pr[i + 2], pr[i + 1])))
			lo = lo.min(Vector2(pr[i], pr[i + 1]))
			hi = hi.max(Vector2(pr[i], pr[i + 1]))
		var mmi := MultiMeshInstance3D.new()
		mmi.name = PROP_NAMES[kind]
		mmi.multimesh = mm
		mmi.material_override = LowPoly.material()
		# measured from the group's edge, not its centre (see _kit_instances): hm posts next to the road
		# were hidden while the middle of the tile's posts was over 400 m away
		mmi.visibility_range_end = (350.0 if kind == 1 else 700.0) + (hi - lo).length() * 0.5
		out.append(mmi)
	return out

