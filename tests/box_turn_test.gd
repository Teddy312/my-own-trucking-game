extends Node
## Junction boxes in the road graph (v4): one turn per intersection for GPS and AI, lanes from the
## mapped turn lanes. Uses tests/data/signal_junction.roads (minimaps.py signal_junction --keep):
## a dual carriageway (y = -6 eastbound, +6 westbound, 3 lanes with turn lanes at the lights)
## crossing a two-way road (x = 0).
##   godot --headless --path . res://tests/box_turn_test.tscn

var fails := 0
var args_debug := false


func check(what: String, ok: bool, got: Variant = null) -> void:
	if not ok:
		fails += 1
	print(("ok   " if ok else "FAIL ") + what + ("" if ok or got == null else "  -> " + str(got)))


func _route(g: RoadGraph, a: Vector2, ha: Vector2, b: Vector2, hb: Vector2) -> Array:
	var start := g.nearest(a.x, a.y, NAN, ha, 40.0)
	var goal := g.nearest(b.x, b.y, NAN, hb, 40.0)
	var refs := g.route(start, goal)
	var nav := Navigator.new(g, null)
	nav.dest_name = "the test"
	nav._build_path(refs, start, goal)
	var texts: Array = []
	for m in nav.maneuvers:
		texts.append(m.text)
	if OS.get_cmdline_user_args().has("debug"):
		print(start, goal, refs, nav.maneuvers, " len ", nav.path_s[nav.path_s.size() - 1])
	nav.free()
	return [refs, texts]


## `-- map [n]`: GPS instructions between the companies on the real map (prints route n in full).
func _map_routes(show: int) -> void:
	var g := RoadGraph.load_file("res://map_data/rotterdam_a15.roads")
	var comp: Array = JSON.parse_string(FileAccess.get_file_as_string("res://data/companies.json"))
	var n_routes := 0
	var n_box := 0
	var n_hint := 0
	var n_all := 0
	for i in comp.size():
		var j := (i + 3) % comp.size()
		var a := Vector2(float(comp[i].e) - g.base_e, float(comp[i].n) - g.base_n)
		var b := Vector2(float(comp[j].e) - g.base_e, float(comp[j].n) - g.base_n)
		var start := g.nearest(a.x, a.y, NAN, Vector2.ZERO, 300.0)
		var goal := g.nearest(b.x, b.y, NAN, Vector2.ZERO, 300.0)
		if start.is_empty() or goal.is_empty():
			continue
		var refs := g.route(start, goal)
		if refs.is_empty():
			continue
		var nav := Navigator.new(g, null)
		nav.dest_name = str(comp[j].get("name", j))
		nav._build_path(refs, start, goal)
		n_routes += 1
		var k := 0
		while k < refs.size() - 1:
			var bt := g.box_turn(refs[k], Array(refs.slice(k + 1, k + 14)))
			if not bt.is_empty():
				n_box += 1
				if args_debug and bt.side != 0:
					var p := g.node_xy(g.to_node(refs[k]))
					print("    box %d side %d ang %.0f in %s/%d lanes %s -> %s (%s) inside %d @ %.0f,%.0f" % [bt.box, bt.side, bt.angle,
							g.cls_of(refs[k] >> 1), g.lanes_dir(refs[k]), str(g.turn_lanes(refs[k])), g.cls_of(int(bt.exit) >> 1),
							g.name_of(int(bt.exit) >> 1), bt.count, p.x + g.base_e, p.y + g.base_n])
			k += 1
		for m in nav.maneuvers:
			n_all += 1
			if m.has("hint"):
				n_hint += 1
			if n_routes - 1 == show:
				print("  %7.0f m  %s" % [m.s, m.text])
		nav.free()
	print("MAP %d routes, %d instructions, %d junction boxes crossed, %d lane hints" % [n_routes, n_all, n_box, n_hint])
	get_tree().quit(0)


func _ready() -> void:
	var args := OS.get_cmdline_user_args()
	args_debug = args.has("debug")
	if args.has("map"):
		_map_routes(int(args[args.find("map") + 1]) if args.size() > args.find("map") + 1 else 0)
		return
	var g := RoadGraph.load_file("res://tests/data/signal_junction.roads")
	var in_box := 0
	for v in g.node_count:
		if g.box_of(v) >= 0:
			in_box += 1
	check("two nodes share one junction box", in_box == 2, in_box)
	var E := Vector2.RIGHT
	var N := Vector2.UP * -1.0            # grid: y = north
	var W := Vector2.LEFT
	var S := Vector2.UP
	var west := Vector2(-300, -6)
	# from the west on the eastbound carriageway
	var r: Array = _route(g, west, E, Vector2(0, 200), N)
	check("left turn over both nodes = one instruction with the left lane",
			r[1].size() == 2 and r[1][0] == "Turn left onto Dwarsweg (left lane)", r[1])
	var refs: PackedInt32Array = r[0]
	var k := 0
	while k < refs.size() and g.box_turn(refs[k], Array(refs.slice(k + 1))).is_empty():
		k += 1
	var bt := g.box_turn(refs[k], Array(refs.slice(k + 1))) if k < refs.size() else {}
	check("box turn: left, one connector inside", not bt.is_empty() and bt.side == RoadGraph.SIDE_LEFT and bt.count == 1, bt)
	if k < refs.size():
		check("3 lanes with turn lanes on the approach", g.lanes_dir(refs[k]) == 3 and g.turn_lanes(refs[k]).size() == 3, g.turn_lanes(refs[k]))
		check("left from lane 2", g.lanes_for(refs[k], RoadGraph.SIDE_LEFT) == Vector2i(2, 2))
		check("straight on from lanes 0-1", g.lanes_for(refs[k], RoadGraph.SIDE_THROUGH) == Vector2i(0, 1))
		check("right from lane 0", g.lanes_for(refs[k], RoadGraph.SIDE_RIGHT) == Vector2i(0, 0))
	r = _route(g, west, E, Vector2(300, -6), E)
	check("straight over the junction: the two right lanes", r[1].size() == 2 and r[1][0] == "Go straight on (2 right lanes)", r[1])
	r = _route(g, west, E, Vector2(0, -200), S)
	check("right turn with the right lane", r[1].size() == 2 and r[1][0] == "Turn right onto Dwarsweg (right lane)", r[1])
	# from the south on the two-way road (one lane: no lane hint)
	r = _route(g, Vector2(0, -200), N, Vector2(-300, 6), W)
	check("left from the side road over both nodes", r[1].size() == 2 and r[1][0] == "Turn left onto Laan", r[1])
	r = _route(g, Vector2(0, -200), N, Vector2(0, 200), N)
	check("side road straight over", r[1].size() == 1, r[1])
	r = _route(g, Vector2(0, -200), N, Vector2(300, -6), E)
	check("right from the side road", r[1].size() == 2 and r[1][0] == "Turn right onto Laan", r[1])
	print("RESULT %s" % ("ok" if fails == 0 else "FAIL (%d)" % fails))
	get_tree().quit(0 if fails == 0 else 1)
