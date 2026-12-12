class_name MapScreen
extends CanvasLayer
## The map screen (M; controller D-pad up; wheel: a button bound in F2 as "Map screen").
##
## The map is the game world itself, seen from above: the camera rises from the truck and
## zooms out. Three zoom levels blend into each other:
##   street (up to ~1.3 km high): the real 3D world around the truck, tilted camera;
##   region (to ~30 km): straight down, the scenery fades into a clean daylight map
##           (overview layer from the map builder: water, towns, industry, green; roads from
##           the road graph, drawn with a fixed width on screen);
##   country: the same clean map with only the main roads.
## While the map is open the tile streamer also loads tiles around the map's focus (street zoom only),
## so the 3D view works anywhere; not-yet-loaded ground shows as a plain plane until its tile arrives.
## Right mouse drag turns the view at street zoom; zooming out turns it back to north up.
## Drawn on top: the route (and the legs after each stop), the truck, destination + stops,
## company yards with their jobs, the current job's pickup / delivery, and the layers
## height / weight limits and truck toll (needs a map built with road graph v5).
## Click (or controller A) on the map: set the destination / add a stop there; click a company:
## its jobs. Single player: the game is paused while the map is open (co-op: the world keeps
## running, see pause_world).

const MIN_H := 150.0
const MAX_H := 400000.0
const OPEN_H := 900.0
const OPEN_TIME := 0.7
const MAP_FOV := 50.0
const TILT := 52.0                 # deg below the horizon at street zoom
const CHUNK := 4000.0              # m: road drawing chunks
const STREAM_H := 2600.0           # m: below this height tiles load around the map focus
const FLAT_H := 1300.0             # m: straight down (and north up) from here
const GROUND_Y := -8.0             # m NAP: plain plane under tiles that aren't loaded yet (below the deepest polder)
const MARKER_R := 11.0             # px: click radius of markers

const C_LAND := Color(0.87, 0.89, 0.81)
const C_WATER := Color(0.62, 0.78, 0.91)
const C_BUILT := Color(0.89, 0.86, 0.82)
const C_INDUSTRY := Color(0.85, 0.83, 0.88)
const C_GREEN := Color(0.74, 0.84, 0.66)
const C_SAND := Color(0.94, 0.90, 0.75)
const C_MINOR := Color(1.0, 1.0, 1.0)
const C_MINOR_CASE := Color(0.70, 0.70, 0.70)
const C_MID := Color(0.99, 0.86, 0.55)
const C_MID_CASE := Color(0.72, 0.58, 0.32)
const C_MAJOR := Color(0.86, 0.40, 0.42)
const C_MAJOR_CASE := Color(0.52, 0.20, 0.22)
const C_TOLL := Color(0.55, 0.25, 0.90, 0.8)
const C_ROUTE := Color(1.0, 0.55, 0.1)
const C_ROUTE_CASE := Color(0.35, 0.16, 0.0)
const C_TRUCK := Color(0.25, 0.65, 1.0)
const C_DEST := Color(0.2, 0.75, 0.35)
const C_STOP := Color(0.95, 0.75, 0.15)

var main: Node                     # main.gd
var is_open := false
var pause_world := true            # single player; co-op (later) keeps the world running
var layers := {"companies": true, "limits": true, "toll": false}

var _map: MapStreamer
var _g: RoadGraph
var _nav: Navigator
var _jobs: JobManager
var _truck: Truck
var _cam: Camera3D
var _prev_cam: Camera3D
var _env: Environment
var _paused_by_us := false
var _hud_was := true

# view: focus point (graph coordinates: grid metres - graph base), camera height above it
var _fx := 0.0
var _fy := 0.0
var _yf := 0.0                     # local height of the ground plane under the map (truck height)
var _h := OPEN_H
var _want_h := OPEN_H
var _anim := 1.0
var _from_xf := Transform3D()
var _from_fov := 60.0
var _ca := 0.0                     # how much of the clean map shows (0 = 3D world only)
var _ppm := 1.0                    # px per m at the focus
var _yaw := 0.0                    # view rotation (rad, 0 = north up), street zoom only
var _rot_drag := false
var _rot_px := 0.0
var _ground: MeshInstance3D
var _drag := false
var _drag_px := 0.0
var _pad_used := false
var _wheel_prev := false
var _built := false
var _side_t := 0.0
var _selected := ""                # company id shown in the side panel

# drawing
var _root: Control
var _clean: Control
var _layer: Node2D
var _overview: MeshInstance2D
var _road_layers := {}             # name -> [Node2D, ShaderMaterial, px, metres]
var _n_meshes := 0
var _over: Control
var _limits: Array = []            # [Vector3 graph x, y, h, text]
var _shields: Array = []           # [Vector3, text]
var _has_overview := false

# panels
var _side: PanelContainer
var _route_box: VBoxContainer
var _company_box: VBoxContainer
var _layer_box: VBoxContainer
var _menu: PanelContainer
var _menu_box: VBoxContainer
var _toast: Label
var _toast_t := 0.0
var _scale_lbl: Label


func _ready() -> void:
	add_to_group("map_screen")
	layer = 12
	process_mode = Node.PROCESS_MODE_ALWAYS
	visible = false
	_map = main.map
	_nav = main.nav
	_jobs = main.jobs
	_truck = main.truck
	_g = _nav.graph
	_cam = Camera3D.new()
	_cam.name = "MapCamera"
	_cam.physics_interpolation_mode = Node.PHYSICS_INTERPOLATION_MODE_OFF
	_cam.process_mode = Node.PROCESS_MODE_ALWAYS
	_cam.fov = MAP_FOV
	main.add_child.call_deferred(_cam)
	_ground = MeshInstance3D.new()
	_ground.name = "MapGround"
	var pm := PlaneMesh.new()
	pm.size = Vector2(60000.0, 60000.0)
	var gm := StandardMaterial3D.new()
	gm.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	gm.albedo_color = C_LAND.darkened(0.25)
	pm.material = gm
	_ground.mesh = pm
	_ground.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_ground.visible = false
	_ground.top_level = true
	main.add_child.call_deferred(_ground)
	_build_ui()


# --- open / close ------------------------------------------------------------

func open() -> void:
	if is_open:
		return
	var pm := main.get_node_or_null("PauseMenu")
	if pm and pm.has_method("is_open") and pm.is_open():
		return
	var ed := main.get_node_or_null("MapEditor")
	if ed and ed.is_open:
		return
	if not _built:
		_build_data()
	is_open = true
	visible = true
	_prev_cam = get_viewport().get_camera_3d()
	_from_xf = _prev_cam.global_transform if _prev_cam else Transform3D()
	_from_fov = _prev_cam.fov if _prev_cam else MAP_FOV
	var tp := _truck_xy()
	_fx = tp.x
	_fy = tp.y
	_yf = _truck.global_position.y
	_h = OPEN_H
	_want_h = OPEN_H
	_anim = 0.0
	_yaw = 0.0
	_selected = ""
	_close_menu()
	_setup_env()
	_cam.make_current()
	if main.hud:
		_hud_was = main.hud.visible
		main.hud.visible = false
	if pause_world and not get_tree().paused:
		get_tree().paused = true
		_paused_by_us = true
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	_map.process_mode = Node.PROCESS_MODE_ALWAYS     # keep streaming tiles while the game is paused
	_ground.visible = true
	_update_view(0.0)
	_refresh_side()


func close() -> void:
	if not is_open:
		return
	is_open = false
	visible = false
	_drag = false
	_rot_drag = false
	_map.view_focus = []
	_map.process_mode = Node.PROCESS_MODE_INHERIT
	_ground.visible = false
	_cam.cull_mask = 0xFFFFF
	_close_menu()
	if _prev_cam and is_instance_valid(_prev_cam):
		_prev_cam.make_current()
	if main.hud:
		main.hud.visible = _hud_was
	if _paused_by_us:
		get_tree().paused = false
		_paused_by_us = false


## Grid [E, N] of the spot in the middle of the map view ([] while closed). Used by Ctrl+G (Street View).
func focus_grid() -> Array:
	if not is_open or _g == null:
		return []
	return [_fx + _g.base_e, _fy + _g.base_n]


func toggle() -> void:
	if is_open:
		close()
	else:
		open()


## The camera gets its own copy of the sky with the fog pushed out with the height.
func _setup_env() -> void:
	if _env == null:
		var we := get_tree().root.find_children("*", "WorldEnvironment", true, false)
		if not we.is_empty() and (we[0] as WorldEnvironment).environment:
			_env = (we[0] as WorldEnvironment).environment.duplicate() as Environment
			_env.ssao_enabled = false
			_cam.environment = _env


# --- data ---------------------------------------------------------------------

func _build_data() -> void:
	_built = true
	var t0 := Time.get_ticks_msec()
	_load_overview()
	# roads: one line mesh per 4 km chunk and class; the shader widens them on the GPU, so zooming
	# never redraws anything (the widths are uniforms set every frame)
	var buckets := {}                 # [chunk, group] -> [verts, offsets, indices]
	for e in _g.edge_count:
		var p0 := _g.e_p0[e]
		var np := _g.e_np[e]
		if np < 2:
			continue
		var k := Vector2i(floori(_g.pts[p0 * 3] / CHUNK), floori(_g.pts[p0 * 3 + 1] / CHUNK))
		var pl := PackedVector2Array()
		for j in np:
			var i := (p0 + j) * 3
			var q := Vector2(_g.pts[i], -_g.pts[i + 1])
			if pl.size() > 0 and j < np - 1 and pl[pl.size() - 1].distance_squared_to(q) < 9.0:
				continue
			pl.append(q)
		var c: int = _g.e_cls[e]
		var group := "major" if c <= 3 else "mid" if c <= 7 else "minor"
		_add_strip(buckets, [k, group], pl)
		if _g.is_toll(e):
			_add_strip(buckets, [k, "toll"], pl)
	for key in buckets:
		var arr: Array = buckets[key]
		if (arr[2] as PackedInt32Array).is_empty():
			continue
		var arrays := []
		arrays.resize(Mesh.ARRAY_MAX)
		arrays[Mesh.ARRAY_VERTEX] = arr[0]
		arrays[Mesh.ARRAY_TEX_UV] = arr[1]
		arrays[Mesh.ARRAY_INDEX] = arr[2]
		var mesh := ArrayMesh.new()
		mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
		var group: String = key[1]
		var names := ["toll"] if group == "toll" else [group + "_case", group]
		for nm in names:
			var mi := MeshInstance2D.new()
			mi.mesh = mesh
			mi.use_parent_material = true     # the layer's road shader (width + colour)
			_road_layers[nm][0].add_child(mi)
		_n_meshes += 1
	# limit signs (one per value per 80 m) and road number shields (one per number per ~3 km)
	var seen := {}
	var shield_seen := {}
	for e in _g.edge_count:
		var mh := _g.max_height_of(e)
		var mw := _g.max_weight_of(e)
		var mid := _g.point(_g.e_p0[e] + _g.e_np[e] / 2)
		for item in [[mh, "%.1f m" % mh], [float(mw), "%d t" % mw]]:
			if float(item[0]) <= 0.0:
				continue
			var key := "%s|%d|%d" % [item[1], floori(mid.x / 80.0), floori(mid.y / 80.0)]
			if seen.has(key):
				continue
			seen[key] = true
			_limits.append([mid, str(item[1])])
		if _g.e_cls[e] <= 2:
			var nm := _g.name_of(e)
			if nm.length() <= 5 and nm.length() >= 2 and (nm[0] == "A" or nm[0] == "N" or nm[0] == "E") and nm.substr(1).is_valid_int():
				var sk := "%s|%d|%d" % [nm, floori(mid.x / 3000.0), floori(mid.y / 3000.0)]
				if not shield_seen.has(sk):
					shield_seen[sk] = true
					_shields.append([mid, nm])
	print("map screen: %d road meshes, %d limit signs, %d shields, overview %s (%d ms)" % [_n_meshes,
		_limits.size(), _shields.size(), "yes" if _has_overview else "no", Time.get_ticks_msec() - t0])


## <map>.overview (tools/map/overview.py): water, towns, industry, green as triangles.
func _load_overview() -> void:
	var path := MapWorld.MAP_DIR.path_join(str(main.world.pack.manifest.roads).get_basename() + ".overview")
	if not FileAccess.file_exists(path):
		return
	var f := FileAccess.open(path, FileAccess.READ)
	if f == null or f.get_buffer(4).get_string_from_ascii() != "NLOV":
		return
	f.get_32()
	var dx := f.get_double() - _g.base_e
	var dy := f.get_double() - _g.base_n
	var count := f.get_32()
	var parts: Array = []
	for i in count:
		var cls := f.get_8()
		var n := f.get_32()
		parts.append([cls, f.get_buffer(n * 24).to_float32_array()])
	var order := {3: 0, 4: 1, 1: 2, 2: 3, 0: 4}           # green under towns, water on top
	parts.sort_custom(func(a: Array, b: Array) -> bool: return order.get(a[0], 9) < order.get(b[0], 9))
	var cols := {0: C_WATER, 1: C_BUILT, 2: C_INDUSTRY, 3: C_GREEN, 4: C_SAND}
	var verts := PackedVector2Array()
	var colours := PackedColorArray()
	for part in parts:
		var arr: PackedFloat32Array = part[1]
		var c: Color = cols.get(part[0], C_LAND)
		var base := verts.size()
		verts.resize(base + arr.size() / 2)
		colours.resize(verts.size())
		for j in range(0, arr.size(), 2):
			verts[base + j / 2] = Vector2(arr[j] + dx, -(arr[j + 1] + dy))
		for j in range(base, verts.size()):
			colours[j] = c
	if verts.is_empty():
		return
	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = verts
	arrays[Mesh.ARRAY_COLOR] = colours
	var mesh := ArrayMesh.new()
	mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
	_overview.mesh = mesh
	_has_overview = true


# --- per frame -----------------------------------------------------------------

func _process(delta: float) -> void:
	_poll_wheel_button()
	if not is_open:
		return
	if _toast_t > 0.0:
		_toast_t -= delta
		_toast.visible = _toast_t > 0.0
	# keyboard / controller pan and zoom
	var pan := Vector2.ZERO
	if not _menu.visible:
		if Input.is_physical_key_pressed(KEY_W) or Input.is_physical_key_pressed(KEY_UP): pan.y += 1.0
		if Input.is_physical_key_pressed(KEY_S) or Input.is_physical_key_pressed(KEY_DOWN): pan.y -= 1.0
		if Input.is_physical_key_pressed(KEY_A) or Input.is_physical_key_pressed(KEY_LEFT): pan.x -= 1.0
		if Input.is_physical_key_pressed(KEY_D) or Input.is_physical_key_pressed(KEY_RIGHT): pan.x += 1.0
	var stick := Vector2(Input.get_joy_axis(0, JOY_AXIS_LEFT_X), -Input.get_joy_axis(0, JOY_AXIS_LEFT_Y))
	if stick.length() > 0.2:
		pan += stick
		_pad_used = true
	var zs := Input.get_joy_axis(0, JOY_AXIS_RIGHT_Y)
	if absf(zs) > 0.2:
		_want_h = clampf(_want_h * exp(zs * 2.0 * delta), MIN_H, MAX_H)
		_pad_used = true
	if Input.is_physical_key_pressed(KEY_Q) or Input.is_physical_key_pressed(KEY_MINUS) or Input.is_physical_key_pressed(KEY_KP_SUBTRACT):
		_want_h = clampf(_want_h * exp(2.0 * delta), MIN_H, MAX_H)
	if Input.is_physical_key_pressed(KEY_E) or Input.is_physical_key_pressed(KEY_EQUAL) or Input.is_physical_key_pressed(KEY_KP_ADD):
		_want_h = clampf(_want_h * exp(-2.0 * delta), MIN_H, MAX_H)
	if pan != Vector2.ZERO:
		var v := pan.limit_length(1.0) * _h * 1.1 * delta
		_pan_screen(v.x, v.y)
		_close_menu()
	_update_view(delta)
	_side_t -= delta
	if _side_t <= 0.0:
		_side_t = 0.5
		_refresh_side()


func _update_view(delta: float) -> void:
	_h = _want_h if delta <= 0.0 else lerpf(_h, _want_h, 1.0 - exp(-10.0 * delta))
	_anim = minf(1.0, _anim + delta / OPEN_TIME)
	var flat := smoothstep(350.0, FLAT_H, _h)
	_ca = smoothstep(FLAT_H, 3200.0, _h)
	if _anim < 1.0:
		_ca *= _anim
	# zoomed out, the view turns back to north up
	if flat > 0.0 and absf(_yaw) > 1e-4:
		_yaw = wrapf(_yaw, -PI, PI)
		_yaw = lerpf(_yaw, 0.0, 1.0 - exp(-(2.0 + 10.0 * flat) * maxf(delta, 0.0)))
		if flat >= 1.0 and absf(_yaw) < 0.002:
			_yaw = 0.0
	var pitch := deg_to_rad(lerpf(TILT, 90.0, flat))
	var f := _local(_fx, _fy, _yf)
	var back := 0.0 if flat >= 1.0 else _h / tan(pitch)
	var basis := Basis.from_euler(Vector3(-pitch, _yaw, 0.0))
	var xf := Transform3D(basis, f + Vector3(0.0, _h, 0.0) + basis.z.slide(Vector3.UP).normalized() * back)
	var fov := MAP_FOV
	if _anim < 1.0:
		var e := ease(_anim, -2.2)
		xf = _from_xf.interpolate_with(xf, e)
		fov = lerpf(_from_fov, MAP_FOV, e)
	_cam.global_transform = xf
	_cam.fov = fov
	_cam.near = clampf(_h / 3000.0, 0.3, 40.0)
	_cam.far = clampf(_h * 8.0, 6000.0, 3000000.0)
	# once the clean map covers everything, the 3D world isn't drawn at all (it was still rendered under it)
	_cam.cull_mask = 0 if _ca >= 0.999 else 0xFFFFF
	if _env:
		_env.fog_depth_begin = maxf(700.0, _h * 2.0)
		_env.fog_depth_end = maxf(2300.0, _h * 7.0)
	_ground.global_position = Vector3(f.x, GROUND_Y, f.z)
	# tiles around the focus at street zoom (the streamer keeps loading around the truck as well)
	if _h < STREAM_H:
		_map.view_focus = [_fx + _g.base_e, _fy + _g.base_n]
		_map.view_radius = clampf(_h * 2.2, 1200.0, MapStreamer.LOAD_RADIUS)
	else:
		_map.view_focus = []
	# the clean map: an affine copy of the ground plane as the camera sees it (straight down by now)
	var s0 := _cam.unproject_position(f)
	var sx := (_cam.unproject_position(_local(_fx + 1000.0, _fy, _yf)) - s0) / 1000.0
	var sy := (_cam.unproject_position(_local(_fx, _fy + 1000.0, _yf)) - s0) / 1000.0
	_ppm = maxf(sx.length(), 1e-6)
	_clean.modulate.a = _ca
	_clean.visible = _ca > 0.003
	if _clean.visible:
		var t2 := Transform2D(sx, -sy, Vector2.ZERO)    # layer y = -north
		t2.origin = s0 - t2.basis_xform(Vector2(_fx, -_fy))
		_layer.transform = t2
		_update_roads()
	_scale_lbl.text = _scale_text()
	_over.queue_redraw()


## A polyline as a strip of quads: vertices on the centre line, the offset direction (unit normal,
## mitred at bends, square caps at the ends) in UV; the road shader moves each vertex by UV x half width.
func _add_strip(buckets: Dictionary, key: Array, pl: PackedVector2Array) -> void:
	var n := pl.size()
	if n < 2:
		return
	if not buckets.has(key):
		buckets[key] = [PackedVector2Array(), PackedVector2Array(), PackedInt32Array()]
	var arr: Array = buckets[key]
	var verts: PackedVector2Array = arr[0]
	var offs: PackedVector2Array = arr[1]
	var idx: PackedInt32Array = arr[2]
	var base := verts.size()
	for i in n:
		var t_in := (pl[i] - pl[i - 1]).normalized() if i > 0 else (pl[1] - pl[0]).normalized()
		var t_out := (pl[i + 1] - pl[i]).normalized() if i < n - 1 else t_in
		var n_in := Vector2(-t_in.y, t_in.x)
		var n_out := Vector2(-t_out.y, t_out.x)
		var m := (n_in + n_out)
		m = n_in if m.length_squared() < 1e-6 else m.normalized()
		var off := m / maxf(m.dot(n_in), 0.4)
		var cap := Vector2.ZERO
		if i == 0:
			cap = -t_out
		elif i == n - 1:
			cap = t_in
		verts.append(pl[i])
		offs.append(off + cap)
		verts.append(pl[i])
		offs.append(-off + cap)
		if i < n - 1:
			var a := base + i * 2
			idx.append_array(PackedInt32Array([a, a + 1, a + 2, a + 1, a + 3, a + 2]))
	arr[0] = verts
	arr[1] = offs
	arr[2] = idx


static var _road_shader: Shader

func _road_material(col: Color) -> ShaderMaterial:
	if _road_shader == null:
		_road_shader = Shader.new()
		_road_shader.code = """shader_type canvas_item;
uniform float half_w = 1.0;
uniform vec4 col : source_color = vec4(1.0);
void vertex() { VERTEX += UV * half_w; }
void fragment() { COLOR = col; }
"""
	var m := ShaderMaterial.new()
	m.shader = _road_shader
	m.set_shader_parameter("col", col)
	return m


## Road widths: at least `px` on screen, the real width (m) when zoomed in that far.
func _update_roads() -> void:
	var mpp := 1.0 / _ppm
	for nm in _road_layers:
		var item: Array = _road_layers[nm]
		var node: Node2D = item[0]
		var vis := true
		if nm.begins_with("minor"):
			vis = _h < 25000.0
		elif nm.begins_with("mid"):
			vis = _h < 140000.0
		elif nm == "toll":
			vis = layers.toll
		node.visible = vis
		if vis:
			(item[1] as ShaderMaterial).set_shader_parameter("half_w", maxf(float(item[2]) * mpp, float(item[3])) * 0.5)


## Move the focus by (right, up) metres as seen on screen (the view may be turned).
func _pan_screen(right: float, up: float) -> void:
	var r := Vector2(cos(_yaw), sin(_yaw))          # screen right in grid E/N
	var u := Vector2(-sin(_yaw), cos(_yaw))         # screen up (forward)
	var d := r * right + u * up
	_fx += d.x
	_fy += d.y


func _screen_to_layer(p: Vector2) -> Vector2:
	return _layer.transform.affine_inverse() * p


# --- coordinates ----------------------------------------------------------------

func _local(x: float, y: float, h: float) -> Vector3:
	return _map.grid_to_local(x + _g.base_e, y + _g.base_n, h)


func _truck_xy() -> Vector2:
	var p := _nav._truck_graph_pos()
	return Vector2(p.x, p.y)


## Graph point (x, y, height) on screen; heights flatten onto the map plane as the clean map shows.
func _to_screen(x: float, y: float, h: float) -> Vector2:
	var lp := _local(x, y, lerpf(h, _yf, _ca))
	if _cam.is_position_behind(lp):
		return Vector2(-1e5, -1e5)
	return _cam.unproject_position(lp)


## Screen point -> graph point on the map plane (x, y), or NAN when it misses the ground.
func _ground_at(p: Vector2) -> Vector2:
	var o := _cam.project_ray_origin(p)
	var d := _cam.project_ray_normal(p)
	if d.y > -1e-4:
		return Vector2(NAN, NAN)
	var t := (_yf - o.y) / d.y
	var hit := o + d * t
	var gp := _map.local_to_grid_precise(hit)
	return Vector2(float(gp[0]) - _g.base_e, float(gp[1]) - _g.base_n)


func _scale_text() -> String:
	var m := 120.0 / _ppm
	var steps := [10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000]
	var best: int = steps[0]
	for s in steps:
		if s <= m:
			best = s
	return ("%d km" % (best / 1000)) if best >= 1000 else "%d m" % best


# --- input ----------------------------------------------------------------------

func _poll_wheel_button() -> void:
	if Settings.get_value("controller", "keyboard") != "wheel":
		return
	var b: Dictionary = Settings.wheel().get("buttons", {}).get("map", {})
	if not b.has("button"):
		return
	var down := Input.is_joy_button_pressed(int(b.get("device", 0)), int(b.button))
	if down and not _wheel_prev:
		toggle()
	_wheel_prev = down


func _input(event: InputEvent) -> void:
	if event.is_action_pressed("map_screen"):
		if not is_open and get_tree().paused:
			return              # another menu (pause menu, settings) has the game paused
		toggle()
		get_viewport().set_input_as_handled()
		return
	if not is_open:
		return
	if event.is_action_pressed("ui_cancel") or (event is InputEventJoypadButton and event.pressed and event.button_index == JOY_BUTTON_B):
		if _menu.visible:
			_close_menu()
		elif _selected != "":
			_selected = ""
			_refresh_side()
		else:
			close()
		get_viewport().set_input_as_handled()
		return
	if event is InputEventKey and event.pressed and not event.echo:
		var k := (event as InputEventKey).physical_keycode
		if k == KEY_SPACE or k == KEY_HOME:
			var tp := _truck_xy()
			_fx = tp.x
			_fy = tp.y
			get_viewport().set_input_as_handled()
	if event is InputEventJoypadButton and event.pressed and event.button_index == JOY_BUTTON_A and not _menu.visible:
		_pad_used = true
		_click(get_viewport().get_visible_rect().size / 2.0)
		get_viewport().set_input_as_handled()


func _unhandled_input(event: InputEvent) -> void:
	if not is_open:
		return
	if event is InputEventMouseButton:
		var mb := event as InputEventMouseButton
		_pad_used = false
		if mb.pressed and (mb.button_index == MOUSE_BUTTON_WHEEL_UP or mb.button_index == MOUSE_BUTTON_WHEEL_DOWN):
			var k := 0.8 if mb.button_index == MOUSE_BUTTON_WHEEL_UP else 1.25
			var before := _ground_at(mb.position)
			var new_h := clampf(_want_h * k, MIN_H, MAX_H)
			if not is_nan(before.x):
				var r := new_h / _want_h            # zoom towards the cursor
				_fx = before.x + (_fx - before.x) * r
				_fy = before.y + (_fy - before.y) * r
			_want_h = new_h
			_close_menu()
		elif mb.button_index == MOUSE_BUTTON_LEFT:
			if mb.pressed:
				_drag = true
				_drag_px = 0.0
			else:
				if _drag and _drag_px < 6.0:
					_click(mb.position)
				_drag = false
		elif mb.button_index == MOUSE_BUTTON_RIGHT:
			# right drag turns the view (street zoom); a right click without dragging opens the plan menu
			if mb.pressed:
				_rot_drag = true
				_rot_px = 0.0
			else:
				if _rot_drag and _rot_px < 6.0:
					_click(mb.position, true)
				_rot_drag = false
		get_viewport().set_input_as_handled()
	elif event is InputEventMouseMotion and _drag:
		var mm := event as InputEventMouseMotion
		_drag_px += mm.relative.length()
		if _drag_px >= 6.0:
			_pan_screen(-mm.relative.x / _ppm, mm.relative.y / _ppm)
			_close_menu()
		get_viewport().set_input_as_handled()
	elif event is InputEventMouseMotion and _rot_drag:
		var mr := event as InputEventMouseMotion
		_rot_px += mr.relative.length()
		if _rot_px >= 6.0 and _h < FLAT_H:
			_yaw -= mr.relative.x * 0.006
			_close_menu()
		get_viewport().set_input_as_handled()


## A click on the map: a marker selects it, anywhere else opens the plan menu there.
func _click(p: Vector2, menu_only := false) -> void:
	_close_menu()
	if not menu_only:
		var hit := _marker_at(p)
		if not hit.is_empty():
			match str(hit.kind):
				"company":
					_selected = str(hit.id)
					_refresh_side()
				"stop":
					_open_menu(p, Vector2(NAN, NAN), int(hit.i))
				"dest":
					_open_menu(p, Vector2(NAN, NAN), -2)
			return
	var gp := _ground_at(p)
	if is_nan(gp.x):
		return
	_open_menu(p, gp, -1)


func _marker_at(p: Vector2) -> Dictionary:
	if _nav.has_destination():
		for i in _nav.stops.size():
			var s: Dictionary = _nav.stops[i]
			if _to_screen(float(s.e) - _g.base_e, float(s.n) - _g.base_n, _yf).distance_to(p) < MARKER_R:
				return {"kind": "stop", "i": i}
		if _to_screen(_nav.dest_e - _g.base_e, _nav.dest_n - _g.base_n, _yf).distance_to(p) < MARKER_R:
			return {"kind": "dest"}
	if layers.companies and _jobs:
		for c in _jobs.companies:
			if _to_screen(float(c.e) - _g.base_e, float(c.n) - _g.base_n, _company_h(c)).distance_to(p) < MARKER_R + 2.0:
				return {"kind": "company", "id": c.id}
	return {}


func _company_h(c: Dictionary) -> float:
	return float(c.spot.pos.z) if c.get("spot", {}).has("pos") else _yf


# --- the plan menu (at the click) ------------------------------------------------

func _open_menu(p: Vector2, gp: Vector2, stop_i: int) -> void:
	for ch in _menu_box.get_children():
		ch.queue_free()
	if stop_i >= 0:
		_menu_label("Stop %d: %s" % [stop_i + 1, _nav.stops[stop_i].name])
		_menu_button("Remove this stop", func() -> void: _nav.remove_stop(stop_i); _close_menu(); _refresh_side())
	elif stop_i == -2:
		_menu_label("Destination: %s" % _nav.dest_name)
		_menu_button("Clear the route", func() -> void: _nav.clear(); _close_menu(); _refresh_side())
	else:
		var near := _g.nearest(gp.x, gp.y, NAN, Vector2.ZERO, 250.0)
		if near.is_empty():
			_menu_label("No truck road near here")
		else:
			var nm := _g.name_of(int(near.edge))
			var label := nm if nm != "" else "Map point"
			var ge: float = float(near.pos.x) + _g.base_e
			var gn: float = float(near.pos.y) + _g.base_n
			_menu_label(label)
			_menu_button("Drive here", func() -> void:
				var ok := _nav.set_destination(ge, gn, label)
				_toast_msg("Route to %s" % label if ok else "No route to %s" % label)
				_close_menu()
				_refresh_side())
			if _nav.has_destination():
				_menu_button("Add as a stop on the way", func() -> void:
					var ok := _nav.add_stop(ge, gn, label)
					_toast_msg("Stop added: %s" % label if ok else "No route via %s" % label)
					_close_menu()
					_refresh_side())
	if StreetView.enabled() and not is_nan(gp.x):
		var se: float = gp.x + _g.base_e
		var sn: float = gp.y + _g.base_n
		var hd: float = StreetView.camera_view(_cam).heading
		_menu_button("Street View here", func() -> void:
			StreetView.open(StreetView.STREET_VIEW, se, sn, hd)
			_toast_msg("Opened Street View in your browser")
			_close_menu())
		_menu_button("Aerial photo here", func() -> void:
			StreetView.open(StreetView.AERIAL, se, sn)
			_toast_msg("Opened the aerial photo in your browser")
			_close_menu())
	_menu_button("Cancel", _close_menu)
	_menu.visible = true
	_menu.reset_size()
	var vs := get_viewport().get_visible_rect().size
	_menu.position = Vector2(clampf(p.x + 14.0, 0.0, vs.x - _menu.size.x - 4.0), clampf(p.y - 10.0, 0.0, vs.y - _menu.size.y - 4.0))
	if _pad_used:
		var first := _menu_box.get_child(_menu_box.get_child_count() - 1)
		for c in _menu_box.get_children():
			if c is Button:
				first = c
				break
		(first as Control).grab_focus.call_deferred()


func _menu_label(t: String) -> void:
	var l := Label.new()
	l.text = t
	l.add_theme_color_override("font_color", UiTheme.ACCENT)
	_menu_box.add_child(l)


func _menu_button(t: String, cb: Callable) -> void:
	var b := Button.new()
	b.text = t
	b.alignment = HORIZONTAL_ALIGNMENT_LEFT
	b.pressed.connect(cb)
	_menu_box.add_child(b)


func _close_menu() -> void:
	if _menu:
		_menu.visible = false


func _toast_msg(t: String) -> void:
	_toast.text = t
	_toast.visible = true
	_toast_t = 3.0


# --- side panel -----------------------------------------------------------------

func _build_ui() -> void:
	_root = Control.new()
	_root.set_anchors_preset(Control.PRESET_FULL_RECT)
	_root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_root.theme = UiTheme.get_theme()
	add_child(_root)
	_clean = Control.new()
	_clean.set_anchors_preset(Control.PRESET_FULL_RECT)
	_clean.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_clean.draw.connect(func() -> void: _clean.draw_rect(Rect2(Vector2.ZERO, _clean.size), C_LAND))
	_root.add_child(_clean)
	_layer = Node2D.new()
	_clean.add_child(_layer)
	_overview = MeshInstance2D.new()
	_layer.add_child(_overview)
	# road layers, bottom to top: casings under fills; [node, material, min px, real width m]
	for item in [["toll", C_TOLL, 13.0, 34.0], ["minor_case", C_MINOR_CASE, 2.4, 7.0], ["minor", C_MINOR, 1.4, 5.5],
			["mid_case", C_MID_CASE, 3.6, 11.0], ["major_case", C_MAJOR_CASE, 4.6, 15.0], ["mid", C_MID, 2.4, 8.5],
			["major", C_MAJOR, 3.2, 12.0]]:
		var node := Node2D.new()
		node.name = item[0]
		var mat := _road_material(item[1])
		node.material = mat
		_layer.add_child(node)
		_road_layers[item[0]] = [node, mat, item[2], item[3]]
	_over = Control.new()
	_over.set_anchors_preset(Control.PRESET_FULL_RECT)
	_over.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_over.draw.connect(_draw_overlay)
	_root.add_child(_over)

	_side = PanelContainer.new()
	_side.set_anchors_preset(Control.PRESET_RIGHT_WIDE)
	_side.offset_left = -380.0
	_side.offset_right = -16.0
	_side.offset_top = 16.0
	_side.offset_bottom = -16.0
	_root.add_child(_side)
	var scroll := ScrollContainer.new()
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_side.add_child(scroll)
	var v := VBoxContainer.new()
	v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	v.add_theme_constant_override("separation", 10)
	scroll.add_child(v)
	var title := Label.new()
	title.text = "Map"
	title.add_theme_font_size_override("font_size", 28)
	v.add_child(title)
	_route_box = VBoxContainer.new()
	v.add_child(_route_box)
	v.add_child(HSeparator.new())
	_company_box = VBoxContainer.new()
	v.add_child(_company_box)
	_layer_box = VBoxContainer.new()
	v.add_child(_layer_box)
	var lt := Label.new()
	lt.text = "Layers"
	lt.add_theme_color_override("font_color", UiTheme.ACCENT)
	_layer_box.add_child(lt)
	for item in [["companies", "Companies and jobs"], ["limits", "Height and weight limits"], ["toll", "Truck toll roads"]]:
		var cb := CheckBox.new()
		cb.text = item[1]
		for st in ["normal", "hover", "pressed", "hover_pressed", "focus"]:
			var sb := StyleBoxFlat.new()
			sb.bg_color = Color(1, 1, 1, 0.06) if st.begins_with("hover") else Color(0, 0, 0, 0)
			sb.set_corner_radius_all(6)
			sb.set_content_margin_all(6)
			cb.add_theme_stylebox_override(st, sb)
		cb.button_pressed = layers[item[0]]
		var key: String = item[0]
		cb.toggled.connect(func(on: bool) -> void: layers[key] = on; _update_roads())
		_layer_box.add_child(cb)
	var help := Label.new()
	help.text = "Drag or WASD: move  ·  wheel or Q/E: zoom\nRight drag: turn the view (close up)\nClick: plan a route  ·  Space: back to the truck\nM or Esc: close"
	help.add_theme_font_size_override("font_size", 14)
	help.add_theme_color_override("font_color", Color(1, 1, 1, 0.6))
	v.add_child(help)

	_menu = PanelContainer.new()
	_menu.visible = false
	_root.add_child(_menu)
	_menu_box = VBoxContainer.new()
	_menu.add_child(_menu_box)

	_toast = Label.new()
	_toast.set_anchors_preset(Control.PRESET_CENTER_TOP)
	_toast.offset_top = 70.0
	_toast.offset_left = -300.0
	_toast.offset_right = 300.0
	_toast.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_toast.add_theme_font_size_override("font_size", 22)
	_toast.add_theme_color_override("font_outline_color", Color.BLACK)
	_toast.add_theme_constant_override("outline_size", 6)
	_toast.visible = false
	_root.add_child(_toast)

	_scale_lbl = Label.new()
	_scale_lbl.position = Vector2(24, 0)
	_scale_lbl.set_anchors_preset(Control.PRESET_BOTTOM_LEFT)
	_scale_lbl.offset_top = -44.0
	_scale_lbl.offset_left = 24.0
	_scale_lbl.add_theme_font_size_override("font_size", 15)
	_scale_lbl.add_theme_color_override("font_color", Color.BLACK)
	_scale_lbl.add_theme_color_override("font_outline_color", Color.WHITE)
	_scale_lbl.add_theme_constant_override("outline_size", 5)
	_root.add_child(_scale_lbl)


func _refresh_side() -> void:
	if not is_open:
		return
	for c in _route_box.get_children():
		c.queue_free()
	for c in _company_box.get_children():
		c.queue_free()
	var head := Label.new()
	head.text = "Route"
	head.add_theme_color_override("font_color", UiTheme.ACCENT)
	_route_box.add_child(head)
	if not _nav.has_destination():
		_route_box.add_child(_wrap_label("No destination. Click the map to plan a route.", 15, Color(1, 1, 1, 0.7)))
	else:
		for i in _nav.stops.size():
			var row := HBoxContainer.new()
			var l := _wrap_label("%d.  %s" % [i + 1, _nav.stops[i].name], 16, Color.WHITE)
			l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			row.add_child(l)
			var x := Button.new()
			x.text = "✕"
			x.tooltip_text = "Remove this stop"
			var idx := i
			x.pressed.connect(func() -> void: _nav.remove_stop(idx); _refresh_side())
			row.add_child(x)
			_route_box.add_child(row)
		_route_box.add_child(_wrap_label("To:  " + _nav.dest_name, 17, Color.WHITE))
		if _nav.has_route():
			_route_box.add_child(_wrap_label("%s  ·  %d min" % [Hud._fmt_dist(_nav.total_remaining_m()),
				roundi(_nav.total_remaining_s() / 60.0)], 16, Color(1, 1, 1, 0.8)))
		var clear := Button.new()
		clear.text = "Clear route"
		clear.pressed.connect(func() -> void: _nav.clear(); _refresh_side())
		_route_box.add_child(clear)
	if _jobs and _jobs.state != JobManager.State.IDLE and not _jobs.job.is_empty():
		var j := _jobs.job
		var what := "Pick up at " + str(_jobs.company(j.from).name) if _jobs.state == JobManager.State.TO_PICKUP else "Deliver to " + str(_jobs.company(j.to).name)
		_route_box.add_child(_wrap_label("Job: %s, %d t. %s" % [_jobs.cargo[j.cargo].name, j.tonnes, what], 15, Color(0.6, 0.85, 1.0)))
	if _selected != "" and _jobs:
		_fill_company(_jobs.company(_selected))
		_company_box.add_child(HSeparator.new())


func _fill_company(c: Dictionary) -> void:
	if c.is_empty():
		return
	var t := Label.new()
	t.text = str(c.name)
	t.add_theme_color_override("font_color", UiTheme.ACCENT)
	t.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	t.custom_minimum_size.x = 320.0
	_company_box.add_child(t)
	var names := func(keys: Array) -> String:
		var out: Array = []
		for k in keys:
			out.append(str(_jobs.cargo[k].name) if _jobs.cargo.has(k) else str(k))
		return ", ".join(out)
	_company_box.add_child(_wrap_label("Ships: " + names.call(c.ships), 14, Color(1, 1, 1, 0.75)))
	_company_box.add_child(_wrap_label("Takes: " + names.call(c.takes), 14, Color(1, 1, 1, 0.75)))
	var busy := _jobs.state != JobManager.State.IDLE
	var any := false
	for i in _jobs.offers.size():
		var o: Dictionary = _jobs.offers[i]
		if o.from != c.id and o.to != c.id:
			continue
		any = true
		var box := VBoxContainer.new()
		var dir := ("To " + str(_jobs.company(o.to).name)) if o.from == c.id else ("From " + str(_jobs.company(o.from).name))
		box.add_child(_wrap_label("%s, %d t\n%s, %.0f km, € %s" % [_jobs.cargo[o.cargo].name, o.tonnes, dir, o.km,
			JobManager._money_str(o.pay)], 15, Color.WHITE))
		if o.from == c.id:
			var b := Button.new()
			b.text = "Take this job" if not busy else "Finish your current job first"
			b.disabled = busy
			var oi := i
			b.pressed.connect(func() -> void:
				_jobs.accept(oi)
				_toast_msg("Job accepted: drive to %s" % c.name)
				_refresh_side())
			box.add_child(b)
		_company_box.add_child(box)
	if not any:
		_company_box.add_child(_wrap_label("No jobs here right now.", 14, Color(1, 1, 1, 0.6)))
	var drive := Button.new()
	drive.text = "Drive here"
	drive.pressed.connect(func() -> void:
		var yd := _jobs.yard_of(str(c.id))
		var g := yd.entrance_grid() if yd else Vector2(float(c.e), float(c.n))
		var ok := _nav.set_destination(g.x, g.y, str(c.name))
		_toast_msg("Route to %s" % c.name if ok else "No route to %s" % c.name)
		_refresh_side())
	_company_box.add_child(drive)


func _wrap_label(t: String, fs: int, col: Color) -> Label:
	var l := Label.new()
	l.text = t
	l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	l.custom_minimum_size.x = 300.0
	l.add_theme_font_size_override("font_size", fs)
	l.add_theme_color_override("font_color", col)
	return l


# --- overlay ----------------------------------------------------------------------

func _draw_overlay() -> void:
	var font := ThemeDB.fallback_font
	var vs := _over.size
	# road number shields (zoomed out)
	if _ca > 0.3 and _h > 2500.0:
		var placed: Array = []
		for s in _shields:
			var q: Vector3 = s[0]
			var sp := _to_screen(q.x, q.y, q.z)
			if not Rect2(Vector2.ZERO, vs).has_point(sp):
				continue
			var clash := false
			for o: Vector2 in placed:
				if o.distance_to(sp) < 90.0:
					clash = true
					break
			if clash:
				continue
			placed.append(sp)
			var txt: String = s[1]
			var tw := font.get_string_size(txt, HORIZONTAL_ALIGNMENT_LEFT, -1, 13).x
			var bg := Color(0.8, 0.12, 0.12) if txt[0] == "A" else Color(0.95, 0.8, 0.1) if txt[0] == "N" else Color(0.1, 0.55, 0.2)
			var r := Rect2(sp - Vector2(tw / 2.0 + 5.0, 9.0), Vector2(tw + 10.0, 18.0))
			_over.draw_rect(r, bg)
			_over.draw_rect(r, Color.WHITE, false, 1.5)
			_over.draw_string(font, Vector2(r.position.x + 5.0, r.position.y + 14.0), txt, HORIZONTAL_ALIGNMENT_LEFT, -1, 13,
				Color.BLACK if txt[0] == "N" else Color.WHITE)
	# route: what is left of the active leg, then the legs after each stop
	if _nav.has_route():
		var i0 := maxi(0, _nav._index_at(_nav.progress))
		var pl := PackedVector2Array()
		var tp := _nav._truck_graph_pos()
		pl.append(_to_screen(tp.x, tp.y, tp.z))
		_append_line(pl, _nav.path, i0 + 1)
		_route_line(pl, 1.0)
		for leg: PackedVector3Array in _nav.later_legs:
			var pl2 := PackedVector2Array()
			_append_line(pl2, leg, 0)
			_route_line(pl2, 0.55)
	# height / weight limits
	if layers.limits and _h < 15000.0:
		var placed2: Array = []
		for item in _limits:
			var q: Vector3 = item[0]
			var sp := _to_screen(q.x, q.y, q.z)
			if not Rect2(Vector2.ZERO, vs).has_point(sp):
				continue
			var clash := false
			for o: Vector2 in placed2:
				if o.distance_to(sp) < 30.0:
					clash = true
					break
			if clash:
				continue
			placed2.append(sp)
			var txt: String = item[1]
			var tw := font.get_string_size(txt, HORIZONTAL_ALIGNMENT_LEFT, -1, 12).x
			var r := Rect2(sp - Vector2(tw / 2.0 + 5.0, 9.0), Vector2(tw + 10.0, 18.0))
			_over.draw_rect(r, Color.WHITE)
			_over.draw_rect(r, Color(0.85, 0.1, 0.1), false, 2.0)
			_over.draw_string(font, Vector2(r.position.x + 5.0, r.position.y + 13.5), txt, HORIZONTAL_ALIGNMENT_LEFT, -1, 12, Color.BLACK)
	# companies
	if layers.companies and _jobs:
		var target_from := ""
		var target_to := ""
		if _jobs.state == JobManager.State.TO_PICKUP:
			target_from = str(_jobs.job.from)
		elif _jobs.state == JobManager.State.TO_DELIVERY:
			target_to = str(_jobs.job.to)
		var label_rects: Array = []
		for c in _jobs.companies:
			var sp := _to_screen(float(c.e) - _g.base_e, float(c.n) - _g.base_n, _company_h(c))
			if not Rect2(Vector2(-50, -50), vs + Vector2(100, 100)).has_point(sp):
				continue
			var n_offers := 0
			for o in _jobs.offers:
				if o.from == c.id:
					n_offers += 1
			var job_ring: bool = c.id == target_from or c.id == target_to
			if job_ring:
				_over.draw_arc(sp, 19.0, 0.0, TAU, 32, Color(0.35, 0.75, 1.0), 4.0, true)
			var sel: bool = c.id == _selected
			var r := Rect2(sp - Vector2(9, 9), Vector2(18, 18))
			_over.draw_rect(r.grow(2.0), Color.WHITE if not sel else UiTheme.ACCENT)
			_over.draw_rect(r, Color(0.16, 0.18, 0.22))
			_over.draw_string(font, r.position + Vector2(4.5, 14.0), str(c.name).substr(0, 1), HORIZONTAL_ALIGNMENT_LEFT, -1, 14, Color.WHITE)
			if n_offers > 0:
				_over.draw_circle(sp + Vector2(11, -11), 7.5, UiTheme.ACCENT)
				_over.draw_string(font, sp + Vector2(7.5, -6.5), str(n_offers), HORIZONTAL_ALIGNMENT_LEFT, -1, 11, Color.BLACK)
			if _h < 60000.0 or sel or job_ring:
				var label := str(c.name)
				if c.id == target_from:
					label = "Pick up: " + label
				elif c.id == target_to:
					label = "Deliver: " + label
				var lr := Rect2(sp + Vector2(14, -10), Vector2(font.get_string_size(label, HORIZONTAL_ALIGNMENT_LEFT, -1, 14).x + 4, 18))
				var free := true
				for o: Rect2 in label_rects:
					if o.intersects(lr):
						free = false
				if free or sel or job_ring:
					label_rects.append(lr)
					_shadow_text(font, sp + Vector2(15, 5), label, 14, Color.WHITE)
	# destination and stops
	if _nav.has_destination():
		for i in _nav.stops.size():
			var s: Dictionary = _nav.stops[i]
			var sp := _to_screen(float(s.e) - _g.base_e, float(s.n) - _g.base_n, _yf)
			_over.draw_circle(sp, 10.0, Color.WHITE)
			_over.draw_circle(sp, 8.0, C_STOP)
			_over.draw_string(font, sp + Vector2(-4, 5), str(i + 1), HORIZONTAL_ALIGNMENT_LEFT, -1, 13, Color.BLACK)
		if _nav.dest_name != "":
			var dp := _to_screen(_nav.dest_e - _g.base_e, _nav.dest_n - _g.base_n, _yf)
			_over.draw_line(dp, dp + Vector2(0, -26), Color(0.1, 0.1, 0.1), 2.5)
			_tri(dp + Vector2(0, -26), dp + Vector2(16, -20), dp + Vector2(0, -14), C_DEST)
			_over.draw_circle(dp, 4.0, C_DEST)
	# the truck
	var tq := _nav._truck_graph_pos()
	var c0 := _to_screen(tq.x, tq.y, tq.z)
	var fw := _truck.global_basis.z
	var c1 := _cam.unproject_position(_truck.global_position + Vector3(fw.x, 0.0, fw.z).normalized() * (40.0 / maxf(_ppm, 0.01)))
	var dir := (c1 - c0).normalized() if c1.distance_to(c0) > 0.5 else Vector2.UP
	var side := Vector2(-dir.y, dir.x)
	var ts := 11.0
	var arrow := PackedVector2Array([c0 + dir * ts * 1.5, c0 - dir * ts + side * ts, c0 - dir * ts * 0.4, c0 - dir * ts - side * ts])
	_tri(arrow[0], arrow[1], arrow[2], C_TRUCK)
	_tri(arrow[0], arrow[2], arrow[3], C_TRUCK)
	arrow.append(arrow[0])
	_over.draw_polyline(arrow, Color.WHITE, 2.0, true)
	# controller crosshair
	if _pad_used:
		var m := vs / 2.0
		_over.draw_arc(m, 10.0, 0.0, TAU, 24, Color(0, 0, 0, 0.7), 2.0, true)
		_over.draw_line(m - Vector2(16, 0), m - Vector2(6, 0), Color(0, 0, 0, 0.7), 2.0)
		_over.draw_line(m + Vector2(6, 0), m + Vector2(16, 0), Color(0, 0, 0, 0.7), 2.0)
	# scale bar
	var bar := 120.0 / _ppm
	var nice := _scale_value(bar)
	var px := nice * _ppm
	var y := vs.y - 22.0
	_over.draw_line(Vector2(24, y), Vector2(24 + px, y), Color.BLACK, 4.0)
	_over.draw_line(Vector2(24, y), Vector2(24 + px, y), Color.WHITE, 2.0)
	# north
	var cp := Vector2(vs.x - 420.0, 48.0)
	var nd := Vector2(-sin(_yaw), -cos(_yaw))
	if absf(_yaw) > 0.001:
		nd = Vector2(sin(_yaw), -cos(_yaw))
	_over.draw_circle(cp, 16.0, Color(0, 0, 0, 0.55))
	_tri(cp + nd * 13.0, cp + Vector2(-nd.y, nd.x) * 5.0, cp - Vector2(-nd.y, nd.x) * 5.0, Color(1.0, 0.35, 0.3))
	_tri(cp - nd * 13.0, cp + Vector2(-nd.y, nd.x) * 5.0, cp - Vector2(-nd.y, nd.x) * 5.0, Color(0.9, 0.9, 0.9))
	_shadow_text(font, cp + nd * 26.0 - Vector2(5, -6), "N", 15, Color.WHITE)


## A filled triangle without polygon triangulation (that fails on degenerate input).
func _tri(a: Vector2, b: Vector2, c: Vector2, col: Color) -> void:
	_over.draw_primitive(PackedVector2Array([a, b, c]), PackedColorArray([col, col, col]), PackedVector2Array())


func _scale_value(m: float) -> float:
	var best := 10.0
	for s in [10.0, 20.0, 50.0, 100.0, 200.0, 500.0, 1000.0, 2000.0, 5000.0, 10000.0, 20000.0, 50000.0, 100000.0]:
		if s <= m:
			best = s
	return best


func _append_line(pl: PackedVector2Array, line: PackedVector3Array, from: int) -> void:
	for i in range(from, line.size()):
		var q := line[i]
		var sp := _to_screen(q.x, q.y, q.z)
		if pl.size() > 0 and pl[pl.size() - 1].distance_squared_to(sp) < 4.0 and i < line.size() - 1:
			continue
		pl.append(sp)


func _route_line(pl: PackedVector2Array, alpha: float) -> void:
	if pl.size() < 2:
		return
	var w := clampf(8.0 * _ppm, 5.0, 12.0)
	_over.draw_polyline(pl, Color(C_ROUTE_CASE, alpha), w + 3.0, true)
	_over.draw_polyline(pl, Color(C_ROUTE, alpha), w, true)


func _shadow_text(font: Font, p: Vector2, t: String, fs: int, col: Color) -> void:
	_over.draw_string_outline(font, p, t, HORIZONTAL_ALIGNMENT_LEFT, -1, fs, 4, Color(0, 0, 0, 0.75))
	_over.draw_string(font, p, t, HORIZONTAL_ALIGNMENT_LEFT, -1, fs, col)
