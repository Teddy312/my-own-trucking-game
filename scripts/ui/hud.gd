class_name Hud
extends CanvasLayer
## Dashboard readout + controls help.

var truck: Truck
var camera: TruckCamera
var map: MapStreamer
var nav: Navigator
var jobs: JobManager

var _speed: Label
var _info: Label
var _rpm_bar: ProgressBar
var _help: Label
var _debug: Label
var _gps: PanelContainer
var _gps_dist: Label
var _gps_text: Label
var _gps_info: Label
var _arrived_until := 0.0
var _arrived_text := ""
var _job_status: Label
var _toast: Label
var _toast_until := 0.0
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
Space      handbrake
C          switch camera (chase / cab)
Right mouse look around   ·   Wheel  zoom
L          speed limiter on/off
J          job market   ·   1-5 accept   ·   Shift+1-5 start hitched   ·   X cancel job
T          couple the trailer (reverse under it) / deliver (park it first)
F6         route test: teleport to any company and drive to another
N          GPS: next company (cycles, then off)
R          reset truck
B          report a bug   ·   Shift+B  replay last bug position
F2         driving settings (gearbox, controller, wheel)   ·   F4  repair (test)
F5         quick save   ·   Esc  menu (save, load, new game, quit)
F1         hide this help
Gamepad: RT/LT throttle/brake, left stick steer, LB/RB shift, Y camera, Start engine"""


func _ready() -> void:
	var root := Control.new()
	root.set_anchors_preset(Control.PRESET_FULL_RECT)
	root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(root)

	var panel := PanelContainer.new()
	panel.set_anchors_preset(Control.PRESET_BOTTOM_RIGHT)
	panel.offset_left = -300.0
	panel.offset_top = -195.0
	panel.grow_vertical = Control.GROW_DIRECTION_BEGIN
	panel.offset_right = -20.0
	panel.offset_bottom = -20.0
	var style := StyleBoxFlat.new()
	style.bg_color = Color(0.05, 0.06, 0.08, 0.72)
	style.set_corner_radius_all(10)
	style.set_content_margin_all(14)
	panel.add_theme_stylebox_override("panel", style)
	root.add_child(panel)

	var box := VBoxContainer.new()
	panel.add_child(box)
	_speed = Label.new()
	_speed.add_theme_font_size_override("font_size", 46)
	box.add_child(_speed)
	_rpm_bar = ProgressBar.new()
	_rpm_bar.min_value = 0.0
	_rpm_bar.max_value = Drivetrain.MAX_RPM
	_rpm_bar.show_percentage = false
	_rpm_bar.custom_minimum_size = Vector2(0, 10)
	box.add_child(_rpm_bar)
	_info = Label.new()
	_info.add_theme_font_size_override("font_size", 18)
	box.add_child(_info)

	_gps = PanelContainer.new()
	_gps.set_anchors_preset(Control.PRESET_TOP_RIGHT)
	_gps.offset_left = -420.0
	_gps.offset_top = 20.0
	_gps.offset_right = -20.0
	_gps.add_theme_stylebox_override("panel", style)
	root.add_child(_gps)
	var gbox := VBoxContainer.new()
	_gps.add_child(gbox)
	_gps_dist = Label.new()
	_gps_dist.add_theme_font_size_override("font_size", 34)
	gbox.add_child(_gps_dist)
	_gps_text = Label.new()
	_gps_text.add_theme_font_size_override("font_size", 20)
	_gps_text.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_gps_text.custom_minimum_size = Vector2(370, 0)
	gbox.add_child(_gps_text)
	_gps_info = Label.new()
	_gps_info.add_theme_font_size_override("font_size", 15)
	_gps_info.add_theme_color_override("font_color", Color(1, 1, 1, 0.7))
	gbox.add_child(_gps_info)
	_gps.visible = false

	_job_status = _shadow_label(17)
	_job_status.set_anchors_preset(Control.PRESET_CENTER_TOP)
	_job_status.offset_left = -420.0
	_job_status.offset_right = 420.0
	_job_status.offset_top = 14.0
	_job_status.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_job_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	root.add_child(_job_status)
	_toast = _shadow_label(22)
	_toast.set_anchors_preset(Control.PRESET_CENTER)
	_toast.offset_left = -450.0
	_toast.offset_right = 450.0
	_toast.offset_top = -160.0
	_toast.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_toast.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	root.add_child(_toast)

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
	_help.text = HELP_TEXT
	_help.position = Vector2(20, 20)
	_help.add_theme_font_size_override("font_size", 15)
	_help.add_theme_color_override("font_shadow_color", Color(0, 0, 0, 0.8))
	_help.add_theme_constant_override("shadow_offset_x", 1)
	_help.add_theme_constant_override("shadow_offset_y", 1)
	root.add_child(_help)

	_debug = Label.new()
	_debug.set_anchors_preset(Control.PRESET_BOTTOM_LEFT)
	_debug.offset_left = 20.0
	_debug.offset_top = -60.0
	_debug.add_theme_font_size_override("font_size", 13)
	_debug.add_theme_color_override("font_color", Color(1, 1, 1, 0.75))
	_debug.add_theme_color_override("font_shadow_color", Color(0, 0, 0, 0.8))
	_debug.add_theme_constant_override("shadow_offset_x", 1)
	_debug.add_theme_constant_override("shadow_offset_y", 1)
	root.add_child(_debug)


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


func on_jobs_changed() -> void:
	if _board.visible:
		_refresh_board()


func show_message(text: String) -> void:
	_toast.text = text
	_toast_until = Time.get_ticks_msec() / 1000.0 + 5.0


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
	_board_text.text = t


func _process(_delta: float) -> void:
	if truck == null:
		return
	var dt := truck.drivetrain
	_speed.text = "%d km/h" % roundi(absf(truck.speed_kmh))
	_rpm_bar.value = dt.rpm
	var lim := "limiter %d" % roundi(truck.speed_limit_kmh) if truck.limiter_on else "limiter off"
	var g := dt.gear_label()
	if dt.mode == Drivetrain.Mode.AUTOMATED and dt.gear > 0:
		g = "A" + g
	elif dt.mode == Drivetrain.Mode.H_SHIFTER and dt.h_layout != "12":
		g += "  " + ("H" if dt.range_high else "L") + ("" if dt.h_layout == "6_range" else ("+" if dt.splitter_high else "-"))
	_info.text = "Gear %s   %4d rpm   %s" % [g, roundi(dt.rpm), lim]
	if not dt.running:
		_info.text += "\nEngine off (I to start)"
	elif truck.clutch_input > 0.05 and not dt.uses_auto_clutch():
		_info.text += "\nClutch %d %%" % roundi(truck.clutch_input * 100.0)
	if truck.damage.total() > 0.005:
		_info.text += "\nDamage %d %%" % roundi(truck.damage.total() * 100.0)
	if jobs:
		_info.text += "\n€ %s" % JobManager._money_str(jobs.money)
		_job_status.text = jobs.status_text()
	_toast.visible = Time.get_ticks_msec() / 1000.0 < _toast_until
	var dbg := "%d fps" % Engine.get_frames_per_second()
	if map:
		var rd := map.local_to_grid_precise(truck.global_position)
		dbg += "   E %.0f N %.0f   tiles %d (+%d loading)" % [rd[0], rd[1], map.loaded_count(), map.pending_count()]
	dbg += "\nMap data © OpenStreetMap contributors" if map else ""
	_debug.text = dbg
	_update_gps()


func show_arrival(dest_name: String) -> void:
	_arrived_text = "You have arrived at " + dest_name
	_arrived_until = Time.get_ticks_msec() / 1000.0 + 6.0


func _update_gps() -> void:
	if nav and nav.has_route():
		_gps.visible = true
		var m := nav.next_maneuver()
		if m.is_empty():
			_gps_dist.text = ""
			_gps_text.text = "Follow the road"
		else:
			_gps_dist.text = _fmt_dist(m.dist)
			_gps_text.text = m.text
		var mins := roundi(nav.remaining_s() / 60.0)
		_gps_info.text = "%s  ·  %s  ·  %d min" % [nav.dest_name, _fmt_dist(nav.remaining_m()), mins]
	elif Time.get_ticks_msec() / 1000.0 < _arrived_until:
		_gps.visible = true
		_gps_dist.text = "Arrived"
		_gps_text.text = _arrived_text
		_gps_info.text = "Press N for the next destination"
	else:
		_gps.visible = false


static func _fmt_dist(m: float) -> String:
	if m >= 1000.0:
		return "%.1f km" % (m / 1000.0)
	if m >= 100.0:
		return "%d m" % (roundi(m / 50.0) * 50)
	return "%d m" % (roundi(m / 10.0) * 10)
