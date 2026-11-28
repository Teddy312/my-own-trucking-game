class_name MatrixBoards
extends Node3D
## MSI matrix signs over the motorway lanes (map_data/<name>.matrix.json from tools/map/signage.py).
## Blank normally. When AI traffic downstream is slow (a queue), the heads show a speed in a red ring with
## flashing amber lamps: 50 within ~600 m before the slow traffic, 70 further upstream (like the Dutch
## motorway signalling). Heads within VIEW m of the truck get a node; the state is checked every second.

const VIEW := 1500.0
const SLOW := 11.0          # m/s (40 km/h): traffic this slow counts as a queue
const NEAR := 600.0

var streamer: MapStreamer
var traffic: TrafficManager
var truck: Node3D
var boards: Array = []      # {e, n, y, yaw, lane, lanes, node, state}
var _t := 0.0
var _blink := 0.0
var _mesh_cache := {}


static func load_for(map_dir: String, roads_file: String, map: MapStreamer) -> MatrixBoards:
	var path := map_dir.path_join(roads_file.get_basename() + ".matrix.json")
	if not FileAccess.file_exists(path):
		return null
	var data: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not data is Dictionary:
		return null
	var mb := MatrixBoards.new()
	mb.streamer = map
	for b: Dictionary in data.get("boards", []):
		mb.boards.append({"e": float(b.e), "n": float(b.n), "y": float(b.y), "yaw": float(b.yaw),
			"lane": int(b.lane), "lanes": int(b.lanes), "node": null, "state": 0})
	return mb


func _init() -> void:
	name = "MatrixBoards"
	process_mode = Node.PROCESS_MODE_PAUSABLE


func _process(delta: float) -> void:
	_t -= delta
	_blink += delta
	if _t <= 0.0:
		_t = 1.0
		_refresh()
	var on := fmod(_blink, 1.0) < 0.5
	for b in boards:
		if b.node != null and b.state != 0:
			var fl: Node3D = (b.node as Node3D).get_node_or_null("Flash")
			if fl:
				fl.visible = on


func _refresh() -> void:
	if streamer == null:
		return
	var tp: Vector3 = truck.global_position if truck else Vector3.ZERO
	var cars: Array = []
	if traffic and traffic.enabled:
		for v: TrafficVehicle in traffic.vehicles:
			if is_instance_valid(v):
				cars.append([v.global_position, v.global_transform.basis.z, v.speed])
	for b in boards:
		var p := streamer.grid_to_local(b.e, b.n, b.y)
		var far := Vector2(p.x - tp.x, p.z - tp.z).length() > VIEW
		if far:
			if b.node != null:
				(b.node as Node3D).queue_free()
				b.node = null
			continue
		var fwd := Basis(Vector3.UP, b.yaw) * Vector3(0, 0, 1)
		var state := _state(p, fwd, cars)
		if b.node == null or state != b.state:
			if b.node != null:
				(b.node as Node3D).queue_free()
			b.node = _make(state)
			add_child(b.node)
			b.state = state
		var n3: Node3D = b.node
		n3.global_transform = Transform3D(Basis(Vector3.UP, b.yaw), p)


## 0 = blank, else the speed to show.
func _state(p: Vector3, fwd: Vector3, cars: Array) -> int:
	var n_near := 0
	var s_near := 0.0
	var n_far := 0
	var s_far := 0.0
	for c in cars:
		var d: Vector3 = c[0] - p
		d.y = 0.0
		var along := d.dot(fwd)
		if along < 0.0 or along > 1300.0:
			continue
		if (d - fwd * along).length() > 25.0 or (c[1] as Vector3).dot(fwd) < 0.7:
			continue
		if along < NEAR:
			n_near += 1
			s_near += c[2]
		else:
			n_far += 1
			s_far += c[2]
	if n_near >= 3 and s_near / n_near < SLOW:
		return 50
	if n_far >= 3 and s_far / n_far < SLOW:
		return 70
	return 0


func _make(state: int) -> Node3D:
	var root := Node3D.new()
	if state == 0:
		return root
	if not _mesh_cache.has(state):
		_mesh_cache[state] = [_face_mesh(state), _flash_mesh()]
	var face := MeshInstance3D.new()
	face.mesh = _mesh_cache[state][0]
	face.material_override = SignText.lit_material()
	face.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	root.add_child(face)
	var fl := MeshInstance3D.new()
	fl.name = "Flash"
	fl.mesh = _mesh_cache[state][1]
	fl.material_override = SignText.lit_material()
	fl.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	root.add_child(fl)
	return root


## Red ring + white number, face looking -Z, centred on the head's face.
static func _face_mesh(speed: int) -> ArrayMesh:
	var v := PackedVector3Array()
	var nrm := PackedVector3Array()
	var col := PackedColorArray()
	var red := Color(1.0, 0.12, 0.08)
	var n := Vector3(0, 0, -1)
	var segs := 28
	for k in segs:
		var a0 := TAU * k / segs
		var a1 := TAU * (k + 1) / segs
		var o0 := Vector3(cos(a0), sin(a0), 0.0)
		var o1 := Vector3(cos(a1), sin(a1), 0.0)
		var p := [o0 * 0.56, o1 * 0.56, o1 * 0.46, o0 * 0.46]
		var z := Vector3(0, 0, -0.005)
		SignText.tri(v, nrm, col, p[0] + z, p[1] + z, p[2] + z, n, red)
		SignText.tri(v, nrm, col, p[0] + z, p[2] + z, p[3] + z, n, red)
	SignText.add(v, nrm, col, str(speed), Transform3D(Basis(), Vector3(0, -0.2, -0.006)), 0.4,
		Color(1, 1, 1), SignText.ALIGN_CENTRE, 0.0, SignText.BOLD)
	return _arrays(v, nrm, col)


static func _flash_mesh() -> ArrayMesh:
	var v := PackedVector3Array()
	var nrm := PackedVector3Array()
	var col := PackedColorArray()
	var amber := Color(1.0, 0.62, 0.05)
	for x in [-0.62, 0.62]:
		var c := Vector3(x, 0.64, -0.006)
		var p := [c + Vector3(-0.06, -0.06, 0), c + Vector3(0.06, -0.06, 0), c + Vector3(0.06, 0.06, 0),
			c + Vector3(-0.06, 0.06, 0)]
		SignText.tri(v, nrm, col, p[0], p[1], p[2], Vector3(0, 0, -1), amber)
		SignText.tri(v, nrm, col, p[0], p[2], p[3], Vector3(0, 0, -1), amber)
	return _arrays(v, nrm, col)


static func _arrays(v: PackedVector3Array, nrm: PackedVector3Array, col: PackedColorArray) -> ArrayMesh:
	var arr := []
	arr.resize(Mesh.ARRAY_MAX)
	arr[Mesh.ARRAY_VERTEX] = v
	arr[Mesh.ARRAY_NORMAL] = nrm
	arr[Mesh.ARRAY_COLOR] = col
	var m := ArrayMesh.new()
	m.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arr)
	return m
