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

	_keys("toggle_limiter", [KEY_L])
	_keys("toggle_help", [KEY_F1])
	_keys("nav_next", [KEY_N])
	_keys("job_board", [KEY_J])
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
