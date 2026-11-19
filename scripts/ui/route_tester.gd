class_name RouteTester
extends CanvasLayer
## F6: test any route between two companies. Pick where to start (0 = right here) and
## where to go; T toggles a loaded trailer. Teleports into the start yard and sets the GPS.

var jobs: JobManager
var _panel: PanelContainer
var _text: RichTextLabel
var _from := -2            # -2 = not chosen yet, -1 = here
var _trailer := false


func _ready() -> void:
	layer = 15
	_panel = PanelContainer.new()
	_panel.set_anchors_preset(Control.PRESET_CENTER_LEFT)
	_panel.offset_left = 20.0
	_panel.offset_right = 560.0
	_panel.offset_top = -220.0
	_panel.offset_bottom = 220.0
	var st := StyleBoxFlat.new()
	st.bg_color = Color(0.05, 0.06, 0.08, 0.92)
	st.set_corner_radius_all(10)
	st.set_content_margin_all(18)
	_panel.add_theme_stylebox_override("panel", st)
	_text = RichTextLabel.new()
	_text.bbcode_enabled = true
	_text.fit_content = true
	_text.scroll_active = false
	_text.add_theme_font_size_override("normal_font_size", 17)
	_text.add_theme_font_size_override("bold_font_size", 22)
	_panel.add_child(_text)
	_panel.visible = false
	add_child(_panel)


func _input(event: InputEvent) -> void:
	if event is InputEventKey and event.pressed and not event.echo and (event as InputEventKey).physical_keycode == KEY_F6:
		_panel.visible = not _panel.visible
		_from = -2
		_refresh()
		get_viewport().set_input_as_handled()
		return
	if not _panel.visible or not (event is InputEventKey) or not event.pressed or event.echo:
		return
	var k := (event as InputEventKey).physical_keycode
	if k == KEY_T:
		_trailer = not _trailer
		_refresh()
		get_viewport().set_input_as_handled()
	elif k >= KEY_0 and k <= KEY_9:
		var i := k - KEY_0 - 1          # 0 -> -1 (here)
		if i >= jobs.companies.size():
			return
		if _from == -2:
			_from = i
			_refresh()
		elif i >= 0:
			var from_id: String = "" if _from < 0 else jobs.companies[_from].id
			_panel.visible = false
			jobs.debug_route(from_id, jobs.companies[i].id, _trailer)
		get_viewport().set_input_as_handled()
	elif k == KEY_ESCAPE:
		_panel.visible = false
		get_viewport().set_input_as_handled()


func _refresh() -> void:
	var t := "[b]Route test[/b]\n\n"
	t += ("Start at:  [color=#aaaaaa](0 = right here)[/color]\n" if _from == -2 else
		"From [color=#ffb347]%s[/color].  Drive to:\n" % ("here" if _from < 0 else jobs.companies[_from].name))
	for i in jobs.companies.size():
		var c: Dictionary = jobs.companies[i]
		t += "[color=#ffb347]%d[/color]  %s%s\n" % [i + 1, c.name, "" if c.has("yard") else "  [color=#888888](no yard)[/color]"]
	t += "\nT  trailer: %s\n[color=#aaaaaa]F6 / Esc close · cancels the current job[/color]" % ("[color=#8fe08f]loaded trailer[/color]" if _trailer else "none")
	_text.text = t
