class_name MapEditor
extends CanvasLayer
## The in-game map editor, phase 1: fix existing roads by hand (Ctrl+E; developer runs only).
##
## Top-down view over the real 3D world with the generator's road centre lines on top (map_data/<map>.edit).
## Every change is a patch in data/map_patches.json (tools/map/patches.py), never a change to the map pack,
## so it survives rebuilds, generator changes and new OSM data. "Rebuild this spot" runs a 2 x 2 km area
## build of the spot in the background and shows its tiles in the running game.
##
## Tools (keys 1-7): Select, Height (height points on the profile, Shift+drag a stretch -> bridge / ground /
## tunnel), Move (drag the road sideways), Width / lanes, Delete road, Terrain (flatten / lower / raise),
## Remove (wall / pillar / building / tree). Mouse: left = the tool, left-drag on empty ground or middle-drag
## = pan, right-drag = turn / tilt, wheel = zoom. Ctrl+Z / Ctrl+Y undo / redo, F = zoom to the selected
## road, Esc / Ctrl+E closes.

enum Tool { SELECT, HEIGHT, MOVE, WIDTH, DELETE, TERRAIN, REMOVE }
const TOOL_NAMES := ["Select", "Height", "Move", "Width", "Delete", "Terrain", "Remove"]
const TOOL_HELP := [
	"Click a road to see what it is and which patches it has.",
	"Profile below: click to add a height point, drag to move it, right-click removes it. Shift+drag on the profile marks a stretch, then Bridge / Ground / Tunnel.",
	"Drag the selected road sideways in the view. The move fades back to the old line 40 m to both sides (drag again further along to extend it). Ctrl+click removes the nearest move point.",
	"Width (m, paved) and lanes for the selected road. 0 = keep the generator's value.",
	"Removes the selected road from the map (OpenStreetMap stays as it is; the patch says to leave it out).",
	"Click the ground: flatten to the height clicked (+ offset), or lower / raise by the amount, within the radius.",
	"Click what has to go: walls and guardrails, pillars and trees within the radius; a building by its outline.",
]
const MIN_H := 25.0
const MAX_H := 4000.0
const FOV := 50.0
const LINE_Y := 0.35               # m: lines float this much over the road
const C_SEL := Color(1.0, 0.55, 0.1)
const C_PATCHED := Color(0.95, 0.25, 0.85)
const C_GHOST := Color(0.2, 0.95, 1.0)
const C_POINT := Color(1.0, 0.95, 0.2)

var main: Node
var is_open := false
var data: EditData
var store: PatchStore
var tool := Tool.SELECT
var sel := -1                       # selected road piece (EditData index)
var sel_way := 0

var _map: MapStreamer
var _truck: Node3D
var _cam: Camera3D
var _prev_cam: Camera3D
var _paused_by_us := false
var _hud_was := true
var _fx := 0.0                      # focus, metres east / north of data.base
var _fy := 0.0
var _fz := 0.0                      # ground height at the focus (m NAP)
var _h := 300.0
var _yaw := 0.0
var _pitch := 60.0
var _drawn_at := Vector3(INF, 0, 0)
var _roads_mesh: ImmediateMesh
var _marks_mesh: ImmediateMesh
var _roads_mi: MeshInstance3D
var _marks_mi: MeshInstance3D
var _pan := false
var _rot := false
var _last_mouse := Vector2.ZERO
var _press_at := Vector2.ZERO
var _move_drag := false             # dragging the selected road sideways
var _move_s := 0.0                  # way-s grabbed
var _move_line := []                # [x, y, h, tx, ty] of the grabbed point on the original line
var _spot: Array = []               # last click in the world [e, n, h] (terrain / remove preview)
var _proc_pid := -1
var _proc_tag := ""
var _proc_t := 0.0

# UI
var _root: Control
var _side: PanelContainer
var _title: Label
var _info: Label
var _help: Label
var _tool_btns: Array[Button] = []
var _box_height: VBoxContainer
var _box_width: VBoxContainer
var _box_terrain: VBoxContainer
var _box_remove: VBoxContainer
var _box_delete: VBoxContainer
var _profile: Control
var _width_spin: SpinBox
var _lanes_spin: SpinBox
var _t_mode: OptionButton
var _t_radius: SpinBox
var _t_value: SpinBox
var _r_kind: OptionButton
var _r_radius: SpinBox
var _status: Label
var _rebuild_btn: Button
var _patch_list: VBoxContainer


func _ready() -> void:
	layer = 13
	process_mode = Node.PROCESS_MODE_ALWAYS
	visible = false
	_map = main.map
	_truck = main.truck
	_cam = Camera3D.new()
	_cam.name = "EditorCamera"
	_cam.physics_interpolation_mode = Node.PHYSICS_INTERPOLATION_MODE_OFF
	_cam.process_mode = Node.PROCESS_MODE_ALWAYS
	_cam.fov = FOV
	main.add_child.call_deferred(_cam)
	_roads_mesh = ImmediateMesh.new()
	_marks_mesh = ImmediateMesh.new()
	_roads_mi = _mesh_node("EditorRoads", _roads_mesh, 10)
	_marks_mi = _mesh_node("EditorMarks", _marks_mesh, 11)
	_build_ui()


func _mesh_node(n: String, m: ImmediateMesh, prio: int) -> MeshInstance3D:
	var mi := MeshInstance3D.new()
	mi.name = n
	mi.mesh = m
	mi.top_level = true
	mi.visible = false
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.vertex_color_use_as_albedo = true
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.no_depth_test = true
	mat.render_priority = prio
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	mi.material_override = mat
	main.add_child.call_deferred(mi)
	return mi


static func allowed() -> bool:
	return OS.is_debug_build()


func toggle() -> void:
	if is_open:
		close()
	else:
		open()


func open() -> void:
	if is_open or not allowed():
		return
	var pm := main.get_node_or_null("PauseMenu")
	if pm and pm.has_method("is_open") and pm.is_open():
		return
	var ms := main.get_node_or_null("MapScreen")
	if ms and ms.is_open:
		return
	if data == null:
		data = EditData.load_for(MapWorld.MAP_DIR, MapWorld.map_name())
		store = PatchStore.new()
		store.changed.connect(_on_patches_changed)
	if not data.ok:
		if main.hud:
			main.hud.show_message("Map editor: map_data/%s.edit is missing. Rebuild the map (build_map.bat --from export) first." % MapWorld.map_name())
		return
	is_open = true
	visible = true
	var tg: Array = _map.local_to_grid_precise(_truck.global_position)
	_fx = float(tg[0]) - data.base_e
	_fy = float(tg[1]) - data.base_n
	_fz = _truck.global_position.y
	_h = 250.0
	_pitch = 62.0
	_prev_cam = get_viewport().get_camera_3d()
	if _prev_cam:
		_yaw = _prev_cam.global_rotation.y
	_cam.make_current()
	if main.hud:
		_hud_was = main.hud.visible
		main.hud.visible = false
	if not get_tree().paused:
		get_tree().paused = true
		_paused_by_us = true
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	_map.process_mode = Node.PROCESS_MODE_ALWAYS
	_roads_mi.visible = true
	_marks_mi.visible = true
	_drawn_at = Vector3(INF, 0, 0)
	if not store.can_write():
		_status.text = "data/map_patches.json is read-only here: run the game from the Godot editor to save patches."
	_set_tool(tool)
	_update_cam()
	_redraw_roads(true)
	_redraw_marks()


func close() -> void:
	if not is_open:
		return
	is_open = false
	visible = false
	_pan = false
	_rot = false
	_move_drag = false
	_map.view_focus = []
	_map.process_mode = Node.PROCESS_MODE_INHERIT
	_roads_mi.visible = false
	_marks_mi.visible = false
	if _prev_cam and is_instance_valid(_prev_cam):
		_prev_cam.make_current()
	if main.hud:
		main.hud.visible = _hud_was
	if _paused_by_us:
		get_tree().paused = false
		_paused_by_us = false


# --- coordinates -------------------------------------------------------------------

func _local(x: float, y: float, h: float) -> Vector3:
	return _map.grid_to_local(x + data.base_e, y + data.base_n, h)


func _to_data(p: Vector3) -> Vector3:
	var g: Array = _map.local_to_grid_precise(p)
	return Vector3(float(g[0]) - data.base_e, float(g[1]) - data.base_n, p.y)


## What the mouse points at in the world: [x, y, h] (data coords) from the collision, else the plane at
## the focus height.
func _world_at(mp: Vector2) -> Vector3:
	var o := _cam.project_ray_origin(mp)
	var d := _cam.project_ray_normal(mp)
	var q := PhysicsRayQueryParameters3D.create(o, o + d * maxf(_h * 6.0, 3000.0))
	q.collide_with_areas = false
	var hit := _cam.get_world_3d().direct_space_state.intersect_ray(q)
	if not hit.is_empty():
		return _to_data(hit.position)
	return _plane_at(mp, _fz)


func _plane_at(mp: Vector2, hz: float) -> Vector3:
	var o := _cam.project_ray_origin(mp)
	var d := _cam.project_ray_normal(mp)
	if absf(d.y) < 1e-4:
		return Vector3(_fx, _fy, hz)
	var t := (hz - o.y) / d.y
	return _to_data(o + d * maxf(t, 0.0))


func _screen(x: float, y: float, h: float) -> Vector2:
	var lp := _local(x, y, h)
	if _cam.is_position_behind(lp):
		return Vector2(-1e5, -1e5)
	return _cam.unproject_position(lp)


# --- frame --------------------------------------------------------------------------

func _process(delta: float) -> void:
	if _proc_pid >= 0:
		_poll_rebuild(delta)
	if not is_open:
		return
	var pan := Vector2.ZERO
	if not _typing():
		if Input.is_physical_key_pressed(KEY_W) or Input.is_physical_key_pressed(KEY_UP): pan.y += 1.0
		if Input.is_physical_key_pressed(KEY_S) or Input.is_physical_key_pressed(KEY_DOWN): pan.y -= 1.0
		if Input.is_physical_key_pressed(KEY_A) or Input.is_physical_key_pressed(KEY_LEFT): pan.x -= 1.0
		if Input.is_physical_key_pressed(KEY_D) or Input.is_physical_key_pressed(KEY_RIGHT): pan.x += 1.0
		if Input.is_physical_key_pressed(KEY_Q): _h = clampf(_h * exp(1.5 * delta), MIN_H, MAX_H)
		if Input.is_physical_key_pressed(KEY_E) and not Input.is_key_pressed(KEY_CTRL): _h = clampf(_h * exp(-1.5 * delta), MIN_H, MAX_H)
	if pan != Vector2.ZERO:
		var v := pan.limit_length(1.0) * _h * 0.9 * delta
		_pan_by(v.x, v.y)
	_update_cam()
	if Vector2(_fx - _drawn_at.x, _fy - _drawn_at.y).length() > maxf(60.0, _h * 0.4) or absf(_h - _drawn_at.z) > _h * 0.35:
		_redraw_roads()


func _typing() -> bool:
	var f := get_viewport().gui_get_focus_owner()
	return f is LineEdit or f is SpinBox


func _pan_by(right: float, up: float) -> void:
	var fwd := Vector2(-sin(_yaw), cos(_yaw))        # data coords: x east, y north; yaw turns the view
	var rgt := Vector2(cos(_yaw), sin(_yaw))
	var d := rgt * right + fwd * up
	_fx += d.x
	_fy += d.y
	# keep the focus on the ground (roads near the focus give the height)
	var p := data.pick(_fx, _fy, 60.0)
	if not p.is_empty():
		_fz = lerpf(_fz, float(p[5]), 0.3)


func _update_cam() -> void:
	var f := _local(_fx, _fy, _fz)
	var pitch := deg_to_rad(_pitch)
	var basis := Basis.from_euler(Vector3(-pitch, _yaw, 0.0))
	var dist := _h / sin(pitch)
	_cam.global_transform = Transform3D(basis, f + basis.z * dist)
	_cam.near = clampf(_h / 400.0, 0.1, 5.0)
	_cam.far = maxf(8000.0, _h * 10.0)
	_map.view_focus = [_fx + data.base_e, _fy + data.base_n]
	_map.view_radius = clampf(_h * 2.5, 800.0, MapStreamer.LOAD_RADIUS)


# --- drawing --------------------------------------------------------------------------

func _road_colour(i: int) -> Color:
	var c := data.cls[i]
	var col := Color(0.95, 0.35, 0.3) if c <= 3 else Color(1.0, 0.85, 0.35) if c <= 9 else \
		Color(0.95, 0.95, 0.95) if c <= 15 else Color(0.55, 0.85, 0.55)
	if store.has_way(data.way_id[i]):
		col = C_PATCHED
	return col


func _redraw_roads(force := false) -> void:
	if data == null or not data.ok:
		return
	_drawn_at = Vector3(_fx, _fy, _h)
	var R := clampf(_h * 3.0, 300.0, 4000.0)
	var paths := _h < 900.0
	var m := _roads_mesh
	m.clear_surfaces()
	var n := 0
	m.surface_begin(Mesh.PRIMITIVE_LINES)
	for i: int in data.roads_near(_fx, _fy, R):
		if not paths and data.cls[i] >= 16:
			continue
		var col := _road_colour(i)
		var p0 := data.first[i]
		for j in data.count[i] - 1:
			var a := p0 + j
			if absf(data.xf(a) - _fx) > R or absf(data.yf(a) - _fy) > R:
				continue
			var cc := col
			if data.built[a] and data.built[a + 1]:
				cc = col.lerp(Color(0.3, 0.6, 1.0), 0.5)      # deck / tunnel ribbon
			m.surface_set_color(cc)
			m.surface_add_vertex(_local(data.xf(a), data.yf(a), data.hf(a) + LINE_Y))
			m.surface_set_color(cc)
			m.surface_add_vertex(_local(data.xf(a + 1), data.yf(a + 1), data.hf(a + 1) + LINE_Y))
			n += 1
	if n == 0:                         # an empty surface is an error
		m.surface_set_color(Color.TRANSPARENT)
		m.surface_add_vertex(Vector3.ZERO)
		m.surface_add_vertex(Vector3.ZERO)
	m.surface_end()
	_roads_mi.global_transform = Transform3D.IDENTITY


func _strip(m: ImmediateMesh, pts: Array, w: float, col: Color) -> void:
	# a flat ribbon w wide along pts ([x, y, h]); started surface PRIMITIVE_TRIANGLES
	for k in pts.size() - 1:
		var a: Vector3 = pts[k]
		var b: Vector3 = pts[k + 1]
		var d := Vector2(b.x - a.x, b.y - a.y)
		if d.length() < 1e-4:
			continue
		var nn := Vector2(-d.y, d.x).normalized() * w * 0.5
		var a0 := _local(a.x + nn.x, a.y + nn.y, a.z + LINE_Y)
		var a1 := _local(a.x - nn.x, a.y - nn.y, a.z + LINE_Y)
		var b0 := _local(b.x + nn.x, b.y + nn.y, b.z + LINE_Y)
		var b1 := _local(b.x - nn.x, b.y - nn.y, b.z + LINE_Y)
		for v in [a0, a1, b0, a1, b1, b0]:
			m.surface_set_color(col)
			m.surface_add_vertex(v)


func _ring(m: ImmediateMesh, x: float, y: float, h: float, r: float, w: float, col: Color) -> void:
	var seg := 32
	for k in seg:
		var t0 := TAU * k / seg
		var t1 := TAU * (k + 1) / seg
		var o0 := _local(x + cos(t0) * r, y + sin(t0) * r, h + LINE_Y)
		var i0 := _local(x + cos(t0) * (r - w), y + sin(t0) * (r - w), h + LINE_Y)
		var o1 := _local(x + cos(t1) * r, y + sin(t1) * r, h + LINE_Y)
		var i1 := _local(x + cos(t1) * (r - w), y + sin(t1) * (r - w), h + LINE_Y)
		for v in [o0, i0, o1, i0, i1, o1]:
			m.surface_set_color(col)
			m.surface_add_vertex(v)


func _dot(m: ImmediateMesh, x: float, y: float, h: float, r: float, col: Color) -> void:
	var seg := 12
	var c := _local(x, y, h + LINE_Y)
	for k in seg:
		var t0 := TAU * k / seg
		var t1 := TAU * (k + 1) / seg
		for v in [c, _local(x + cos(t0) * r, y + sin(t0) * r, h + LINE_Y), _local(x + cos(t1) * r, y + sin(t1) * r, h + LINE_Y)]:
			m.surface_set_color(col)
			m.surface_add_vertex(v)


## Selected road, its patches as markers, the moved line as a ghost, terrain / removal spots as rings.
func _redraw_marks() -> void:
	var m := _marks_mesh
	m.clear_surfaces()
	m.surface_begin(Mesh.PRIMITIVE_TRIANGLES)
	var w := clampf(_h / 120.0, 0.8, 12.0)
	m.surface_set_color(Color.TRANSPARENT)
	for k in 3:
		m.surface_add_vertex(Vector3.ZERO)
	if sel >= 0:
		for i: int in data.pieces_of(sel_way):
			var pts := []
			var p0 := data.first[i]
			for j in data.count[i]:
				pts.append(Vector3(data.xf(p0 + j), data.yf(p0 + j), data.hf(p0 + j)))
			_strip(m, pts, w, Color(C_SEL, 0.85 if i == sel else 0.5))
			# ghost: where the move patch puts it
			if not store.moves(sel_way).is_empty():
				var L := _way_length(sel_way)
				var gp := []
				for j in data.count[i]:
					var a := p0 + j
					var sv := data.s0[i] + data.s[a]
					var dx := store.move_at(sel_way, sv, L)
					var t := data.at_s(i, data.s[a])
					gp.append(Vector3(data.xf(a) - float(t[4]) * dx, data.yf(a) + float(t[3]) * dx, data.hf(a)))
				_strip(m, gp, w * 0.6, Color(C_GHOST, 0.9))
		# height points and move points on the road
		for hp: Array in store.heights(sel_way):
			var at := _way_at(sel_way, float(hp[0]))
			if not at.is_empty():
				_dot(m, at[0], at[1], float(hp[1]), w * 1.4, C_POINT)
		for mp: Array in store.moves(sel_way):
			var at := _way_at(sel_way, float(mp[0]))
			if not at.is_empty():
				var dx := float(mp[1])
				_dot(m, at[0] - float(at[4]) * dx, at[1] + float(at[3]) * dx, at[2], w * 1.2, C_GHOST)
		for kd: Array in store.kinds(sel_way):
			var col := Color(0.3, 0.6, 1.0) if kd[2] == "bridge" else Color(0.45, 0.3, 0.2) if kd[2] == "tunnel" else Color(0.3, 0.8, 0.3)
			var pts := []
			var sv := float(kd[0])
			while sv <= float(kd[1]):
				var at := _way_at(sel_way, sv)
				if not at.is_empty():
					pts.append(Vector3(at[0], at[1], at[2]))
				sv += 4.0
			_strip(m, pts, w * 1.8, Color(col, 0.6))
	for key in ["terrain", "remove"]:
		for t: Dictionary in store.data[key]:
			if not t.has("e"):
				continue
			var x := float(t["e"]) - data.base_e
			var y := float(t["n"]) - data.base_n
			if absf(x - _fx) > 3000.0 or absf(y - _fy) > 3000.0:
				continue
			var hz := _height_near(x, y)
			var col := Color(0.3, 0.9, 0.4) if key == "terrain" else Color(1.0, 0.25, 0.2)
			var r := maxf(float(t.get("r", 2.0)), 2.0)
			_ring(m, x, y, hz, r, maxf(w * 0.5, 0.3), col)
	if not _spot.is_empty() and tool in [Tool.TERRAIN, Tool.REMOVE]:
		var r := _t_radius.value if tool == Tool.TERRAIN else _r_radius.value
		_ring(m, _spot[0], _spot[1], _spot[2], r, maxf(w * 0.3, 0.2), Color(1, 1, 1, 0.8))
	m.surface_end()
	_marks_mi.global_transform = Transform3D.IDENTITY


func _height_near(x: float, y: float) -> float:
	var p := data.pick(x, y, 80.0)
	return float(p[5]) if not p.is_empty() else _fz


func _way_length(w: int) -> float:
	var L := 0.0
	for i: int in data.pieces_of(w):
		L = maxf(L, data.s0[i] + data.piece_length(i))
	return L


## Point at way-s: [x, y, h, tx, ty] from the piece that covers it, or [].
func _way_at(w: int, sv: float) -> Array:
	for i: int in data.pieces_of(w):
		if sv >= data.s0[i] - 0.01 and sv <= data.s0[i] + data.piece_length(i) + 0.01:
			return data.at_s(i, sv - data.s0[i])
	return []


func _on_patches_changed() -> void:
	_redraw_roads(true)
	_redraw_marks()
	_refresh_side()
	if _profile:
		_profile.queue_redraw()


# --- input ----------------------------------------------------------------------------

func _input(event: InputEvent) -> void:
	if not (event is InputEventKey and event.pressed and not event.echo):
		return
	var k := event as InputEventKey
	if k.keycode == KEY_E and k.ctrl_pressed:
		if allowed():
			toggle()
			get_viewport().set_input_as_handled()
		return
	if not is_open:
		return
	if k.keycode == KEY_ESCAPE:
		close()
		get_viewport().set_input_as_handled()
		return
	if _typing():
		return
	if k.ctrl_pressed and k.keycode == KEY_Z:
		_status.text = "Undone." if store.undo() else "Nothing to undo."
	elif k.ctrl_pressed and (k.keycode == KEY_Y or (k.shift_pressed and k.keycode == KEY_Z)):
		_status.text = "Redone." if store.redo() else "Nothing to redo."
	elif k.keycode >= KEY_1 and k.keycode <= KEY_7 and not k.ctrl_pressed:
		_set_tool(k.keycode - KEY_1)
	elif k.keycode == KEY_F and sel >= 0:
		var mid := data.at_s(sel, data.piece_length(sel) / 2)
		_fx = mid[0]
		_fy = mid[1]
		_fz = mid[2]
		_h = clampf(data.piece_length(sel) * 0.8, 60.0, 1500.0)
	elif k.keycode == KEY_DELETE and sel >= 0 and tool == Tool.DELETE:
		_delete_road()
	else:
		return
	get_viewport().set_input_as_handled()


func _unhandled_input(event: InputEvent) -> void:
	if not is_open:
		return
	if event is InputEventMouseButton:
		var mb := event as InputEventMouseButton
		if mb.button_index == MOUSE_BUTTON_WHEEL_UP and mb.pressed:
			_h = clampf(_h / 1.15, MIN_H, MAX_H)
		elif mb.button_index == MOUSE_BUTTON_WHEEL_DOWN and mb.pressed:
			_h = clampf(_h * 1.15, MIN_H, MAX_H)
		elif mb.button_index == MOUSE_BUTTON_MIDDLE:
			_pan = mb.pressed
		elif mb.button_index == MOUSE_BUTTON_RIGHT:
			_rot = mb.pressed
		elif mb.button_index == MOUSE_BUTTON_LEFT:
			if mb.pressed:
				_press_at = mb.position
				_left_down(mb)
			else:
				if _move_drag:
					_move_drag = false
					store.commit()
				elif _pan and mb.position.distance_to(_press_at) < 4.0:
					_click(mb)
				_pan = false
		_last_mouse = mb.position
		get_viewport().set_input_as_handled()
	elif event is InputEventMouseMotion:
		var mm := event as InputEventMouseMotion
		var d := mm.position - _last_mouse
		_last_mouse = mm.position
		if _move_drag:
			_drag_move(mm.position)
		elif _rot:
			_yaw -= d.x * 0.006
			_pitch = clampf(_pitch + d.y * 0.25, 25.0, 90.0)
		elif _pan:
			var mpp := _h * 2.0 * tan(deg_to_rad(FOV) / 2.0) / get_viewport().get_visible_rect().size.y
			_pan_by(-d.x * mpp, d.y * mpp)
		get_viewport().set_input_as_handled()


## Left button down: the tool decides whether this is a drag of its own or a pan / click.
func _left_down(mb: InputEventMouseButton) -> void:
	if tool == Tool.MOVE and sel >= 0:
		if mb.ctrl_pressed:
			_remove_move_point(mb.position)
			return
		var hit := _pick_road(mb.position)
		if not hit.is_empty() and data.way_id[hit[0]] == sel_way:
			_move_s = data.s0[hit[0]] + float(hit[2])
			_move_line = data.at_s(hit[0], float(hit[2]))
			_move_drag = true
			store.begin()
			return
	_pan = true                     # becomes a click on release if the mouse didn't move


func _pick_road(mp: Vector2) -> Array:
	var w := _world_at(mp)
	var r := clampf(_h / 25.0, 3.0, 60.0)
	return data.pick(w.x, w.y, r, w.z)


func _click(mb: InputEventMouseButton) -> void:
	match tool:
		Tool.TERRAIN:
			var w := _world_at(mb.position)
			_spot = [w.x, w.y, w.z]
			_add_terrain(w)
		Tool.REMOVE:
			var w := _world_at(mb.position)
			_spot = [w.x, w.y, w.z]
			_add_remove(w)
		_:
			var hit := _pick_road(mb.position)
			if hit.is_empty():
				sel = -1
				sel_way = 0
			else:
				sel = hit[0]
				sel_way = data.way_id[sel]
			_refresh_side()
			_profile.queue_redraw()
	_redraw_marks()


# --- tools ----------------------------------------------------------------------------

func _set_tool(t: int) -> void:
	tool = t as Tool
	for k in _tool_btns.size():
		_tool_btns[k].button_pressed = k == t
	_help.text = TOOL_HELP[t]
	_box_height.visible = tool == Tool.HEIGHT
	_box_width.visible = tool == Tool.WIDTH
	_box_terrain.visible = tool == Tool.TERRAIN
	_box_remove.visible = tool == Tool.REMOVE
	_box_delete.visible = tool == Tool.DELETE
	_refresh_side()
	_redraw_marks()


func _drag_move(mp: Vector2) -> void:
	var w := _plane_at(mp, float(_move_line[2]))
	var tx := float(_move_line[3])
	var ty := float(_move_line[4])
	# left of the drawing direction is (-ty, tx)
	var dx := (w.x - float(_move_line[0])) * -ty + (w.y - float(_move_line[1])) * tx
	dx = snappedf(dx, 0.05)
	var L := _way_length(sel_way)
	var pts := store.moves(sel_way).duplicate(true)
	if pts.is_empty():
		# a short plateau around the grab with 32 m fades: the generator smooths the line afterwards, a sharp
		# peak would come out lower than dragged
		pts = [[maxf(_move_s - 40.0, 0.0), 0.0], [minf(_move_s + 40.0, L), 0.0]]
		if _move_s - 40.0 <= 0.0:
			pts[0] = [0.0, dx]
		elif _move_s - 8.0 > 0.0:
			pts.append([_move_s - 8.0, dx])
		if _move_s + 40.0 >= L:
			pts[1] = [L, dx]
		elif _move_s + 8.0 < L:
			pts.append([_move_s + 8.0, dx])
	var near := -1
	for k in pts.size():
		if absf(float(pts[k][0]) - _move_s) < 3.0:
			near = k
	for k in pts.size():
		var ds := absf(float(pts[k][0]) - _move_s)
		if ds > 7.5 and ds < 8.5:
			pts[k][1] = dx                  # the plateau around this grab follows
	if near >= 0:
		pts[near][1] = dx
	else:
		pts.append([_move_s, dx])
		# beyond the outermost points: fade back to the old line 40 m further on
		pts.sort_custom(func(a, b) -> bool: return float(a[0]) < float(b[0]))
		if float(pts[0][0]) >= _move_s - 0.01 and _move_s > 0.5:
			pts.insert(0, [maxf(_move_s - 40.0, 0.0), 0.0])
		if float(pts[-1][0]) <= _move_s + 0.01 and _move_s < L - 0.5:
			pts.append([minf(_move_s + 40.0, L), 0.0])
	store.set_moves(sel_way, pts)
	_status.text = "Moving %.2f m to the %s at %.0f m." % [absf(dx), "left" if dx >= 0 else "right", _move_s]
	_redraw_marks()


func _remove_move_point(mp: Vector2) -> void:
	var pts := store.moves(sel_way).duplicate(true)
	if pts.is_empty():
		return
	var best := -1
	var bd := 40.0
	for k in pts.size():
		var at := _way_at(sel_way, float(pts[k][0]))
		if at.is_empty():
			continue
		var dx := float(pts[k][1])
		var sp := _screen(at[0] - float(at[4]) * dx, at[1] + float(at[3]) * dx, at[2])
		var d := sp.distance_to(mp)
		if d < bd:
			bd = d
			best = k
	if best >= 0:
		store.begin()
		pts.remove_at(best)
		store.set_moves(sel_way, pts)
		store.commit()


func _add_terrain(w: Vector3) -> void:
	var mode: String = ["flatten", "lower", "raise"][_t_mode.selected]
	var v := _t_value.value
	if mode == "flatten":
		v = w.z + _t_value.value
	store.begin()
	store.add_terrain(w.x + data.base_e, w.y + data.base_n, _t_radius.value, maxf(_t_radius.value * 0.6, 3.0), mode, v)
	store.commit()
	_status.text = "Terrain: %s at %.0f, %.0f (r %.0f m)." % [mode, w.x + data.base_e, w.y + data.base_n, _t_radius.value]


func _add_remove(w: Vector3) -> void:
	var kind: String = ["wall", "pillar", "building", "tree"][_r_kind.selected]
	store.begin()
	if kind == "building":
		var b := data.building_at(w.x, w.y)
		if b < 0:
			_status.text = "No building there."
			store.commit()
			return
		store.add_remove("building", data.b_x[b] + data.base_e, data.b_y[b] + data.base_n, 0.0, data.b_id[b])
		_status.text = "Building %d removed." % data.b_id[b]
	else:
		store.add_remove(kind, w.x + data.base_e, w.y + data.base_n, _r_radius.value)
		_status.text = "%s within %.0f m removed." % [kind.capitalize(), _r_radius.value]
	store.commit()


func _delete_road() -> void:
	if sel < 0:
		return
	store.begin()
	store.set_value(sel_way, "drop", true)
	store.set_value(sel_way, "note", "deleted in the map editor (%s)" % data.name_of(sel))
	store.commit()
	_status.text = "Road %d is left out from the next build (Ctrl+Z brings it back)." % sel_way


func _apply_width() -> void:
	if sel < 0:
		return
	store.begin()
	store.set_value(sel_way, "width", _width_spin.value if _width_spin.value > 0.0 else null)
	if _lanes_spin.value > 0:
		store.set_tag(sel_way, "lanes", str(int(_lanes_spin.value)))
	else:
		var p := store.way(sel_way)
		if p.has("tags"):
			(p["tags"] as Dictionary).erase("lanes")
	store.commit()


func _apply_kind(kind: String) -> void:
	var pv := _profile as ProfileView
	if sel < 0 or pv.sel_a < 0.0:
		_status.text = "Shift+drag on the profile first to mark the stretch."
		return
	store.begin()
	store.set_kind(sel_way, minf(pv.sel_a, pv.sel_b), maxf(pv.sel_a, pv.sel_b), kind)
	store.commit()
	pv.sel_a = -1.0
	_status.text = "Stretch set to %s (applied on the next rebuild)." % (kind if kind != "" else "the generator's choice")


func _clear_road() -> void:
	if sel < 0:
		return
	store.begin()
	store.clear_way(sel_way)
	store.commit()


func _remove_spots_here() -> void:
	if _spot.is_empty():
		return
	var near := store.spots_near(_spot[0] + data.base_e, _spot[1] + data.base_n, 2.0)
	if near.is_empty():
		_status.text = "No terrain / removal patch at the last clicked spot."
		return
	store.begin()
	near.sort_custom(func(a, b) -> bool: return a[1] > b[1])
	for q: Array in near:
		store.remove_spot(q[0], q[1])
	store.commit()
	_status.text = "%d patch(es) at that spot undone." % near.size()


# --- rebuild this spot ------------------------------------------------------------------

func _rebuild_spot() -> void:
	if _proc_pid >= 0:
		_status.text = "A rebuild is already running."
		return
	if OS.get_name() != "Windows":
		_status.text = "Rebuild this spot runs build_map.bat (Windows only)."
		return
	var e := roundi(_fx + data.base_e)
	var n := roundi(_fy + data.base_n)
	_proc_tag = MapWorld.map_name() + "_spot"
	_map.set_overlay(null)          # let go of the old spot pack: the build replaces it
	var bat := ProjectSettings.globalize_path("res://tools/map/build_map.bat")
	OS.set_environment("NLMAP_NOPAUSE", "1")
	_proc_pid = OS.create_process("cmd.exe", ["/c", "call", bat, "--area", "%d,%d" % [e, n], "--name", _proc_tag,
		"--no-checkpoints", "--jobs", "0"], true)
	_proc_t = 0.0
	if _proc_pid < 0:
		_status.text = "Could not start build_map.bat."
		return
	_rebuild_btn.disabled = true
	_status.text = "Rebuilding the 2 x 2 km around %d, %d (a window shows the build; about 2-4 minutes)..." % [e, n]


func _poll_rebuild(delta: float) -> void:
	_proc_t += delta
	if OS.is_process_running(_proc_pid):
		if is_open and int(_proc_t) % 5 == 0:
			_status.text = "Rebuilding this spot... %d s" % int(_proc_t)
		return
	_proc_pid = -1
	_rebuild_btn.disabled = false
	var man := MapWorld.MAP_DIR.path_join(_proc_tag + ".json")
	var p := MapPack.open(man) if FileAccess.file_exists(man) else null
	if p == null:
		_status.text = "The spot build failed: see map_data/%s.build.log." % _proc_tag
		return
	_map.set_overlay(p)
	_status.text = "Spot rebuilt in %d s: its tiles are shown now. The full map gets it on the next build_map.bat run." % int(_proc_t)
	if main.hud and not is_open:
		main.hud.show_message("Map editor: the spot rebuild is done.")


# --- UI -------------------------------------------------------------------------------

func _build_ui() -> void:
	_root = Control.new()
	_root.set_anchors_preset(Control.PRESET_FULL_RECT)
	_root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_root.theme = UiTheme.get_theme()
	add_child(_root)
	_side = PanelContainer.new()
	_side.set_anchors_preset(Control.PRESET_RIGHT_WIDE)
	_side.custom_minimum_size = Vector2(400, 0)
	_side.offset_left = -410
	_side.clip_contents = true
	_side.offset_right = -10
	_side.offset_top = 10
	_side.offset_bottom = -10
	_root.add_child(_side)
	var sc := ScrollContainer.new()
	sc.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_side.add_child(sc)
	var v := VBoxContainer.new()
	v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	v.add_theme_constant_override("separation", 6)
	sc.add_child(v)
	_title = Label.new()
	_title.text = "Map editor"
	_title.add_theme_font_size_override("font_size", 20)
	v.add_child(_title)
	var grid := GridContainer.new()
	grid.columns = 4
	v.add_child(grid)
	for k in TOOL_NAMES.size():
		var b := Button.new()
		b.text = "%d %s" % [k + 1, TOOL_NAMES[k]]
		b.add_theme_font_size_override("font_size", 14)
		b.custom_minimum_size = Vector2(86, 0)
		b.toggle_mode = true
		b.focus_mode = Control.FOCUS_NONE
		b.pressed.connect(_set_tool.bind(k))
		grid.add_child(b)
		_tool_btns.append(b)
	_help = _wrap(v, "", 13, Color(0.8, 0.8, 0.8))
	_info = _wrap(v, "", 14, Color.WHITE)

	_box_height = VBoxContainer.new()
	v.add_child(_box_height)
	var pv := ProfileView.new()
	pv.ed = self
	pv.custom_minimum_size = Vector2(350, 200)
	_box_height.add_child(pv)
	_profile = pv
	var kr := HBoxContainer.new()
	_box_height.add_child(kr)
	for kd in [["Bridge", "bridge"], ["Ground", "ground"], ["Tunnel", "tunnel"], ["Auto", ""]]:
		var b := Button.new()
		b.text = kd[0]
		b.focus_mode = Control.FOCUS_NONE
		b.pressed.connect(_apply_kind.bind(kd[1]))
		kr.add_child(b)
	var clr := Button.new()
	clr.text = "Clear height points"
	clr.focus_mode = Control.FOCUS_NONE
	clr.pressed.connect(func() -> void:
		if sel >= 0:
			store.begin(); store.set_heights(sel_way, []); store.commit())
	_box_height.add_child(clr)

	_box_width = VBoxContainer.new()
	v.add_child(_box_width)
	_width_spin = _spin(_box_width, "Paved width (m)", 0.0, 40.0, 0.1)
	_lanes_spin = _spin(_box_width, "Lanes (all directions)", 0, 8, 1)
	var ab := Button.new()
	ab.text = "Apply"
	ab.focus_mode = Control.FOCUS_NONE
	ab.pressed.connect(_apply_width)
	_box_width.add_child(ab)

	_box_delete = VBoxContainer.new()
	v.add_child(_box_delete)
	var db := Button.new()
	db.text = "Delete this road (Del)"
	db.focus_mode = Control.FOCUS_NONE
	db.pressed.connect(_delete_road)
	_box_delete.add_child(db)

	_box_terrain = VBoxContainer.new()
	v.add_child(_box_terrain)
	_t_mode = _option(_box_terrain, "Mode", ["Flatten (to the clicked height + value)", "Lower by value", "Raise by value"])
	_t_radius = _spin(_box_terrain, "Radius (m)", 2.0, 100.0, 1.0)
	_t_radius.value = 10.0
	_t_value = _spin(_box_terrain, "Value (m)", -20.0, 20.0, 0.1)
	_t_value.value = 0.0

	_box_remove = VBoxContainer.new()
	v.add_child(_box_remove)
	_r_kind = _option(_box_remove, "What", ["Walls and guardrails", "Pillars", "Building (click it)", "Trees"])
	_r_radius = _spin(_box_remove, "Radius (m)", 1.0, 60.0, 0.5)
	_r_radius.value = 5.0
	var ub := Button.new()
	ub.text = "Remove patches at the clicked spot"
	ub.focus_mode = Control.FOCUS_NONE
	ub.pressed.connect(_remove_spots_here)
	_box_remove.add_child(ub)

	var cb := Button.new()
	cb.text = "Clear this road's patches"
	cb.focus_mode = Control.FOCUS_NONE
	cb.pressed.connect(_clear_road)
	v.add_child(cb)
	_patch_list = VBoxContainer.new()
	v.add_child(_patch_list)
	var row := HBoxContainer.new()
	v.add_child(row)
	for bd in [["Undo", func() -> void: store.undo()], ["Redo", func() -> void: store.redo()]]:
		var b := Button.new()
		b.text = bd[0]
		b.focus_mode = Control.FOCUS_NONE
		b.pressed.connect(bd[1])
		row.add_child(b)
	_rebuild_btn = Button.new()
	_rebuild_btn.text = "Rebuild this spot (2 x 2 km)"
	_rebuild_btn.focus_mode = Control.FOCUS_NONE
	_rebuild_btn.pressed.connect(_rebuild_spot)
	v.add_child(_rebuild_btn)
	var close_b := Button.new()
	close_b.text = "Close (Esc)"
	close_b.focus_mode = Control.FOCUS_NONE
	close_b.pressed.connect(close)
	v.add_child(close_b)
	_status = _wrap(v, "", 13, Color(1.0, 0.85, 0.5))


func _wrap(parent: Control, t: String, fs: int, col: Color) -> Label:
	var l := Label.new()
	l.text = t
	l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	l.custom_minimum_size = Vector2(340, 0)
	l.add_theme_font_size_override("font_size", fs)
	l.add_theme_color_override("font_color", col)
	parent.add_child(l)
	return l


func _spin(parent: Control, label: String, lo: float, hi: float, step: float) -> SpinBox:
	var r := HBoxContainer.new()
	parent.add_child(r)
	var l := Label.new()
	l.text = label
	l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	r.add_child(l)
	var s := SpinBox.new()
	s.min_value = lo
	s.max_value = hi
	s.step = step
	s.custom_minimum_size = Vector2(110, 0)
	r.add_child(s)
	return s


func _option(parent: Control, label: String, items: Array) -> OptionButton:
	var l := Label.new()
	l.text = label
	parent.add_child(l)
	var o := OptionButton.new()
	for it in items:
		o.add_item(it)
	o.focus_mode = Control.FOCUS_NONE
	parent.add_child(o)
	return o


func _refresh_side() -> void:
	if _info == null or data == null:
		return
	if sel < 0:
		_info.text = "No road selected. Click a road (tool 1, 2, 3, 4 or 5)."
	else:
		var i := sel
		var L := _way_length(sel_way)
		var t := "%s  (%s)\nOSM way %d, %d piece(s), %.0f m\nlanes %d, width %.1f m, layer %d%s%s" % [
			data.name_of(i) if data.name_of(i) != "" else "(no name)", data.class_name_of(i), sel_way,
			data.pieces_of(sel_way).size(), L, data.lanes[i], data.width[i], data.layer_of(i),
			", bridge" if data.flags[i] & EditData.F_BRIDGE else "", ", tunnel" if data.flags[i] & EditData.F_TUNNEL else ""]
		var p := store.way(sel_way)
		if not p.is_empty():
			var parts := []
			for k in p:
				if k != "note":
					parts.append(k)
			t += "\nPatched: " + ", ".join(parts)
		_info.text = t
		if tool == Tool.WIDTH:
			_width_spin.set_value_no_signal(float(p.get("width", 0.0)))
			_lanes_spin.set_value_no_signal(float((p.get("tags", {}) as Dictionary).get("lanes", 0)))
	for c in _patch_list.get_children():
		c.queue_free()
	var nw := (store.data["ways"] as Dictionary).size()
	var lbl := Label.new()
	lbl.text = "Patches in the file: %d roads, %d terrain spots, %d removals" % [nw, (store.data["terrain"] as Array).size(), (store.data["remove"] as Array).size()]
	lbl.add_theme_font_size_override("font_size", 12)
	_patch_list.add_child(lbl)


## The selected way's height profile: road height (orange), ground profile (green), built parts (blue
## bands), patched stretches (coloured bands along the bottom), height points (yellow).
class ProfileView extends Control:
	var ed: MapEditor
	var sel_a := -1.0
	var sel_b := -1.0
	var _drag_pt := -1
	var _shift_drag := false
	var _s1 := 1.0
	var _h0 := 0.0
	var _h1 := 1.0
	const PAD := 26.0

	func _ready() -> void:
		mouse_filter = Control.MOUSE_FILTER_STOP

	func _xs(sv: float) -> float:
		return PAD + (size.x - PAD - 6.0) * sv / maxf(_s1, 1e-6)

	func _ys(hv: float) -> float:
		return size.y - 18.0 - (size.y - 26.0) * (hv - _h0) / maxf(_h1 - _h0, 1e-6)

	func _sv(px: float) -> float:
		return clampf((px - PAD) / maxf(size.x - PAD - 6.0, 1.0) * _s1, 0.0, _s1)

	func _hv(py: float) -> float:
		return _h0 + (size.y - 18.0 - py) / maxf(size.y - 26.0, 1.0) * (_h1 - _h0)

	func _samples() -> Array:
		var out := []
		var d := ed.data
		for i: int in d.pieces_of(ed.sel_way):
			var p0 := d.first[i]
			for j in d.count[i]:
				out.append([d.s0[i] + d.s[p0 + j], d.hf(p0 + j), d.gf(p0 + j), d.built[p0 + j]])
		return out

	func _draw() -> void:
		draw_rect(Rect2(Vector2.ZERO, size), Color(0.08, 0.09, 0.1, 0.9))
		if ed == null or ed.sel < 0:
			draw_string(get_theme_default_font(), Vector2(10, 24), "Select a road to see its height profile", HORIZONTAL_ALIGNMENT_LEFT, -1, 13)
			return
		var sm := _samples()
		if sm.size() < 2:
			return
		_s1 = maxf(float(sm[-1][0]), 1.0)
		var lo := INF
		var hi := -INF
		for q: Array in sm:
			lo = minf(lo, minf(q[1], q[2]))
			hi = maxf(hi, maxf(q[1], q[2]))
		for hp: Array in ed.store.heights(ed.sel_way):
			lo = minf(lo, float(hp[1]))
			hi = maxf(hi, float(hp[1]))
		var pad := maxf((hi - lo) * 0.15, 1.0)
		_h0 = lo - pad
		_h1 = hi + pad
		var f := get_theme_default_font()
		for k in 5:
			var hv := lerpf(_h0, _h1, k / 4.0)
			draw_line(Vector2(PAD, _ys(hv)), Vector2(size.x, _ys(hv)), Color(1, 1, 1, 0.08))
			draw_string(f, Vector2(2, _ys(hv) + 4), "%.0f" % hv, HORIZONTAL_ALIGNMENT_LEFT, -1, 10, Color(1, 1, 1, 0.5))
		for k in range(1, sm.size()):
			if sm[k][3] and sm[k - 1][3]:
				draw_rect(Rect2(_xs(sm[k - 1][0]), 2, _xs(sm[k][0]) - _xs(sm[k - 1][0]), size.y - 20), Color(0.3, 0.55, 1.0, 0.18))
		for kd: Array in ed.store.kinds(ed.sel_way):
			var col := Color(0.3, 0.6, 1.0) if kd[2] == "bridge" else Color(0.55, 0.38, 0.25) if kd[2] == "tunnel" else Color(0.3, 0.8, 0.3)
			draw_rect(Rect2(_xs(float(kd[0])), size.y - 16, _xs(float(kd[1])) - _xs(float(kd[0])), 6), col)
		var gl := PackedVector2Array()
		var hl := PackedVector2Array()
		for q: Array in sm:
			gl.append(Vector2(_xs(q[0]), _ys(q[2])))
			hl.append(Vector2(_xs(q[0]), _ys(q[1])))
		draw_polyline(gl, Color(0.45, 0.8, 0.4), 1.5)
		draw_polyline(hl, Color(1.0, 0.55, 0.1), 2.0)
		var hp := ed.store.heights(ed.sel_way)
		if hp.size() >= 2:
			var pl := PackedVector2Array()
			for q: Array in hp:
				pl.append(Vector2(_xs(float(q[0])), _ys(float(q[1]))))
			draw_polyline(pl, Color(1.0, 0.95, 0.2, 0.5), 1.0)
		for q: Array in hp:
			draw_circle(Vector2(_xs(float(q[0])), _ys(float(q[1]))), 5.0, Color(1.0, 0.95, 0.2))
		if sel_a >= 0.0:
			var a := _xs(minf(sel_a, sel_b))
			var b := _xs(maxf(sel_a, sel_b))
			draw_rect(Rect2(a, 0, b - a, size.y - 18), Color(1, 1, 1, 0.15))
		draw_string(f, Vector2(PAD, size.y - 2), "0 m", HORIZONTAL_ALIGNMENT_LEFT, -1, 10, Color(1, 1, 1, 0.6))
		draw_string(f, Vector2(size.x - 60, size.y - 2), "%.0f m" % _s1, HORIZONTAL_ALIGNMENT_LEFT, -1, 10, Color(1, 1, 1, 0.6))

	func _point_at(p: Vector2) -> int:
		var hp := ed.store.heights(ed.sel_way)
		for k in hp.size():
			if Vector2(_xs(float(hp[k][0])), _ys(float(hp[k][1]))).distance_to(p) < 8.0:
				return k
		return -1

	func _gui_input(event: InputEvent) -> void:
		if ed == null or ed.sel < 0:
			return
		if event is InputEventMouseButton:
			var mb := event as InputEventMouseButton
			if mb.button_index == MOUSE_BUTTON_LEFT and mb.pressed:
				if mb.shift_pressed:
					_shift_drag = true
					sel_a = _sv(mb.position.x)
					sel_b = sel_a
				else:
					_drag_pt = _point_at(mb.position)
					ed.store.begin()
					if _drag_pt < 0:
						var hp := ed.store.heights(ed.sel_way).duplicate(true)
						hp.append([_sv(mb.position.x), _hv(mb.position.y)])
						ed.store.set_heights(ed.sel_way, hp)
						_drag_pt = _point_at(mb.position)
			elif mb.button_index == MOUSE_BUTTON_LEFT and not mb.pressed:
				if _shift_drag:
					_shift_drag = false
					if absf(sel_b - sel_a) < 1.0:
						sel_a = -1.0
				else:
					_drag_pt = -1
					ed.store.commit()
			elif mb.button_index == MOUSE_BUTTON_RIGHT and mb.pressed:
				var k := _point_at(mb.position)
				if k >= 0:
					ed.store.begin()
					var hp := ed.store.heights(ed.sel_way).duplicate(true)
					hp.remove_at(k)
					ed.store.set_heights(ed.sel_way, hp)
					ed.store.commit()
			accept_event()
			queue_redraw()
		elif event is InputEventMouseMotion:
			var mm := event as InputEventMouseMotion
			if _shift_drag:
				sel_b = _sv(mm.position.x)
				queue_redraw()
			elif _drag_pt >= 0:
				var hp := ed.store.heights(ed.sel_way).duplicate(true)
				hp[_drag_pt] = [_sv(mm.position.x), _hv(mm.position.y)]
				ed.store.set_heights(ed.sel_way, hp)
				# the list is sorted: find the point again
				_drag_pt = _point_at(mm.position)
				ed._redraw_marks()
				queue_redraw()
			accept_event()
