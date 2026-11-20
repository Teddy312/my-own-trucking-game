extends Node
## EU turning-circle test (Directive 96/53/EC, annex I 1.5): a vehicle combination must be able to
## turn within a ring of outer radius 12.5 m and inner radius 5.3 m. Measured the way the type
## approval does it: the outermost front corner of the tractor follows the 12.5 m circle and the
## inner side of the semi-trailer must stay outside 5.3 m once the rig has settled into the turn.
## Also checks the tractor alone at full lock (its kerb-to-kerb circle must fit inside 12.5 m) and
## the vehicle sizes against the EU limits (width 2.55 m, semi combination <= 16.5 m).
##   godot --headless --path . --fixed-fps 60 res://tests/turning_circle_test.tscn -- --test-world [geometry]
## "geometry" prints the analytic steady-state values only (no driving).
const OUTER := 12.5
const INNER := 5.3
const TRUCK_FRONT := 3.25        # bumper, truck-local z (tools/models/build_truck.py cz1 + 0.15)
const TRUCK_REAR := -3.14
const TRUCK_HALF_W := 1.27       # cab incl. sun visor, mirrors not counted
const SPEED := 5.0               # km/h, walking pace like the approval test

var main: Node3D
var truck: Truck
var trailer: Trailer
var t := 0.0
var phase := "settle"
var phase_t := 0.0
var yaw_acc := 0.0
var last_yaw := 0.0
var max_outer := 0.0
var min_inner := INF
var lock_outer := 0.0
var fails: Array = []
var ring_r := 0.0
var laps := 0
var lap_axle: Array = []
var lap_front: Array = []
var lap_inner: Array = []


func _ready() -> void:
	if "geometry" in OS.get_cmdline_user_args():
		_geometry()
		print(_sizes())
		get_tree().quit(0)
		return
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("axles="):
			Settings.set_value("truck_axles", arg.substr(6), false)
		elif arg.begins_with("brand="):
			Settings.set_value("truck_brand", arg.substr(6), false)
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	Settings.set_value("gearbox", "automated", false)
	truck = main.truck
	truck.read_devices = false


## Steady-state values from the geometry alone (low speed, no tyre slip): rear axle radius R for
## the outer front corner on 12.5 m, kingpin radius, trailer middle axle radius.
func _geometry() -> void:
	var f := TRUCK_FRONT - Truck.REAR_AXLE_Z
	var r := sqrt(OUTER * OUTER - f * f) - TRUCK_HALF_W
	var k := JobManager.FIFTH_WHEEL.z - Truck.REAR_AXLE_Z
	var rk := sqrt(r * r + k * k)
	var lt := -Trailer.AXLES_Z[1]
	var ra := sqrt(maxf(rk * rk - lt * lt, 0.0))
	print("tractor rear axle radius %.2f m, steer %.1f deg (lock %.1f), kingpin %.2f m" % [r, rad_to_deg(atan(Truck.WHEELBASE / r)), rad_to_deg(Truck.MAX_LOCK), rk])
	print("trailer kingpin -> middle axle %.2f m: middle axle radius %.2f m, inner side %.2f m (need >= %.1f)" % [lt, ra, ra - Trailer.WIDTH / 2, INNER])
	var rl := Truck.WHEELBASE / tan(Truck.MAX_LOCK)
	print("tractor alone at full lock: outer corner %.2f m" % sqrt(pow(rl + TRUCK_HALF_W, 2) + f * f))


## Height and width of every trailer kind from its meshes (EU: 4.0 m high, 2.55 m wide, 2.60 m for
## reefers; mirrors and lamps not counted).
func _sizes() -> Array:
	var bad: Array = []
	for kind in Trailer.Kind.values():
		var t := Trailer.new()
		t.setup(kind, Color(0.8, 0.8, 0.8), 20000.0)
		add_child(t)                      # the trailer builds its meshes in _ready
		t.freeze = true
		var lo := INF
		var hi := -INF
		var wmax := 0.0
		for mi in t.find_children("*", "MeshInstance3D", true, false):
			var xf := Transform3D()
			var n: Node = mi
			while n != t:
				xf = (n as Node3D).transform * xf
				n = n.get_parent()
			var bb: AABB = xf * (mi as MeshInstance3D).get_aabb()
			bb.position.y += t.com_offset.y        # trailer frame: y = 0 on the road
			if bb.get_volume() < 0.02:
				continue                           # lamps and markers don't count
			lo = minf(lo, bb.position.y)
			hi = maxf(hi, bb.end.y)
			var w2 := maxf(absf(bb.position.x), absf(bb.end.x)) * 2.0
			wmax = maxf(wmax, w2)
		var limit_w := 2.60 if kind == Trailer.Kind.REEFER else 2.55
		var name: String = Trailer.Kind.keys()[kind]
		print("trailer %-9s height %.2f m (max 4.00), width %.2f m (max %.2f)" % [name, hi, wmax, limit_w])
		if hi > 4.0 + 0.005:
			bad.append("%s %.2f m high" % [name, hi])
		if wmax > limit_w + 0.025:              # thin trim strips may stand 1 cm proud
			bad.append("%s %.2f m wide" % [name, wmax])
		t.free()
	return bad


func _yaw() -> float:
	return atan2(truck.global_basis.z.x, truck.global_basis.z.z)


## Instantaneous centre of the turn: on the rear axle line, R = wheelbase / tan(steer) to the left.
func _centre() -> Vector3:
	var st := truck.steer_angle
	var r := truck.wheelbase / tan(maxf(absf(st), 0.01))
	return truck.global_transform * Vector3(r * signf(st), 0.0, truck.rear_axle_z)


func _flat(a: Vector3, b: Vector3) -> float:
	return Vector2(a.x - b.x, a.z - b.z).length()


func _physics_process(delta: float) -> void:
	if truck == null:
		return
	t += delta
	phase_t += delta
	var inp := truck.input
	inp.steer_direct = true
	inp.shift_up = false
	inp.shift_down = false
	inp.engine_toggle = false
	# speed hold
	var err := SPEED - truck.speed_kmh
	inp.throttle = clampf(err * 0.25, 0.0, 0.6) if phase != "settle" and phase != "hitch" else 0.0
	inp.brake = 0.0 if phase != "settle" and phase != "hitch" else 1.0
	if err < -1.5:
		inp.brake = 0.3
	var y := _yaw()
	if phase_t > 0.1:
		yaw_acc += absf(wrapf(y - last_yaw, -PI, PI))
	last_yaw = y
	match phase:
		"settle":
			inp.steer = 1.0
			if phase_t > 2.0:
				_next("lock")
		"lock":
			# tractor alone, full lock: one full circle, outer front corner radius
			inp.steer = 1.0
			if yaw_acc > PI * 0.5:
				var c := _centre()
				lock_outer = maxf(lock_outer, _flat(truck.global_transform * Vector3(-TRUCK_HALF_W, 0, TRUCK_FRONT), c))
			if yaw_acc > TAU + PI * 0.5:
				_next("hitch")
		"hitch":
			inp.steer = 0.0
			if phase_t > 1.5 and trailer == null:
				_hitch()
			if phase_t > 4.0:
				_next("ring")
		"ring":
			# outer front corner on the 12.5 m circle. Start from the geometry, then each lap fit
			# the real circle (tyres slip a little) and correct the steering for the next lap.
			if ring_r == 0.0:
				var f := TRUCK_FRONT - truck.rear_axle_z
				ring_r = sqrt(OUTER * OUTER - f * f) - TRUCK_HALF_W
			inp.steer = clampf(atan(truck.wheelbase / ring_r) / Truck.MAX_LOCK, -1.0, 1.0)
			if yaw_acc > TAU * 0.75:          # the trailer has wound into the turn
				lap_axle.append(truck.global_transform * Vector3(0, 0, truck.rear_axle_z))
				lap_front.append(truck.global_transform * Vector3(-TRUCK_HALF_W, 0, TRUCK_FRONT))
				var tf := trailer.frame()
				var inner_pts: Array = []
				var z := Trailer.FRONT
				while z >= Trailer.FRONT - Trailer.LENGTH - 0.01:
					inner_pts.append(tf * Vector3(Trailer.WIDTH / 2, 0, z))
					z -= 0.5
				inner_pts.append(truck.global_transform * Vector3(TRUCK_HALF_W, 0, TRUCK_REAR))
				lap_inner.append(inner_pts)
				if yaw_acc > TAU * 0.75 + TAU * (laps + 1):
					_lap_done()
			if fmod(phase_t, 5.0) < delta:
				var hy := rad_to_deg(wrapf(atan2(trailer.global_basis.z.x, trailer.global_basis.z.z) - y, -PI, PI))
				print("t=%5.1f %4.1f km/h  turned %4.0f deg  articulation %6.1f  steer %.1f deg" % [t, truck.speed_kmh, rad_to_deg(yaw_acc), hy, rad_to_deg(truck.steer_angle)])
	if t > 600.0:
		fails.append("timeout in phase " + phase)
		_finish()


## Least-squares circle through points (x/z plane): centre.
func _fit(pts: Array) -> Vector3:
	var n := float(pts.size())
	var mx := 0.0
	var mz := 0.0
	for p in pts:
		mx += p.x
		mz += p.z
	mx /= n
	mz /= n
	var suu := 0.0; var svv := 0.0; var suv := 0.0; var suuu := 0.0; var svvv := 0.0; var suvv := 0.0; var svuu := 0.0
	for p in pts:
		var u: float = p.x - mx
		var v: float = p.z - mz
		suu += u * u; svv += v * v; suv += u * v
		suuu += u * u * u; svvv += v * v * v; suvv += u * v * v; svuu += v * u * u
	var a := 0.5 * (suuu + suvv)
	var b := 0.5 * (svvv + svuu)
	var det := suu * svv - suv * suv
	var uc := (a * svv - b * suv) / det
	var vc := (b * suu - a * suv) / det
	return Vector3(mx + uc, 0.0, mz + vc)


func _lap_done() -> void:
	var c := _fit(lap_axle)
	var outer := 0.0
	for p in lap_front:
		outer = maxf(outer, _flat(p, c))
	var inner := INF
	for pts in lap_inner:
		for p in pts:
			inner = minf(inner, _flat(p, c))
	laps += 1
	print("lap %d: rear axle radius %.2f m (steered for %.2f)  outer %.2f m  inner %.2f m" % [laps, _flat(lap_axle[0], c), ring_r, outer, inner])
	max_outer = outer
	min_inner = inner
	lap_axle.clear()
	lap_front.clear()
	lap_inner.clear()
	if absf(outer - OUTER) < 0.15 or laps >= 2:
		_finish()
		return
	ring_r = maxf(ring_r + (OUTER - outer), 3.0)


func _next(p: String) -> void:
	phase = p
	phase_t = 0.0
	yaw_acc = 0.0


func _hitch() -> void:
	trailer = Trailer.new()
	trailer.setup(Trailer.Kind.BOX, Color(0.8, 0.8, 0.8), 20000.0)
	main.add_child(trailer)
	var b := truck.global_basis
	var fw := truck.global_transform * JobManager.FIFTH_WHEEL
	trailer.set_frame(Transform3D(b, fw - b * Vector3(0.0, Trailer.KINGPIN_Y, 0.0) + b.y * 0.05))
	trailer.set_coupled(truck)
	# same coupling as JobManager.couple (no job manager on the test polder)
	var j := Generic6DOFJoint3D.new()
	main.add_child(j)
	j.global_transform = Transform3D(b, fw)
	for axis in ["x", "y", "z"]:
		var lim: float = {"x": 0.35, "y": PI, "z": 0.12}[axis]
		j.call("set_flag_" + axis, Generic6DOFJoint3D.FLAG_ENABLE_ANGULAR_LIMIT, axis != "y")
		j.call("set_param_" + axis, Generic6DOFJoint3D.PARAM_ANGULAR_LOWER_LIMIT, -lim)
		j.call("set_param_" + axis, Generic6DOFJoint3D.PARAM_ANGULAR_UPPER_LIMIT, lim)
	j.node_a = j.get_path_to(truck)
	j.node_b = j.get_path_to(trailer)
	truck.set_fifth_wheel_load(trailer.mass * clampf(1.0 - trailer.com_offset.z / Trailer.AXLES_Z[1], 0.0, 1.0))


func _finish() -> void:
	set_physics_process(false)
	print("tractor alone, full lock: outer corner radius %.2f m (max %.1f)" % [lock_outer, OUTER])
	print("combination on the %.1f m ring: outer %.2f m, inner %.2f m (min %.1f)" % [OUTER, max_outer, min_inner, INNER])
	var length := TRUCK_FRONT - JobManager.FIFTH_WHEEL.z + (Trailer.LENGTH - Trailer.FRONT)
	print("sizes: trailer %.2f x %.2f m, combination length %.2f m (max 16.5), kingpin -> middle axle %.2f m" % [Trailer.LENGTH, Trailer.WIDTH, length, -Trailer.AXLES_Z[1]])
	if lock_outer > OUTER:
		fails.append("tractor needs %.2f m at full lock" % lock_outer)
	if max_outer > OUTER + 0.3:
		fails.append("swept outside the ring: %.2f m" % max_outer)
	if min_inner < INNER:
		fails.append("trailer cuts inside the ring: %.2f m < %.1f m" % [min_inner, INNER])
	fails.append_array(_sizes())
	if length > 16.5 + 0.01:
		fails.append("combination %.2f m > 16.5 m" % length)
	print("RESULT ok" if fails.is_empty() else "RESULT FAIL " + "; ".join(fails))
	get_tree().quit(0 if fails.is_empty() else 1)
