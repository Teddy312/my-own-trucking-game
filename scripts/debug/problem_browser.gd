class_name ProblemBrowser
extends CanvasLayer
## Ctrl+N: jump to the next problem the map builder's checking pass found
## (map_data/<name>.problems.json, written by tools/map/checks.py); Ctrl+Shift+N goes back.
## Puts the truck on the spot, facing along the road, and shows what is wrong there.
## Errors come first in the file. Any job or trailer is cancelled.

var main: Node
var problems: Array = []
var index := -1
var _card: PanelContainer
var _label: RichTextLabel
var _hide_at := 0.0


static func problems_path(map_name := MapWorld.DEFAULT_MAP) -> String:
	return MapWorld.MAP_DIR.path_join(map_name + ".problems.json")


func _ready() -> void:
	layer = 15
	var data = null
	if FileAccess.file_exists(problems_path()):
		data = JSON.parse_string(FileAccess.get_file_as_string(problems_path()))
	if data is Dictionary:
		problems = data.get("problems", [])
	_card = PanelContainer.new()
	_card.theme = UiTheme.get_theme()
	_card.set_anchors_preset(Control.PRESET_CENTER_TOP)
	_card.offset_left = -360.0
	_card.offset_right = 360.0
	_card.offset_top = 90.0
	_card.offset_bottom = 190.0
	_label = RichTextLabel.new()
	_label.bbcode_enabled = true
	_label.fit_content = true
	_label.scroll_active = false
	_label.add_theme_font_size_override("normal_font_size", 17)
	_card.add_child(_label)
	_card.visible = false
	add_child(_card)


func _input(event: InputEvent) -> void:
	if not (event is InputEventKey) or not event.pressed or event.echo:
		return
	var k := event as InputEventKey
	if k.physical_keycode != KEY_N or not k.ctrl_pressed:
		return
	get_viewport().set_input_as_handled()
	if problems.is_empty():
		_show("[b]No map problems listed[/b]\n[color=#aaaaaa]Rebuild the map to run the checking pass.[/color]")
		return
	index = (index + (-1 if k.shift_pressed else 1) + problems.size()) % problems.size()
	go_to(index)


## Teleport to problem i and describe it.
func go_to(i: int) -> void:
	var p: Dictionary = problems[i]
	var map: MapStreamer = main.map
	var truck: Truck = main.truck
	if main.jobs and (main.jobs.state != JobManager.State.IDLE or main.jobs.trailer):
		main.jobs.cancel()
	var e := float(p.e)
	var n := float(p.n)
	map.recentre(e, n)
	var yaw := PI - deg_to_rad(float(p.get("heading", 0.0)))
	truck.global_transform = Transform3D(Basis(Vector3.UP, yaw), map.grid_to_local(e, n, float(p.h) + 0.6))
	truck.linear_velocity = Vector3.ZERO
	truck.angular_velocity = Vector3.ZERO
	truck.reset_physics_interpolation()
	map.load_around_now()
	var col := "#ff6b5b" if str(p.sev) == "error" else "#ffb347"
	_show("[b]Map problem %d / %d[/b]   [color=%s]%s · %s[/color]\n%s\n[color=#aaaaaa]E %.0f  N %.0f · Ctrl+N next, Ctrl+Shift+N back · B to report[/color]" % [
		i + 1, problems.size(), col, p.kind, p.sev, p.msg, e, n])


func _show(text: String) -> void:
	_label.text = text
	_card.visible = true
	_hide_at = Time.get_ticks_msec() / 1000.0 + 8.0


func _process(_d: float) -> void:
	if _card.visible and Time.get_ticks_msec() / 1000.0 > _hide_at:
		_card.visible = false
