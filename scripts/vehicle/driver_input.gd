class_name DriverInput
extends RefCounted
## Everything the driver does this tick, from keyboard, controller or wheel (Settings
## "controller"). The truck only reads this, so later a network peer or an AI can fill it in.

var throttle := 0.0
var brake := 0.0
var clutch := 0.0            # 1 = pedal fully pressed
var steer := 0.0             # -1..1, + = left
var steer_direct := false    # true: steer is an absolute wheel position (steering wheel)
var handbrake := false
var shift_up := false        # edge-triggered this tick
var shift_down := false
var slot := 0                # H-shifter: -1 R, 0 N, 1..12
var slot_changed := false
var range_high := false
var splitter_high := false
var engine_toggle := false
var indicator_left := false      # edge-triggered
var indicator_right := false
var hazard := false

var _prev := {}
var _kb_slot := 0


## Read the devices. Call once per physics tick.
func poll() -> void:
	var dev: String = Settings.get_value("controller", "keyboard")
	throttle = Input.get_action_strength("throttle")
	brake = Input.get_action_strength("brake")
	clutch = Input.get_action_strength("clutch")
	steer = Input.get_axis("steer_right", "steer_left")
	steer_direct = false
	handbrake = Input.is_action_pressed("handbrake")
	shift_up = _edge("shift_up")
	shift_down = _edge("shift_down")
	engine_toggle = _edge("engine")
	indicator_left = _edge("indicator_left")
	indicator_right = _edge("indicator_right")
	hazard = _edge("hazard")
	if _edge("range"):
		range_high = not range_high
	if _edge("splitter"):
		splitter_high = not splitter_high

	# Keyboard / controller H-shifter: slots latch until another is chosen.
	for i in 12:
		if _edge("gear_slot_%d" % (i + 1)):
			_kb_slot = i + 1
	if _edge("gear_slot_r"):
		_kb_slot = -1
	if _edge("gear_neutral"):
		_kb_slot = 0
	var new_slot := _kb_slot

	if dev == "wheel":
		var w := Settings.wheel()
		var s := _axis(w.get("steer", {}))
		if not is_nan(s):
			steer = -s
			steer_direct = true
		throttle = maxf(throttle, _pedal(w.get("throttle", {})))
		brake = maxf(brake, _pedal(w.get("brake", {})))
		clutch = maxf(clutch, _pedal(w.get("clutch", {})))
		# Wheel shifter: a slot is held as long as its button is down; none = neutral.
		var held := 0
		var any_bound := false
		var buttons: Dictionary = w.get("buttons", {})
		for key in buttons:
			var b: Dictionary = buttons[key]
			if not b.has("button") or String(key) == "map":     # "map": the map screen reads it
				continue
			var down := Input.is_joy_button_pressed(int(b.get("device", 0)), int(b.button))
			match String(key):
				"range":
					if _edge_raw("range_btn", down):
						range_high = not range_high
				"splitter":
					if _edge_raw("split_btn", down):
						splitter_high = not splitter_high
				"R":
					any_bound = true
					if down: held = -1
				_:
					any_bound = true
					if down: held = int(key)
		if any_bound:
			new_slot = held
	slot_changed = new_slot != slot
	slot = new_slot


func _edge(action: StringName) -> bool:
	return _edge_raw(action, InputMap.has_action(action) and Input.is_action_pressed(action))


func _edge_raw(key: String, down: bool) -> bool:
	var was: bool = _prev.get(key, false)
	_prev[key] = down
	return down and not was


## Steering axis -> -1..1 (NAN when not bound).
static func _axis(b: Dictionary) -> float:
	if not b.has("axis"):
		return NAN
	var v := Input.get_joy_axis(int(b.get("device", 0)), int(b.axis))
	return -v if b.get("invert", false) else v


## Pedal axis -> 0..1 using the values recorded at rest and fully pressed.
static func _pedal(b: Dictionary) -> float:
	if not b.has("axis"):
		return 0.0
	var v := Input.get_joy_axis(int(b.get("device", 0)), int(b.axis))
	var rest := float(b.get("rest", -1.0))
	var full := float(b.get("full", 1.0))
	if absf(full - rest) < 0.05:
		return 0.0
	return clampf((v - rest) / (full - rest), 0.0, 1.0)
