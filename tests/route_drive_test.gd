extends Node
## Drives the truck along a recorded route with a simple autopilot (pure pursuit
## steering + speed control) and checks it follows the expected heights.
##   godot --headless --path . --fixed-fps 60 res://tests/route_drive_test.tscn -- <route> [speed_kmh]
## Routes live in tests/data/routes.json as [[E, N, height], ...] in RD metres.

var main: Node3D
var route: Array = []
var target_speed := 70.0
var t := 0.0
var idx := 0
var max_err := 0.0
var max_h := -99.0
var min_h := 99.0
var off_route := 0.0
var _next_log := 0.0


func _ready() -> void:
	var args := OS.get_cmdline_user_args()
	var route_name: String = args[0] if args.size() > 0 else "botlektunnel"
	if args.size() > 1:
		target_speed = float(args[1])
	route = JSON.parse_string(FileAccess.get_file_as_string("res://tests/data/routes.json"))[route_name]
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	var map: MapStreamer = main.map
	var p0: Array = route[0]
	var p1: Array = route[3]
	map.set_origin(p0[0], p0[1])
	for tile in map._tiles.values():
		tile.queue_free()
	map._tiles.clear()
	var dir := Vector3(p1[0] - p0[0], 0.0, -(p1[1] - p0[1])).normalized()
	main.truck.global_transform = Transform3D(Basis.looking_at(-dir, Vector3.UP), map.rd_to_local(p0[0], p0[1], p0[2] + 0.8))
	main.truck.reset_physics_interpolation()
	map.load_around_now()
	print("route %s: %d points, target %d km/h" % [route_name, route.size(), target_speed])


func _local(i: int) -> Vector3:
	var p: Array = route[i]
	return main.map.rd_to_local(p[0], p[1], p[2])


func _physics_process(delta: float) -> void:
	t += delta
	var truck: Truck = main.truck
	var pos := truck.global_position
	# advance along the route
	while idx < route.size() - 2 and Vector2(_local(idx + 1).x - pos.x, _local(idx + 1).z - pos.z).length() < Vector2(_local(idx).x - pos.x, _local(idx).z - pos.z).length():
		idx += 1
	if idx >= route.size() - 3:
		_finish("reached end")
		return
	var here := _local(idx)
	var err := Vector2(here.x - pos.x, here.z - pos.z).length()
	var dz := pos.y - here.y
	if t > 3.0:
		max_err = maxf(max_err, err)
		max_h = maxf(max_h, pos.y + main.map.origin_n * 0.0)
		min_h = minf(min_h, pos.y)
		if absf(dz) > 2.5:
			off_route += delta
	# speed limited by the sharpest curve in the next 80 m (lateral accel <= 3 m/s²)
	var v_curve := target_speed
	var k := idx
	while k < route.size() - 3 and Vector2(_local(k).x - pos.x, _local(k).z - pos.z).length() < 80.0:
		var a0 := _local(k)
		var a1 := _local(k + 1)
		var a2 := _local(k + 2)
		var h1 := atan2(a1.x - a0.x, a1.z - a0.z)
		var h2 := atan2(a2.x - a1.x, a2.z - a1.z)
		var dh := absf(wrapf(h2 - h1, -PI, PI))
		var seg := Vector2(a2.x - a1.x, a2.z - a1.z).length()
		if dh > 0.001:
			v_curve = minf(v_curve, sqrt(3.0 * seg / dh) * 3.6)
		k += 1
	var v_target := maxf(25.0, v_curve)
	# pure pursuit on a look-ahead point + cross-track correction
	var look := 10.0 + absf(truck.speed_kmh) * 0.18
	var j := idx
	while j < route.size() - 1 and Vector2(_local(j).x - pos.x, _local(j).z - pos.z).length() < look:
		j += 1
	var tgt := _local(j)
	var fwd := truck.global_basis.z
	var to := (tgt - pos)
	to.y = 0.0
	var ang := atan2(fwd.cross(to.normalized()).y, fwd.dot(to.normalized()))
	var steer := clampf(ang * 3.0, -1.0, 1.0)
	_release()
	if steer > 0.0:
		Input.action_press("steer_left", steer)
	elif steer < 0.0:
		Input.action_press("steer_right", -steer)
	if truck.speed_kmh < v_target - 2.0:
		Input.action_press("throttle")
	elif truck.speed_kmh > v_target + 3.0:
		Input.action_press("brake", clampf((truck.speed_kmh - v_target) / 15.0, 0.2, 1.0))
	if t >= _next_log:
		_next_log += 4.0
		print("t=%4.0f %5.1f km/h  y=%6.2f (route %6.2f)  lateral err %4.1f m  up=%.3f" % [t, truck.speed_kmh, pos.y, here.y, err, truck.global_basis.y.y])
	if t > (240.0 if OS.get_cmdline_user_args().size() < 3 else float(OS.get_cmdline_user_args()[2])):
		_finish("timeout")


func _release() -> void:
	for a in ["throttle", "brake", "steer_left", "steer_right"]:
		Input.action_release(a)


func _finish(why: String) -> void:
	_release()
	var rd: Array = main.map.local_to_rd_precise(main.truck.global_position)
	print("final RD %.1f, %.1f" % [rd[0], rd[1]])
	print("RESULT %s: t=%.0fs  max lateral err %.1f m, y range %.2f..%.2f, time off expected height %.1fs" % [why, t, max_err, min_h, max_h, off_route])
	get_tree().quit()
