class_name Truck
extends VehicleBody3D
## 4x2 tractor unit. VehicleBody3D convention: +Z is forward, +X is the
## left (driver) side, origin at ground level between the axles.

const TRACTOR_MODEL := "res://assets/models/tractor.glb"
const WHEEL_MODEL := "res://assets/models/wheel.glb"

const WHEEL_RADIUS := 0.52
const FRONT_AXLE_Z := 1.9
const REAR_AXLE_Z := -1.9
const MAX_BRAKE_DECEL := 7.0     # m/s² at full brake
const ENGINE_BRAKE_DECEL := 0.5  # m/s² when coasting
const MAX_DRIVE_ACCEL := 2.2     # traction-control cap, m/s²
const REVERSE_MAX_KMH := 12.0
const DRAG_COEFF := 3.2          # 0.5 * rho * Cd * A  (Cd 0.6, A 9 m²)
const ROLLING_RESISTANCE := 0.006
const WHEELBASE := FRONT_AXLE_Z - REAR_AXLE_Z
const MAX_LATERAL_ACCEL := 4.0   # m/s², steering assist target
const ANTI_ROLL_STIFFNESS := 30.0  # x mass -> N·m per rad of body roll
const ANTI_ROLL_DAMPING := 8.0
const REVERSE_HOLD_TIME := 0.5   # seconds holding brake at standstill
const REAR_STIFFNESS := 40.0

signal was_reset

@export var speed_limit_kmh := 90.0

var drivetrain := Drivetrain.new()
var limiter_on := true
var speed_kmh := 0.0
var throttle_input := 0.0
var brake_input := 0.0

var _steer := 0.0
var steer_angle: float:
	get: return _steer
var _exterior: Node3D
var _interior: Node3D
var _steering_wheel: Node3D
var _reverse_hold := 0.0
var _last_safe := Transform3D()
var _has_safe := false
var _safe_timer := 0.0
var _drown_timer := 0.0
var _front: Array[VehicleWheel3D] = []
var _rear: Array[VehicleWheel3D] = []


func _ready() -> void:
	mass = 9000.0
	center_of_mass_mode = RigidBody3D.CENTER_OF_MASS_MODE_CUSTOM
	center_of_mass = Vector3(0.0, 0.95, 0.4)
	can_sleep = false
	add_to_group("player_truck")
	# No built-in damping: we model aero drag and rolling resistance ourselves.
	linear_damp_mode = RigidBody3D.DAMP_MODE_REPLACE
	linear_damp = 0.0
	_build_collision()
	_build_visual()
	for side in [1.0, -1.0]:
		_front.append(_add_wheel(Vector3(1.03 * side, 0.74, FRONT_AXLE_Z), true, false, false))
	for side in [1.0, -1.0]:
		_rear.append(_add_wheel(Vector3(0.92 * side, 0.74, REAR_AXLE_Z), false, true, true))


func _physics_process(delta: float) -> void:
	var fwd_speed := linear_velocity.dot(global_basis.z)
	speed_kmh = fwd_speed * 3.6

	var throttle := Input.get_action_strength("throttle")
	var brake := Input.get_action_strength("brake")
	var steer_in := Input.get_axis("steer_right", "steer_left")

	# Arcade reverse like ETS2: hold brake at standstill to back up.
	if drivetrain.reverse:
		if throttle > 0.1 and fwd_speed > -0.5:
			drivetrain.reverse = false
	elif brake > 0.1 and throttle < 0.05 and absf(fwd_speed) < 0.3:
		_reverse_hold += delta
		if _reverse_hold > REVERSE_HOLD_TIME:
			drivetrain.reverse = true
			drivetrain.gear = 1
	else:
		_reverse_hold = 0.0

	var drive := throttle
	var stop := brake
	if drivetrain.reverse:
		drive = brake
		stop = throttle
	throttle_input = drive
	brake_input = stop

	# Engine force with speed limiter and traction cap.
	var force := drivetrain.update(delta, absf(fwd_speed), drive, WHEEL_RADIUS)
	var limit := REVERSE_MAX_KMH if drivetrain.reverse else (speed_limit_kmh if limiter_on else 200.0)
	force *= clampf((limit - absf(speed_kmh)) / 3.0, 0.0, 1.0)
	force = minf(force, mass * MAX_DRIVE_ACCEL)
	if stop > 0.05:
		force = 0.0
	var dir := -1.0 if drivetrain.reverse else 1.0

	# Brakes are impulses per physics tick in VehicleBody3D.
	var ticks := float(Engine.physics_ticks_per_second)
	var wheel_count := float(_front.size() + _rear.size())
	var brake_per_wheel := MAX_BRAKE_DECEL * stop * mass / (ticks * wheel_count)
	var coast := 0.0
	if drive < 0.05 and stop < 0.05:
		coast = ENGINE_BRAKE_DECEL * mass / (ticks * _rear.size())
	var handbrake := 0.0
	if Input.is_action_pressed("handbrake"):
		handbrake = 6.0 * mass / (ticks * _rear.size())

	for w in _rear:
		w.engine_force = force * dir / _rear.size()
		w.brake = maxf(brake_per_wheel + coast, handbrake)
	for w in _front:
		w.brake = brake_per_wheel

	# Aerodynamic drag + rolling resistance.
	var v := linear_velocity
	var spd := v.length()
	if spd > 0.1:
		var resist := DRAG_COEFF * spd * spd + ROLLING_RESISTANCE * mass * 9.81
		apply_central_force(-v / spd * resist)

	# Speed-sensitive steering.
	# Anti-roll bars: VehicleBody3D has none, so resist body roll directly.
	var grounded := 0
	for w in _front + _rear:
		if w.is_in_contact():
			grounded += 1
	_track_safe_position(delta, grounded)
	if grounded >= 3:
		var fwd_axis := global_basis.z
		var roll := asin(clampf(global_basis.x.y, -1.0, 1.0))
		var roll_rate := angular_velocity.dot(fwd_axis)
		apply_torque(-fwd_axis * (roll * ANTI_ROLL_STIFFNESS + roll_rate * ANTI_ROLL_DAMPING) * mass)

	# Steering assist: limit lock to what the tyres can hold at this speed.
	var v2 := maxf(fwd_speed * fwd_speed, 1.0)
	var max_steer := minf(0.55, atan(WHEELBASE * MAX_LATERAL_ACCEL / v2) * 1.15)
	_steer = move_toward(_steer, steer_in * max_steer, delta * 1.4)
	for w in _front:
		w.steering = _steer
	if _steering_wheel:
		_steering_wheel.rotation.z = -_steer * 6.0


## Cab camera shows the interior instead of the (inside-out) exterior shell.
func set_cab_view(on: bool) -> void:
	_exterior.visible = not on
	_interior.visible = on


func toggle_limiter() -> void:
	limiter_on = not limiter_on


## Remember where we last drove normally, so a reset after a swim works.
func _track_safe_position(delta: float, grounded: int) -> void:
	_safe_timer += delta
	if grounded >= 4 and global_basis.y.y > 0.95 and not _on_water_bed() and _safe_timer > 1.0:
		_safe_timer = 0.0
		_last_safe = global_transform
		_has_safe = true
	# In the water = resting on the water bed, or sinking for a while with no ground under
	# the wheels. Height says nothing: polders and tunnels are well below sea level.
	var sinking := grounded == 0 and linear_velocity.y < -3.0
	if _on_water_bed() or sinking:
		_drown_timer += delta
		if _drown_timer > 3.0:
			reset_upright()
			_drown_timer = 0.0
	else:
		_drown_timer = 0.0


func _on_water_bed() -> bool:
	for w in _front + _rear:
		var b := w.get_contact_body()
		if b and b.is_in_group("water_bed"):
			return true
	return false


## Called by the map streamer when the floating origin moves.
func shift_origin(delta: Vector3) -> void:
	global_position -= delta
	_last_safe.origin -= delta
	reset_physics_interpolation()


func reset_upright() -> void:
	if _drown_timer > 0.0 and _has_safe:
		global_transform = _last_safe
		global_position += Vector3.UP * 0.5
		linear_velocity = Vector3.ZERO
		angular_velocity = Vector3.ZERO
		reset_physics_interpolation()
		was_reset.emit()
		return
	var fwd := global_basis.z
	fwd.y = 0.0
	if fwd.length() < 0.01:
		fwd = Vector3.FORWARD
	var t := Transform3D(Basis.looking_at(-fwd.normalized(), Vector3.UP), global_position + Vector3.UP * 1.0)
	global_transform = t
	linear_velocity = Vector3.ZERO
	angular_velocity = Vector3.ZERO
	reset_physics_interpolation()
	was_reset.emit()


## Weight of a coupled trailer on the fifth wheel (kg, 0 when solo): the rear springs
## carry it, so they are stiffened in proportion (VehicleBody3D scales spring forces with
## the truck's own mass only) and the truck stays level.
func set_fifth_wheel_load(kg: float) -> void:
	var rear_static := mass * 0.45
	var f := (rear_static + kg) / rear_static
	for w in _rear:
		w.suspension_stiffness = REAR_STIFFNESS * f
		w.suspension_max_force = 150000.0 * f
		w.damping_compression = 2.2 * sqrt(f)
		w.damping_relaxation = 3.0 * sqrt(f)


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("toggle_limiter"):
		toggle_limiter()


# --- construction --------------------------------------------------------

func _build_collision() -> void:
	_add_box_shape(Vector3(2.5, 2.7, 2.4), Vector3(0.0, 2.45, 1.95))   # cab
	_add_box_shape(Vector3(1.3, 0.55, 6.1), Vector3(0.0, 0.85, -0.05)) # frame


func _add_box_shape(size: Vector3, pos: Vector3) -> void:
	var cs := CollisionShape3D.new()
	var bs := BoxShape3D.new()
	bs.size = size
	cs.shape = bs
	cs.position = pos
	add_child(cs)


func _build_visual() -> void:
	var scene: PackedScene = load(TRACTOR_MODEL)
	_exterior = scene.instantiate()
	add_child(_exterior)
	LowPoly.apply_material(_exterior)
	_build_interior()


func _build_interior() -> void:
	_interior = Node3D.new()
	_interior.name = "Interior"
	_interior.visible = false
	add_child(_interior)
	var trim := Color(0.30, 0.31, 0.33)
	var dark := Color(0.12, 0.12, 0.13)
	var body := Color(0.62, 0.10, 0.08)
	var m := LowPoly.new()
	m.box(Vector3(0.0, 1.85, 2.85), Vector3(2.3, 0.6, 0.45), dark)          # dashboard
	m.box(Vector3(0.55, 2.2, 2.82), Vector3(0.6, 0.18, 0.2), dark)          # instrument hood
	m.box(Vector3(0.55, 2.12, 2.715), Vector3(0.5, 0.12, 0.01), Color(0.2, 0.5, 0.7))  # gauges
	for sx in [1.0, -1.0]:
		m.box(Vector3(1.18 * sx, 2.62, 3.0), Vector3(0.14, 1.0, 0.14), trim)  # A-pillars
		m.box(Vector3(1.22 * sx, 1.9, 1.9), Vector3(0.06, 0.7, 2.3), body)    # door panels
		m.box(Vector3(1.22 * sx, 2.62, 1.4), Vector3(0.06, 0.8, 1.3), trim)   # wall behind side window
		m.box(Vector3(1.22 * sx, 3.12, 1.9), Vector3(0.06, 0.18, 2.3), trim)  # above side window
	m.box(Vector3(0.0, 3.17, 3.0), Vector3(2.5, 0.16, 0.2), trim)           # header above windscreen
	m.box(Vector3(0.0, 3.27, 1.9), Vector3(2.5, 0.06, 2.3), trim)           # roof liner
	m.box(Vector3(0.0, 2.3, 0.8), Vector3(2.5, 1.9, 0.08), trim)            # rear wall
	m.box(Vector3(0.0, 1.18, 1.9), Vector3(2.5, 0.06, 2.3), dark)           # floor
	m.box(Vector3(0.55, 1.6, 1.85), Vector3(0.55, 0.5, 0.55), dark)         # driver seat
	m.box(Vector3(0.55, 2.2, 1.6), Vector3(0.55, 0.9, 0.12), dark)          # seat back
	m.box(Vector3(-1.4, 2.55, 2.75), Vector3(0.08, 0.7, 0.12), dark)        # passenger mirror
	m.box(Vector3(1.4, 2.55, 2.75), Vector3(0.08, 0.7, 0.12), dark)         # driver mirror
	_interior.add_child(m.instance("Cab"))

	_steering_wheel = Node3D.new()
	_steering_wheel.position = Vector3(0.55, 2.2, 2.62)
	_steering_wheel.rotation.x = 0.7
	_interior.add_child(_steering_wheel)
	var sw := LowPoly.new()
	for i in 10:
		var a := TAU * i / 10.0
		var seg := LowPoly.new()
		seg.box(Vector3(0.0, 0.23, 0.0), Vector3(0.15, 0.04, 0.04), dark)
		var mi := seg.instance("Rim")
		mi.rotation.z = a
		_steering_wheel.add_child(mi)
	sw.box(Vector3.ZERO, Vector3(0.1, 0.1, 0.06), trim)
	sw.box(Vector3(0.11, 0.0, 0.0), Vector3(0.22, 0.04, 0.03), dark)
	sw.box(Vector3(-0.11, 0.0, 0.0), Vector3(0.22, 0.04, 0.03), dark)
	_steering_wheel.add_child(sw.instance("Hub"))


func _add_wheel(pos: Vector3, steer: bool, drive: bool, dual: bool) -> VehicleWheel3D:
	var w := VehicleWheel3D.new()
	w.position = pos
	w.wheel_radius = WHEEL_RADIUS
	w.wheel_rest_length = 0.30
	w.suspension_travel = 0.22
	w.suspension_stiffness = 40.0
	w.suspension_max_force = 150000.0
	w.damping_compression = 2.2
	w.damping_relaxation = 3.0
	w.wheel_friction_slip = 1.3
	w.wheel_roll_influence = 0.04
	w.use_as_steering = steer
	w.use_as_traction = drive
	add_child(w)

	var scene: PackedScene = load(WHEEL_MODEL)
	var offsets := [0.0]
	if dual:
		offsets = [0.17, -0.17]
	for ox in offsets:
		var m: Node3D = scene.instantiate()
		m.position.x = ox
		w.add_child(m)
		LowPoly.apply_material(m)
	return w
