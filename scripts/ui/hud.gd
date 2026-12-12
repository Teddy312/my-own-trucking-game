class_name Hud
extends CanvasLayer
## Dashboard readout + controls help.

var truck: Truck
var camera: TruckCamera
var map: MapStreamer
var nav: Navigator
var jobs: JobManager

var _help: Label
var _help_hint: Label
var _debug: Label
var _dash: DashGauges
var _minimap: Minimap
var _money: Label
var _notes: VBoxContainer
var _job_status: Label
var _outside: Array[Control] = []       # hidden in the cab view (no HUD in the cab)
var _cab_dash: DashGauges
var _cab_nav: Minimap
var _bezel: Panel
var _road_name := ""              # the road the truck is on (sat nav), from _road_limit
var _road_cls := 99
var _cab_viewports: Array[SubViewport] = []
var _limit_t := 0.0
var _board: PanelContainer
var _board_text: RichTextLabel
var _results: PanelContainer
var _results_text: RichTextLabel
var _prompt: Label

const HELP_TEXT := """W / S      throttle / brake (automated: hold S when stopped to reverse)
A / D      steer
Q / E      shift down / up (sequential; automated: override)
Shift      clutch   ·   Numpad 1-9 / 0 / .  H-shifter slot / R / neutral
Z / V      range / splitter   ·   I  engine on/off
Space      handbrake   ·   [ / ]  indicators   ·   H  hazard lights
C          switch camera (chase / cab / top-down)
Right mouse look around   ·   Wheel  zoom
L          speed limiter on/off
J          job market   ·   1-5 accept   ·   Shift+1-5 start hitched   ·   X cancel job
T          couple the trailer (reverse under it) / deliver (park it first)
F6         route test: teleport to any company and drive to another
Ctrl+N     next map problem from the checking pass (Ctrl+Shift+N back, Ctrl+M it's fine)
Ctrl+U     debug ruler (road and lane widths, distance to the road edge)
N          GPS: next company (cycles, then off)
M          Map (plan a route, stops, jobs)
R          reset truck
B          report a bug   ·   Shift+B  replay last bug position
Ctrl+G     Street View of this spot in your browser   ·   Ctrl+Shift+G  aerial photo
F2         driving settings (gearbox, controller, wheel)   ·   F4  repair (test)
F5         quick save   ·   Esc  menu (save, load, new game, quit)
F1         hide this help
Gamepad: RT/LT throttle/brake, left stick steer, LB/RB shift, Y camera, Start engine"""


func _ready() -> void:
	var root := Control.new()
	root.set_anchors_preset(Control.PRESET_FULL_RECT)
	root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	root.theme = UiTheme.get_theme()
	add_child(root)

	var style := StyleBoxFlat.new()
	style.bg_color = Color(0.05, 0.06, 0.08, 0.72)
	style.set_corner_radius_all(10)
	style.set_content_margin_all(14)

	# outside cameras: gauges bottom right, map bottom left, money top right
	_dash = DashGauges.new()
	_dash.truck = truck
	_dash.set_anchors_preset(Control.PRESET_BOTTOM_RIGHT)
	_dash.offset_left = -480.0
	_dash.offset_top = -210.0
	_dash.offset_right = -16.0
	_dash.offset_bottom = -16.0
	_dash.mouse_filter = Control.MOUSE_FILTER_IGNORE
	root.add_child(_dash)
	_outside.append(_dash)
	if nav:
		_minimap = Minimap.new()
		_minimap.nav = nav
		_minimap.truck = truck
		_minimap.set_anchors_preset(Control.PRESET_BOTTOM_LEFT)
		_minimap.mouse_filter = Control.MOUSE_FILTER_IGNORE
		_bezel = Panel.new()                 # the device's black casing around the sat nav look
		var sb := StyleBoxFlat.new()
		sb.bg_color = Color(0.07, 0.07, 0.08)
		sb.set_corner_radius_all(14)
		sb.border_color = Color(0.25, 0.26, 0.28)
		sb.set_border_width_all(1)
		_bezel.add_theme_stylebox_override("panel", sb)
		_bezel.set_anchors_preset(Control.PRESET_BOTTOM_LEFT)
		_bezel.mouse_filter = Control.MOUSE_FILTER_IGNORE
		root.add_child(_bezel)
		_outside.append(_bezel)
		root.add_child(_minimap)
		_outside.append(_minimap)
		_apply_minimap_style()
		Settings.changed.connect(_apply_minimap_style)
	_money = _shadow_label(20)
	_money.set_anchors_preset(Control.PRESET_TOP_RIGHT)
	_money.offset_left = -300.0
	_money.offset_right = -20.0
	_money.offset_top = 14.0
	_money.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	root.add_child(_money)
	_outside.append(_money)
	# pop-up notifications, top right, newest at the bottom
	_notes = VBoxContainer.new()
	_notes.set_anchors_preset(Control.PRESET_TOP_RIGHT)
	_notes.offset_left = -440.0
	_notes.offset_right = -20.0
	_notes.offset_top = 52.0
	_notes.add_theme_constant_override("separation", 6)
	_notes.mouse_filter = Control.MOUSE_FILTER_IGNORE
	root.add_child(_notes)

	_job_status = _shadow_label(17)
	_job_status.set_anchors_preset(Control.PRESET_CENTER_TOP)
	_job_status.offset_left = -420.0
	_job_status.offset_right = 420.0
	_job_status.offset_top = 14.0
	_job_status.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_job_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	root.add_child(_job_status)
	_outside.append(_job_status)

	_board = PanelContainer.new()
	_board.set_anchors_preset(Control.PRESET_CENTER)
	_board.offset_left = -430.0
	_board.offset_right = 430.0
	_board.offset_top = -200.0
	_board.offset_bottom = 200.0
	var bstyle := style.duplicate() as StyleBoxFlat
	bstyle.bg_color = Color(0.05, 0.06, 0.08, 0.9)
	bstyle.set_content_margin_all(22)
	_board.add_theme_stylebox_override("panel", bstyle)
	_board_text = RichTextLabel.new()
	_board_text.bbcode_enabled = true
	_board_text.fit_content = true
	_board_text.scroll_active = false
	_board_text.add_theme_font_size_override("normal_font_size", 17)
	_board_text.add_theme_font_size_override("bold_font_size", 24)
	_board.add_child(_board_text)
	_board.visible = false
	root.add_child(_board)

	_results = _board.duplicate() as PanelContainer
	_results_text = _results.get_child(0) as RichTextLabel
	_results.visible = false
	root.add_child(_results)

	_prompt = _shadow_label(22)
	_prompt.set_anchors_preset(Control.PRESET_CENTER_BOTTOM)
	_prompt.offset_left = -500.0
	_prompt.offset_right = 500.0
	_prompt.offset_top = -170.0
	_prompt.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_prompt.add_theme_color_override("font_color", Color(1.0, 0.85, 0.4))
	root.add_child(_prompt)

	_help = Label.new()
	_help.visible = false
	_help.text = HELP_TEXT
	_help.position = Vector2(20, 20)
	_help.add_theme_font_size_override("font_size", 15)
	_help.add_theme_color_override("font_shadow_color", Color(0, 0, 0, 0.8))
	_help.add_theme_constant_override("shadow_offset_x", 1)
	_help.add_theme_constant_override("shadow_offset_y", 1)
	root.add_child(_help)
	_help_hint = _shadow_label(14)
	_help_hint.text = "F1  controls"
	_help_hint.position = Vector2(20, 16)
	_help_hint.add_theme_color_override("font_color", Color(1, 1, 1, 0.6))
	root.add_child(_help_hint)

	_debug = Label.new()
	_debug.set_anchors_preset(Control.PRESET_BOTTOM_LEFT)
	_debug.offset_left = 20.0
	_debug.offset_top = -40.0
	_debug.add_theme_font_size_override("font_size", 13)
	_debug.add_theme_color_override("font_color", Color(1, 1, 1, 0.75))
	_debug.add_theme_color_override("font_shadow_color", Color(0, 0, 0, 0.8))
	_debug.add_theme_constant_override("shadow_offset_x", 1)
	_debug.add_theme_constant_override("shadow_offset_y", 1)
	root.add_child(_debug)
	_build_cab_displays()


func _shadow_label(size: int) -> Label:
	var l := Label.new()
	l.add_theme_font_size_override("font_size", size)
	l.add_theme_color_override("font_shadow_color", Color(0, 0, 0, 0.85))
	l.add_theme_constant_override("shadow_offset_x", 1)
	l.add_theme_constant_override("shadow_offset_y", 1)
	l.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return l


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("toggle_help"):
		_help.visible = not _help.visible
		_help_hint.visible = not _help.visible
	elif _results.visible and (event.is_action_pressed("job_board") or event.is_action_pressed("ui_accept")
			or event.is_action_pressed("couple")):
		_results.visible = false
		get_viewport().set_input_as_handled()
	elif event.is_action_pressed("job_board") and jobs:
		_board.visible = not _board.visible
		if _board.visible:
			_help.visible = false
			_refresh_board()
	elif jobs and _board.visible:
		var shift := event is InputEventKey and (event as InputEventKey).shift_pressed
		for i in 5:
			if event.is_action_pressed("job_%d" % (i + 1)):
				jobs.accept(i, shift)
				_board.visible = false
				get_viewport().set_input_as_handled()
		if event is InputEventKey and event.pressed and (event as InputEventKey).physical_keycode == KEY_9:
			jobs.repair_at_yard()
			_refresh_board()
			get_viewport().set_input_as_handled()
		elif event is InputEventKey and event.pressed and (event as InputEventKey).physical_keycode == KEY_8:
			jobs.refuel_at_yard()
			_refresh_board()
			get_viewport().set_input_as_handled()


func on_jobs_changed() -> void:
	if _board.visible:
		_refresh_board()


## Pop-up notification card (fades after 5 s, at most 4 at once).
func show_message(text: String) -> void:
	if text == "":
		return
	var card := PanelContainer.new()
	var st := StyleBoxFlat.new()
	st.bg_color = Color(0.07, 0.08, 0.1, 0.88)
	st.border_color = Color(1.0, 0.6, 0.15)
	st.border_width_left = 4
	st.set_corner_radius_all(8)
	st.set_content_margin_all(10)
	card.add_theme_stylebox_override("panel", st)
	card.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var l := Label.new()
	l.text = text
	l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	l.add_theme_font_size_override("font_size", 17)
	card.add_child(l)
	_notes.add_child(card)
	while _notes.get_child_count() > 4:
		var old := _notes.get_child(0)
		_notes.remove_child(old)
		old.queue_free()
	var tw := card.create_tween()
	tw.tween_interval(5.0)
	tw.tween_property(card, "modulate:a", 0.0, 0.6)
	tw.tween_callback(card.queue_free)


func show_prompt(text: String) -> void:
	_prompt.text = text
	_prompt.visible = text != ""


## Results screen after a delivery (J / Enter / T closes it).
func show_results(r: Dictionary) -> void:
	var mins := func(sec: float) -> String: return "%d:%02d" % [int(sec) / 60, int(sec) % 60]
	var park: String = {"easy": "Easy parking", "hard": "Parked at a dock", "skipped": "Parking skipped", "beacon": "Delivered"}.get(r.parking, "")
	var t := "[b]Delivery complete[/b]\n\n"
	t += "%s, %d t\n%s  →  %s\n\n" % [r.cargo, r.tonnes, r.from, r.to]
	t += "Distance driven       %.1f km\n" % r.km
	t += "Time                       %s  (window %s)  %s\n" % [mins.call(r.time), mins.call(r.limit),
		"[color=#ff8a6a]late[/color]" if r.late else "[color=#8fe08f]on time[/color]"]
	t += "Parking                  %s\n" % park
	t += "Cargo damage         %d %%\n\n" % roundi(r.damage * 100.0)
	t += "Pay                        € %s\n" % JobManager._money_str(r.pay)
	if r.late_fee > 0:
		t += "Late delivery fee    [color=#ff8a6a]- € %s[/color]\n" % JobManager._money_str(r.late_fee)
	if r.damage_fee > 0:
		t += "Cargo damage         [color=#ff8a6a]- € %s[/color]\n" % JobManager._money_str(r.damage_fee)
	t += "[b]Total                     € %s[/b]\n\n" % JobManager._money_str(r.total)
	t += "[color=#aaaaaa]Enter or J to close[/color]"
	_results_text.text = t
	_results.visible = true
	_board.visible = false


func _refresh_board() -> void:
	var t := "[b]Job market[/b]          € %s   ·   %d jobs delivered\n\n" % [JobManager._money_str(jobs.money), jobs.jobs_done]
	if jobs.state != JobManager.State.IDLE:
		t += "Current job: %s\n\n[color=#aaaaaa]X cancel the job · J close[/color]" % jobs.describe(jobs.job)
	else:
		for i in jobs.offers.size():
			var o: Dictionary = jobs.offers[i]
			t += "[color=#ffb347]%d[/color]  %s, %d t\n     %s  →  %s\n     [color=#bbbbbb]%.1f km[/color]   [color=#8fe08f]€ %s[/color]\n\n" % [
				i + 1, jobs.cargo[o.cargo].name, o.tonnes, jobs.company(o.from).name, jobs.company(o.to).name,
				o.km, JobManager._money_str(o.pay)]
		t += "[color=#aaaaaa]1-5 accept (drive to the pickup) · Shift+1-5 start hitched at the pickup · J close[/color]"
	if jobs.truck and jobs.repair_cost() > 0:
		t += "\n[color=#ffb347]9[/color]  Repair the truck (%d %% damage) for € %s %s" % [roundi(jobs.truck.damage.total() * 100.0),
			JobManager._money_str(jobs.repair_cost()), "" if jobs.in_any_yard() else "[color=#aaaaaa](at a company yard)[/color]"]
	if jobs.truck and jobs.truck.fuel < Truck.FUEL_CAPACITY - 1.0:
		t += "\n[color=#ffb347]8[/color]  Refuel %d L for € %s %s" % [roundi(Truck.FUEL_CAPACITY - jobs.truck.fuel),
			JobManager._money_str(jobs.refuel_cost()), "" if jobs.in_any_yard() else "[color=#aaaaaa](at a company yard)[/color]"]
	_board_text.text = t


func _process(delta: float) -> void:
	if truck == null:
		return
	var in_cab := camera != null and camera.mode == TruckCamera.Mode.CAB
	for c in _outside:
		c.visible = not in_cab and (c != _bezel or bool(_bezel.get_meta("on", false)))
	for v in _cab_viewports:
		v.render_target_update_mode = SubViewport.UPDATE_ALWAYS if in_cab else SubViewport.UPDATE_DISABLED
	if _cab_nav:
		_cab_nav.active = in_cab       # don't draw the sat nav while its screen isn't shown
	if _cab_dash:
		_cab_dash.active = in_cab
	if jobs:
		_money.text = "€ %s" % JobManager._money_str(jobs.money)
		_job_status.text = jobs.status_text()
	_limit_t -= delta
	if _limit_t <= 0.0:
		_limit_t = 0.5
		var lim := _road_limit()
		for m in [_minimap, _cab_nav]:
			if m:
				m.road_name = _road_name
				m.road_cls = _road_cls
		for d in [_dash, _cab_dash]:
			if d:
				d.speed_limit = lim
		for m in [_minimap, _cab_nav]:
			if m:
				m.speed_limit = lim
	var dbg := "%d fps" % Engine.get_frames_per_second()
	if map:
		var rd := map.local_to_grid_precise(truck.global_position)
		dbg += "   E %.0f N %.0f   tiles %d (+%d loading)" % [rd[0], rd[1], map.loaded_count(), map.pending_count()]
	dbg += "   ·   Map data © OpenStreetMap contributors" if map else ""
	_debug.text = dbg


## Speed limit for lorries on the road under the truck (NL: 80 on motorways and outside towns).
func _road_limit() -> int:
	if nav == null:
		return 0
	var g := nav.graph
	var tp := nav._truck_graph_pos()
	var fw := truck.global_basis.z
	var hit := g.nearest(tp.x, tp.y, tp.z, Vector2(fw.x, -fw.z), 15.0)
	_road_name = ""
	_road_cls = 99
	if hit.is_empty():
		return 0
	var e: int = hit.edge
	_road_name = g.name_of(e)
	_road_cls = g.e_cls[e]
	var road := int(g.e_speed[e])
	if road <= 0:
		return 0
	return mini(road, 80)


func show_arrival(dest_name: String) -> void:
	show_message("You have arrived at " + dest_name)



## Outside cameras: the minimap looks like the cab sat nav (Settings "minimap" = "satnav", a wide screen like a
## real device) or the old dark round-cornered map ("dark").
func _apply_minimap_style() -> void:
	if _minimap == null:
		return
	var sat := str(Settings.get_value("minimap", "satnav")) == "satnav"
	_minimap.set_satnav(sat)
	_minimap.offset_left = 16.0
	_minimap.offset_bottom = -46.0
	_minimap.offset_right = 16.0 + (500.0 if sat else 320.0)
	_minimap.offset_top = -46.0 - (290.0 if sat else 320.0)
	_bezel.visible = sat and (camera == null or camera.mode != TruckCamera.Mode.CAB)
	_bezel.set_meta("on", sat)
	var m := 9.0
	_bezel.offset_left = _minimap.offset_left - m
	_bezel.offset_right = _minimap.offset_right + m
	_bezel.offset_top = _minimap.offset_top - m
	_bezel.offset_bottom = _minimap.offset_bottom + m


## Instrument cluster and sat nav in the cab: the same 2D drawings rendered into
## textures on the dashboard (only updated while the cab camera is on).
func _build_cab_displays() -> void:
	var interior: Node3D = truck.get_node_or_null("Interior")
	if interior == null:
		return
	var eye := TruckCamera.SEAT
	_cab_dash = DashGauges.new()
	_cab_dash.truck = truck
	_cab_dash.cab_style = true
	_screen(interior, _cab_dash, Vector2i(640, 240), Vector3(0.55, 2.36, 2.765), Vector2(0.42, 0.13), eye, 0.0)
	if nav:
		_cab_nav = Minimap.new()
		_cab_nav.nav = nav
		_cab_nav.truck = truck
		_cab_nav.satnav = true
		# set into the dash right of the wheel, facing straight back (reads as a level rectangle)
		var nav_screen := _screen(interior, _cab_nav, Vector2i(560, 320), Vector3(0.06, 2.29, 2.765), Vector2(0.33, 0.20), eye, 0.0, 0.0)
		var m := LowPoly.new()
		m.box(Vector3(0, 0, -0.015), Vector3(0.37, 0.24, 0.025), Color(0.66, 0.68, 0.70))   # silver bezel
		m.box(Vector3(0, 0, -0.06), Vector3(0.35, 0.22, 0.07), Color(0.12, 0.12, 0.13))     # housing into the dash
		nav_screen.add_child(m.instance("SatNavBezel"))


## A screen in the cab: content rendered into a texture on a quad at pos, turned towards the
## driver's eyes by `turn` (sideways) and `tilt` (up/down): 0 = facing straight back, 1 = fully
## towards the eyes.
## Returns the screen's node (children are in its frame, +Z towards the driver).
func _screen(parent: Node3D, content: Control, px: Vector2i, pos: Vector3, size_m: Vector2, eye: Vector3, turn: float, tilt := 1.0) -> Node3D:
	var vp := SubViewport.new()
	vp.size = px
	vp.transparent_bg = false
	vp.render_target_update_mode = SubViewport.UPDATE_DISABLED
	content.set_anchors_preset(Control.PRESET_FULL_RECT)
	vp.add_child(content)
	add_child(vp)
	_cab_viewports.append(vp)
	var q := QuadMesh.new()
	q.size = size_m
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.albedo_texture = vp.get_texture()
	q.material = mat
	var mi := MeshInstance3D.new()
	mi.mesh = q
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	var node := Node3D.new()
	node.add_child(mi)
	parent.add_child(node)
	# the quad's front (+Z) faces back towards the driver, turned towards the eyes by `turn`
	var to_screen := pos - eye
	to_screen.x *= turn
	to_screen.y *= tilt
	node.transform = Transform3D(Basis.looking_at(to_screen.normalized(), Vector3.UP), pos)
	return node


static func _fmt_dist(m: float) -> String:
	if m >= 1000.0:
		return "%.1f km" % (m / 1000.0)
	if m >= 100.0:
		return "%d m" % (roundi(m / 50.0) * 50)
	return "%d m" % (roundi(m / 10.0) * 10)
