class_name JobManager
extends Node3D
## Quick jobs (v2). Offers between the companies in data/companies.json. Each company has a
## yard from the map (Yard): the trailer waits at a dock or in the yard, you reverse under it
## and couple (T), drive it to the other company's yard, park it (easy box or a dock, see the
## "parking" setting) and press T to deliver. A results screen shows the pay, a late fee if the
## time window was missed, and cargo damage. Money and stats are saved to user://career.json.
## Maps built before yards existed fall back to v1: beacon on the road, T loads/delivers.

signal message(text: String)
signal changed
signal delivered(result: Dictionary)
## The HUD shows this as a choice (1 easy, 2 hard, 3 skip); empty text hides it.
signal prompt(text: String)
## Something worth saving happened (delivery, repair): SaveManager autosaves.
signal saved

enum State { IDLE, TO_PICKUP, TO_DELIVERY }

const SAVE_PATH := "user://career.json"
const SAVE_VERSION := 2
const OFFER_COUNT := 5
const SPOT_RADIUS := 40.0          # v1 fallback: m from the beacon to load / deliver
const MAX_STOP_KMH := 3.0
const FIFTH_WHEEL := Vector3(0.0, Trailer.KINGPIN_Y, -1.25)   # truck-local (0.65 m ahead of the rear axle)
const COUPLE_DIST := 1.2           # m between kingpin and fifth wheel (horizontal)
const COUPLE_ANGLE := 35.0
const SPAWN_DIST := 700.0          # spawn the waiting trailer when this close to the yard
const DECOR_DIST := 900.0
const LATE_FEE := 0.15
const AVG_KMH := 40.0              # for time windows

var graph: RoadGraph
var streamer: MapStreamer
var nav: Navigator
var truck: Truck
var camera: TruckCamera
var yard_data: Array = []          # manifest "yards"

var companies: Array = []          # [{id, name, e, n, ships, takes, spot, yard}]
var cargo := {}
var offers: Array = []             # [{from, to, cargo, tonnes, km, pay, colour}]
var state := State.IDLE
var job := {}
var money := 0
var jobs_done := 0
var km_driven := 0.0
var stats := {"on_time": 0, "late": 0, "fines": 0, "cargo_damage": 0, "park_easy": 0, "park_hard": 0,
	"park_skipped": 0, "hitched_starts": 0, "repairs": 0}

var trailer: Trailer = null        # coupled trailer
var waiting: Trailer = null        # job trailer parked at the pickup yard
var _joint: Generic6DOFJoint3D = null
var _parked: Array[Trailer] = []
var _decor := {}                   # yard id -> [Trailer]
var _beacon: MeshInstance3D
var _beacon_spot := {}
var _rng := RandomNumberGenerator.new()
var _last_pos := Vector3.ZERO
var _asking := false


func _init(road_graph: RoadGraph, map: MapStreamer, navigator: Navigator, yards: Array = []) -> void:
	graph = road_graph
	streamer = map
	nav = navigator
	yard_data = yards
	name = "Jobs"


func _ready() -> void:
	_rng.randomize()
	if graph == null:
		return
	cargo = JSON.parse_string(FileAccess.get_file_as_string("res://data/cargo.json"))
	companies = JSON.parse_string(FileAccess.get_file_as_string("res://data/companies.json"))
	var by_id := {}
	for y in yard_data:
		by_id[y.id] = y
	for c in companies:
		c.erase("yard")          # a placement override for the map builder, not a Yard node
		c.spot = graph.nearest(float(c.e) - graph.base_e, float(c.n) - graph.base_n, NAN, Vector2.ZERO, 400.0, 4)
		if by_id.has(c.id):
			var yd := Yard.from_manifest(by_id[c.id])
			yd.display_name = c.name
			add_child(yd)
			yd.place(streamer)
			c.yard = yd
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


func has_yards() -> bool:
	for c in companies:
		if c.has("yard"):
			return true
	return false


func yard_of(id: String) -> Yard:
	var c := company(id)
	return c.get("yard") as Yard if c.has("yard") else null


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


## Accept offer i. hitched: start at the pickup yard with the trailer already coupled.
func accept(i: int, hitched := false) -> void:
	if i < 0 or i >= offers.size():
		return
	if state != State.IDLE:
		message.emit("Finish or cancel your current job first (X).")
		return
	job = offers[i].duplicate()
	job.pickup_bay = _rng.randi() % Yard.BAYS
	job.delivery_bay = _rng.randi() % Yard.BAYS
	job.elapsed = 0.0
	job.km_start = km_driven
	job.damage_start = truck.damage.total() if truck else 0.0
	job.park_mode = _parking_setting()
	# parked decoration trailers come back without the job's docks
	_free_decor(str(job.from))
	_free_decor(str(job.to))
	var src := company(job.from)
	var to_pickup := 0.0
	if not hitched:
		var tp := streamer.local_to_grid_precise(truck.global_position)
		to_pickup = Vector2(float(src.e) - tp[0], float(src.n) - tp[1]).length() * 1.3 / 1000.0
	job.time_limit = ((to_pickup + float(job.km)) / AVG_KMH * 3600.0) * 1.4 + 600.0
	changed.emit()
	if hitched:
		start_hitched()
		return
	state = State.TO_PICKUP
	var yd := yard_of(job.from)
	if yd:
		var g := yd.entrance_grid()
		nav.set_destination(g.x, g.y, src.name)
		var where := "the yellow box" if _pickup_mode() == "easy" else "dock %d" % (int(job.pickup_bay) + 1)
		message.emit("Job accepted. Drive to %s; the trailer waits at %s." % [src.name, where])
	else:
		_show_beacon(src.spot, Color(1.0, 0.6, 0.1, 0.35))
		nav.set_destination(float(src.e), float(src.n), src.name)
		message.emit("Job accepted. Drive to %s and stop at the orange beacon." % src.name)
	changed.emit()


## Teleport to the pickup yard with the job's trailer coupled (quick start).
func start_hitched() -> void:
	_teleport_to(str(job.from))
	var t := _make_trailer()
	get_parent().add_child(t)
	_place_behind_truck(t)
	couple(t)
	stats.hitched_starts += 1
	_go_deliver()
	message.emit("Hitched to %d t of %s. Deliver to %s." % [job.tonnes, cargo[job.cargo].name.to_lower(), company(job.to).name])


## Put the truck in a company's yard (facing the road) or at its road spot.
func _teleport_to(id: String) -> void:
	var src := company(id)
	var yd := yard_of(id)
	if yd:
		var g := yd.grid_of(-12.0, 22.0)
		streamer.recentre(g.x, g.y)
		yd.place(streamer)
		truck.global_transform = yd.start_transform()
	else:
		var p: Vector3 = src.spot.pos
		streamer.recentre(p.x + graph.base_e, p.y + graph.base_n)
		truck.global_transform = Transform3D(truck.global_basis, streamer.grid_to_local(p.x + graph.base_e, p.y + graph.base_n, p.z + 0.7))
	truck.linear_velocity = Vector3.ZERO
	truck.angular_velocity = Vector3.ZERO
	truck.reset_physics_interpolation()
	streamer.load_around_now()


## Route test (F6): optionally teleport to company `from_id` ("" = stay), plan the GPS to
## `to_id`, optionally with a loaded trailer (cargo picked at random). Cancels any job.
func debug_route(from_id: String, to_id: String, with_trailer: bool) -> void:
	if state != State.IDLE:
		cancel()
	if trailer:
		var old := trailer
		_uncouple()
		old.queue_free()
	if from_id != "":
		_teleport_to(from_id)
	if with_trailer:
		var keys := cargo.keys()
		var key: String = keys[_rng.randi() % keys.size()]
		var info: Dictionary = cargo[key]
		var t := Trailer.new()
		t.name = "TestTrailer"
		t.setup(trailer_kind(str(info.trailer)), Color(str(info.colours[0])), float(info.tonnes[1]) * 1000.0)
		get_parent().add_child(t)
		_place_behind_truck(t)
		couple(t)
	var dst := company(to_id)
	var yd := yard_of(to_id)
	var ok := false
	if yd:
		var g := yd.entrance_grid()
		ok = nav.set_destination(g.x, g.y, dst.name)
	else:
		ok = nav.set_destination(float(dst.e), float(dst.n), dst.name)
	message.emit(("Route test: drive to %s." % dst.name) if ok else "No route to %s." % dst.name)


func cancel() -> void:
	if state == State.IDLE:
		if trailer:          # route-test trailer
			var tt := trailer
			_uncouple()
			tt.queue_free()
			message.emit("Trailer removed.")
		return
	if trailer:
		var t := trailer
		_uncouple()
		t.queue_free()
	if waiting:
		waiting.queue_free()
		waiting = null
	_clear_highlights()
	_set_prompt(false)
	state = State.IDLE
	job = {}
	_beacon.visible = false
	nav.clear()
	message.emit("Job cancelled.")
	make_offers()


func _parking_setting() -> String:
	return str(Settings.get_value("parking", "ask"))


## Where the trailer waits at pickup: a dock in "hard" mode, else the easy box.
func _pickup_mode() -> String:
	return "hard" if _parking_setting() == "hard" else "easy"


# --- loading / delivering --------------------------------------------------------

## T: couple the waiting trailer, or deliver.
func use() -> void:
	match state:
		State.TO_PICKUP:
			var yd := yard_of(job.from)
			if yd == null:
				if not _at_spot(company(job.from)):
					return
				var t := _make_trailer()
				get_parent().add_child(t)
				_place_behind_truck(t)
				couple(t)
				_go_deliver()
				message.emit("Loaded %d t of %s. Deliver to %s." % [job.tonnes, cargo[job.cargo].name.to_lower(), company(job.to).name])
				return
			_try_couple()
		State.TO_DELIVERY:
			var yd := yard_of(job.to)
			if yd == null:
				if _at_spot(company(job.to)):
					_finish("beacon")
				return
			if not yd.contains(trailer.frame().origin if trailer else truck.global_position):
				message.emit("Drive into the yard at %s." % company(job.to).name)
				return
			if job.park_mode == "ask":
				_set_prompt(true)
				return
			var mode: String = job.park_mode
			var r := yd.check_parking(trailer, mode, int(job.delivery_bay))
			if not r.ok:
				message.emit(r.text)
				return
			if absf(truck.speed_kmh) > 1.0:
				message.emit("Stop the truck first.")
				return
			_finish(mode)
		_:
			message.emit("No job. Press J for the job market.")


func _try_couple() -> void:
	if waiting == null:
		message.emit("Drive to %s; the trailer is in the yard." % company(job.from).name)
		return
	var fw := truck.global_transform * FIFTH_WHEEL
	var kp := waiting.kingpin_global()
	var gap := Vector2(fw.x - kp.x, fw.z - kp.z).length()
	var tf := waiting.global_basis.z
	var ff := truck.global_basis.z
	var ang := rad_to_deg(absf(wrapf(atan2(tf.x, tf.z) - atan2(ff.x, ff.z), -PI, PI)))
	if gap > COUPLE_DIST or ang > COUPLE_ANGLE:
		message.emit("Reverse under the trailer: %.1f m to the kingpin%s." % [gap, ", straighten up" if ang > COUPLE_ANGLE else ""])
		return
	if absf(truck.speed_kmh) > MAX_STOP_KMH:
		message.emit("Stop the truck first.")
		return
	var t := waiting
	waiting = null
	t.global_position += fw - kp
	t.reset_physics_interpolation()
	couple(t)
	_clear_highlights()
	_go_deliver()
	message.emit("Coupled: %d t of %s. Deliver to %s." % [job.tonnes, cargo[job.cargo].name.to_lower(), company(job.to).name])


func _go_deliver() -> void:
	state = State.TO_DELIVERY
	_beacon.visible = false
	var dst := company(job.to)
	var yd := yard_of(job.to)
	if yd:
		var g := yd.entrance_grid()
		nav.set_destination(g.x, g.y, dst.name)
	else:
		_show_beacon(dst.spot, Color(0.2, 0.9, 0.3, 0.35))
		nav.set_destination(float(dst.e), float(dst.n), dst.name)
	changed.emit()


## Choice from the "ask on arrival" prompt: 1 easy, 2 hard, 3 skip (auto-park).
func choose_parking(k: int) -> void:
	if not _asking:
		return
	_set_prompt(false)
	match k:
		1:
			job.park_mode = "easy"
		2:
			job.park_mode = "hard"
		3:
			var yd := yard_of(job.to)
			var t := trailer
			_uncouple()
			t.set_frame(yd.bay_transform(int(job.delivery_bay)))
			t.linear_velocity = Vector3.ZERO
			t.reset_physics_interpolation()
			_finish("skipped", t)
			return
	_highlight_target()
	message.emit("Park in the yellow box." if job.park_mode == "easy" else "Back the trailer into dock %d." % (int(job.delivery_bay) + 1))


func _set_prompt(on: bool) -> void:
	_asking = on
	if on:
		prompt.emit("Parking at %s:   1  easy (yellow box)   ·   2  hard (dock %d)   ·   3  skip (auto-park)" % [company(job.to).name, int(job.delivery_bay) + 1])
	else:
		prompt.emit("")


## Job done: leave the trailer, work out the pay, show the results.
func _finish(parking: String, left: Trailer = null) -> void:
	var t := left
	if t == null:
		t = trailer
		_uncouple()
	if t:
		t.linear_velocity = Vector3.ZERO
		t.freeze = true
		_parked.append(t)
	_clear_highlights()
	var pay := int(job.pay)
	var late := float(job.elapsed) > float(job.time_limit)
	var late_fee := int(round(pay * LATE_FEE / 10.0) * 10) if late else 0
	var dmg := maxf(0.0, (truck.damage.total() if truck else 0.0) - float(job.damage_start))
	var dmg_fee := int(round(pay * minf(0.5, dmg) / 10.0) * 10)
	var total := maxi(0, pay - late_fee - dmg_fee)
	money += total
	jobs_done += 1
	stats.on_time += 0 if late else 1
	stats.late += 1 if late else 0
	stats.fines += late_fee
	stats.cargo_damage += dmg_fee
	match parking:
		"easy": stats.park_easy += 1
		"hard": stats.park_hard += 1
		"skipped": stats.park_skipped += 1
	var result := {"cargo": cargo[job.cargo].name, "tonnes": job.tonnes, "from": company(job.from).name,
		"to": company(job.to).name, "km": km_driven - float(job.km_start), "time": float(job.elapsed),
		"limit": float(job.time_limit), "late": late, "parking": parking, "pay": pay, "late_fee": late_fee,
		"damage": dmg, "damage_fee": dmg_fee, "total": total}
	state = State.IDLE
	job = {}
	_beacon.visible = false
	nav.clear()
	_save()
	make_offers()
	message.emit("Delivered! € %s." % _money_str(total))
	delivered.emit(result)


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
	var g := streamer.local_to_grid_precise(truck.global_position)
	var p: Vector3 = spot.pos
	return Vector2(g[0] - graph.base_e - p.x, g[1] - graph.base_n - p.y).length()


func _dist_to_yard(yd: Yard) -> float:
	var g := streamer.local_to_grid_precise(truck.global_position)
	var c := yd.grid_of(0.0, yd.d / 2.0)
	return Vector2(g[0] - c.x, g[1] - c.y).length()


static func trailer_kind(name: String) -> Trailer.Kind:
	match name:
		"tank": return Trailer.Kind.TANK
		"container": return Trailer.Kind.CONTAINER
		"reefer": return Trailer.Kind.REEFER
		"curtain": return Trailer.Kind.CURTAIN
	return Trailer.Kind.BOX


func _make_trailer() -> Trailer:
	var t := Trailer.new()
	t.name = "Trailer"
	t.setup(trailer_kind(str(cargo[job.cargo].trailer)), Color(str(job.colour)), float(job.tonnes) * 1000.0)
	return t


func _place_behind_truck(t: Trailer) -> void:
	var b := truck.global_basis
	var fw := truck.global_transform * FIFTH_WHEEL
	t.set_frame(Transform3D(b, fw - b * Vector3(0.0, Trailer.KINGPIN_Y, 0.0) + b.y * 0.05))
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
	var com_z := t.com_offset.z
	truck.set_fifth_wheel_load(t.mass * clampf(1.0 - com_z / Trailer.AXLES_Z[1], 0.0, 1.0))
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
	for c in companies:
		if c.has("yard"):
			(c.yard as Yard).place(streamer)
	_last_pos -= delta
	_update_beacon()


## Repair at a company yard (job board, key 9): costs money.
func repair_cost() -> int:
	return int(round(truck.damage.total() * 4000.0 / 10.0) * 10) if truck else 0


func in_any_yard() -> Yard:
	for c in companies:
		if c.has("yard") and (c.yard as Yard).contains(truck.global_position):
			return c.yard
	return null


const FUEL_PRICE := 1.75           # € per litre


func refuel_cost() -> int:
	return int(ceil((Truck.FUEL_CAPACITY - truck.fuel) * FUEL_PRICE)) if truck else 0


## Diesel at a company yard (job board, key 8) until there are fuel stations.
func refuel_at_yard() -> void:
	if in_any_yard() == null:
		message.emit("You can refuel at company yards.")
		return
	if absf(truck.speed_kmh) > 2.0:
		message.emit("Stop the truck first.")
		return
	var cost := refuel_cost()
	var litres := truck.refuel()
	if litres < 1.0:
		message.emit("The tank is full.")
		return
	money -= cost
	message.emit("Refuelled %d L for € %s." % [roundi(litres), _money_str(cost)])
	_save()
	changed.emit()


func repair_at_yard() -> void:
	if in_any_yard() == null:
		message.emit("Repairs are done at company yards.")
		return
	var cost := repair_cost()
	if cost <= 0:
		message.emit("The truck isn't damaged.")
		return
	money -= cost
	stats.repairs += 1
	truck.repair()
	message.emit("Repaired for € %s." % _money_str(cost))
	_save()
	changed.emit()


# --- per frame ---------------------------------------------------------------------

func _physics_process(delta: float) -> void:
	if truck == null:
		return
	var p := truck.global_position
	var step := p.distance_to(_last_pos)
	if step < 50.0:
		km_driven += step / 1000.0
	_last_pos = p
	if state != State.IDLE:
		job.elapsed = float(job.elapsed) + delta
	# the job's trailer appears at the pickup yard once we're close (its tiles are loaded)
	if state == State.TO_PICKUP and waiting == null:
		var yd := yard_of(job.from)
		if yd and _dist_to_yard(yd) < SPAWN_DIST:
			_spawn_waiting(yd)
	if state == State.TO_DELIVERY and trailer and job.park_mode == "ask" and not _asking:
		var yd := yard_of(job.to)
		if yd and yd.contains(trailer.frame().origin, 0.0):
			_set_prompt(true)
	_update_decor()
	# parked trailers disappear once we're well away
	for t in _parked.duplicate():
		if not is_instance_valid(t) or t.global_position.distance_to(p) > 400.0:
			_parked.erase(t)
			if is_instance_valid(t):
				t.queue_free()


func _spawn_waiting(yd: Yard) -> void:
	var t := _make_trailer()
	t.freeze = true
	get_parent().add_child(t)
	if _pickup_mode() == "hard":
		t.set_frame(yd.bay_transform(int(job.pickup_bay)))
		yd.highlight(int(job.pickup_bay), Color(1.0, 0.6, 0.1, 0.3))
	else:
		t.set_frame(yd.easy_transform())
		yd.highlight(-1, Color(1.0, 0.6, 0.1, 0.3))
	t.reset_physics_interpolation()
	t.set_coupled(null)
	t.freeze = true
	waiting = t
	_free_decor(yd.id)


func _highlight_target() -> void:
	var yd := yard_of(job.to)
	if yd == null:
		return
	if job.park_mode == "hard":
		yd.highlight(int(job.delivery_bay))
	elif job.park_mode == "easy":
		yd.highlight(-1)


func _clear_highlights() -> void:
	for c in companies:
		if c.has("yard"):
			(c.yard as Yard).highlight(-2)


## A few parked trailers at the docks of nearby yards, for life (frozen, no physics).
func _update_decor() -> void:
	if Engine.get_physics_frames() % 30 != 0:
		return
	for c in companies:
		if not c.has("yard"):
			continue
		var yd: Yard = c.yard
		var near := _dist_to_yard(yd) < DECOR_DIST
		if near and not _decor.has(yd.id):
			var list: Array = []
			var used := []
			if state != State.IDLE:
				used = [int(job.get("pickup_bay", -1)) if job.from == yd.id else -1,
					int(job.get("delivery_bay", -1)) if job.to == yd.id else -1]
			var r := RandomNumberGenerator.new()
			r.seed = hash(yd.id)
			for k in Yard.BAYS:
				if k in used or r.randf() < 0.55:
					continue
				var key: String = c.ships[r.randi() % c.ships.size()] if not c.ships.is_empty() else "food"
				var info: Dictionary = cargo[key]
				var t := Trailer.new()
				t.name = "ParkedTrailer"
				t.setup(trailer_kind(str(info.trailer)), Color(str(info.colours[r.randi() % info.colours.size()])), 0.0)
				t.freeze = true
				get_parent().add_child(t)
				t.set_frame(yd.bay_transform(k))
				t.freeze = true
				t.reset_physics_interpolation()
				list.append(t)
			_decor[yd.id] = list
		elif not near and _decor.has(yd.id):
			_free_decor(yd.id)


func _free_decor(id: String) -> void:
	for t in _decor.get(id, []):
		if is_instance_valid(t):
			t.queue_free()
	_decor.erase(id)


func _process(_delta: float) -> void:
	_update_beacon()
	for c in companies:
		if c.has("yard"):
			(c.yard as Yard).place(streamer)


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


func time_left() -> float:
	return float(job.get("time_limit", 0.0)) - float(job.get("elapsed", 0.0))


func status_text() -> String:
	if state == State.IDLE:
		return ""
	var tl := time_left()
	var clock := ("%d:%02d left" % [int(tl) / 60, int(tl) % 60]) if tl >= 0.0 else ("%d min late" % ceili(-tl / 60.0))
	match state:
		State.TO_PICKUP:
			if yard_of(job.from):
				var where := "in the yellow box" if _pickup_mode() == "easy" else "at dock %d" % (int(job.pickup_bay) + 1)
				return "Pick up %s (%d t) at %s: the trailer waits %s. Reverse under it and press T  ·  %s" % [
					cargo[job.cargo].name, job.tonnes, company(job.from).name, where, clock]
			return "Pick up %s (%d t) at %s - stop at the orange beacon and press T" % [cargo[job.cargo].name, job.tonnes, company(job.from).name]
		State.TO_DELIVERY:
			if yard_of(job.to):
				var park: String = {"easy": "park in the yellow box", "hard": "back into dock %d" % (int(job.delivery_bay) + 1),
					"ask": "choose how to park on arrival"}.get(job.park_mode, "")
				return "Deliver %s to %s: %s, then press T  ·  € %s  ·  %s" % [cargo[job.cargo].name, company(job.to).name, park, _money_str(job.pay), clock]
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
	elif _asking:
		for k in 3:
			if event.is_action_pressed("job_%d" % (k + 1)):
				choose_parking(k + 1)
				get_viewport().set_input_as_handled()


# --- save -----------------------------------------------------------------------

## Money and stats live in save games now (SaveManager); career.json from before saves
## existed is read once as the starting point.
func _save() -> void:
	saved.emit()


func _load() -> void:
	if not FileAccess.file_exists(SAVE_PATH):
		return
	var d: Variant = JSON.parse_string(FileAccess.get_file_as_string(SAVE_PATH))
	if d is Dictionary:
		career_from_dict(d)


func career_to_dict() -> Dictionary:
	return {"money": money, "jobs_done": jobs_done, "km": km_driven, "stats": stats.duplicate()}


func career_from_dict(d: Dictionary) -> void:
	money = int(d.get("money", 0))
	jobs_done = int(d.get("jobs_done", 0))
	km_driven = float(d.get("km", 0.0))
	for k in stats:
		stats[k] = 0
	var s: Variant = d.get("stats", {})
	if s is Dictionary:
		for k in s:
			stats[k] = int(s[k])


## Current job + trailer for a save game (trailer: coupled or not; a waiting trailer respawns).
func job_to_dict() -> Dictionary:
	if state == State.IDLE:
		return {}
	var j := job.duplicate()
	j.state = state
	j.coupled = trailer != null
	return j


## Restore a job from a save. Call after the truck is placed and the tiles are loaded.
func job_from_dict(d: Dictionary) -> void:
	if trailer:
		var old := trailer
		_uncouple()
		old.queue_free()
	if waiting:
		waiting.queue_free()
		waiting = null
	_clear_highlights()
	_set_prompt(false)
	state = State.IDLE
	job = {}
	_beacon.visible = false
	nav.clear()
	if d.is_empty() or not d.has("from") or company(str(d.from)).is_empty() or company(str(d.to)).is_empty():
		make_offers()
		return
	job = d.duplicate()
	for k in ["pickup_bay", "delivery_bay", "tonnes"]:
		job[k] = int(job.get(k, 0))
	for k in ["elapsed", "time_limit", "km_start", "damage_start", "km", "pay"]:
		job[k] = float(job.get(k, 0.0))
	var st := int(d.get("state", State.TO_PICKUP))
	job.erase("state")
	job.erase("coupled")
	if st == State.TO_DELIVERY and d.get("coupled", false):
		var t := _make_trailer()
		get_parent().add_child(t)
		_place_behind_truck(t)
		couple(t)
		_go_deliver()
	else:
		state = State.TO_PICKUP
		var src := company(job.from)
		var yd := yard_of(job.from)
		if yd:
			var g := yd.entrance_grid()
			nav.set_destination(g.x, g.y, src.name)
		else:
			_show_beacon(src.spot, Color(1.0, 0.6, 0.1, 0.35))
			nav.set_destination(float(src.e), float(src.n), src.name)
	changed.emit()
