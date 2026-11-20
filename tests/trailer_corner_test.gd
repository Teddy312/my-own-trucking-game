extends Node
## Trailer cornering: a loaded trailer behind the truck on the test polder, driven through
## steady turns at a few speeds. Measures how much the trailer's middle axle slides sideways
## (a trailer on real tyres tracks behind the kingpin with a small slip angle). Fails if the
## trailer slides more than 2 deg on average in the normal turns or the rig can't hold speed.
##   godot --headless --path . --fixed-fps 60 res://tests/trailer_corner_test.tscn -- --test-world [tonnes]
var main: Node3D
var t := 0.0
var trailer: Trailer
var fails: Array = []
# phases: [until t, target km/h, steer (+ = left), label]
var phases := [
	[4.0, 0.0, 0.0, "settle"],
	[18.0, 15.0, 0.0, "accelerate"],
	[24.0, 12.0, 1.0, "full lock 12"],
	[42.0, 25.0, 0.0, "straight"],
	[58.0, 25.0, 0.5, "half lock 25"],
	[66.0, 40.0, 0.0, "straight 40"],
	[82.0, 40.0, -0.25, "quarter right 40"],
	[94.0, 60.0, 0.0, "straight 60"],
	[110.0, 60.0, 0.12, "lane bend 60"],
]
var stats := {}


func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	Settings.set_value("gearbox", "automated", false)


func _physics_process(delta: float) -> void:
	t += delta
	var truck: Truck = main.truck
	if trailer == null and t > 1.0:
		var tonnes := 20.0
		for a in OS.get_cmdline_user_args():
			if a.is_valid_float():
				tonnes = float(a)
		trailer = Trailer.new()
		trailer.setup(Trailer.Kind.BOX, Color(0.8, 0.8, 0.8), tonnes * 1000.0)
		main.add_child(trailer)
		var b := truck.global_basis
		var fw := truck.global_transform * JobManager.FIFTH_WHEEL
		trailer.set_frame(Transform3D(b, fw - b * Vector3(0.0, Trailer.KINGPIN_Y, 0.0) + b.y * 0.05))
		trailer.set_coupled(truck)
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
	for a in ["throttle", "brake", "steer_left", "steer_right"]:
		Input.action_release(a)
	var ph: Array = []
	for p in phases:
		if t < p[0]:
			ph = p
			break
	if ph.is_empty():
		_finish()
		return
	var err: float = ph[1] - truck.speed_kmh
	if ph[1] > 0.0 and err > 0.0:
		Input.action_press("throttle", clampf(err * 0.15, 0.05, 1.0))
	elif err < -2.0:
		Input.action_press("brake", clampf(-err * 0.05, 0.0, 0.5))
	if ph[2] > 0.0:
		Input.action_press("steer_left", ph[2])
	elif ph[2] < 0.0:
		Input.action_press("steer_right", -ph[2])
	if trailer == null or t < 3.0:
		return
	# sideways speed at the trailer's middle axle and the truck's rear axle
	var mid := trailer.frame() * Vector3(0, 0.5, Trailer.AXLES_Z[1])
	var vt := trailer.linear_velocity + trailer.angular_velocity.cross(mid - trailer.global_position)
	var lat_t := absf(vt.dot(trailer.global_basis.x))
	var fwd_t := absf(vt.dot(trailer.global_basis.z))
	var rear := truck.global_transform * Vector3(0, 0.5, -1.9)
	var vr := truck.linear_velocity + truck.angular_velocity.cross(rear - truck.global_transform * truck.center_of_mass)
	var lat_r := absf(vr.dot(truck.global_basis.x))
	var slip := rad_to_deg(atan2(lat_t, maxf(fwd_t, 0.5)))
	var label: String = ph[3]
	if not stats.has(label):
		stats[label] = {"g": 0.0, "n": 0, "slip": 0.0, "max_slip": 0.0, "lat": 0.0, "lat_r": 0.0, "kmh": 0.0, "skid": 1.0}
	var s: Dictionary = stats[label]
	s.n += 1
	s.slip += slip
	s.max_slip = maxf(s.max_slip, slip)
	s.lat += lat_t
	s.lat_r += lat_r
	s.kmh += truck.speed_kmh
	s.g += absf(truck.linear_velocity.length() * truck.angular_velocity.y) / 9.81
	for c in trailer.get_children():
		if c is VehicleWheel3D:
			s.skid = minf(s.skid, (c as VehicleWheel3D).get_skidinfo())
	if fmod(t, 2.0) < delta:
		var hy := rad_to_deg(atan2(trailer.global_basis.z.x, trailer.global_basis.z.z) - atan2(truck.global_basis.z.x, truck.global_basis.z.z))
		print("t=%4.1f %-20s %5.1f km/h  trailer axle slip %5.2f deg (lat %.2f m/s)  truck rear lat %.2f m/s  articulation %6.1f" % [t, label, truck.speed_kmh, slip, lat_t, lat_r, wrapf(hy, -180, 180)])


func _finish() -> void:
	for label in stats:
		var s: Dictionary = stats[label]
		var n := float(s.n)
		print("%-18s %4.2f g  avg %5.1f km/h  trailer slip avg %5.2f max %5.2f deg  lat %.2f m/s  truck rear lat %.2f m/s  min skidinfo %.2f" % [label, s.g / n, s.kmh / n, s.slip / n, s.max_slip, s.lat / n, s.lat_r / n, s.skid])
	for label in ["half lock 25", "quarter right 40", "lane bend 60"]:
		var s: Dictionary = stats.get(label, {"n": 0})
		if s.n == 0:
			fails.append(label + " not reached")
			continue
		if s.slip / s.n > 2.0:
			fails.append("%s: trailer slides (%.1f deg)" % [label, s.slip / s.n])
	var q: Dictionary = stats.get("quarter right 40", {"n": 1, "kmh": 0.0})
	if q.kmh / q.n < 34.0:
		fails.append("can't hold 40 km/h in a gentle bend (%.0f)" % (q.kmh / q.n))
	print("RESULT ok" if fails.is_empty() else "RESULT FAIL " + "; ".join(fails))
	get_tree().quit(0 if fails.is_empty() else 1)
