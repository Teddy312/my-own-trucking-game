class_name Drivetrain
extends RefCounted
## Diesel engine, clutch and 12-speed gearbox. Three modes (Settings "gearbox"):
##   automated   - picks gears itself (Q/E can override for a few seconds), arcade reverse
##   sequential  - you shift up/down through R N 1..12, the clutch is automatic
##   h_shifter   - you pick a slot on an H pattern (+ range / splitter, see Settings "h_layout")
##                 and work the clutch yourself, unless "auto_clutch" is on
## Pure simulation state: inputs in, wheel force out (no nodes), so it can be replicated later.

enum Mode { AUTOMATED, SEQUENTIAL, H_SHIFTER }

const GEARS: Array[float] = [14.94, 11.73, 9.04, 7.09, 5.54, 4.35, 3.44, 2.70, 2.08, 1.63, 1.27, 1.00]
const REVERSE_RATIO := 11.0
const FINAL_DRIVE := 2.53
const EFFICIENCY := 0.9

const IDLE_RPM := 600.0
const MAX_RPM := 2100.0          # governor: no torque above this
const REDLINE_RPM := 2500.0      # above this, locked to the wheels, the engine takes damage
const STALL_RPM := 330.0
const UPSHIFT_RPM := 1650.0
const DOWNSHIFT_RPM := 1000.0
const SHIFT_TIME := 0.25
const OVERRIDE_TIME := 4.0       # automated: how long a manual Q/E choice is kept
const ENGINE_INERTIA := 4.0      # kg m^2
const CLUTCH_MAX_TORQUE := 3400.0

var mode := Mode.AUTOMATED
var h_layout := "6_range"        # 6_range | 3_range_split | 12
var auto_clutch := true          # used by h_shifter only (others always automatic)

var gear := 1                    # -1 = R, 0 = N, 1..12
var running := true
var rpm := IDLE_RPM
var shifting := false
var clutch_engagement := 1.0     # 0 = disengaged, 1 = locked
var slipping := false
var range_high := false
var splitter_high := false
var power_factor := 1.0          # < 1 when the engine is damaged
var over_rev := 0.0              # seconds spent above the redline (engine damage)
## Short messages for the HUD ("Gears grind", "Engine stalled").
signal event(text: String)

var _shift_timer := 0.0
var _override_timer := 0.0
var wheel_r := 0.52


var reverse: bool:
	get: return gear < 0
	set(v):
		gear = -1 if v else maxi(gear, 1)


func set_mode_name(n: String) -> void:
	var m: Mode = {"automated": Mode.AUTOMATED, "sequential": Mode.SEQUENTIAL, "h_shifter": Mode.H_SHIFTER}.get(n, Mode.AUTOMATED)
	if m == mode:
		return
	mode = m
	if mode == Mode.AUTOMATED and gear == 0:
		gear = 1
	elif mode == Mode.H_SHIFTER:
		gear = 0        # start in neutral: the stick decides from here
	running = true


func mode_name() -> String:
	return ["automated", "sequential", "h_shifter"][mode]


func uses_auto_clutch() -> bool:
	return mode != Mode.H_SHIFTER or auto_clutch


## Torque curve of a ~530 hp 13-litre diesel (Nm).
func torque_at(r: float) -> float:
	if r < 1000.0:
		return lerpf(1600.0, 2600.0, clampf((r - IDLE_RPM) / 400.0, 0.0, 1.0))
	if r <= 1400.0:
		return 2600.0
	if r <= MAX_RPM:
		return lerpf(2600.0, 1800.0, (r - 1400.0) / (MAX_RPM - 1400.0))
	return 0.0


func ratio_of(g: int) -> float:
	if g < 0:
		return REVERSE_RATIO * FINAL_DRIVE
	if g == 0:
		return 0.0
	return GEARS[g - 1] * FINAL_DRIVE


func ratio() -> float:
	return ratio_of(gear)


func gear_label() -> String:
	if gear < 0:
		return "R"
	if gear == 0:
		return "N"
	return str(gear)


# --- driver commands -------------------------------------------------------

func shift_up() -> void:
	if mode == Mode.H_SHIFTER:
		return
	var g := gear + 1
	if mode == Mode.AUTOMATED:
		g = maxi(g, 1)
		_override_timer = OVERRIDE_TIME
	_shift(mini(g, GEARS.size()))


func shift_down() -> void:
	if mode == Mode.H_SHIFTER:
		return
	var g := gear - 1
	if mode == Mode.AUTOMATED:
		if gear <= 1:
			return
		_override_timer = OVERRIDE_TIME
	_shift(maxi(g, -1))


## H-shifter: slot 0 = neutral, -1 = R, 1..n = positions in the H. Range and splitter
## pick which of the 12 gears a slot means (depends on h_layout).
func select_slot(slot: int, clutch_in: bool) -> void:
	var g := gear_for_slot(slot)
	if g == gear:
		return
	if g != 0 and not uses_auto_clutch() and not clutch_in and running:
		if gear != 0:
			gear = 0
		event.emit("Gears grind - press the clutch")
		return
	gear = g
	if uses_auto_clutch() and g != 0:
		shifting = true
		_shift_timer = SHIFT_TIME


func gear_for_slot(slot: int) -> int:
	if slot < 0:
		return -1
	if slot == 0:
		return 0
	match h_layout:
		"3_range_split":
			var s := clampi(slot, 1, 3)
			return (6 if range_high else 0) + (s - 1) * 2 + (2 if splitter_high else 1)
		"12":
			return clampi(slot, 1, 12)
		_:
			return clampi(slot, 1, 6) + (6 if range_high else 0)


func start_engine(clutch_in: bool) -> void:
	if running:
		running = false
		return
	if gear != 0 and not clutch_in and not uses_auto_clutch():
		event.emit("Press the clutch or select neutral to start")
		return
	running = true
	rpm = IDLE_RPM
	event.emit("Engine started")


# --- simulation ------------------------------------------------------------

## wheel_speed_ms: signed road speed (+ forward). throttle 0..1, clutch_pedal 0..1 (1 = pressed).
## Returns the total wheel force in Newtons, signed (+ pushes forward).
func update(delta: float, wheel_speed_ms: float, throttle: float, clutch_pedal: float, wheel_radius: float) -> float:
	wheel_r = wheel_radius
	_override_timer = maxf(0.0, _override_timer - delta)
	if shifting:
		_shift_timer -= delta
		if _shift_timer <= 0.0:
			shifting = false
	var dir := -1.0 if gear < 0 else 1.0
	var wheel_rpm := wheel_speed_ms / wheel_radius * 60.0 / TAU
	var driveline := wheel_rpm * ratio() * dir          # engine-side rpm of the gearbox input

	if mode == Mode.AUTOMATED and running and not shifting:
		_auto_shift(absf(wheel_rpm), throttle)
		driveline = wheel_rpm * ratio() * (-1.0 if gear < 0 else 1.0)

	if not running:
		rpm = move_toward(rpm, 0.0, 1500.0 * delta)
		clutch_engagement = 0.0 if gear == 0 else 1.0 - clutch_pedal
		slipping = false
		return 0.0

	var force := 0.0
	if uses_auto_clutch():
		force = _auto_clutch(delta, driveline, throttle)
	else:
		force = _manual_clutch(delta, driveline, throttle, clutch_pedal)
	if rpm > REDLINE_RPM:
		over_rev += delta
	return force * dir


func _auto_clutch(delta: float, driveline: float, throttle: float) -> float:
	if gear == 0 or shifting:
		clutch_engagement = 0.0
		slipping = false
		_free_rev(delta, throttle)
		return 0.0
	var target := driveline
	slipping = driveline < 1000.0
	if slipping:
		# Clutch slips while pulling away, so the engine never stalls.
		target = maxf(driveline, IDLE_RPM + 450.0 * throttle)
		clutch_engagement = clampf(driveline / 1000.0, 0.0, 1.0)
	else:
		clutch_engagement = 1.0
	target = clampf(target, IDLE_RPM, REDLINE_RPM + 400.0)
	rpm = lerpf(rpm, target, 1.0 - exp(-12.0 * delta))
	if throttle <= 0.0:
		return 0.0
	return _engine_torque(rpm, throttle) * ratio() * EFFICIENCY / wheel_r


func _manual_clutch(delta: float, driveline: float, throttle: float, pedal: float) -> float:
	# Bite point in the middle of the pedal travel.
	var e := 0.0 if gear == 0 else clampf((0.85 - pedal) / 0.6, 0.0, 1.0)
	clutch_engagement = e
	var governor := clampf((IDLE_RPM - rpm) / 120.0, 0.0, 0.7)   # idle governor: holds idle under load
	var t_engine := _engine_torque(rpm, maxf(throttle, governor)) - _friction(rpm)
	var transmitted := 0.0
	var slip := rpm - driveline
	if e > 0.97 and absf(slip) < 40.0:
		slipping = false
		rpm = driveline
		transmitted = t_engine
	else:
		slipping = e > 0.0
		var cap := e * CLUTCH_MAX_TORQUE
		transmitted = clampf(slip * 30.0, -cap, cap)
		rpm += (t_engine - transmitted) / ENGINE_INERTIA * 60.0 / TAU * delta
		if e == 0.0:
			rpm = maxf(rpm, 0.0)
	if rpm < STALL_RPM:
		running = false
		event.emit("Engine stalled - press I to restart")
		return 0.0
	return transmitted * ratio() * EFFICIENCY / wheel_r


func _free_rev(delta: float, throttle: float) -> void:
	var target := IDLE_RPM + throttle * (MAX_RPM - IDLE_RPM)
	rpm = lerpf(rpm, target, 1.0 - exp(-(6.0 if target > rpm else 3.0) * delta))


func _engine_torque(r: float, throttle: float) -> float:
	return torque_at(r) * throttle * power_factor


func _friction(r: float) -> float:
	return 120.0 + 0.12 * r


## Engine-brake strength 0..1 for the truck's coast braking: only when the engine is
## connected to the wheels and nobody is on the throttle.
func engine_brake_factor(throttle: float) -> float:
	if gear == 0 or shifting or throttle > 0.05:
		return 0.0
	if not running:
		return clutch_engagement * 0.6
	return clutch_engagement if not slipping else 0.0


func _auto_shift(wheel_rpm_abs: float, throttle: float) -> void:
	if gear < 1 or _override_timer > 0.0:
		return
	var engine_from_wheels := wheel_rpm_abs * ratio()
	if engine_from_wheels > UPSHIFT_RPM and gear < GEARS.size() and throttle > 0.05:
		_shift(gear + 1)
	elif engine_from_wheels < DOWNSHIFT_RPM and gear > 1:
		# Drop to the highest gear that brings revs back into band.
		var g := gear - 1
		while g > 1 and wheel_rpm_abs * GEARS[g - 1] * FINAL_DRIVE < 1150.0:
			g -= 1
		_shift(g)


func _shift(new_gear: int) -> void:
	if new_gear == gear:
		return
	gear = new_gear
	shifting = new_gear != 0
	_shift_timer = SHIFT_TIME
