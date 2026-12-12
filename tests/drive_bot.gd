extends Node
## Test-driving bot (work order step 5): drives the truck (optionally with a loaded trailer) along GPS
## routes between the companies in data/companies.json at the speed limit, in the rightmost lane,
## and logs what goes wrong as events with grid coordinates:
##   bump     vertical acceleration over 0.8 g (a step or kink in the road)
##   offroad  more than 3 m off its lane for over a second (gaps, bad junction shapes, lanes jump)
##   stuck    standing still for 6 s where it should drive (walls, kerbs, holes) - skips 60 m ahead
##   fell     rolled over or dropped 4 m below the road (fell through) - skips 60 m ahead
##   timeout  a route took far longer than it should
## Writes bot_runs/<time>.json and bot_runs/latest.json (Ctrl+N in-game visits the events after the
## map problems; tools/bot/heatmap.py draws them over the road network).
##   godot --headless --path . --fixed-fps 60 res://tests/drive_bot.tscn -- [routes=8] [trailer] [minutes=60] [from=<company id>]
## routes: how many company -> company routes (each company to the next ones, cycling); "all" = every pair.

const BUMP_G := 0.8
const OFF_M := 3.0
const LOOK_MIN := 8.0

var main: Node3D
var truck: Truck
var graph: RoadGraph
var map: MapStreamer
var companies: Array = []
var routes: Array = []
var ri := -1
var path := PackedVector2Array()
var hz := PackedFloat32Array()
var vmax := PackedFloat32Array()
var cum := PackedFloat32Array()
var prog := 0
var events: Array = []
var summary: Array = []
var stuck_t := 0.0
var off_t := 0.0
var last_event_at := {}
var vy_hist: Array = []
var t := 0.0
var t_route := 0.0
var t_limit := 0.0
var settle := 0.0
var since_drop := 0.0
var max_minutes := 60.0
var with_trailer := false
var started := ""


func _ready() -> void:
	var n_routes := 8
	var from := ""
	for a in OS.get_cmdline_user_args():
		if a.begins_with("routes="):
			n_routes = 999 if a.substr(7) == "all" else int(a.substr(7))
		elif a.begins_with("minutes="):
			max_minutes = float(a.substr(8))
		elif a.begins_with("from="):
			from = a.substr(5)
		elif a == "trailer":
			with_trailer = true
	companies = JSON.parse_string(FileAccess.get_file_as_string("res://data/companies.json"))
	var n := companies.size()
	for step in range(1, n):
		for i in n:
			if from != "" and companies[i].id != from:
				continue
			routes.append([i, (i + step) % n])
	routes = routes.slice(0, n_routes)
	Settings.set_value("gearbox", "automated", false)
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	truck = main.truck
	truck.read_devices = false
	graph = main.nav.graph
	map = main.map
	started = Time.get_datetime_string_from_system().replace(":", "-").replace("T", "_")
	print("bot: %d routes" % routes.size())


func _physics_process(delta: float) -> void:
	t += delta
	if t > max_minutes * 60.0:
		_event("timeout", "bot time limit reached", "warn")
		_write()
		get_tree().quit(0)
		return
	if ri < 0 or (settle <= 0.0 and _at_end()):
		_next_route()
		return
	if settle > 0.0:
		# frozen while the new area's collision is added (in pieces over a few frames), then put down
		settle -= delta
		truck.input.brake = 1.0
		truck.input.throttle = 0.0
		if settle <= 0.0:
			_drop_truck()
		return
	t_route += delta
	since_drop += delta
	if t_route > t_limit:
		_event("timeout", "route %s -> %s took over %.0f s" % [companies[routes[ri][0]].id, companies[routes[ri][1]].id, t_limit], "warn")
		_next_route()
		return
	_drive(delta)
	_watch(delta)


# --- routes ----------------------------------------------------------------------

func _next_route() -> void:
	if ri >= 0:
		summary.append({"from": companies[routes[ri][0]].id, "to": companies[routes[ri][1]].id,
			"km": snappedf(cum[cum.size() - 1] / 1000.0 if cum.size() else 0.0, 0.1), "s": snappedf(t_route, 1)})
		_write()
	ri += 1
	if ri >= routes.size():
		print("bot: done, %d events" % events.size())
		_write()
		get_tree().quit(0)
		return
	var a: Dictionary = companies[routes[ri][0]]
	var b: Dictionary = companies[routes[ri][1]]
	var sa := graph.nearest(float(a.e) - graph.base_e, float(a.n) - graph.base_n, NAN, Vector2.ZERO, 400.0, 2)
	var sb := graph.nearest(float(b.e) - graph.base_e, float(b.n) - graph.base_n, NAN, Vector2.ZERO, 400.0, 2)
	var refs := graph.route(sa, sb)
	if refs.is_empty():
		_event("timeout", "no route %s -> %s" % [a.id, b.id], "warn")
		_next_route()
		return
	_build_path(refs, sa, sb)
	prog = 0
	t_route = 0.0
	t_limit = cum[cum.size() - 1] / 8.0 + 90.0
	_put_truck(0)
	print("bot: route %d/%d %s -> %s, %.1f km" % [ri + 1, routes.size(), a.id, b.id, cum[cum.size() - 1] / 1000.0])


## Lane-centre polyline of the route (rightmost lane), heights and target speeds.
func _build_path(refs: PackedInt32Array, sa: Dictionary, sb: Dictionary) -> void:
	path = PackedVector2Array()
	hz = PackedFloat32Array()
	var lim := PackedFloat32Array()
	for k in refs.size():
		var ref := refs[k]
		var e := ref >> 1
		var sh := graph.shape(ref)
		var lw := graph.lane_width_of(e)
		if lw <= 0.0:
			lw = 3.3
		var lanes: int = maxi(1, graph.e_lanes[e])
		var oneway: bool = graph.e_flags[e] & RoadGraph.ONEWAY != 0
		var per_dir: int = lanes if oneway else maxi(1, lanes / 2)
		var off := lanes * lw * 0.5 - lw * 0.5
		var spd := float(graph.e_speed[e]) if graph.e_speed[e] > 0 else 50.0
		spd = minf(spd, 80.0) / 3.6
		for i in sh.size():
			if k > 0 and i == 0:
				continue
			var a := sh[maxi(i - 1, 0)]
			var b := sh[mini(i + 1, sh.size() - 1)]
			var d := Vector2(b.x - a.x, b.y - a.y).normalized()
			var right := Vector2(d.y, -d.x)
			var o := off
			var hw := graph.half_at(graph.shape_index(ref, i))
			if hw > 0.0:          # graph v3: the lanes as built here (tapers, gore tips)
				var lw_here := (2.0 * hw / per_dir) if oneway else (hw / per_dir)
				o = hw - lw_here * 0.5
			if graph.has_lanes():      # graph v6: the rightmost lane that is there (the lane model)
				var nl := graph.lanes_dir(ref)
				for ln in nl:
					o = graph.lane_centre(ref, ln, i)
					if graph.lane_width(ref, ln, i) >= 2.2:
						break
			path.append(Vector2(sh[i].x, sh[i].y) + right * o)
			hz.append(sh[i].z)
			lim.append(spd)
	# start / end where the companies are
	var i0 := _closest(Vector2(sa.pos.x, sa.pos.y), 0, mini(path.size(), 400))
	var i1 := _closest(Vector2(sb.pos.x, sb.pos.y), maxi(0, path.size() - 400), path.size())
	path = path.slice(i0, i1 + 1)
	hz = hz.slice(i0, i1 + 1)
	lim = lim.slice(i0, i1 + 1)
	# resample every 2 m
	var p2 := PackedVector2Array()
	var h2 := PackedFloat32Array()
	var l2 := PackedFloat32Array()
	p2.append(path[0])
	h2.append(hz[0])
	l2.append(lim[0])
	var carry := 0.0
	for i in range(1, path.size()):
		var a := path[i - 1]
		var b := path[i]
		var seg := a.distance_to(b)
		var x := 2.0 - carry
		while x <= seg:
			p2.append(a.lerp(b, x / seg))
			h2.append(lerpf(hz[i - 1], hz[i], x / seg))
			l2.append(lim[i])
			x += 2.0
		carry = seg - (x - 2.0)
	path = p2
	hz = h2
	cum = PackedFloat32Array()
	cum.resize(path.size())
	for i in range(1, path.size()):
		cum[i] = cum[i - 1] + path[i - 1].distance_to(path[i])
	# speed: limit, bends (2.0 m/s² sideways), braking 1.3 m/s² towards slower parts
	vmax = PackedFloat32Array()
	vmax.resize(path.size())
	for i in path.size():
		var v := l2[i]
		if i >= 5 and i < path.size() - 5:
			var r := _radius(path[i - 5], path[i], path[i + 5])
			v = minf(v, sqrt(2.0 * r))
		vmax[i] = maxf(v, 3.0)
	for i in range(path.size() - 2, -1, -1):
		vmax[i] = minf(vmax[i], sqrt(vmax[i + 1] * vmax[i + 1] + 2.0 * 1.3 * 2.0))


func _radius(a: Vector2, b: Vector2, c: Vector2) -> float:
	var cr := absf((b - a).cross(c - a))
	if cr < 1e-4:
		return 1e6
	return a.distance_to(b) * b.distance_to(c) * c.distance_to(a) / (2.0 * cr)


func _closest(p: Vector2, i0: int, i1: int) -> int:
	var best := i0
	var bd := INF
	for i in range(i0, i1):
		var d := path[i].distance_squared_to(p)
		if d < bd:
			bd = d
			best = i
	return best


func _at_end() -> bool:
	return path.size() > 0 and cum[cum.size() - 1] - cum[prog] < 12.0


## Put the truck on the path at point i, facing along it, standing still.
func _put_truck(i: int) -> void:
	i = clampi(i, 0, path.size() - 2)
	prog = i
	var e := path[i].x + graph.base_e
	var n := path[i].y + graph.base_n
	map.recentre(e, n)
	map.load_around_now()
	_drop_truck()
	truck.freeze = true
	if with_trailer and main.jobs:
		if main.jobs.trailer == null:
			main.jobs.job = {"cargo": "steel_coils", "tonnes": 20, "colour": Color(0.7, 0.7, 0.72)}
			var tr: Trailer = main.jobs._make_trailer()
			main.add_child(tr)
			main.jobs._place_behind_truck(tr)
			main.jobs.couple(tr)
		else:
			main.jobs._place_behind_truck(main.jobs.trailer)
	settle = 1.5
	stuck_t = 0.0
	off_t = 0.0
	vy_hist.clear()


func _drop_truck() -> void:
	var i := prog
	var e := path[i].x + graph.base_e
	var n := path[i].y + graph.base_n
	var d := (path[mini(i + 3, path.size() - 1)] - path[i]).normalized()
	var fwd := Vector3(d.x, 0.0, -d.y)
	truck.freeze = false
	since_drop = 0.0
	truck.global_transform = Transform3D(Basis.looking_at(-fwd, Vector3.UP), map.grid_to_local(e, n, hz[i] + 0.8))
	truck.linear_velocity = Vector3.ZERO
	truck.angular_velocity = Vector3.ZERO
	truck.reset_physics_interpolation()
	if with_trailer and main.jobs and main.jobs.trailer:
		main.jobs._place_behind_truck(main.jobs.trailer)


# --- driving ---------------------------------------------------------------------

func _grid_pos() -> Vector2:
	var g := map.local_to_grid_precise(truck.global_position)
	return Vector2(g[0] - graph.base_e, g[1] - graph.base_n)


func _drive(_delta: float) -> void:
	var pos := _grid_pos()
	# progress along the path (search a little ahead)
	var best := prog
	var bd := path[prog].distance_squared_to(pos)
	for i in range(prog + 1, mini(prog + 40, path.size())):
		var d := path[i].distance_squared_to(pos)
		if d < bd:
			bd = d
			best = i
	prog = best
	var v := truck.linear_velocity.length()
	var look := clampf(6.0 + 0.4 * v, LOOK_MIN, 30.0)
	var j := prog
	while j < path.size() - 1 and cum[j] - cum[prog] < look:
		j += 1
	var fw := truck.global_basis.z
	var hd := Vector2(fw.x, -fw.z).normalized()
	var rear := pos + hd * truck.rear_axle_z
	var to := path[j] - rear
	var alpha := hd.angle_to(to)                 # counter-clockwise (+) = target to the left
	var ld := maxf(to.length(), 1.0)
	var steer := atan(2.0 * truck.wheelbase * sin(alpha) / ld)
	truck.input.steer_direct = true
	truck.input.steer = clampf(steer / Truck.MAX_LOCK, -1.0, 1.0)
	# speed: the slowest target in the next stretch
	var target := vmax[prog]
	for k in range(prog, mini(prog + 8, vmax.size())):
		target = minf(target, vmax[k])
	var err := target - v
	truck.input.throttle = clampf(err * 0.35, 0.0, 1.0)
	truck.input.brake = clampf(-err * 0.25, 0.0, 1.0) if err < -0.8 else 0.0


func _watch(delta: float) -> void:
	var pos := _grid_pos()
	var v := truck.linear_velocity.length()
	# vertical acceleration (0.1 s average)
	vy_hist.append(truck.linear_velocity.y)
	if vy_hist.size() > 7:
		vy_hist.pop_front()
		var a_y: float = (float(vy_hist[6]) - float(vy_hist[0])) / (6.0 * delta)
		if absf(a_y) > BUMP_G * 9.81 and v > 3.0 and since_drop > 3.0:
			_event("bump", "%.1f g vertical at %.0f km/h" % [absf(a_y) / 9.81, v * 3.6], "warn", 30.0)
	# off the lane
	var lat := INF
	for i in range(maxi(prog - 2, 0), mini(prog + 3, path.size() - 1)):
		lat = minf(lat, _seg_dist(pos, path[i], path[i + 1]))
	off_t = off_t + delta if lat > OFF_M else 0.0
	if off_t > 1.0:
		_event("offroad", "%.1f m off its lane" % lat, "warn", 100.0)
		off_t = -5.0
	# stuck
	var target := vmax[prog]
	stuck_t = stuck_t + delta if (v < 0.6 and target > 4.0) else 0.0
	if stuck_t > 6.0:
		_event("stuck", "stuck (%.0f km/h wanted)" % (target * 3.6), "error")
		_skip_ahead()
		return
	# fell or rolled
	var g := map.local_to_grid_precise(truck.global_position)
	var y := truck.global_position.y - map.grid_to_local(g[0], g[1], 0.0).y
	if truck.global_basis.y.y < 0.5 or y < hz[prog] - 4.0:
		_event("fell", "rolled over" if truck.global_basis.y.y < 0.5 else "fell %.1f m below the road" % (hz[prog] - y), "error")
		_skip_ahead()


func _seg_dist(p: Vector2, a: Vector2, b: Vector2) -> float:
	var ab := b - a
	var tt := clampf((p - a).dot(ab) / maxf(ab.length_squared(), 1e-6), 0.0, 1.0)
	return p.distance_to(a + ab * tt)


func _skip_ahead() -> void:
	var i := prog
	while i < path.size() - 2 and cum[i] - cum[prog] < 60.0:
		i += 1
	_put_truck(i)


func _event(kind: String, msg: String, sev: String, spacing := 0.0) -> void:
	var pos := _grid_pos() if ri >= 0 and path.size() > 0 else Vector2.ZERO
	var along := cum[prog] if cum.size() > prog else 0.0
	var key := "%s_%d" % [kind, ri]
	if spacing > 0.0 and last_event_at.has(key) and absf(along - float(last_event_at[key])) < spacing:
		return
	last_event_at[key] = along
	var fw := truck.global_basis.z
	var hd := fposmod(rad_to_deg(atan2(fw.x, -fw.z)), 360.0)      # compass bearing, 0 = north
	var route := "%s -> %s" % [companies[routes[ri][0]].id, companies[routes[ri][1]].id] if ri >= 0 and ri < routes.size() else ""
	var ev := {"kind": "bot", "sev": sev, "e": snappedf(pos.x + graph.base_e, 0.01), "n": snappedf(pos.y + graph.base_n, 0.01),
		"h": snappedf(hz[prog] if hz.size() > prog else 0.0, 0.01), "heading": snappedf(hd, 0.1),
		"msg": "test drive (%s): %s - %s" % [route, kind, msg], "event": kind, "route": route, "t": snappedf(t, 0.1)}
	events.append(ev)
	print("bot event: ", JSON.stringify(ev))


func _write() -> void:
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path("res://bot_runs"))
	var counts := {}
	for ev in events:
		counts[ev.event] = counts.get(ev.event, 0) + 1
	var doc := {"version": 1, "started": started, "trailer": with_trailer, "routes": summary, "counts": counts,
		"problems": events}
	var txt := JSON.stringify(doc, " ")
	for p in ["res://bot_runs/%s.json" % started, "res://bot_runs/latest.json"]:
		var f := FileAccess.open(p, FileAccess.WRITE)
		if f:
			f.store_string(txt)
