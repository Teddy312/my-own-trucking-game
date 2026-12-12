class_name SettingsPanel
extends CanvasLayer
## F2: driving settings - controller type, gearbox mode, H-shifter layout, clutch,
## rumble, and binding the wheel's axes and shifter buttons ("Bind" then move/press it).
## The game is paused while the panel is open.

const GEARBOXES := [["automated", "Automated"], ["sequential", "Sequential"], ["h_shifter", "H-shifter + clutch"]]
const LAYOUTS := [["6_range", "6 slots + range (gears 1-6 / 7-12)"], ["3_range_split", "3 slots + range + splitter"], ["12", "12 slots"]]
const PARKING := [["ask", "Ask on arrival"], ["easy", "Easy (yellow box)"], ["hard", "Hard (back into a dock)"]]
const AUTOSAVE := [[5, "Every 5 minutes"], [10, "Every 10 minutes"], [0, "Off (still saves after deliveries)"]]
const TRAFFIC := [[0.0, "Off"], [0.5, "Quiet"], [1.0, "Normal"], [1.5, "Busy"]]
const MINIMAP := [["satnav", "Sat nav"], ["dark", "Dark map"]]
const CAB_FOV := [[66.0, "Narrow"], [72.0, "Normal"], [80.0, "Wide"]]
const BRANDS := [["valk", "Valk"], ["nordtrek", "Nordtrek"], ["kraus", "Kraus"], ["lionne", "Lionne"]]
const AXLES := [["4x2", "4x2"], ["6x2", "6x2 (tag axle)"], ["6x4", "6x4 (two driven axles)"]]
const COLOURS := [["", "Brand colour"], ["red", "Red"], ["white", "White"], ["blue", "Blue"], ["silver", "Silver"],
		["black", "Black"], ["green", "Green"], ["orange", "Orange"], ["yellow", "Yellow"]]
const CONTROLLERS := [["keyboard", "Keyboard"], ["controller", "Controller"], ["wheel", "Steering wheel"]]

var _root: PanelContainer
var _box: VBoxContainer
var _wheel_box: VBoxContainer
var _status: Label
var _listening := ""          # binding being detected ("steer", "throttle", "button:3", ...)
var _rest := {}               # [device, axis] -> value at the start of detection
var _best := {}               # for pedals: extreme value seen
var _listen_time := 0.0


func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	layer = 20
	_root = PanelContainer.new()
	_root.set_anchors_preset(Control.PRESET_CENTER)
	_root.custom_minimum_size = Vector2(900, 0)
	_root.grow_horizontal = Control.GROW_DIRECTION_BOTH
	_root.grow_vertical = Control.GROW_DIRECTION_BOTH
	_root.theme = UiTheme.get_theme()
	add_child(_root)
	_root.visible = false
	_build()


func _build() -> void:
	for c in _root.get_children():
		c.queue_free()
	_box = VBoxContainer.new()
	_box.add_theme_constant_override("separation", 10)
	_root.add_child(_box)
	var title := Label.new()
	title.text = "Settings"
	title.add_theme_font_size_override("font_size", 22)
	_box.add_child(title)

	_option("Controller", "controller", CONTROLLERS)
	_option("Gearbox", "gearbox", GEARBOXES)
	_option("H-shifter layout", "h_layout", LAYOUTS)
	_option("Parking at delivery", "parking", PARKING)
	_option("Autosave", "autosave_minutes", AUTOSAVE)
	_option("Traffic", "traffic_density", TRAFFIC)
	_option("Cab view", "cab_fov", CAB_FOV)
	_option("Map outside the cab", "minimap", MINIMAP)
	_option("Truck", "truck_brand", BRANDS)
	_option("Axles", "truck_axles", AXLES)
	_option("Truck colour", "truck_colour", COLOURS)
	var ac := CheckBox.new()
	ac.text = "Automatic clutch for the H-shifter"
	ac.button_pressed = Settings.get_value("auto_clutch", false)
	ac.toggled.connect(func(v: bool) -> void: Settings.set_value("auto_clutch", v))
	_box.add_child(ac)
	var rum := HBoxContainer.new()
	var rl := Label.new()
	rl.text = "Controller rumble"
	rl.custom_minimum_size.x = 170
	rum.add_child(rl)
	var sl := HSlider.new()
	sl.min_value = 0.0
	sl.max_value = 1.0
	sl.step = 0.05
	sl.value = Settings.get_value("rumble", 0.7)
	sl.custom_minimum_size.x = 300
	sl.value_changed.connect(func(v: float) -> void: Settings.set_value("rumble", v))
	rum.add_child(sl)
	_box.add_child(rum)

	_wheel_box = VBoxContainer.new()
	_box.add_child(_wheel_box)
	_build_wheel()

	_status = Label.new()
	_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_status.add_theme_color_override("font_color", Color(1.0, 0.75, 0.35))
	_box.add_child(_status)
	var hint := Label.new()
	hint.text = "F2 or Esc to close. Force feedback on wheels needs a native plugin; for now controllers rumble on impacts."
	hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	hint.add_theme_font_size_override("font_size", 13)
	hint.add_theme_color_override("font_color", Color(1, 1, 1, 0.6))
	_box.add_child(hint)


func _option(label: String, key: String, items: Array) -> void:
	var row := HBoxContainer.new()
	var l := Label.new()
	l.text = label
	l.custom_minimum_size.x = 170
	row.add_child(l)
	var ob := OptionButton.new()
	ob.custom_minimum_size.x = 300
	var cur: Variant = Settings.get_value(key, items[0][0])
	for i in items.size():
		ob.add_item(items[i][1], i)
		var num := typeof(cur) in [TYPE_INT, TYPE_FLOAT] and typeof(items[i][0]) in [TYPE_INT, TYPE_FLOAT]
		if (num and float(items[i][0]) == float(cur)) or (not num and str(items[i][0]) == str(cur)):
			ob.select(i)
	ob.item_selected.connect(func(i: int) -> void:
		Settings.set_value(key, items[i][0])
		_build_wheel())
	row.add_child(ob)
	_box.add_child(row)


func _build_wheel() -> void:
	if _wheel_box == null:
		return
	for c in _wheel_box.get_children():
		c.queue_free()
	var is_wheel: bool = Settings.get_value("controller", "keyboard") == "wheel"
	if not is_wheel:
		return
	var head := Label.new()
	head.text = "Wheel, pedals and shifter (click Bind, then turn / press it fully)"
	_wheel_box.add_child(head)
	var grid := GridContainer.new()
	grid.columns = 6
	grid.add_theme_constant_override("h_separation", 12)
	_wheel_box.add_child(grid)
	for item in [["steer", "Steering (turn LEFT)"], ["throttle", "Throttle pedal"], ["brake", "Brake pedal"], ["clutch", "Clutch pedal"]]:
		_bind_row(grid, item[0], item[1])
	var slots: Array = ["1", "2", "3", "4", "5", "6", "R", "range"]
	match Settings.get_value("h_layout", "6_range"):
		"3_range_split": slots = ["1", "2", "3", "R", "range", "splitter"]
		"12": slots = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "R"]
	if Settings.get_value("gearbox", "") == "h_shifter":
		for s in slots:
			_bind_row(grid, "button:" + s, "Shifter " + ("slot " + s if s.is_valid_int() or s == "R" else s))
	_bind_row(grid, "button:map", "Map screen")
	var clear := Button.new()
	clear.text = "Clear wheel bindings"
	clear.pressed.connect(func() -> void:
		Settings.data.wheel = {"steer": {}, "throttle": {}, "brake": {}, "clutch": {}, "buttons": {}}
		Settings.save()
		_build_wheel())
	_wheel_box.add_child(clear)


func _bind_row(grid: GridContainer, key: String, label: String) -> void:
	var l := Label.new()
	l.text = label
	l.custom_minimum_size.x = 170
	grid.add_child(l)
	var cur := Label.new()
	cur.text = _describe(key)
	cur.add_theme_font_size_override("font_size", 13)
	cur.custom_minimum_size.x = 150
	grid.add_child(cur)
	var b := Button.new()
	b.text = "Bind"
	b.add_theme_constant_override("h_separation", 0)
	b.pressed.connect(func() -> void: _start_listen(key))
	grid.add_child(b)


func _describe(key: String) -> String:
	var w := Settings.wheel()
	if key.begins_with("button:"):
		var bb: Dictionary = w.get("buttons", {}).get(key.substr(7), {})
		return "button %d (device %d)" % [bb.button, bb.get("device", 0)] if bb.has("button") else "-"
	var a: Dictionary = w.get(key, {})
	if not a.has("axis"):
		return "-"
	return "axis %d (device %d)%s" % [a.axis, a.get("device", 0), " inverted" if a.get("invert", false) else ""]


func _start_listen(key: String) -> void:
	_listening = key
	_listen_time = 0.0
	_rest.clear()
	_best.clear()
	for dev in Input.get_connected_joypads():
		for ax in 10:
			_rest[Vector2i(dev, ax)] = Input.get_joy_axis(dev, ax)
	_status.text = "Waiting: press the button" if key.begins_with("button:") else "Waiting: move it all the way and hold"


func _input(event: InputEvent) -> void:
	if event.is_action_pressed("settings") or (_root.visible and event.is_action_pressed("ui_cancel")):
		_toggle()
		get_viewport().set_input_as_handled()
		return
	if _listening == "" or not _root.visible:
		return
	if _listening.begins_with("button:") and event is InputEventJoypadButton and event.pressed:
		var w := Settings.wheel()
		if not w.has("buttons"):
			w.buttons = {}
		w.buttons[_listening.substr(7)] = {"device": event.device, "button": event.button_index}
		_finish()
	elif event is InputEventJoypadMotion and not _listening.begins_with("button:"):
		var k := Vector2i(event.device, event.axis)
		var rest: float = _rest.get(k, 0.0)
		var dv: float = event.axis_value - rest
		if absf(dv) > 0.5:
			var b: Dictionary = _best.get(k, {"v": event.axis_value})
			if absf(event.axis_value - rest) >= absf(float(b.v) - rest):
				b.v = event.axis_value
			_best[k] = b


func _process(delta: float) -> void:
	if _listening == "" or _listening.begins_with("button:") or _best.is_empty():
		return
	_listen_time += delta
	if _listen_time < 1.0:
		return
	# The axis that moved furthest from rest wins.
	var best_k := Vector2i(-1, -1)
	var best_d := 0.0
	for k in _best:
		var d := absf(float(_best[k].v) - float(_rest.get(k, 0.0)))
		if d > best_d:
			best_d = d
			best_k = k
	var w := Settings.wheel()
	var rest: float = _rest.get(best_k, 0.0)
	var full: float = _best[best_k].v
	if _listening == "steer":
		# Turned LEFT: the game wants left = +, and reads steer = -axis.
		w.steer = {"device": best_k.x, "axis": best_k.y, "invert": full > rest}
	else:
		w[_listening] = {"device": best_k.x, "axis": best_k.y, "rest": rest, "full": full}
	_finish()


func _finish() -> void:
	Settings.save()
	Settings.changed.emit()
	_status.text = "Saved."
	_listening = ""
	_build_wheel()


func _toggle() -> void:
	_root.visible = not _root.visible
	_listening = ""
	get_tree().paused = _root.visible
	if _root.visible:
		_build()
		_root.visible = true
		Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
