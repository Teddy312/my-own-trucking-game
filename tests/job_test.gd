extends Node
## Job flow + trailer physics, headless:
##   godot --headless --path . --fixed-fps 60 res://tests/job_test.tscn
## Loads a trailer behind the truck at the spawn (A15), drives the GPS route with the
## trailer (autopilot), brakes hard, then teleports to the destination beacon and delivers.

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


func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	jobs = main.jobs
	money0 = jobs.money
	jobs.job = jobs.offers[0]
	print("job: ", jobs.describe(jobs.job))
	jobs.state = JobManager.State.TO_PICKUP
	jobs._spawn_trailer()
	jobs.state = JobManager.State.TO_DELIVERY
	var dst := jobs.company(jobs.job.to)
	main.nav.set_destination(float(dst.e), float(dst.n), dst.name)
	route = main.nav.path_grid(5.0)
	print("trailer %s, %.0f kg; route %.1f km" % [Trailer.Kind.keys()[jobs.trailer.kind], jobs.trailer.mass, main.nav.remaining_m() / 1000.0])


func _local(i: int) -> Vector3:
	var p: Array = route[i]
	return main.map.grid_to_local(p[0], p[1], p[2])


func _physics_process(delta: float) -> void:
	t += delta
	_phase_t += delta
	var truck: Truck = main.truck
	var tr: Trailer = jobs.trailer
	_release()
	if tr:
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
				phase = "deliver"
				_phase_t = 0.0
				_teleport_to_destination()
		"deliver":
			if _phase_t > 4.0:
				jobs.use()
				var ok := jobs.state == JobManager.State.IDLE and jobs.money > money0
				print("RESULT %s: money %d -> %d, max trailer angle %.1f°, max kingpin gap %.2f m, min up %.3f, damage %.2f" % [
					"delivered" if ok else "FAILED", money0, jobs.money, max_angle, max_gap, min_up, main.truck.damage.total()])
				# don't keep the test's earnings
				jobs.money = money0
				jobs.jobs_done -= 1 if ok else 0
				jobs._save()
				get_tree().quit(0 if ok else 1)


func _teleport_to_destination() -> void:
	var dst := jobs.company(jobs.job.to)
	var g := jobs.graph
	var sp: Dictionary = dst.spot
	var sh := g.shape(sp.ref)
	var dir := Vector2(sh[sh.size() - 1].x - sh[0].x, sh[sh.size() - 1].y - sh[0].y).normalized()
	var p: Vector3 = sp.pos
	var e := p.x + g.base_e
	var n := p.y + g.base_n
	main.map.set_origin(e, n)
	for tile in main.map._tiles.values():
		tile.queue_free()
	main.map._tiles.clear()
	var fwd := Vector3(dir.x, 0.0, -dir.y)
	main.truck.global_transform = Transform3D(Basis.looking_at(-fwd, Vector3.UP), main.map.grid_to_local(e, n, p.z + 0.7))
	main.truck.linear_velocity = Vector3.ZERO
	main.truck.reset_physics_interpolation()
	main.map.load_around_now()
	jobs.on_truck_reset()
	print("teleported to %s" % dst.name)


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
