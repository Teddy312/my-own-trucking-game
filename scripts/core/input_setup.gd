extends Node
## Registers all input actions in code so project.godot stays readable.
## Keyboard + Xbox-style gamepad. Wheels show up as joypad axes; we'll add
## a binding screen for them later.


func _enter_tree() -> void:
	_keys("throttle", [KEY_W, KEY_UP])
	_axis("throttle", JOY_AXIS_TRIGGER_RIGHT, 1.0)

	_keys("brake", [KEY_S, KEY_DOWN])
	_axis("brake", JOY_AXIS_TRIGGER_LEFT, 1.0)

	_keys("steer_left", [KEY_A, KEY_LEFT])
	_axis("steer_left", JOY_AXIS_LEFT_X, -1.0)

	_keys("steer_right", [KEY_D, KEY_RIGHT])
	_axis("steer_right", JOY_AXIS_LEFT_X, 1.0)

	_keys("handbrake", [KEY_SPACE])
	_button("handbrake", JOY_BUTTON_A)

	_keys("camera_next", [KEY_C])
	_button("camera_next", JOY_BUTTON_Y)

	_keys("reset_truck", [KEY_R])
	_button("reset_truck", JOY_BUTTON_BACK)

	# Gearbox (see Drivetrain): sequential/automated override, clutch, H-shifter slots.
	_keys("shift_up", [KEY_E])
	_button("shift_up", JOY_BUTTON_RIGHT_SHOULDER)
	_keys("shift_down", [KEY_Q])
	_button("shift_down", JOY_BUTTON_LEFT_SHOULDER)
	_keys("clutch", [KEY_SHIFT])
	_keys("range", [KEY_Z])
	_keys("splitter", [KEY_V])
	_keys("engine", [KEY_I])
	_button("engine", JOY_BUTTON_START)
	var pad := [KEY_KP_1, KEY_KP_2, KEY_KP_3, KEY_KP_4, KEY_KP_5, KEY_KP_6, KEY_KP_7, KEY_KP_8, KEY_KP_9,
		KEY_KP_DIVIDE, KEY_KP_MULTIPLY, KEY_KP_SUBTRACT]
	for i in 12:
		_keys("gear_slot_%d" % (i + 1), [pad[i]])
	_keys("gear_slot_r", [KEY_KP_0])
	_keys("gear_neutral", [KEY_KP_PERIOD])
	_keys("indicator_left", [KEY_BRACKETLEFT])
	_button("indicator_left", JOY_BUTTON_DPAD_LEFT)
	_keys("indicator_right", [KEY_BRACKETRIGHT])
	_button("indicator_right", JOY_BUTTON_DPAD_RIGHT)
	_keys("hazard", [KEY_H])
	_keys("settings", [KEY_F2])
	_keys("repair", [KEY_F4])

	_keys("toggle_limiter", [KEY_L])
	_keys("toggle_help", [KEY_F1])
	_keys("nav_next", [KEY_N])
	_keys("job_board", [KEY_J])
	_keys("map_screen", [KEY_M])
	_button("map_screen", JOY_BUTTON_DPAD_UP)
	_keys("couple", [KEY_T])
	_keys("job_cancel", [KEY_X])
	for i in 5:
		_keys("job_%d" % (i + 1), [KEY_1 + i])
	# Not F7-F9: the Godot editor uses those to pause/stop the running game.
	_keys("bug_report", [KEY_B])
	_ensure("bug_replay")
	var replay := InputEventKey.new()
	replay.physical_keycode = KEY_B
	replay.shift_pressed = true
	InputMap.action_add_event("bug_replay", replay)
	# Street View / aerial photo of the spot (developer builds; scripts/debug/street_view.gd).
	_ensure("street_view")
	var sv := InputEventKey.new()
	sv.physical_keycode = KEY_G
	sv.ctrl_pressed = true
	InputMap.action_add_event("street_view", sv)
	_ensure("aerial_view")
	var av := InputEventKey.new()
	av.physical_keycode = KEY_G
	av.ctrl_pressed = true
	av.shift_pressed = true
	InputMap.action_add_event("aerial_view", av)


## Wheel mode: the controller's default stick/trigger bindings would pick up the wheel's
## axes too (wheels are joypads), so they are switched off; the wheel is read from its
## own bindings in DriverInput instead.
func set_gamepad_enabled(on: bool) -> void:
	for action in InputMap.get_actions():
		for e in InputMap.action_get_events(action):
			if e is InputEventJoypadMotion or e is InputEventJoypadButton:
				e.device = -1 if on else 64


func _ready() -> void:
	set_gamepad_enabled(Settings.get_value("controller", "keyboard") != "wheel")
	Settings.changed.connect(func() -> void:
		set_gamepad_enabled(Settings.get_value("controller", "keyboard") != "wheel"))


func _ensure(action: StringName) -> void:
	if not InputMap.has_action(action):
		InputMap.add_action(action, 0.08)


func _keys(action: StringName, keys: Array) -> void:
	_ensure(action)
	for k in keys:
		var e := InputEventKey.new()
		e.physical_keycode = k
		InputMap.action_add_event(action, e)


func _axis(action: StringName, axis: JoyAxis, dir: float) -> void:
	_ensure(action)
	var e := InputEventJoypadMotion.new()
	e.axis = axis
	e.axis_value = dir
	InputMap.action_add_event(action, e)


func _button(action: StringName, button: JoyButton) -> void:
	_ensure(action)
	var e := InputEventJoypadButton.new()
	e.button_index = button
	InputMap.action_add_event(action, e)
