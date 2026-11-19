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
const MAX_LOCK := 0.55           # rad, road-wheel angle at full lock

signal was_reset
## Short messages for the HUD (stalls, grinding gears, damage).
signal notice(text: String)

@export var speed_limit_kmh := 90.0

var drivetrain := Drivetrain.new()
var input := DriverInput.new()
var damage := TruckDamage.new()
## false when something else (network, AI, a test) fills `input` itself.
var read_devices := true
var clutch_input := 0.0
var last_impact := 0.0
const FUEL_CAPACITY := 700.0     # litres
var fuel := FUEL_CAPACITY
var fuel_rate := 0.0             # litres per hour right now
var indicator := 0               # -1 right, 0 off, 1 left, 2 hazard
var blink_on := false            # current blink phase (lamps, dash, sound later)
var handbrake_on := false
var _blink_t := 0.0
var _ind_peak := 0.0             # how far we steered while indicating (self-cancel)
var _blinkers: Array = []        # [MeshInstance3D, side] amber lamps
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
	contact_monitor = true
	max_contacts_reported = 8
	_build_collision()
	_build_visual()
	_apply_settings()
	Settings.changed.connect(_apply_settings)
	drivetrain.event.connect(func(t: String) -> void: notice.emit(t))
	for side in [1.0, -1.0]:
		_front.append(_add_wheel(Vector3(1.03 * side, 0.74, FRONT_AXLE_Z), true, false, false))
	for side in [1.0, -1.0]:
		_rear.append(_add_wheel(Vector3(0.92 * side, 0.74, REAR_AXLE_Z), false, true, true))


func _apply_settings() -> void:
	drivetrain.set_mode_name(Settings.get_value("gearbox", "automated"))
	drivetrain.h_layout = Settings.get_value("h_layout", "6_range")
	drivetrain.auto_clutch = Settings.get_value("auto_clutch", false)


func _physics_process(delta: float) -> void:
	var fwd_speed := linear_velocity.dot(global_basis.z)
	speed_kmh = fwd_speed * 3.6
	if read_devices:
		input.poll()
	var dt := drivetrain
	var throttle := input.throttle
	var brake := input.brake
	var steer_in := input.steer
	clutch_input = input.clutch

	# Gearbox commands.
	if input.engine_toggle:
		if fuel <= 0.0 and not dt.running:
			notice.emit("Out of fuel")
		else:
			dt.start_engine(input.clutch > 0.6)
	_update_indicators(delta)
	dt.range_high = input.range_high
	dt.splitter_high = input.splitter_high
	match dt.mode:
		Drivetrain.Mode.H_SHIFTER:
			var g := dt.gear_for_slot(input.slot)
			if input.slot_changed or (g != dt.gear and (input.clutch > 0.6 or dt.uses_auto_clutch())):
				dt.select_slot(input.slot, input.clutch > 0.6)
		_:
			if input.shift_up:
				dt.shift_up()
			if input.shift_down:
				dt.shift_down()

	var drive := throttle
	var stop := brake
	if dt.mode == Drivetrain.Mode.AUTOMATED:
		# Arcade reverse like ETS2: hold brake at standstill to back up.
		if dt.reverse:
			if throttle > 0.1 and fwd_speed > -0.5:
				dt.gear = 1
		elif brake > 0.1 and throttle < 0.05 and absf(fwd_speed) < 0.3:
			_reverse_hold += delta
			if _reverse_hold > REVERSE_HOLD_TIME:
				dt.gear = -1
		else:
			_reverse_hold = 0.0
		if dt.reverse:
			drive = brake
			stop = throttle
	throttle_input = drive
	brake_input = stop

	# Engine force (signed) with speed limiter and traction cap.
	dt.power_factor = damage.power_factor()
	var force := dt.update(delta, fwd_speed, drive, clutch_input, WHEEL_RADIUS)
	var limit := REVERSE_MAX_KMH if dt.reverse else (speed_limit_kmh if limiter_on else 200.0)
	if force * (-1.0 if dt.reverse else 1.0) > 0.0:
		force *= clampf((limit - absf(speed_kmh)) / 3.0, 0.0, 1.0)
	force = clampf(force, -mass * MAX_DRIVE_ACCEL, mass * MAX_DRIVE_ACCEL)
	if stop > 0.05 and dt.mode == Drivetrain.Mode.AUTOMATED:
		force = 0.0
	if dt.over_rev > 0.0:
		damage.add_engine_wear(dt.over_rev * 0.02)
		dt.over_rev = 0.0
	# Fuel: ~200 g/kWh at the wheels' power, plus idling.
	if dt.running:
		var power_kw := maxf(0.0, force * fwd_speed * (-1.0 if dt.reverse else 1.0)) / 1000.0 / Drivetrain.EFFICIENCY
		fuel_rate = 2.5 * (dt.rpm / Drivetrain.IDLE_RPM) + power_kw * 0.200 / 0.84
		fuel = maxf(0.0, fuel - fuel_rate * delta / 3600.0)
		if fuel <= 0.0:
			dt.running = false
			notice.emit("Out of fuel")
	else:
		fuel_rate = 0.0

	# Brakes are impulses per physics tick in VehicleBody3D.
	var ticks := float(Engine.physics_ticks_per_second)
	var wheel_count := float(_front.size() + _rear.size())
	var brake_per_wheel := MAX_BRAKE_DECEL * stop * mass / (ticks * wheel_count)
	var coast := ENGINE_BRAKE_DECEL * dt.engine_brake_factor(drive) * mass / (ticks * _rear.size())
	var handbrake := 0.0
	handbrake_on = input.handbrake
	if input.handbrake:
		handbrake = 6.0 * mass / (ticks * _rear.size())

	for w in _rear:
		w.engine_force = force / _rear.size()
		w.brake = maxf(brake_per_wheel + coast, handbrake)
	for w in _front:
		w.brake = brake_per_wheel

	_check_impacts()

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

	if input.steer_direct:
		# Steering wheel: the road wheels follow it directly, full rotation = full lock.
		_steer = move_toward(_steer, steer_in * MAX_LOCK, delta * 6.0)
	else:
		# Keys / stick: limit lock to what the tyres can hold at this speed.
		var v2 := maxf(fwd_speed * fwd_speed, 1.0)
		var max_steer := minf(MAX_LOCK, atan(WHEELBASE * MAX_LATERAL_ACCEL / v2) * 1.15)
		_steer = move_toward(_steer, steer_in * max_steer, delta * 1.4)
	# A bent chassis pulls to one side once rolling.
	var pull := damage.pull * clampf(absf(fwd_speed) / 10.0, 0.0, 1.0)
	for w in _front:
		w.steering = _steer + pull
	if _steering_wheel:
		_steering_wheel.rotation.z = -_steer * 6.0


## Indicators: [ / ] toggle left / right, H hazards. A turn signal cancels itself once the
## wheel has been turned and comes back to centre.
func _update_indicators(delta: float) -> void:
	if input.indicator_left:
		indicator = 0 if indicator == 1 else 1
		_ind_peak = 0.0
	if input.indicator_right:
		indicator = 0 if indicator == -1 else -1
		_ind_peak = 0.0
	if input.hazard:
		indicator = 0 if indicator == 2 else 2
	if indicator == 1 or indicator == -1:
		var turned := _steer * float(indicator)
		_ind_peak = maxf(_ind_peak, turned)
		if _ind_peak > 0.25 and turned < 0.05:
			indicator = 0
	if indicator == 0:
		_blink_t = 0.0
		blink_on = false
	else:
		_blink_t += delta
		blink_on = fmod(_blink_t, 0.8) < 0.45
	for b in _blinkers:
		var side: float = b[1]
		(b[0] as Node3D).visible = blink_on and (indicator == 2 or float(indicator) == side)


func refuel(litres := -1.0) -> float:
	var add := FUEL_CAPACITY - fuel if litres < 0.0 else minf(litres, FUEL_CAPACITY - fuel)
	fuel += add
	return add


## Collisions: the strongest contact impulse this tick becomes a dent + wear.
func _check_impacts() -> void:
	var st := PhysicsServer3D.body_get_direct_state(get_rid())
	if st == null:
		return
	var best := 0.0
	var best_p := Vector3.ZERO
	var best_d := Vector3.ZERO
	for i in st.get_contact_count():
		var imp := st.get_contact_impulse(i)
		var dv := imp.length() / mass
		var n := st.get_contact_local_normal(i)
		if n.y > 0.75 and dv < 4.0:
			continue          # frame scraping the road over a kerb or ramp
		if dv > best:
			best = dv
			best_p = st.get_contact_local_position(i)
			best_d = imp.normalized()
	if best < TruckDamage.MIN_DV:
		return
	var p_local := to_local(best_p)
	var d_local := (global_basis.inverse() * best_d).normalized()
	var amount := damage.hit(p_local, d_local, best)
	damage.update_meshes()
	last_impact = amount
	_rumble(clampf(best / 8.0, 0.2, 1.0), 0.25 + amount)
	if amount > 0.08:
		notice.emit("Damage: %d %%" % roundi(damage.total() * 100.0))


func repair() -> void:
	damage.repair()
	damage.update_meshes()
	notice.emit("Truck repaired")


func _rumble(strength: float, seconds: float) -> void:
	var k: float = Settings.get_value("rumble", 0.7)
	if k <= 0.0:
		return
	for id in Input.get_connected_joypads():
		Input.start_joy_vibration(id, strength * k * 0.6, strength * k, seconds)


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
	elif event.is_action_pressed("repair"):
		repair()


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
	damage.attach(_exterior, self)
	var lamp := StandardMaterial3D.new()
	lamp.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	lamp.albedo_color = Color(1.0, 0.65, 0.1)
	for side in [1.0, -1.0]:
		for pos in [Vector3(1.13 * side, 0.85, 3.29), Vector3(0.95 * side, 0.875, -3.16), Vector3(1.28 * side, 1.25, 1.1)]:
			var mi := MeshInstance3D.new()
			var bm := BoxMesh.new()
			bm.size = Vector3(0.22, 0.14, 0.06) if absf(pos.z) > 3.0 else Vector3(0.05, 0.1, 0.25)
			bm.material = lamp
			mi.mesh = bm
			mi.position = pos
			mi.visible = false
			mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
			add_child(mi)
			_blinkers.append([mi, side])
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
	var silver := Color(0.66, 0.68, 0.70)
	var panel := Color(0.17, 0.17, 0.18)
	# dashboard (modern truck layout: wheel close to the driver, digital cluster seen through
	# the upper half of the wheel, wide sat nav screen built into the dash on its right)
	# placed to match a modern cab seen from the driver's eyes (TruckCamera.SEAT): windscreen
	# bottom ~12 deg below eye level, cluster ~20 deg, sat nav ~24 deg down and ~33 deg right
	m.box(Vector3(0.0, 2.115, 2.955), Vector3(2.36, 0.65, 0.33), dark)      # main dash, top at 2.44
	m.box(Vector3(0.55, 2.465, 2.83), Vector3(0.50, 0.05, 0.12), dark)      # hood over the cluster
	m.box(Vector3(0.55, 2.445, 2.772), Vector3(0.50, 0.012, 0.012), silver) # hood edge
	for sx in [0.33, 0.77]:
		m.box(Vector3(sx, 2.36, 2.785), Vector3(0.025, 0.14, 0.02), silver) # cluster bezel sides
	m.box(Vector3(0.08, 2.29, 2.79), Vector3(0.37, 0.24, 0.02), silver)     # sat nav bezel
	m.box(Vector3(-0.48, 2.30, 2.785), Vector3(0.56, 0.16, 0.012), panel)   # centre panel (buttons)
	for i in 4:
		m.box(Vector3(-0.28 - i * 0.12, 2.30, 2.777), Vector3(0.07, 0.035, 0.01), Color(0.3, 0.3, 0.32))
	m.box(Vector3(-0.2, 2.13, 2.785), Vector3(1.8, 0.022, 0.015), silver)   # trim strip across the dash
	m.box(Vector3(0.55, 1.85, 2.70), Vector3(0.45, 0.6, 0.16), panel)       # column cover / knee panel
	m.box(Vector3(-0.15, 1.65, 2.40), Vector3(0.45, 0.45, 0.7), dark)       # centre console
	m.box(Vector3(0.0, 3.12, 2.55), Vector3(2.3, 0.18, 0.75), panel)        # overhead storage
	m.box(Vector3(0.0, 3.025, 2.92), Vector3(2.3, 0.012, 0.02), silver)
	# camera mirror monitor on the driver's A-pillar
	m.box(Vector3(0.93, 2.62, 2.93), Vector3(0.15, 0.42, 0.04), dark)
	m.box(Vector3(0.93, 2.62, 2.905), Vector3(0.12, 0.38, 0.01), Color(0.42, 0.48, 0.55))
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

	# steering wheel: close to the driver, leaning forward; the cluster shows above the hub
	_steering_wheel = Node3D.new()
	_steering_wheel.position = Vector3(0.55, 2.29, 2.62)
	_steering_wheel.rotation.x = 0.5
	_interior.add_child(_steering_wheel)
	var sw := LowPoly.new()
	for i in 14:
		var a := TAU * i / 14.0
		var seg := LowPoly.new()
		seg.box(Vector3(0.0, 0.215, 0.0), Vector3(0.105, 0.042, 0.048), Color(0.07, 0.07, 0.08))
		var mi := seg.instance("Rim")
		mi.rotation.z = a
		_steering_wheel.add_child(mi)
	sw.box(Vector3(0.0, -0.02, 0.0), Vector3(0.17, 0.14, 0.07), Color(0.09, 0.09, 0.1))   # hub
	var knob := Color(0.36, 0.37, 0.39)
	sw.box(Vector3(0.0, -0.005, -0.037), Vector3(0.06, 0.018, 0.004), knob)                # badge
	for side in [1.0, -1.0]:
		sw.box(Vector3(0.14 * side, -0.01, 0.0), Vector3(0.13, 0.05, 0.035), Color(0.09, 0.09, 0.1))  # spokes
		sw.box(Vector3(0.13 * side, -0.01, -0.019), Vector3(0.035, 0.022, 0.004), knob)             # spoke buttons
	sw.box(Vector3(0.0, -0.14, 0.0), Vector3(0.06, 0.12, 0.035), Color(0.09, 0.09, 0.1))         # lower spoke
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
