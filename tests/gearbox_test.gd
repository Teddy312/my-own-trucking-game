extends Node
## Gearbox modes, clutch, stalling and damage on the test polder:
##   godot --headless --path . --fixed-fps 60 res://tests/gearbox_test.tscn -- --test-world
## Prints "RESULT ok" when every check passes, else "RESULT FAIL <reasons>".

var main: Node3D
var truck: Truck
var t := 0.0
var step := 0
var step_t := 0.0
var fails: Array[String] = []
var _wall: StaticBody3D
var _hold: Array[StringName] = []
var _v0: Vector3


func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	truck = main.truck
	truck.notice.connect(func(s: String) -> void: print("   notice: ", s))


func _setting(key: String, v: Variant) -> void:
	Settings.set_value(key, v, false)


func _press(a: StringName, strength := 1.0) -> void:
	Input.action_press(a, strength)
	if not _hold.has(a):
		_hold.append(a)


func _release() -> void:
	for a in _hold:
		Input.action_release(a)
	_hold.clear()


func _check(ok: bool, what: String) -> void:
	print("   %s %s" % ["ok  " if ok else "FAIL", what])
	if not ok:
		fails.append(what)


func _next() -> void:
	step += 1
	step_t = 0.0


func _stop_truck() -> void:
	truck.linear_velocity = Vector3.ZERO
	truck.angular_velocity = Vector3.ZERO


func _physics_process(delta: float) -> void:
	t += delta
	step_t += delta
	var dt := truck.drivetrain
	_release()
	match step:
		0:   # settle, switch to sequential
			if step_t > 1.0:
				print("--- sequential")
				_setting("gearbox", "sequential")
				dt.gear = 0
				_next()
		1:   # N -> 1 with E, then drive, shifting up every 2 s
			if step_t < 0.1:
				_press("shift_up")
			elif step_t < 0.2:
				if step_t + delta >= 0.2:
					_check(dt.gear == 1, "sequential: E selects 1st from neutral (gear %s)" % dt.gear_label())
			else:
				_press("throttle")
				if fmod(step_t, 2.5) < 0.05 and dt.rpm > 1500.0:
					_press("shift_up")
			if step_t > 30.0:
				_check(truck.speed_kmh > 45.0 and dt.gear >= 7, "sequential: accelerates through the gears (%.0f km/h, gear %s)" % [truck.speed_kmh, dt.gear_label()])
				_check(dt.running, "sequential: engine never stalls")
				_next()
		2:   # brake to a stop in a high gear: auto clutch must not stall
			_press("brake")
			if step_t > 12.0:
				_check(dt.running and absf(truck.speed_kmh) < 1.0, "sequential: stopped in gear %s, engine running" % dt.gear_label())
				print("--- H-shifter, manual clutch")
				_setting("gearbox", "h_shifter")
				_setting("h_layout", "6_range")
				_setting("auto_clutch", false)
				_stop_truck()
				dt.gear = 0
				dt.running = true
				dt.rpm = Drivetrain.IDLE_RPM
				_next()
		3:   # grind: select 1st without the clutch
			if step_t < 0.1:
				_press("gear_slot_1")
			elif step_t < 0.3:
				_press("gear_neutral")
			else:
				_check(dt.gear == 0, "H: no gear without the clutch (gear %s)" % dt.gear_label())
				_next()
		4:   # clutch in, 1st, slow release with a little throttle -> pulls away
			if step_t < 1.5:
				_press("clutch")
				if step_t > 0.5:
					_press("gear_slot_1")
			elif step_t < 4.5:
				# Slip the clutch by holding the pedal partly down (analog strength).
				var pedal := clampf(1.0 - (step_t - 1.5) / 3.0, 0.0, 1.0)
				if pedal > 0.01:
					_press("clutch", pedal)
				_press("throttle", 0.35)
			elif step_t < 8.0:
				_press("throttle", 0.6)
			else:
				_check(dt.running and dt.gear == 1 and truck.speed_kmh > 4.0, "H: pulls away in 1st with the clutch (%.1f km/h, %s)" % [truck.speed_kmh, "running" if dt.running else "stalled"])
				_next()
		5:   # 2nd and 3rd with the clutch
			if step_t < 0.5:
				_press("clutch")
			elif step_t < 0.8:
				_press("clutch")
				_press("gear_slot_2")
			elif step_t < 6.0:
				_press("throttle")
			elif step_t < 6.5:
				_press("clutch")
				_press("gear_slot_3")
			elif step_t < 12.0:
				_press("throttle")
			else:
				_check(dt.gear == 3 and truck.speed_kmh > 12.0 and dt.running, "H: 2nd and 3rd (%.1f km/h, gear %s)" % [truck.speed_kmh, dt.gear_label()])
				_next()
		6:   # range: slot 1 high = 7th? (only checks the mapping)
			_check(dt.gear_for_slot(1) == 1, "H 6+range: slot 1 low = 1st")
			dt.range_high = true
			_check(dt.gear_for_slot(1) == 7 and dt.gear_for_slot(6) == 12, "H 6+range: high range = 7-12")
			dt.h_layout = "3_range_split"
			dt.splitter_high = true
			_check(dt.gear_for_slot(3) == 12 and dt.gear_for_slot(1) == 8, "H 3+range+splitter: slot 3 high/high = 12th")
			dt.range_high = false
			dt.splitter_high = false
			_check(dt.gear_for_slot(1) == 1 and dt.gear_for_slot(2) == 3, "H 3+range+splitter: slot 1 = 1st, slot 2 = 3rd")
			dt.h_layout = "6_range"
			_next()
		7:   # stall: stop, 3rd gear, dump the clutch
			_press("brake")
			_press("clutch")
			if step_t > 6.0:
				_press("gear_slot_3")
			if step_t > 7.0:
				_next()
		8:
			_press("gear_slot_3")
			if step_t > 2.0:
				_check(not dt.running, "H: dumping the clutch at a standstill in 3rd stalls")
				_next()
		9:   # restart: clutch in + I
			_press("clutch")
			_press("gear_slot_3")
			if step_t > 0.2 and step_t < 0.3:
				_press("engine")
			if step_t > 1.0:
				_check(dt.running, "H: restarts with the clutch in")
				print("--- damage")
				_setting("gearbox", "automated")
				dt.gear = 1
				_stop_truck()
				_wall = StaticBody3D.new()
				var cs := CollisionShape3D.new()
				var bs := BoxShape3D.new()
				bs.size = Vector3(8, 4, 1)
				cs.shape = bs
				_wall.add_child(cs)
				add_child(_wall)
				_wall.global_position = truck.global_transform * Vector3(0, 2, 60)
				_v0 = _first_vertex()
				_next()
		10:  # drive into the wall
			_press("throttle")
			if truck.damage.cab > 0.0 and step_t > 1.0:
				_next()
			elif step_t > 25.0:
				_next()
		11:
			if step_t > 1.0:
				_check(truck.damage.cab > 0.0 and truck.damage.engine > 0.0, "damage: hitting a wall damages cab %.2f, engine %.2f" % [truck.damage.cab, truck.damage.engine])
				_check(truck.damage.power_factor() < 1.0, "damage: less engine power (%.2f)" % truck.damage.power_factor())
				_check(_dent_depth() > 0.01, "damage: cab mesh dented %.2f m" % _dent_depth())
				truck.repair()
				_check(truck.damage.total() == 0.0 and _dent_depth() < 0.001, "damage: repair resets it")
				var r := truck.damage.to_dict()
				truck.damage.from_dict(r)
				print("RESULT ok" if fails.is_empty() else "RESULT FAIL " + "; ".join(fails))
				get_tree().quit(0 if fails.is_empty() else 1)
	if fmod(t, 2.0) < delta:
		print("t=%5.1f step %d  %5.1f km/h  gear %-3s %4d rpm  clutch %.2f/%.2f  %s" % [t, step, truck.speed_kmh, dt.gear_label(), roundi(dt.rpm), truck.clutch_input, dt.clutch_engagement, "" if dt.running else "STALLED"])


## Largest distance any exterior vertex moved from its undamaged position.
func _dent_depth() -> float:
	var best := 0.0
	for m in truck.damage._meshes:
		if not m.has("cur"):
			continue
		for si in m.base.size():
			var orig: PackedVector3Array = m.base[si][Mesh.ARRAY_VERTEX]
			var cur: PackedVector3Array = m.cur[si]
			for i in orig.size():
				best = maxf(best, orig[i].distance_to(cur[i]))
	return best


func _first_vertex() -> Vector3:
	return Vector3.ZERO
