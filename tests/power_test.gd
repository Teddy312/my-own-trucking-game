extends Node
## Truck power check on the test polder: full throttle from standstill with the automated gearbox, solo or
## with a loaded trailer, optionally on a simulated grade (gravity tilted backwards along the heading).
## Prints the times to 30 / 50 / 80 km/h and, on a grade, whether the rig pulls away.
##   godot --headless --path . --fixed-fps 60 res://tests/power_test.tscn -- --test-world [tonnes=0] [grade=0]
## Reference (real 400-530 hp tractors): solo 0-80 km/h ~15-20 s; 40 t combination 0-80 ~40-60 s;
## startability of a 40 t combination >= 12 % (EU spec sheets).
var main: Node3D
var t := 0.0
var trailer: Trailer
var tonnes := 0.0
var grade := 0.0
var marks := {}
var started := -1.0
var fails: Array = []


func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	Settings.set_value("gearbox", "automated", false)
	for a in OS.get_cmdline_user_args():
		if a.begins_with("tonnes="):
			tonnes = float(a.substr(7))
		elif a.begins_with("grade="):
			grade = float(a.substr(6))


func _couple() -> void:
	var truck: Truck = main.truck
	trailer = Trailer.new()
	trailer.setup(Trailer.Kind.BOX, Color(0.8, 0.8, 0.8), maxf(0.0, tonnes * 1000.0 - main.truck.mass - Trailer.EMPTY_MASS))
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


func _physics_process(delta: float) -> void:
	t += delta
	var truck: Truck = main.truck
	if t > 0.8 and trailer == null and tonnes > 0.0:
		_couple()
	if t > 1.5 and grade != 0.0 and started < 0.0:
		# a grade = gravity tilted backwards along the truck's heading
		var fwd := truck.global_basis.z
		fwd.y = 0.0
		fwd = fwd.normalized()
		var a := atan(grade / 100.0)
		var g := (Vector3.DOWN * cos(a) - fwd * sin(a)).normalized()
		PhysicsServer3D.area_set_param(get_viewport().world_3d.space, PhysicsServer3D.AREA_PARAM_GRAVITY_VECTOR, g)
	Input.action_release("throttle")
	if t < 3.0:
		Input.action_press("brake", 1.0)
		return
	Input.action_release("brake")
	if started < 0.0:
		started = t
	Input.action_press("throttle", 1.0)
	var el := t - started
	var v := truck.speed_kmh
	for k in [10, 30, 50, 80]:
		if v >= k - 1.0 and not marks.has(k):
			marks[k] = el
	if (marks.has(79) or marks.has(80)) or el > (40.0 if grade != 0.0 else 120.0):
		_finish(el)


func _finish(el: float) -> void:
	var truck: Truck = main.truck
	var mass := truck.mass + (trailer.mass if trailer else 0.0)
	var s := "POWER %.1f t, grade %.1f %%: " % [mass / 1000.0, grade]
	for k in [10, 30, 50, 80]:
		s += "0-%d %s  " % [k, ("%.1f s" % marks[k]) if marks.has(k) else "-"]
	s += "(%.0f s, %.0f km/h, gear %s)" % [el, truck.speed_kmh, truck.drivetrain.gear_label()]
	print(s)
	if grade != 0.0 and not marks.has(10):
		fails.append("doesn't pull away on %.0f %%" % grade)
	print("RESULT ", "ok" if fails.is_empty() else "FAIL " + ", ".join(fails))
	get_tree().quit()
