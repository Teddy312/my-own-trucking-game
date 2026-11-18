class_name Hud
extends CanvasLayer
## Dashboard readout + controls help.

var truck: Truck
var camera: TruckCamera
var map: MapStreamer
var nav: Navigator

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

const HELP_TEXT := """W / S      throttle / brake (hold S when stopped to reverse)
A / D      steer
Space      handbrake
C          switch camera (chase / cab)
Right mouse look around   ·   Wheel  zoom
L          speed limiter on/off
N          GPS: next destination (cycles, then off)
R          reset truck
B          report a bug   ·   Shift+B  replay last bug position
F1         hide this help   ·   Esc  quit
Gamepad: RT/LT throttle/brake, left stick steer, Y camera"""


func _ready() -> void:
	var root := Control.new()
	root.set_anchors_preset(Control.PRESET_FULL_RECT)
	root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(root)

	var panel := PanelContainer.new()
	panel.set_anchors_preset(Control.PRESET_BOTTOM_RIGHT)
	panel.offset_left = -300.0
	panel.offset_top = -170.0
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


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("toggle_help"):
		_help.visible = not _help.visible


func _process(_delta: float) -> void:
	if truck == null:
		return
	var dt := truck.drivetrain
	_speed.text = "%d km/h" % roundi(absf(truck.speed_kmh))
	_rpm_bar.value = dt.rpm
	var lim := "limiter %d" % roundi(truck.speed_limit_kmh) if truck.limiter_on else "limiter off"
	_info.text = "Gear %s   %4d rpm   %s" % [dt.gear_label(), roundi(dt.rpm), lim]
	var dbg := "%d fps" % Engine.get_frames_per_second()
	if map:
		var rd := map.local_to_rd_precise(truck.global_position)
		dbg += "   RD %.0f, %.0f   tiles %d (+%d loading)" % [rd[0], rd[1], map.loaded_count(), map.pending_count()]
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
