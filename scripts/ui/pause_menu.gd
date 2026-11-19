class_name PauseMenu
extends CanvasLayer
## Esc: pause menu - resume, save, load, new game, settings, quit. The game is paused while
## it is open.

var saves: SaveManager
var settings_panel: SettingsPanel

var _panel: PanelContainer
var _box: VBoxContainer
var _page := ""


func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	layer = 19
	_panel = PanelContainer.new()
	_panel.set_anchors_preset(Control.PRESET_CENTER)
	_panel.custom_minimum_size = Vector2(780, 0)
	_panel.grow_horizontal = Control.GROW_DIRECTION_BOTH
	_panel.grow_vertical = Control.GROW_DIRECTION_BOTH
	var st := StyleBoxFlat.new()
	st.bg_color = Color(0.06, 0.07, 0.09, 0.95)
	st.set_corner_radius_all(12)
	st.set_content_margin_all(22)
	_panel.add_theme_stylebox_override("panel", st)
	add_child(_panel)
	_panel.visible = false


func is_open() -> bool:
	return _panel.visible


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("ui_cancel"):
		if not _panel.visible:
			open()
		elif _page != "main":
			_show("main")
		else:
			close()
		get_viewport().set_input_as_handled()


func _process(_delta: float) -> void:
	# the settings panel un-pauses when it closes; keep the game paused while we're open
	if _panel.visible and not get_tree().paused:
		get_tree().paused = true


func open() -> void:
	_panel.visible = true
	get_tree().paused = true
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	_show("main")


func close() -> void:
	_panel.visible = false
	get_tree().paused = false


func _show(page: String) -> void:
	_page = page
	for c in _panel.get_children():
		c.queue_free()
	_box = VBoxContainer.new()
	_box.add_theme_constant_override("separation", 10)
	_panel.add_child(_box)
	match page:
		"main":
			_title("Paused")
			var first := _button("Resume", close)
			if saves and saves.enabled:
				_button("Save game", func() -> void: _show("save"))
				_button("Load game", func() -> void: _show("load"))
				_button("New game", func() -> void: _show("new"))
			_button("Settings", func() -> void:
				if settings_panel:
					settings_panel._toggle())
			_button("Quit", func() -> void:
				if saves and saves.enabled:
					saves.autosave()
				get_tree().quit())
			first.grab_focus.call_deferred()
		"save":
			_title("Save game")
			var name_edit := LineEdit.new()
			name_edit.placeholder_text = "Name"
			name_edit.text = "Save %s" % Time.get_datetime_string_from_system(false, true).substr(0, 16)
			_box.add_child(name_edit)
			var go := func() -> void:
				saves.save_manual(name_edit.text if name_edit.text.strip_edges() != "" else "Save")
				close()
			name_edit.text_submitted.connect(func(_t: String) -> void: go.call())
			_button("Save", go)
			_button("Back", func() -> void: _show("main"))
			name_edit.grab_focus.call_deferred()
			name_edit.select_all.call_deferred()
		"load":
			_title("Load game")
			var list := saves.list_saves()
			if list.is_empty():
				_label("No saves yet.")
			var scroll := ScrollContainer.new()
			scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
			scroll.custom_minimum_size = Vector2(0, mini(420, 54 * list.size()))
			var col := VBoxContainer.new()
			col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			scroll.add_child(col)
			_box.add_child(scroll)
			var first: Button = null
			for s in list:
				var row := HBoxContainer.new()
				var b := Button.new()
				b.text = "%s   ·   %s   ·   € %s   %s" % [s.name, str(s.date).substr(0, 16).replace("T", " "),
					JobManager._money_str(int(s.money)), s.where]
				b.alignment = HORIZONTAL_ALIGNMENT_LEFT
				b.clip_text = true
				b.custom_minimum_size = Vector2(0, 44)
				b.size_flags_horizontal = Control.SIZE_EXPAND_FILL
				var id: String = s.id
				b.pressed.connect(func() -> void:
					close()
					saves.load_save(id))
				row.add_child(b)
				var del := Button.new()
				del.text = "Delete"
				del.pressed.connect(func() -> void:
					saves.delete(id)
					_show("load"))
				row.add_child(del)
				col.add_child(row)
				if first == null:
					first = b
			_button("Back", func() -> void: _show("main"))
			if first:
				first.grab_focus.call_deferred()
		"new":
			_title("Start a new game?")
			_label("Your saves stay; this starts again with no money at the start of the map.")
			var yes := _button("New game", func() -> void:
				close()
				saves.new_game())
			_button("Back", func() -> void: _show("main"))
			yes.grab_focus.call_deferred()


func _title(t: String) -> void:
	var l := Label.new()
	l.text = t
	l.add_theme_font_size_override("font_size", 26)
	_box.add_child(l)


func _label(t: String) -> void:
	var l := Label.new()
	l.text = t
	l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_box.add_child(l)


func _button(t: String, cb: Callable) -> Button:
	var b := Button.new()
	b.text = t
	b.custom_minimum_size = Vector2(0, 40)
	b.pressed.connect(cb)
	_box.add_child(b)
	return b
