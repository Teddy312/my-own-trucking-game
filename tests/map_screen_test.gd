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
			ms._want_h = 6000.0
			ms._h = 6000.0
			step = 2
			_wait = 30
		2:
			_shot("2_region.png")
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
			ms.layers.toll = true
			ms.layers.limits = true
			ms._want_h = 3500.0
			ms._h = 3500.0
			step = 5
			_wait = 30
		5:
			_shot("5_layers.png")
			ms.close()
			_check(not ms.is_open and not get_tree().paused, "close resumes the game")
			_check(get_viewport().get_camera_3d() == main.cam, "truck camera back")
			_end()


func _end() -> void:
	print("RESULT " + ("ok" if fails.is_empty() else "FAIL %d" % fails.size()))
	get_tree().quit()
