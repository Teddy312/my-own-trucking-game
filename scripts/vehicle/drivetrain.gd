class_name Drivetrain
extends RefCounted
## Diesel engine + 12-speed automated gearbox (like a modern AMT).
## Turns throttle into a total drive force at the wheels.

const GEARS: Array[float] = [14.94, 11.73, 9.04, 7.09, 5.54, 4.35, 3.44, 2.70, 2.08, 1.63, 1.27, 1.00]
const REVERSE_RATIO := 11.0
const FINAL_DRIVE := 2.53
const EFFICIENCY := 0.9

const IDLE_RPM := 600.0
const MAX_RPM := 2100.0
const UPSHIFT_RPM := 1650.0
const DOWNSHIFT_RPM := 1000.0
const SHIFT_TIME := 0.25

var gear := 1          # 1..12 forward
var reverse := false
var rpm := IDLE_RPM
var shifting := false
var _shift_timer := 0.0


## Torque curve of a ~530 hp 13-litre diesel (Nm).
func torque_at(r: float) -> float:
	if r < 1000.0:
		return lerpf(1600.0, 2600.0, clampf((r - IDLE_RPM) / 400.0, 0.0, 1.0))
	if r <= 1400.0:
		return 2600.0
	if r <= MAX_RPM:
		return lerpf(2600.0, 1800.0, (r - 1400.0) / (MAX_RPM - 1400.0))
	return 0.0


func ratio() -> float:
	return (REVERSE_RATIO if reverse else GEARS[gear - 1]) * FINAL_DRIVE


func gear_label() -> String:
	if reverse:
		return "R"
	return str(gear)


## speed_ms: absolute road speed. Returns total wheel force in Newtons (>= 0).
func update(delta: float, speed_ms: float, throttle: float, wheel_radius: float) -> float:
	var wheel_rpm := speed_ms / wheel_radius * 60.0 / TAU
	var engine_from_wheels := wheel_rpm * ratio()

	# Clutch slips while pulling away, so the engine never stalls.
	var target := engine_from_wheels
	if engine_from_wheels < 1100.0:
		target = maxf(engine_from_wheels, IDLE_RPM + 450.0 * throttle)
	target = clampf(target, IDLE_RPM, MAX_RPM + 100.0)
	rpm = lerpf(rpm, target, 1.0 - exp(-12.0 * delta))

	if shifting:
		_shift_timer -= delta
		if _shift_timer <= 0.0:
			shifting = false
		return 0.0

	if not reverse:
		if engine_from_wheels > UPSHIFT_RPM and gear < GEARS.size() and throttle > 0.05:
			_shift(gear + 1)
			return 0.0
		if engine_from_wheels < DOWNSHIFT_RPM and gear > 1:
			# Drop to the highest gear that brings revs back into band.
			var g := gear - 1
			while g > 1 and wheel_rpm * GEARS[g - 1] * FINAL_DRIVE < 1150.0:
				g -= 1
			_shift(g)
			return 0.0

	if throttle <= 0.0:
		return 0.0
	return torque_at(rpm) * ratio() * EFFICIENCY / wheel_radius * throttle


func _shift(new_gear: int) -> void:
	gear = clampi(new_gear, 1, GEARS.size())
	shifting = true
	_shift_timer = SHIFT_TIME
