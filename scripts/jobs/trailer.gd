class_name Trailer
extends VehicleBody3D
## 13.6 m tri-axle semi-trailer. Same conventions as the truck: +Z forward, +X left.
## Its "frame" (frame() / set_frame()) has the origin at ground level below the kingpin; all
## the constants below are in that frame. The body's own origin sits at the centre of mass
## (com_offset in the frame), because Godot's VehicleBody3D works out wheel velocities and
## impulses around the body origin: with the origin 5.6 m in front of the centre of mass the
## wheels saw a sideways slide in every turn that wasn't there, and the "correction" broke
## the tyres loose. Coupled to a truck with a joint at the kingpin; brakes with the truck.

enum Kind { BOX, TANK, CONTAINER, REEFER, CURTAIN }

const LENGTH := 13.6
const FRONT := 1.6               # body extends this far in front of the kingpin
const WIDTH := 2.55
const KINGPIN_Y := 1.22          # height of the kingpin / fifth wheel plate
const AXLES_Z := [-6.29, -7.6, -8.91]   # kingpin -> middle axle 7.6 m (EU turning ring)
const WHEEL_RADIUS := 0.48
const EMPTY_MASS := 7000.0
const MAX_BRAKE_DECEL := 6.5
const ANTI_ROLL_STIFFNESS := 25.0
const ANTI_ROLL_DAMPING := 7.0

var kind: Kind = Kind.BOX
var colour := Color(0.85, 0.85, 0.82)
var cargo_mass := 0.0
var com_offset := Vector3(0.0, 1.2, -5.6)   # centre of mass in the frame = body origin
var tractor: Truck = null
var _wheels: Array[VehicleWheel3D] = []
var _legs: Array[CollisionShape3D] = []
var _leg_visual: Node3D
var _blinkers: Array = []         # [MeshInstance3D, side] amber lamps, follow the tractor's indicators
var _brake_lamps: Array[MeshInstance3D] = []


func setup(trailer_kind: Kind, body_colour: Color, cargo_kg: float) -> void:
	kind = trailer_kind
	colour = body_colour
	cargo_mass = cargo_kg
	com_offset = Vector3(0.0, 1.6 if cargo_mass > 0.0 else 1.2, -5.6)


func _ready() -> void:
	mass = EMPTY_MASS + cargo_mass
	center_of_mass_mode = RigidBody3D.CENTER_OF_MASS_MODE_CUSTOM
	center_of_mass = Vector3.ZERO
	can_sleep = false
	linear_damp_mode = RigidBody3D.DAMP_MODE_REPLACE
	linear_damp = 0.0
	angular_damp = 0.3
	add_to_group("trailer")
	_build_collision()
	_build_visual()
	_build_lamps()
	for z in AXLES_Z:
		for side in [1.0, -1.0]:
			_wheels.append(_add_wheel(Vector3(0.92 * side, 0.72, z) - com_offset))   # tyres end inside 2.55 m


func _physics_process(_delta: float) -> void:
	var ticks := float(Engine.physics_ticks_per_second)
	var brake := 0.0
	if tractor != null:
		brake = tractor.brake_input
		if Input.is_action_pressed("handbrake"):
			brake = 0.0
	elif linear_velocity.length() < 2.0:
		brake = 1.0           # parked: spring brakes
	var per_wheel := MAX_BRAKE_DECEL * brake * mass / (ticks * _wheels.size())
	for w in _wheels:
		w.brake = per_wheel
	_follow_steer()
	_update_lamps()
	# rolling resistance + a little drag (the truck's drag model covers the front area)
	var v := linear_velocity
	var spd := v.length()
	if spd > 0.1:
		apply_central_force(-v / spd * (0.006 * mass * 9.81 + 1.2 * spd * spd))
	var grounded := 0
	for w in _wheels:
		if w.is_in_contact():
			grounded += 1
	if grounded >= 3:
		var fwd_axis := global_basis.z
		var roll := asin(clampf(global_basis.x.y, -1.0, 1.0))
		var roll_rate := angular_velocity.dot(fwd_axis)
		apply_torque(-fwd_axis * (roll * ANTI_ROLL_STIFFNESS + roll_rate * ANTI_ROLL_DAMPING) * mass)


## The front and rear axles of the tri-axle group steer a little so every wheel rolls along
## the curve the middle axle is on. Godot's wheel model has no tyre slip angles: without this
## the three rigid axles fight each other in a turn until all six wheels lose grip and the
## trailer slides out. (Real tyres flex instead; many real trailers have steering axles.)
func _follow_steer() -> void:
	var b := global_basis
	var mid := frame() * Vector3(0.0, 0.0, AXLES_Z[1])
	var v := linear_velocity + angular_velocity.cross(mid - global_position)
	var vf := v.dot(b.z)
	var yaw_rate := angular_velocity.dot(b.y)
	var fade := clampf((absf(vf) - 0.05) / 0.25, 0.0, 1.0)   # also at walking pace: low-speed turns are where a rigid tri-axle scrubs most
	for w in _wheels:
		var dz := w.position.z + com_offset.z - AXLES_Z[1]
		var ang := 0.0
		if fade > 0.0:
			# the wheel at dz moves sideways at yaw_rate * dz relative to the middle axle
			ang = atan2(yaw_rate * dz, absf(vf)) * signf(vf) * fade
		w.steering = clampf(ang, -0.3, 0.3)


## Indicator and brake lamps at the rear and amber side markers, driven by the tractor.
func _build_lamps() -> void:
	var amber := StandardMaterial3D.new()
	amber.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	amber.albedo_color = Color(1.0, 0.65, 0.1)
	var red := StandardMaterial3D.new()
	red.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	red.albedo_color = Color(1.0, 0.12, 0.08)
	var z_rear := FRONT - LENGTH - 0.05
	for side in [1.0, -1.0]:
		for spec in [[Vector3(0.72 * side, 0.95, z_rear), Vector3(0.24, 0.12, 0.05), amber, true],
				[Vector3(1.0 * side, 0.95, z_rear - 0.01), Vector3(0.3, 0.12, 0.05), red, false],
				[Vector3(1.285 * side, 1.0, FRONT - LENGTH * 0.5), Vector3(0.04, 0.08, 0.2), amber, true]]:
			var mi := MeshInstance3D.new()
			var bm := BoxMesh.new()
			bm.size = spec[1]
			bm.material = spec[2]
			mi.mesh = bm
			mi.position = (spec[0] as Vector3) - com_offset
			mi.visible = false
			mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
			add_child(mi)
			if spec[3]:
				_blinkers.append([mi, side])
			else:
				_brake_lamps.append(mi)


func _update_lamps() -> void:
	var ind := tractor.indicator if tractor else 0
	var on := tractor != null and tractor.blink_on
	for b in _blinkers:
		(b[0] as Node3D).visible = on and (ind == 2 or float(ind) == float(b[1]))
	var braking := tractor != null and tractor.brake_input > 0.05
	for l in _brake_lamps:
		l.visible = braking


## Landing legs touch the ground only while uncoupled.
func set_coupled(truck: Truck) -> void:
	tractor = truck
	if truck != null:
		freeze = false
	for l in _legs:
		l.disabled = truck != null
	_leg_visual.position.y = -com_offset.y + (0.35 if truck != null else 0.0)


## The trailer's frame: origin on the ground below the kingpin (where docks, saves and the
## coupling measure from).
func frame() -> Transform3D:
	return global_transform * Transform3D(Basis(), -com_offset)


func set_frame(t: Transform3D) -> void:
	global_transform = t * Transform3D(Basis(), com_offset)


func kingpin_global() -> Vector3:
	return frame() * Vector3(0.0, KINGPIN_Y, 0.0)


func shift_origin(delta: Vector3) -> void:
	global_position -= delta
	reset_physics_interpolation()


# --- construction --------------------------------------------------------

func _build_collision() -> void:
	var body_h := 4.0 - 1.35
	_box(Vector3(WIDTH, body_h, LENGTH), Vector3(0.0, 1.35 + body_h * 0.5, FRONT - LENGTH * 0.5))
	for side in [1.0, -1.0]:
		var leg := _box(Vector3(0.3, 0.5, 0.3), Vector3(0.9 * side, 0.3, -1.6))
		_legs.append(leg)


func _box(size: Vector3, pos: Vector3) -> CollisionShape3D:
	var cs := CollisionShape3D.new()
	var bs := BoxShape3D.new()
	bs.size = size
	cs.shape = bs
	cs.position = pos - com_offset
	add_child(cs)
	return cs


func _build_visual() -> void:
	var m := LowPoly.new()
	var chassis := Color(0.16, 0.16, 0.17)
	var z_mid := FRONT - LENGTH * 0.5
	m.box(Vector3(0.0, 1.2, z_mid), Vector3(1.1, 0.3, LENGTH - 0.2), chassis)            # main beams
	m.box(Vector3(0.0, KINGPIN_Y - 0.05, 0.0), Vector3(0.12, 0.12, 0.12), chassis)       # kingpin
	match kind:
		Kind.TANK:
			_tank(m, z_mid)
		Kind.CONTAINER:
			_container(m, z_mid)
		Kind.REEFER:
			_reefer(m, z_mid)
		Kind.CURTAIN:
			_curtain(m, z_mid)
		_:
			_box_body(m, z_mid)
	# rear lights + bumper
	m.box(Vector3(0.0, 0.75, FRONT - LENGTH + 0.05), Vector3(WIDTH - 0.1, 0.18, 0.12), chassis)
	for side in [1.0, -1.0]:
		m.box(Vector3(1.0 * side, 0.95, FRONT - LENGTH - 0.02), Vector3(0.35, 0.12, 0.06), Color(0.8, 0.08, 0.06))
		m.box(Vector3(1.24 * side, 0.95, AXLES_Z[1]), Vector3(0.06, 0.55, 3.6), chassis)          # mudguards/side skirt
	var body := m.instance("Body")
	body.position = -com_offset
	add_child(body)
	# landing legs (visual, slide up when coupled)
	_leg_visual = Node3D.new()
	_leg_visual.position = -com_offset
	add_child(_leg_visual)
	var lg := LowPoly.new()
	for side in [1.0, -1.0]:
		lg.box(Vector3(0.9 * side, 0.65, -1.6), Vector3(0.18, 1.1, 0.18), Color(0.25, 0.25, 0.27))
		lg.box(Vector3(0.9 * side, 0.08, -1.6), Vector3(0.32, 0.08, 0.32), Color(0.2, 0.2, 0.2))
	_leg_visual.add_child(lg.instance("Legs"))


## Dry box van: smooth panels, rear doors.
func _box_body(m: LowPoly, z_mid: float) -> void:
	m.box(Vector3(0.0, 2.675, z_mid), Vector3(WIDTH, 2.65, LENGTH), colour)
	m.box(Vector3(0.0, 3.975, z_mid), Vector3(WIDTH - 0.04, 0.05, LENGTH - 0.04), colour.darkened(0.15))
	for side in [1.0, -1.0]:
		m.box(Vector3((WIDTH * 0.5 + 0.005) * side, 1.42, z_mid), Vector3(0.01, 0.12, LENGTH), colour.darkened(0.3))
	_rear_doors(m)


## Curtainsider: coloured curtains with straps, aluminium rails top and bottom.
func _curtain(m: LowPoly, z_mid: float) -> void:
	var rail := Color(0.7, 0.71, 0.72)
	m.box(Vector3(0.0, 2.675, z_mid), Vector3(WIDTH - 0.02, 2.55, LENGTH - 0.1), colour)
	m.box(Vector3(0.0, 3.94, z_mid), Vector3(WIDTH, 0.12, LENGTH), rail)
	m.box(Vector3(0.0, 1.38, z_mid), Vector3(WIDTH, 0.12, LENGTH), rail)
	m.box(Vector3(0.0, 2.66, FRONT - 0.05), Vector3(WIDTH, 2.64, 0.1), rail)             # headboard
	for k in 12:
		var z := FRONT - 0.7 - k * 1.1
		for side in [1.0, -1.0]:
			m.box(Vector3((WIDTH * 0.5 - 0.01) * side, 2.6, z), Vector3(0.03, 2.5, 0.05), colour.darkened(0.3))
	_rear_doors(m)


## Refrigerated box: thick white walls, cooling unit on the front.
func _reefer(m: LowPoly, z_mid: float) -> void:
	m.box(Vector3(0.0, 2.635, z_mid), Vector3(WIDTH, 2.7, LENGTH), colour)
	m.box(Vector3(0.0, 3.975, z_mid), Vector3(WIDTH - 0.06, 0.05, LENGTH - 0.06), colour.darkened(0.08))
	for k in 9:
		var z := FRONT - 0.8 - k * 1.5
		for side in [1.0, -1.0]:
			m.box(Vector3((WIDTH * 0.5 + 0.005) * side, 2.7, z), Vector3(0.01, 2.6, 0.04), colour.darkened(0.12))
	var unit := Color(0.85, 0.86, 0.86)
	m.box(Vector3(0.0, 3.1, FRONT + 0.35), Vector3(2.1, 1.6, 0.6), unit)
	m.box(Vector3(0.0, 3.1, FRONT + 0.66), Vector3(1.6, 1.0, 0.04), Color(0.2, 0.22, 0.24))   # grille
	_rear_doors(m)


func _rear_doors(m: LowPoly) -> void:
	var z := FRONT - LENGTH - 0.01
	var dark := colour.darkened(0.35)
	m.box(Vector3(0.0, 2.675, z), Vector3(0.04, 2.6, 0.02), dark)
	for side in [1.0, -1.0]:
		m.box(Vector3(0.45 * side, 2.675, z), Vector3(0.05, 2.5, 0.03), Color(0.6, 0.6, 0.62))
		m.box(Vector3(0.75 * side, 2.675, z), Vector3(0.05, 2.5, 0.03), Color(0.6, 0.6, 0.62))


func _container(m: LowPoly, z_mid: float) -> void:
	var c := colour
	m.box(Vector3(0.0, 1.38, z_mid), Vector3(WIDTH - 0.1, 0.12, LENGTH - 0.4), Color(0.2, 0.2, 0.22))   # skeletal frame
	m.box(Vector3(0.0, 2.69, z_mid), Vector3(2.44, 2.59, 12.19), c)                                       # 40 ft box
	for k in 24:   # corrugation
		var z := z_mid + 6.0 - k * 0.52
		for side in [1.0, -1.0]:
			m.box(Vector3(1.225 * side, 2.69, z), Vector3(0.02, 2.5, 0.22), c.darkened(0.12))


func _tank(m: LowPoly, z_mid: float) -> void:
	var r := 1.15
	var cy := 1.35 + r
	var n := 10
	var length := LENGTH - 1.0
	for i in n:
		var a0 := TAU * i / n
		var a1 := TAU * (i + 1) / n
		var p0 := Vector3(cos(a0) * r, cy + sin(a0) * r, 0.0)
		var p1 := Vector3(cos(a1) * r, cy + sin(a1) * r, 0.0)
		var f := Vector3(0, 0, z_mid + length * 0.5)
		var b := Vector3(0, 0, z_mid - length * 0.5)
		var shade := colour.darkened(0.1 * absf(sin((a0 + a1) * 0.5)))
		m.quad(p0 + b, p1 + b, p1 + f, p0 + f, shade)
		m.tri(Vector3(0, cy, f.z), p0 + f, p1 + f, colour)        # front cap
		m.tri(Vector3(0, cy, b.z), p1 + b, p0 + b, colour)        # rear cap
	m.box(Vector3(0.0, cy + r + 0.08, z_mid), Vector3(0.6, 0.12, length - 2.0), Color(0.5, 0.5, 0.52))  # walkway


func _add_wheel(pos: Vector3) -> VehicleWheel3D:
	var w := VehicleWheel3D.new()
	w.position = pos
	w.wheel_radius = WHEEL_RADIUS
	w.wheel_rest_length = 0.3
	w.suspension_travel = 0.2
	w.suspension_stiffness = 45.0
	w.suspension_max_force = 200000.0
	w.damping_compression = 2.4
	w.damping_relaxation = 3.2
	w.wheel_friction_slip = 1.3
	w.wheel_roll_influence = 0.04
	add_child(w)
	var scene: PackedScene = load(Truck.WHEEL_MODEL)
	for ox in [0.17, -0.17]:
		var mesh: Node3D = scene.instantiate()
		mesh.position.x = ox
		mesh.scale = Vector3.ONE * (WHEEL_RADIUS / Truck.WHEEL_RADIUS)
		w.add_child(mesh)
		LowPoly.apply_material(mesh)
	return w
