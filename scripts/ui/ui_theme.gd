class_name UiTheme
extends RefCounted
## One flat, modern look for all menus and panels (dark panels, orange accent).

const ACCENT := Color(1.0, 0.6, 0.15)
const PANEL := Color(0.06, 0.07, 0.09, 0.95)
const BUTTON := Color(0.14, 0.15, 0.18)
const BUTTON_HOVER := Color(0.20, 0.21, 0.25)

static var _theme: Theme


static func get_theme() -> Theme:
	if _theme:
		return _theme
	var t := Theme.new()
	t.default_font_size = 17
	var panel := _box(PANEL, 12, 20)
	t.set_stylebox("panel", "PanelContainer", panel)
	t.set_stylebox("panel", "Panel", panel)
	for cls in ["Button", "OptionButton", "MenuButton"]:
		t.set_stylebox("normal", cls, _box(BUTTON, 8, 10))
		t.set_stylebox("hover", cls, _box(BUTTON_HOVER, 8, 10))
		t.set_stylebox("pressed", cls, _box(ACCENT.darkened(0.35), 8, 10))
		t.set_stylebox("disabled", cls, _box(Color(BUTTON, 0.5), 8, 10))
		var focus := _box(Color(0, 0, 0, 0), 8, 10)
		focus.border_color = ACCENT
		focus.set_border_width_all(2)
		t.set_stylebox("focus", cls, focus)
		t.set_color("font_color", cls, Color(0.93, 0.94, 0.95))
		t.set_color("font_hover_color", cls, Color.WHITE)
	var edit := _box(Color(0.1, 0.11, 0.13), 8, 10)
	edit.border_color = Color(1, 1, 1, 0.15)
	edit.set_border_width_all(1)
	t.set_stylebox("normal", "LineEdit", edit)
	var edit_f := edit.duplicate() as StyleBoxFlat
	edit_f.border_color = ACCENT
	t.set_stylebox("focus", "LineEdit", edit_f)
	t.set_stylebox("panel", "PopupMenu", _box(Color(0.1, 0.11, 0.13), 8, 8))
	t.set_color("font_hover_color", "PopupMenu", ACCENT)
	var grab := _box(ACCENT, 6, 0)
	t.set_stylebox("grabber_area", "HSlider", grab)
	t.set_stylebox("grabber_area_highlight", "HSlider", grab)
	var track := _box(Color(1, 1, 1, 0.15), 3, 0)
	track.content_margin_top = 3
	track.content_margin_bottom = 3
	t.set_stylebox("slider", "HSlider", track)
	_theme = t
	return t


static func _box(c: Color, radius: int, margin: int) -> StyleBoxFlat:
	var s := StyleBoxFlat.new()
	s.bg_color = c
	s.set_corner_radius_all(radius)
	s.set_content_margin_all(margin)
	return s
