class_name JobManager
extends Node3D
## Freight jobs: offers between the companies in data/companies.json, picking up the
## trailer at the source (stop at the beacon, press T), delivering it at the destination
## (stop at the beacon, press T) and getting paid. Money and stats are saved to
## user://career.json.

signal message(text: String)
signal changed

enum State { IDLE, TO_PICKUP, TO_DELIVERY }

const SAVE_PATH := "user://career.json"
const OFFER_COUNT := 5
const SPOT_RADIUS := 40.0          # m from the beacon to load / deliver
const MAX_STOP_KMH := 3.0
const FIFTH_WHEEL := Vector3(0.0, Trailer.KINGPIN_Y, -1.55)   # truck-local

var graph: RoadGraph
var streamer: MapStreamer
var nav: Navigator
var truck: Truck
var camera: TruckCamera

var companies: Array = []          # [{id, name, e, n, ships, takes, spot}]
var cargo := {}
var offers: Array = []             # [{from, to, cargo, tonnes, km, pay, colour}]
var state := State.IDLE
var job := {}
var money := 0
var jobs_done := 0
var km_driven := 0.0

var trailer: Trailer = null
var _joint: Generic6DOFJoint3D = null
var _parked: Array[Trailer] = []
var _beacon: MeshInstance3D
var _beacon_spot := {}
var _rng := RandomNumberGenerator.new()
var _last_pos := Vector3.ZERO


func _init(road_graph: RoadGraph, map: MapStreamer, navigator: Navigator) -> void:
	graph = road_graph
	streamer = map
	nav = navigator
	name = "Jobs"


func _ready() -> void:
	_rng.randomize()
	if graph == null:
		return
	cargo = JSON.parse_string(FileAccess.get_file_as_string("res://data/cargo.json"))
	companies = JSON.parse_string(FileAccess.get_file_as_string("res://data/companies.json"))
	for c in companies:
		c.spot = graph.nearest(float(c.e) - graph.base_e, float(c.n) - graph.base_n, NAN, Vector2.ZERO, 400.0, 4)
	_load()
	_beacon = MeshInstance3D.new()
	_beacon.name = "Beacon"
	var cyl := CylinderMesh.new()
	cyl.top_radius = 2.5
	cyl.bottom_radius = 2.5
	cyl.height = 40.0
	cyl.radial_segments = 10
	cyl.rings = 1
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.albedo_color = Color(1.0, 0.6, 0.1, 0.35)
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	cyl.material = mat
	_beacon.mesh = cyl
	_beacon.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_beacon.visible = false
	add_child(_beacon)
	make_offers()
	if truck:
		_last_pos = truck.global_position


# --- offers --------------------------------------------------------------------

func make_offers() -> void:
	offers = []
	var tries := 0
	while offers.size() < OFFER_COUNT and tries < 200:
		tries += 1
		var src: Dictionary = companies[_rng.randi() % companies.size()]
		var key: String = src.ships[_rng.randi() % src.ships.size()]
		var dests: Array = []
		for c in companies:
			if c != src and key in c.takes:
				dests.append(c)
		if dests.is_empty() or src.spot.is_empty():
			continue
		var dst: Dictionary = dests[_rng.randi() % dests.size()]
		if dst.spot.is_empty():
			continue
		var dup := false
		for o in offers:
			if o.from == src.id and o.to == dst.id and o.cargo == key:
				dup = true
		if dup:
			continue
		# road distance estimate (planning every offer's route would stall the game)
		var a: Vector3 = src.spot.pos
		var b: Vector3 = dst.spot.pos
		var m := Vector2(a.x - b.x, a.y - b.y).length() * 1.3
		var info: Dictionary = cargo[key]
		var tonnes := _rng.randi_range(int(info.tonnes[0]), int(info.tonnes[1]))
		var km := m / 1000.0
		var pay := int(round((250.0 + km * float(info.rate) * 55.0 * (0.7 + tonnes / 40.0)) / 10.0) * 10)
		var colours: Array = info.colours
		offers.append({"from": src.id, "to": dst.id, "cargo": key, "tonnes": tonnes, "km": km, "pay": pay,
			"colour": colours[_rng.randi() % colours.size()]})
	changed.emit()


func company(id: String) -> Dictionary:
	for c in companies:
		if c.id == id:
			return c
	return {}


func describe(o: Dictionary) -> String:
	return "%s, %d t: %s -> %s, %.1f km, € %s" % [cargo[o.cargo].name, o.tonnes, company(o.from).name,
		company(o.to).name, o.km, _money_str(o.pay)]


func accept(i: int) -> void:
	if i < 0 or i >= offers.size():
		return
	if state != State.IDLE:
		message.emit("Finish or cancel your current job first (X).")
		return
	job = offers[i]
	state = State.TO_PICKUP
	var src := company(job.from)
	_show_beacon(src.spot, Color(1.0, 0.6, 0.1, 0.35))
	nav.set_destination(float(src.e), float(src.n), src.name)
	message.emit("Job accepted. Drive to %s and stop at the orange beacon." % src.name)
	changed.emit()


func cancel() -> void:
	if state == State.IDLE:
		return
	if trailer:
		var t := trailer
		_uncouple()
		t.queue_free()
	state = State.IDLE
	job = {}
	_beacon.visible = false
	nav.clear()
	message.emit("Job cancelled.")
	make_offers()


# --- loading / delivering --------------------------------------------------------

## T: load the trailer at the pickup beacon, or deliver it at the destination beacon.
func use() -> void:
	match state:
		State.TO_PICKUP:
			if not _at_spot(company(job.from)):
				return
			_spawn_trailer()
			state = State.TO_DELIVERY
			var dst := company(job.to)
			_show_beacon(dst.spot, Color(0.2, 0.9, 0.3, 0.35))
			nav.set_destination(float(dst.e), float(dst.n), dst.name)
			message.emit("Loaded %d t of %s. Deliver to %s." % [job.tonnes, cargo[job.cargo].name.to_lower(), dst.name])
			changed.emit()
		State.TO_DELIVERY:
			if not _at_spot(company(job.to)):
				return
			var t := trailer
			_uncouple()
			_parked.append(t)
			money += int(job.pay)
			jobs_done += 1
			message.emit("Delivered! You earned € %s." % _money_str(job.pay))
			state = State.IDLE
			job = {}
			_beacon.visible = false
			nav.clear()
			_save()
			make_offers()
		_:
			message.emit("No job. Press J for the job market.")


func _at_spot(c: Dictionary) -> bool:
	var d := _dist_to_spot(c.spot)
	if d > SPOT_RADIUS:
		message.emit("Drive to the beacon at %s (%s away)." % [c.name, Hud._fmt_dist(d)])
		return false
	if absf(truck.speed_kmh) > MAX_STOP_KMH:
		message.emit("Stop the truck first.")
		return false
	return true


func _dist_to_spot(spot: Dictionary) -> float:
	var rd := streamer.local_to_grid_precise(truck.global_position)
	var p: Vector3 = spot.pos
	return Vector2(rd[0] - graph.base_e - p.x, rd[1] - graph.base_n - p.y).length()


func _spawn_trailer() -> void:
	var colour := Color(str(job.colour))
	var kind := Trailer.Kind.BOX
	match str(cargo[job.cargo].trailer):
		"tank":
			kind = Trailer.Kind.TANK
		"container":
			kind = Trailer.Kind.CONTAINER
	var t := Trailer.new()
	t.name = "Trailer"
	t.setup(kind, colour, float(job.tonnes) * 1000.0)
	get_parent().add_child(t)
	_place_behind_truck(t)
	couple(t)


func _place_behind_truck(t: Trailer) -> void:
	var b := truck.global_basis
	var fw := truck.global_transform * FIFTH_WHEEL
	t.global_transform = Transform3D(b, fw - b * Vector3(0.0, Trailer.KINGPIN_Y, 0.0) + b.y * 0.05)
	t.linear_velocity = truck.linear_velocity
	t.angular_velocity = Vector3.ZERO
	t.reset_physics_interpolation()


## Joint at the fifth wheel: free yaw, a little pitch and roll.
func couple(t: Trailer) -> void:
	trailer = t
	t.set_coupled(truck)
	_joint = Generic6DOFJoint3D.new()
	_joint.name = "FifthWheel"
	add_child(_joint)
	_joint.global_transform = Transform3D(truck.global_basis, truck.global_transform * FIFTH_WHEEL)
	# yaw (y) is free; pitch (x) and roll (z) are limited
	for axis in ["x", "y", "z"]:
		var lim: float = {"x": 0.35, "y": PI, "z": 0.12}[axis]
		_joint.call("set_flag_" + axis, Generic6DOFJoint3D.FLAG_ENABLE_ANGULAR_LIMIT, axis != "y")
		_joint.call("set_param_" + axis, Generic6DOFJoint3D.PARAM_ANGULAR_LOWER_LIMIT, -lim)
		_joint.call("set_param_" + axis, Generic6DOFJoint3D.PARAM_ANGULAR_UPPER_LIMIT, lim)
	_joint.node_a = _joint.get_path_to(truck)
	_joint.node_b = _joint.get_path_to(t)
	# share of the trailer's weight on the kingpin (centre of mass vs. middle axle)
	var com_z := t.center_of_mass.z
	truck.set_fifth_wheel_load(t.mass * clampf(com_z / Trailer.AXLES_Z[1], 0.0, 1.0))
	if camera:
		camera.distance = maxf(camera.distance, 26.0)


func _uncouple() -> void:
	if _joint:
		_joint.queue_free()
		_joint = null
	if trailer:
		trailer.set_coupled(null)
	trailer = null
	if truck:
		truck.set_fifth_wheel_load(0.0)


## After the truck was reset (R) or teleported: put the trailer back behind it.
func on_truck_reset() -> void:
	if trailer == null:
		return
	var t := trailer
	_uncouple()
	_place_behind_truck(t)
	couple(t)


func shift_origin(delta: Vector3) -> void:
	for t in get_tree().get_nodes_in_group("trailer"):
		(t as Trailer).shift_origin(delta)
	_last_pos -= delta
	_update_beacon()


# --- per frame ---------------------------------------------------------------------

func _physics_process(_delta: float) -> void:
	if truck == null:
		return
	var p := truck.global_position
	var step := p.distance_to(_last_pos)
	if step < 50.0:
		km_driven += step / 1000.0
	_last_pos = p
	# parked trailers disappear once we're well away
	for t in _parked.duplicate():
		if not is_instance_valid(t) or t.global_position.distance_to(p) > 250.0:
			_parked.erase(t)
			if is_instance_valid(t):
				t.queue_free()


func _process(_delta: float) -> void:
	_update_beacon()


func _show_beacon(spot: Dictionary, colour: Color) -> void:
	_beacon_spot = spot
	(_beacon.mesh.surface_get_material(0) as StandardMaterial3D).albedo_color = colour
	_beacon.visible = true
	_update_beacon()


func _update_beacon() -> void:
	if _beacon == null or not _beacon.visible or _beacon_spot.is_empty():
		return
	var p: Vector3 = _beacon_spot.pos
	_beacon.global_position = Vector3(p.x + graph.base_e - streamer.origin_e, p.z + 20.0, -(p.y + graph.base_n - streamer.origin_n))


func status_text() -> String:
	match state:
		State.TO_PICKUP:
			return "Pick up %s (%d t) at %s - stop at the orange beacon and press T" % [cargo[job.cargo].name, job.tonnes, company(job.from).name]
		State.TO_DELIVERY:
			return "Deliver %s to %s - stop at the green beacon and press T  ·  € %s" % [cargo[job.cargo].name, company(job.to).name, _money_str(job.pay)]
	return ""


static func _money_str(v: int) -> String:
	var s := str(absi(v))
	var out := ""
	while s.length() > 3:
		out = "." + s.substr(s.length() - 3) + out
		s = s.substr(0, s.length() - 3)
	return ("-" if v < 0 else "") + s + out


# --- input ------------------------------------------------------------------------

func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("couple"):
		use()
	elif event.is_action_pressed("job_cancel"):
		cancel()


# --- save -----------------------------------------------------------------------

func _exit_tree() -> void:
	_save()


func _save() -> void:
	var f := FileAccess.open(SAVE_PATH, FileAccess.WRITE)
	if f:
		f.store_string(JSON.stringify({"money": money, "jobs_done": jobs_done, "km": km_driven}))


func _load() -> void:
	if not FileAccess.file_exists(SAVE_PATH):
		return
	var d: Variant = JSON.parse_string(FileAccess.get_file_as_string(SAVE_PATH))
	if d is Dictionary:
		money = int(d.get("money", 0))
		jobs_done = int(d.get("jobs_done", 0))
		km_driven = float(d.get("km", 0.0))
