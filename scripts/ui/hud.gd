class_name Hud
extends CanvasLayer
## Dashboard readout + controls help.

var truck: Truck
var camera: TruckCamera
var map: MapStreamer

var _speed: Label
var _info: Label
var _rpm_bar: ProgressBar
var _help: Label
var _debug: Label

const HELP_TEXT := """W / S      throttle / brake (hold S when stopped to reverse)
A / D      steer
Space      handbrake
C          switch camera (chase / cab)
Right mouse look around   ·   Wheel  zoom
L          speed limiter on/off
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
