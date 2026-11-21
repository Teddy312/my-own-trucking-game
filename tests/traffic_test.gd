extends Node
## AI traffic sanity: spawns around the parked truck on the A15, runs 60 s, checks count,
## movement, no overlapping vehicles in a lane, nobody drives into the parked truck, cost.
##   godot --headless --path . --fixed-fps 60 res://tests/traffic_test.tscn
var main: Node3D
var t := 0.0
var fails: Array[String] = []
var max_phys := 0.0
var sum_phys := 0.0
var n_phys := 0
var min_gap := INF
var queued_behind := 0
var last_dmg := 0.0
var yaw_last := {}       # vehicle id -> [yaw, yaw change last tick]
var yaw_ticks := 0
var yaw_jumps := 0       # ticks where the heading jumped (> 2 deg more than the tick before)
var yaw_max := 0.0
var lane_changes := 0


func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	main.traffic.enabled = not OS.get_cmdline_user_args().has("--no-traffic")


func _check(ok: bool, what: String) -> void:
	print("   %s %s" % ["ok  " if ok else "FAIL", what])
	if not ok:
		fails.append(what)


func _physics_process(delta: float) -> void:
	t += delta
	Input.action_press("handbrake")
	var tr: TrafficManager = main.traffic
	# smooth steering: the heading change per tick should itself change gradually (no steps)
	for v in tr.vehicles:
		if v.guard > 0 or v.place_every > 1:
			yaw_last.erase(v.id)        # far away (placed every few ticks): not what anyone sees
			continue
		var fw: Vector3 = v.global_basis.z
		var yaw := atan2(fw.x, fw.z)
		if yaw_last.has(v.id):
			var dy := wrapf(yaw - float(yaw_last[v.id][0]), -PI, PI)
			if t > 5.0:
				yaw_ticks += 1
				var jerk := absf(dy - float(yaw_last[v.id][1]))
				yaw_max = maxf(yaw_max, jerk)
				if jerk > deg_to_rad(2.0):
					yaw_jumps += 1
					if OS.get_cmdline_user_args().has("--yaw-debug") and yaw_jumps <= 40:
						print("   YAW %.1f deg id %d kind %d v %.1f s %.1f/%.1f ref %d prev %d uturn %s path0 %d off %.2f slope %.3f" % [rad_to_deg(jerk), v.id, v.kind, v.speed, v.s, tr._geom(v.ref).len, v.ref, v.prev_ref, str(v.prev_ref == (v.ref ^ 1)), v.next_ref, v.offset, v.off_slope])
			yaw_last[v.id] = [yaw, dy]
		else:
			yaw_last[v.id] = [yaw, 0.0]
	if main.truck.damage.total() > last_dmg:
		last_dmg = main.truck.damage.total()
		for v in tr.vehicles:
			var d: float = v.global_position.distance_to(main.truck.global_position)
			if d < 25.0:
				var lp: Vector3 = main.truck.to_local(v.global_position)
				print("   HIT t=%.1f by %s kind %d speed %.1f local %s ref %d lane %d off %.1f lanes %d" % [t, v.name, v.kind, v.speed, lp, v.ref, v.lane, v.offset, tr.lanes_of(v.ref)])
	if t > 5.0:
		var ms := Performance.get_monitor(Performance.TIME_PHYSICS_PROCESS) * 1000.0
		max_phys = maxf(max_phys, ms)
		sum_phys += ms
		n_phys += 1
		# gaps between neighbours in the same lane
		var by := {}
		for v in tr.vehicles:
			var k := Vector2i(v.ref, v.lane)
			if not by.has(k):
				by[k] = []
			by[k].append(v)
		for k in by:
			var l: Array = by[k]
			l.sort_custom(func(a, b): return a.s < b.s)
			for i in range(1, l.size()):
				var gg: float = l[i].s - l[i - 1].s - (l[i].length + l[i - 1].length) * 0.5
				if gg < -0.5 and gg < min_gap:
					print("OVERLAP t=%.1f ref %d lane %d: id %d kind %d s %.1f v %.1f wait %.1f | id %d kind %d s %.1f v %.1f wait %.1f  L %.1f lanes %d" % [t, k.x, k.y,
						l[i-1].id, l[i-1].kind, l[i-1].s, l[i-1].speed, l[i-1].waiting, l[i].id, l[i].kind, l[i].s, l[i].speed, l[i].waiting, tr._geom(k.x).len, tr.lanes_of(k.x)])
					print("   prev %d (lanes %d, len %.1f) vs prev %d (lanes %d, len %.1f) node %d outs %s" % [l[i-1].prev_ref, tr.lanes_of(maxi(l[i-1].prev_ref,0)), tr._geom(maxi(l[i-1].prev_ref,0)).len, l[i].prev_ref, tr.lanes_of(maxi(l[i].prev_ref,0)), tr._geom(maxi(l[i].prev_ref,0)).len, tr.graph.to_node(maxi(l[i].prev_ref,0)), str(tr.graph.out_refs[tr.graph.to_node(maxi(l[i].prev_ref,0))])])
				min_gap = minf(min_gap, gg)
	if fmod(t, 10.0) < delta:
		var moving := 0
		var avg := 0.0
		var ind := [0, 0, 0]
		var lc := 0
		var multi := 0
		var right_lane := 0
		for v in tr.vehicles:
			lc += v.lane_changes
			if tr.lanes_of(v.ref) >= 2 and v.speed > 15.0:
				multi += 1
				if v.lane == 0:
					right_lane += 1
			avg += v.speed
			if v.indicator == 1 or v.indicator == -1:
				ind[0 if v.indicator == 1 else 1] += 1
			if v.braking:
				ind[2] += 1
			if v.speed > 2.0:
				moving += 1
		print("t=%4.0f  vehicles %d / %d  moving %d  avg %.0f km/h  min gap %.1f m  indicating L %d R %d  braking %d  lane changes %d  keep-right %d of %d" % [t, tr.vehicles.size(), tr.target_count(),
			moving, avg / maxf(1, tr.vehicles.size()) * 3.6, min_gap, ind[0], ind[1], ind[2], lc, right_lane, multi])
		lane_changes = lc
	if t > 70.0:
		Input.action_release("handbrake")
		var moving := 0
		var near_stopped := 0
		var tp: Vector3 = main.truck.global_position
		for v in tr.vehicles:
			if v.speed > 2.0:
				moving += 1
			if v.global_position.distance_to(tp) < 60.0 and v.speed < 0.5:
				near_stopped += 1
		_check(tr.vehicles.size() >= tr.target_count() * 0.8, "enough vehicles (%d of %d)" % [tr.vehicles.size(), tr.target_count()])
		_check(moving > tr.vehicles.size() * 0.5, "most are moving (%d)" % moving)
		_check(min_gap > -0.5, "no vehicles overlap in a lane (min gap %.1f m)" % min_gap)
		_check(main.truck.damage.total() == 0.0, "nobody drove into the parked truck (damage %.2f, %d waiting behind it)" % [main.truck.damage.total(), near_stopped])
		print("   (whole physics frame avg %.2f ms, max %.1f ms)" % [sum_phys / maxf(1, n_phys), max_phys])
		_check(float(yaw_jumps) / maxf(1, yaw_ticks) < 0.002, "smooth steering: %d heading steps > 2 deg in %d vehicle-ticks (worst %.1f deg)" % [yaw_jumps, yaw_ticks, rad_to_deg(yaw_max)])
		var tot := 0
		for k in main.traffic.prof:
			tot += int(main.traffic.prof[k])
		for k in main.traffic.prof:
			print("   prof %-18s %5.1f %%" % [k, 100.0 * float(main.traffic.prof[k]) / maxf(1, tot)])
		_check(lane_changes >= 10, "vehicles change lanes (%d changes so far)" % lane_changes)
		_check(main.traffic.cost_ms < 3.0, "traffic cost %.2f ms per physics tick (%d vehicles)" % [main.traffic.cost_ms, main.traffic.vehicles.size()])
		print("RESULT ok" if fails.is_empty() else "RESULT FAIL " + "; ".join(fails))
		get_tree().quit(0 if fails.is_empty() else 1)
