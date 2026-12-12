extends Node
## Map screen test: open/close + pause, route with stops planned from the map, click mapping,
## zoom levels, company panel / job accept, save dict with stops. Renders screenshots when a
## folder is given (needs a renderer, not --headless):
##   godot --headless --path . res://tests/map_screen_test.tscn
##   xvfb-run godot --path . --rendering-driver opengl3 res://tests/map_screen_test.tscn -- shots=/tmp/map
## Needs map_data (a pack with no tiles is enough: the truck is frozen, the map draws from the road graph).

var main: Node3D
var ms: MapScreen
var frame := 0
var shots := ""
var fails: Array = []
var step := 0
var _wait := 0
var _t_last := 0
var _times: Array = []


func _ready() -> void:
	for a in OS.get_cmdline_user_args():
		if a.begins_with("shots="):
			shots = a.substr(6)
	main = load("res://scenes/main.tscn").instantiate()
	main.process_mode = Node.PROCESS_MODE_PAUSABLE
	add_child(main)


func _check(ok: bool, what: String) -> void:
	print(("ok    " if ok else "FAIL  ") + what)
	if not ok:
		fails.append(what)


func _shot(name: String) -> void:
	if shots == "":
		return
	DirAccess.make_dir_recursive_absolute(shots)
	var img := get_viewport().get_texture().get_image()
	img.save_png(shots.path_join(name))
	print("saved ", name)


func _process(_delta: float) -> void:
	frame += 1
	if _wait > 0:
		_wait -= 1
		return
	match step:
		0:
			if frame < 5:
				return
			main.truck.freeze = true
			ms = main.map_screen
			_check(ms != null, "map screen exists")
			if ms == null:
				_end()
				return
			# a route with a stop, a job offer at the first company
			var c0: Dictionary = main.jobs.companies[0]
			var c3: Dictionary = main.jobs.companies[3]
			_check(main.nav.set_destination(float(c3.e), float(c3.n), str(c3.name)), "destination set")
			_check(main.nav.add_stop(float(c0.e), float(c0.n), str(c0.name)), "stop added")
			_check(main.nav.stops.size() == 1 and main.nav.target_name() == str(c0.name), "route goes to the stop first")
			_check(main.nav.later_legs.size() == 1 and main.nav.later_m > 1000.0, "leg after the stop planned (%.0f m)" % main.nav.later_m)
			var d: Dictionary = main.saves.snapshot("test", "manual")
			if not d.is_empty():
				_check(d.has("gps") and d.gps.stops.size() == 1, "save keeps the stop")
			# fake v5 data on the A15 near the truck (limits + toll layers) when the map is older
			var g: RoadGraph = main.nav.graph
			if g.version < 5:
				g.e_maxh.resize(g.edge_count)
				g.e_maxw.resize(g.edge_count)
				g.e_xflags.resize(g.edge_count)
				var tp: Vector3 = main.nav._truck_graph_pos()
				var n_set := 0
				for e in g.edge_count:
					if g.e_cls[e] <= 1:
						g.e_xflags[e] = RoadGraph.XF_TOLL
					var q := g.point(g.e_p0[e])
					if g.e_cls[e] >= 6 and Vector2(q.x - tp.x, q.y - tp.y).length() < 2500.0 and n_set < 6:
						g.e_maxh[e] = 37 if n_set % 2 == 0 else 0
						g.e_maxw[e] = 0 if n_set % 2 == 0 else 12
						n_set += 1
			ms.open()
			_check(ms.is_open and get_tree().paused, "open pauses the game")
			step = 1
			_wait = 60
		1:
			_shot("1_street.png")
			# clicking a screen point and mapping it back: ground_at / to_screen agree
			var vs := get_viewport().get_visible_rect().size
			var p := vs * Vector2(0.35, 0.55)
			var g := ms._ground_at(p)
			var back := ms._to_screen(g.x, g.y, ms._yf)
			_check(back.distance_to(p) < 1.5, "street zoom: click maps back to the same pixel (%.2f px)" % back.distance_to(p))
			_check(main.map.view_focus.size() == 2 and main.map.process_mode == Node.PROCESS_MODE_ALWAYS,
				"street zoom: tiles stream around the map focus")
			# turned view: clicks still map back, and screen-right panning moves along the turned axis
			ms._yaw = 0.8
			ms._update_view(0.0)
			g = ms._ground_at(p)
			back = ms._to_screen(g.x, g.y, ms._yf)
			_check(back.distance_to(p) < 1.5, "turned view: click maps back (%.2f px)" % back.distance_to(p))
			var c0 := ms._to_screen(ms._fx, ms._fy, ms._yf)
			var fx0: float = ms._fx
			var fy0: float = ms._fy
			ms._pan_screen(100.0, 0.0)
			ms._update_view(0.0)
			var moved := ms._to_screen(fx0, fy0, ms._yf)
			_check(moved.x < c0.x - 5.0 and absf(moved.y - c0.y) < 5.0, "turned view: panning right moves the map left on screen")
			_shot("1b_turned.png")
			ms._want_h = 6000.0
			ms._h = 6000.0
			step = 2
			_wait = 30
		2:
			_shot("2_region.png")
			_check(absf(ms._yaw) < 0.01, "zoomed out: turned back to north up (%.3f)" % ms._yaw)
			_check(main.map.view_focus.is_empty(), "zoomed out: no tiles streamed around the focus")
			_check(ms._cam.cull_mask == 0, "zoomed out: 3D world not drawn under the clean map")
			_check(ms._ca > 0.99, "region zoom shows the clean map (%.2f)" % ms._ca)
			var vs := get_viewport().get_visible_rect().size
			var p := vs * Vector2(0.3, 0.4)
			var g := ms._ground_at(p)
			var lp := ms._layer.transform * Vector2(g.x, -g.y)
			_check(lp.distance_to(p) < 1.5, "clean map lines up with the camera (%.2f px)" % lp.distance_to(p))
			# plan from the map: the menu's "Drive here" on a road point
			var tp := ms._truck_xy()
			ms._open_menu(vs / 2.0, Vector2(tp.x + 3000.0, tp.y + 1500.0), -1)
			_check(ms._menu.visible, "plan menu opens")
			var drive: Button = null
			for c in ms._menu_box.get_children():
				if c is Button and (c as Button).text == "Drive here":
					drive = c
			if drive:
				drive.pressed.emit()
				_check(main.nav.has_route() and main.nav.stops.is_empty(), "Drive here: new route, stops cleared")
			else:
				_check(false, "no road near the test point")
			# company panel
			ms._selected = str(main.jobs.companies[1].id)
			ms._refresh_side()
			step = 3
			_wait = 10
		3:
			_shot("3_company.png")
			ms._want_h = 45000.0
			ms._h = 45000.0
			step = 4
			_wait = 30
		4:
			_shot("4_country.png")
			_times = []
			_t_last = Time.get_ticks_usec()
			step = 40
		40:
			# zoom sweep 3 -> 80 km and back, one zoom step per frame: frame times
			var now := Time.get_ticks_usec()
			_times.append(now - _t_last)
			_t_last = now
			var k := _times.size()
			var hh := 3000.0 * pow(80000.0 / 3000.0, (k if k <= 120 else 240 - k) / 120.0)
			ms._want_h = hh
			ms._h = hh
			if k >= 240:
				_times.sort()
				var avg := 0.0
				for t in _times:
					avg += t
				avg /= _times.size()
				print("PERF zoom sweep: avg %.1f ms, p95 %.1f ms, max %.1f ms" % [avg / 1000.0, _times[int(_times.size() * 0.95)] / 1000.0, _times[-1] / 1000.0])
				step = 41
		41:
			ms.layers.toll = true
			ms.layers.limits = true
			ms._want_h = 3500.0
			ms._h = 3500.0
			step = 5
			_wait = 30
		5:
			_shot("5_layers.png")
			ms.close()
			_check(main.map.view_focus.is_empty() and main.map.process_mode == Node.PROCESS_MODE_INHERIT, "close: streamer back to the truck only")
			_check(not ms.is_open and not get_tree().paused, "close resumes the game")
			_check(get_viewport().get_camera_3d() == main.cam, "truck camera back")
			_end()


func _end() -> void:
	print("RESULT " + ("ok" if fails.is_empty() else "FAIL %d" % fails.size()))
	get_tree().quit()
