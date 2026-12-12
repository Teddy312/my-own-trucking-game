extends Node
## Traffic lights: parks the camera/truck above a signalled intersection with AI traffic on and checks
## that vehicles stop at red, drive on green and never cross a stop line well into a red.
##   godot --headless --path . --fixed-fps 60 res://tests/lights_test.tscn [-- junction_id] [seconds=150]
var main: Node3D
var t := 0.0
var fails: Array[String] = []
var lights: TrafficLights
var ji := -1
var secs := 150.0
var front := {}          # vehicle id -> [ref, front s] last tick
var n_green := 0
var n_amber := 0
var n_red := 0
var max_wait := 0
var started := false
var last_pos := {}
var n_turn_ticks := 0
var max_jump := 0.0


func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	for a in OS.get_cmdline_user_args():
		if a.begins_with("seconds="):
			secs = float(a.substr(8))
		elif a.is_valid_int():
			ji = int(a)


func _check(ok: bool, what: String) -> void:
	print("   %s %s" % ["ok  " if ok else "FAIL", what])
	if not ok:
		fails.append(what)


func _start() -> void:
	lights = main.lights
	if lights == null:
		print("RESULT FAIL no signals file for this map")
		get_tree().quit(1)
		return
	# busiest intersection: most approaches matched to the road graph (or the one asked for)
	if ji < 0:
		var best := -1
		var counts := {}
		for r in lights._stops:
			for st: Array in lights._stops[r]:
				counts[int(st[1])] = int(counts.get(int(st[1]), 0)) + 1
		for j in counts:
			if counts[j] > best and lights.junctions[j].phases.size() >= 2:
				best = counts[j]
				ji = j
	var j: Dictionary = lights.junctions[ji]
	var p: Vector2 = j.p
	print("junction %d at E %.0f N %.0f: %d approaches, %d phases, cycle %.0f s" % [ji, p.x, p.y, j.apps.size(), j.phases.size(), j.cycle])
	var map: MapStreamer = main.map
	map.recentre(p.x, p.y)
	var truck: Truck = main.truck
	truck.freeze = true
	truck.global_transform = Transform3D(Basis(), map.grid_to_local(p.x, p.y, float(j.apps[0].z) + 40.0))
	truck.reset_physics_interpolation()
	map.load_around_now()
	main.traffic.ignore_player = true
	main.traffic.enabled = true
	main.traffic.clear_all()
	started = true


func _physics_process(delta: float) -> void:
	if not started:
		if t > 0.5:
			_start()
		t += delta
		return
	t += delta
	var tr: TrafficManager = main.traffic
	var waiting := 0
	# junction curves (TrafficManager._plan_turn): bodies must not jump when a curve starts or ends
	for v in tr.vehicles:
		if v.place_every > 1 or v.trailer != null:
			continue
		var p3: Vector3 = v.global_position
		if last_pos.has(v.id) and v.age > 1.0:
			var lp: Array = last_pos[v.id]
			var jump: float = p3.distance_to(lp[0]) - maxf(v.speed, float(lp[1])) * delta
			if not v.turn.is_empty() or bool(lp[2]):
				n_turn_ticks += 1
				if jump < 3.0:          # (bigger = a floating-origin shift)
					if jump > 0.35 and OS.get_cmdline_user_args().has("jumps"):
						var g: RoadGraph = tr.graph
						var q: Vector3 = g.point(g.shape_index(v.ref, 0))
						print("JUMP %.2f m id %d ref %d (%s, %d lanes) s %.1f lane %d offset %.2f prev %d turn %s was_turn %s at %.0f,%.0f" % [jump,
							v.id, v.ref, g.name_of(v.ref >> 1), tr.lanes_of(v.ref), v.s, v.lane, v.offset, v.prev_ref,
							str(v.turn.get("lane", "-")) + "/" + str(v.turn.get("exit", "-")), str(lp[2]), q.x + g.base_e, q.y + g.base_n])
					max_jump = maxf(max_jump, jump)
		last_pos[v.id] = [p3, v.speed, not v.turn.is_empty()]
	for v in tr.vehicles:
		var f: float = v.s + v.length * 0.5
		var last: Array = front.get(v.id, [])
		if not last.is_empty() and int(last[0]) == v.ref:
			for st: Array in lights.stops_on(v.ref):
				var s0 := float(st[0])
				if float(last[1]) < s0 and f >= s0:
					var now := lights.state(int(st[1]), int(st[2]))
					if now == TrafficLights.GREEN:
						n_green += 1
					elif now == TrafficLights.AMBER:
						n_amber += 1
					elif v.age > 6.0 and lights.state_at(int(st[1]), int(st[2]), lights._time - 2.5) == TrafficLights.RED:
						n_red += 1         # red for more than 2.5 s already: not a late amber
						var p: Vector3 = tr.sample(v.ref, v.s)[0]
						print("   RED crossed by %s kind %d at %.1f m/s, age %.0f s, E %.0f N %.0f" % [v.name, v.kind, v.speed, v.age, p.x + tr.graph.base_e, p.y + tr.graph.base_n])
		for st: Array in lights.stops_on(v.ref):
			if int(st[1]) == ji and v.speed < 0.5 and float(st[0]) - f < 60.0 and float(st[0]) - f > -1.0:
				waiting += 1
		front[v.id] = [v.ref, f]
	max_wait = maxi(max_wait, waiting)
	if fmod(t, 15.0) < delta:
		var j: Dictionary = lights.junctions[ji]
		var sts := []
		for g in j.phases.size():
			if int(j.phases[g].group) >= 0:
				sts.append(["G", "A", "R"][lights.state(ji, int(j.phases[g].group))])
		print("t=%4.0f vehicles %d  lights %s  waiting here %d  crossings green %d amber %d red %d" % [
			t, tr.vehicles.size(), "".join(sts), waiting, n_green, n_amber, n_red])
	if t > secs:
		_check(n_green >= 5, "vehicles drive through on green (%d crossings)" % n_green)
		_check(max_wait >= 2, "vehicles queue at this junction's red lights (max %d waiting)" % max_wait)
		_check(n_red == 0, "nobody crosses a stop line well into a red (%d)" % n_red)
		_check(n_turn_ticks > 200 and max_jump < 0.35, "junction curves: no jumps (%d vehicle-ticks on a curve, worst %.2f m)" % [n_turn_ticks, max_jump])
		print("RESULT ok" if fails.is_empty() else "RESULT FAIL " + "; ".join(fails))
		get_tree().quit(0 if fails.is_empty() else 1)
