extends Node
## Map editor (scripts/editor/): loads map_data/<map>.edit, opens over the paused world, picks a road with a
## mouse click, every tool writes the right patch (into a test copy of data/map_patches.json), undo / redo,
## the spot overlay swaps tiles.
##   godot --path . res://tests/map_editor_test.tscn -- map=lc2 [shot=<png>]
## Needs a map with a .edit file (an area build: build_map.py ... --area e,n --name lc2). Prints RESULT ok / FAIL.

var fails := 0
var main: Node
var ed: MapEditor
var t := 0.0
var stage := 0
var stage_t := 0.0
var shot := ""


func check(ok: bool, what: String) -> void:
	print(("  ok    " if ok else "  FAIL  ") + what)
	if not ok:
		fails += 1


func _ready() -> void:
	for a in OS.get_cmdline_user_args():
		if a.begins_with("shot="):
			shot = a.substr(5)
	PatchStore.path = "user://map_editor_test_patches.json"
	if FileAccess.file_exists(PatchStore.path):
		DirAccess.remove_absolute(ProjectSettings.globalize_path(PatchStore.path))
	process_mode = Node.PROCESS_MODE_ALWAYS
	main = load("res://scenes/main.tscn").instantiate()
	main.process_mode = Node.PROCESS_MODE_PAUSABLE
	add_child(main)


func _process(delta: float) -> void:
	t += delta
	stage_t += delta
	match stage:
		0:
			if t > 4.0:
				_open()
		1:
			if stage_t > 2.0:
				_tools()
		2:
			if stage_t > 1.0:
				_finish()


func _next() -> void:
	stage += 1
	stage_t = 0.0


func _open() -> void:
	ed = main.get_node_or_null("MapEditor")
	check(ed != null, "editor node in main (debug build)")
	if ed == null:
		_finish()
		return
	var k := InputEventKey.new()
	k.keycode = KEY_E
	k.ctrl_pressed = true
	k.pressed = true
	Input.parse_input_event(k)
	_next()


func _click(p: Vector2, button := MOUSE_BUTTON_LEFT) -> void:
	for down in [true, false]:
		var mb := InputEventMouseButton.new()
		mb.button_index = button
		mb.pressed = down
		mb.position = p
		mb.global_position = p
		ed._unhandled_input(mb)


func _tools() -> void:
	check(ed.is_open, "Ctrl+E opens the editor")
	check(get_tree().paused, "the world is paused")
	check(ed.data != null and ed.data.ok, "editor data loaded (%d roads)" % (ed.data.n_roads if ed.data else 0))
	if not ed.is_open or not ed.data.ok:
		_finish()
		return
	check(ed._roads_mesh.get_surface_count() > 0, "road lines drawn")
	# a road near the focus, clicked on screen
	var best: Array = ed.data.pick(ed._fx, ed._fy, 400.0, NAN, true)
	check(not best.is_empty(), "a road near the truck")
	if best.is_empty():
		_finish()
		return
	var i: int = best[0]
	var mid := ed.data.at_s(i, ed.data.piece_length(i) / 2)
	ed._fx = mid[0]
	ed._fy = mid[1]
	ed._fz = mid[2]
	ed._h = 120.0
	ed._pitch = 90.0
	ed._update_cam()
	var sp := ed._screen(mid[0], mid[1], mid[2])
	ed._set_tool(MapEditor.Tool.SELECT)
	_click(sp)
	check(ed.sel >= 0 and ed.data.way_id[ed.sel] == ed.data.way_id[i], "clicking the road selects it (way %d)" % ed.data.way_id[i])
	if ed.sel < 0:
		ed.sel = i
		ed.sel_way = ed.data.way_id[i]
	var w := ed.sel_way
	var L := ed._way_length(w)
	# height points
	ed.store.begin()
	ed.store.set_heights(w, [[L * 0.3, 2.0], [L * 0.6, 2.5]])
	ed.store.commit()
	var f := JSON.parse_string(FileAccess.get_file_as_string(PatchStore.path)) as Dictionary
	check(f != null and f.ways.has(str(w)) and (f.ways[str(w)].heights as Array).size() == 2, "height points saved")
	# stretch kind
	ed.store.begin()
	ed.store.set_kind(w, L * 0.2, L * 0.4, "bridge")
	ed.store.set_kind(w, L * 0.3, L * 0.5, "tunnel")
	ed.store.commit()
	var kd := ed.store.kinds(w)
	check(kd.size() == 2 and kd[0][2] == "bridge" and absf(float(kd[0][1]) - L * 0.3) < 0.02 and kd[1][2] == "tunnel",
		"stretches: a new one cuts the one it overlaps")
	# move by dragging the road
	ed._set_tool(MapEditor.Tool.MOVE)
	var down := InputEventMouseButton.new()
	down.button_index = MOUSE_BUTTON_LEFT
	down.pressed = true
	down.position = sp
	ed._unhandled_input(down)
	check(ed._move_drag, "Move: pressing on the selected road grabs it")
	var mv := InputEventMouseMotion.new()
	var tg := Vector2(-float(mid[4]), float(mid[3]))           # left of the road in data coords
	mv.position = ed._screen(mid[0] + tg.x * 3.0, mid[1] + tg.y * 3.0, mid[2])
	ed._last_mouse = sp
	ed._unhandled_input(mv)
	var up := down.duplicate() as InputEventMouseButton
	up.pressed = false
	up.position = mv.position
	ed._unhandled_input(up)
	var mvs := ed.store.moves(w)
	var at_grab := ed.store.move_at(w, ed._move_s, L)
	check(mvs.size() >= 2 and absf(at_grab - 3.0) < 0.3, "Move: dragged 3 m to the left (%.2f m, %d points)" % [at_grab, mvs.size()])
	# width / lanes
	ed._set_tool(MapEditor.Tool.WIDTH)
	ed._width_spin.value = 7.5
	ed._lanes_spin.value = 2
	ed._apply_width()
	var p := ed.store.way(w)
	check(float(p.get("width", 0)) == 7.5 and str((p.get("tags", {}) as Dictionary).get("lanes", "")) == "2", "width and lanes")
	# terrain + removal at the screen centre
	ed._set_tool(MapEditor.Tool.TERRAIN)
	var c := get_viewport().get_visible_rect().size * Vector2(0.35, 0.5)
	_click(c)
	check((ed.store.data.terrain as Array).size() == 1, "terrain spot added by a click")
	ed._set_tool(MapEditor.Tool.REMOVE)
	ed._r_kind.selected = 0
	_click(c)
	check((ed.store.data.remove as Array).size() == 1 and ed.store.data.remove[0].kind == "wall", "wall removal added by a click")
	# delete + undo / redo
	ed._set_tool(MapEditor.Tool.DELETE)
	ed._delete_road()
	check(ed.store.way(w).get("drop", false) == true, "delete road")
	ed.store.undo()
	check(not ed.store.way(w).has("drop"), "undo brings it back")
	ed.store.redo()
	check(ed.store.way(w).get("drop", false) == true, "redo deletes it again")
	ed.store.undo()
	ed._redraw_marks()
	check(ed._marks_mesh.get_surface_count() > 0, "markers drawn")
	# the patch file is what the generator reads: keys, number types
	var txt := FileAccess.get_file_as_string(PatchStore.path)
	f = JSON.parse_string(txt) as Dictionary
	check(f.has("ways") and f.has("terrain") and f.has("remove") and f.has("ignore"), "patch file has every section")
	print("  patch file:\n", txt.substr(0, 900))
	# spot overlay: the same pack as overlay swaps the loaded tiles back in
	var map: MapStreamer = main.map
	var n0 := map._tiles.size()
	var ov := MapPack.open(MapWorld.manifest_path())
	map.set_overlay(ov)
	check(map.overlay_tiles.size() > 0 and map._tiles.size() < n0, "overlay: covered tiles unloaded to stream in again (%d -> %d)" % [n0, map._tiles.size()])
	map.set_overlay(null)
	if shot != "":
		ed.sel = i
		ed.sel_way = w
		ed._set_tool(MapEditor.Tool.HEIGHT)
		ed._h = 220.0
		ed._pitch = 60.0
		_next()
		return
	_next()


func _finish() -> void:
	if shot != "" and ed:
		var img := get_viewport().get_texture().get_image()
		img.save_png(shot)
		print("  shot: ", shot)
	if ed and ed.is_open:
		ed.close()
		check(not get_tree().paused, "closing unpauses")
	print("RESULT %s (%d failed)" % ["ok" if fails == 0 else "FAIL", fails])
	get_tree().quit(1 if fails else 0)
