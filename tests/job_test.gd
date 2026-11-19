extends Node
## Job flow + trailer physics, headless:
##   godot --headless --path . --fixed-fps 60 res://tests/job_test.tscn
## Couples a trailer at the spawn (A15), drives the GPS route with it (autopilot), brakes hard,
## then: drops it into the delivery dock and delivers (hard parking), couples a waiting trailer
## at a pickup yard, delivers with "ask on arrival" -> skip, and starts a job hitched.

var main: Node3D
var jobs: JobManager
var t := 0.0
var phase := "drive"
var route: Array = []
var idx := 0
var money0 := 0
var max_angle := 0.0
var max_gap := 0.0
var min_up := 1.0
var _next_log := 0.0
var _phase_t := 0.0
var results: Array = []
var fails: Array[String] = []


func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	jobs = main.jobs
	Settings.set_value("parking", "hard", false)
	money0 = jobs.money
	jobs.delivered.connect(func(r: Dictionary) -> void: results.append(r))
	var seed_arg := OS.get_cmdline_user_args()
	jobs._rng.seed = int(seed_arg[0]) if seed_arg.size() > 0 else 7
	jobs.make_offers()
	jobs.accept(0)
	print("job: ", jobs.describe(jobs.job), "   yards: ", jobs.has_yards())
	var t0 := jobs._make_trailer()
	main.add_child(t0)
	jobs._place_behind_truck(t0)
	jobs.couple(t0)
	jobs._go_deliver()
	route = main.nav.path_grid(5.0)
	print("trailer %s, %.0f kg; route %.1f km" % [Trailer.Kind.keys()[jobs.trailer.kind], jobs.trailer.mass, main.nav.remaining_m() / 1000.0])


func _check(ok: bool, what: String) -> void:
	print("   %s %s" % ["ok  " if ok else "FAIL", what])
	if not ok:
		fails.append(what)


func _local(i: int) -> Vector3:
	var p: Array = route[i]
	return main.map.grid_to_local(p[0], p[1], p[2])


## Truck pose that puts a coupled trailer exactly at trailer pose `tp`, the fifth wheel `ahead` m
## in front of the kingpin.
func _truck_for_trailer(tp: Transform3D, ahead := 0.0) -> Transform3D:
	return Transform3D(tp.basis, tp.origin + tp.basis * Vector3(0.0, 0.6, -JobManager.FIFTH_WHEEL.z + ahead))


## Recentre on a yard, put the truck at a pose there (computed after recentring) and load tiles.
func _go_near(yd: Yard, pose: Callable) -> void:
	var g := yd.grid_of(0.0, 20.0)
	main.map.recentre(g.x, g.y)
	yd.place(main.map)
	_place_truck(pose.call())
	main.map.load_around_now()


func _place_truck(tf: Transform3D) -> void:
	var truck: Truck = main.truck
	truck.global_transform = tf
	truck.linear_velocity = Vector3.ZERO
	truck.angular_velocity = Vector3.ZERO
	truck.reset_physics_interpolation()


func _physics_process(delta: float) -> void:
	t += delta
	_phase_t += delta
	var truck: Truck = main.truck
	var tr: Trailer = jobs.trailer
	_release()
	if tr and phase == "drive":
		var yaw := wrapf(atan2(tr.global_basis.z.x, tr.global_basis.z.z) - atan2(truck.global_basis.z.x, truck.global_basis.z.z), -PI, PI)
		max_angle = maxf(max_angle, absf(rad_to_deg(yaw)))
		var gap := (truck.global_transform * JobManager.FIFTH_WHEEL).distance_to(tr.kingpin_global())
		max_gap = maxf(max_gap, gap)
		min_up = minf(min_up, minf(truck.global_basis.y.y, tr.global_basis.y.y))
		if t >= _next_log:
			_next_log += 5.0
			print("t=%5.1f %-6s %5.1f km/h  trailer angle %5.1f°  kingpin gap %.2f m  pitch %.1f°/%.1f°  y %.1f" % [
				t, phase, truck.speed_kmh, rad_to_deg(yaw), gap, rad_to_deg(asin(truck.global_basis.z.y)), rad_to_deg(asin(tr.global_basis.z.y)), truck.global_position.y])
	match phase:
		"drive":
			_autopilot(truck, 80.0)
			if _phase_t > 100.0 or idx >= route.size() - 5:
				phase = "brake"
				_phase_t = 0.0
		"brake":
			Input.action_press("brake")
			if _phase_t > 8.0:
				_check(max_gap < 0.2 and min_up > 0.95, "drive: trailer stays coupled and upright (gap %.2f m, angle %.1f°, up %.3f)" % [max_gap, max_angle, min_up])
				if not jobs.has_yards():
					print("RESULT FAILED map has no yards")
					get_tree().quit(1)
					return
				# drop the trailer straight into the delivery dock
				var yd := jobs.yard_of(jobs.job.to)
				_go_near(yd, func() -> Transform3D: return _truck_for_trailer(yd.bay_transform(int(jobs.job.delivery_bay))))
				jobs.on_truck_reset()
				phase = "dock"
				_phase_t = 0.0
		"dock":
			Input.action_press("brake")
			if _phase_t > 4.0 - delta * 0.5 and _phase_t <= 4.0 + delta * 0.5:
				var yd0 := jobs.yard_of(jobs.job.to)
				var lt := yd0.global_transform.affine_inverse() * jobs.trailer.global_transform
				var lk := yd0.global_transform.affine_inverse() * truck.global_transform
				print("   dock t=%.1f trailer local %s yaw %.1f  truck local %s yaw %.1f" % [_phase_t, lt.origin, rad_to_deg(atan2(lt.basis.z.x, lt.basis.z.z)), lk.origin, rad_to_deg(atan2(lk.basis.z.x, lk.basis.z.z))])
			if _phase_t > 4.0:
				var yd := jobs.yard_of(jobs.job.to)
				print("   ", yd.check_parking(jobs.trailer, "hard", int(jobs.job.delivery_bay)).text)
				jobs.use()
				_check(results.size() == 1 and results[0].parking == "hard", "delivered at the dock (hard parking)")
				if results.size() == 1:
					print("   result: ", results[0])
				# pickup: the trailer waits at a dock, reverse under it and couple
				jobs.accept(0)
				var yp := jobs.yard_of(jobs.job.from)
				_go_near(yp, yp.start_transform)
				phase = "pickup"
				_phase_t = 0.0
		"pickup":
			Input.action_press("brake")
			if _phase_t > 0.5 and _phase_t < 0.52 and jobs.waiting:
				_place_truck(_truck_for_trailer(jobs.waiting.global_transform, 0.7))
			if _phase_t > 4.0:
				_check(jobs.waiting != null, "pickup trailer waits at the yard")
				jobs.use()
				_check(jobs.trailer != null and jobs.state == JobManager.State.TO_DELIVERY, "coupled the waiting trailer")
				# ask-on-arrival: drive into the delivery yard, choose 3 = skip
				jobs.job.park_mode = "ask"
				var yd := jobs.yard_of(jobs.job.to)
				_go_near(yd, yd.start_transform)
				jobs.on_truck_reset()
				phase = "ask"
				_phase_t = 0.0
		"ask":
			Input.action_press("brake")
			if _phase_t > 3.0:
				_check(jobs._asking, "asked how to park on arrival")
				jobs.choose_parking(3)
				_check(results.size() == 2 and results[1].parking == "skipped", "skip parking delivers")
				jobs.accept(0, true)
				_check(jobs.trailer != null and jobs.state == JobManager.State.TO_DELIVERY, "start hitched at the pickup yard")
				phase = "hitched"
				_phase_t = 0.0
		"hitched":
			if _phase_t > 4.0:
				var up := truck.global_basis.y.y
				_check(up > 0.98 and absf(truck.speed_kmh) < 2.0 and jobs.trailer.global_basis.y.y > 0.98, "hitched start stands still in the yard (up %.3f)" % up)
				jobs.cancel()
				print("RESULT %s: money %d -> %d, max trailer angle %.1f°, max kingpin gap %.2f m, min up %.3f, damage %.2f" % [
					"delivered" if fails.is_empty() else "FAILED " + "; ".join(fails), money0, jobs.money, max_angle, max_gap, min_up, main.truck.damage.total()])
				# don't keep the test's earnings
				jobs.money = money0
				jobs.jobs_done -= results.size()
				jobs._save()
				get_tree().quit(0 if fails.is_empty() else 1)


func _autopilot(truck: Truck, target_speed: float) -> void:
	var pos := truck.global_position
	while idx < route.size() - 2 and Vector2(_local(idx + 1).x - pos.x, _local(idx + 1).z - pos.z).length() < Vector2(_local(idx).x - pos.x, _local(idx).z - pos.z).length():
		idx += 1
	var v_curve := target_speed
	var k := idx
	while k < route.size() - 3 and Vector2(_local(k).x - pos.x, _local(k).z - pos.z).length() < 100.0:
		var a0 := _local(k)
		var a1 := _local(k + 1)
		var a2 := _local(k + 2)
		var dh := absf(wrapf(atan2(a2.x - a1.x, a2.z - a1.z) - atan2(a1.x - a0.x, a1.z - a0.z), -PI, PI))
		var seg := Vector2(a2.x - a1.x, a2.z - a1.z).length()
		if dh > 0.001:
			v_curve = minf(v_curve, sqrt(2.5 * seg / dh) * 3.6)
		k += 1
	var v_target := maxf(15.0, v_curve)
	var look := 10.0 + absf(truck.speed_kmh) * 0.18
	var j := idx
	while j < route.size() - 1 and Vector2(_local(j).x - pos.x, _local(j).z - pos.z).length() < look:
		j += 1
	var to := _local(j) - pos
	to.y = 0.0
	var fwd := truck.global_basis.z
	var ang := atan2(fwd.cross(to.normalized()).y, fwd.dot(to.normalized()))
	var steer := clampf(ang * 3.0, -1.0, 1.0)
	if steer > 0.0:
		Input.action_press("steer_left", steer)
	elif steer < 0.0:
		Input.action_press("steer_right", -steer)
	if truck.speed_kmh < v_target - 2.0:
		Input.action_press("throttle")
	elif truck.speed_kmh > v_target + 3.0:
		Input.action_press("brake", clampf((truck.speed_kmh - v_target) / 15.0, 0.2, 1.0))


func _release() -> void:
	for a in ["throttle", "brake", "steer_left", "steer_right"]:
		Input.action_release(a)
