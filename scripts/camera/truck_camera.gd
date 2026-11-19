class_name TruckCamera
extends Camera3D
## Chase, cab and top-down cameras; C cycles through them. Hold the right mouse button to
## look around, mouse wheel to zoom (chase distance / top-down height).
## Cab: looks straight ahead; the eye point sits far enough back from the dash and the field of
## view (Settings "cab_fov", vertical degrees) is wide enough that the instrument cluster and
## the sat nav are in view without moving the camera.
## Top-down: heading-up from above; the view slides ahead of the truck when driving forwards
## and behind it (over the trailer) when reversing.

enum Mode { CHASE, CAB, TOP }

const SEAT := Vector3(0.55, 2.62, 2.05)   # driver's eyes (left-hand drive)
const CAB_PITCH := 0.0                    # default cab view: straight ahead
const CAB_YAW := 0.0
const CHASE_FOV := 62.0

var target: Truck
var mode := Mode.CHASE
var distance := 15.0
var orbit_yaw := 0.0
var orbit_pitch := 0.20
var look_yaw := 0.0
var look_pitch := CAB_PITCH
var top_height := 38.0
var _top_shift := 0.0                     # m along the truck: + ahead, - behind (reversing)
var _top_h := 38.0                        # current height: below a tunnel roof / bridge deck if there is one

var _heading := 0.0
var _dragging := false
var _initialised := false


func _ready() -> void:
	# Positioned every frame from the truck's interpolated transform, so it must not interpolate itself.
	physics_interpolation_mode = Node.PHYSICS_INTERPOLATION_MODE_OFF
	near = 0.12
	far = 6000.0
	fov = 62.0


func _unhandled_input(event: InputEvent) -> void:
	if event is InputEventMouseButton:
		var mb := event as InputEventMouseButton
		if mb.button_index == MOUSE_BUTTON_RIGHT:
			_dragging = mb.pressed
			Input.mouse_mode = Input.MOUSE_MODE_CAPTURED if mb.pressed else Input.MOUSE_MODE_VISIBLE
		elif mb.pressed and mb.button_index == MOUSE_BUTTON_WHEEL_UP:
			distance = maxf(7.0, distance * 0.9)
		elif mb.pressed and mb.button_index == MOUSE_BUTTON_WHEEL_DOWN:
			distance = minf(45.0, distance * 1.1)
	elif event is InputEventMouseMotion and _dragging:
		var rel := (event as InputEventMouseMotion).relative
		if mode == Mode.CHASE:
			orbit_yaw -= rel.x * 0.005
			orbit_pitch = clampf(orbit_pitch + rel.y * 0.004, -0.02, 1.3)
		else:
			look_yaw = clampf(look_yaw - rel.x * 0.004, -2.4, 2.4)
			look_pitch = clampf(look_pitch - rel.y * 0.004, -1.0, 0.8)
	elif event.is_action_pressed("camera_next"):
		set_mode(((mode + 1) % Mode.size()) as Mode)


func set_mode(m: Mode) -> void:
	mode = m
	if target:
		target.set_cab_view(mode == Mode.CAB)
	look_yaw = 0.0
	look_pitch = CAB_PITCH
	_top_shift = 0.0


func _process(delta: float) -> void:
	if target == null:
		return
	var t := target.get_global_transform_interpolated()
	var fwd := t.basis.z
	var heading := atan2(fwd.x, fwd.z)
	if not _initialised:
		_heading = heading
		_initialised = true

	if mode == Mode.CHASE:
		fov = CHASE_FOV
		_heading = lerp_angle(_heading, heading, 1.0 - exp(-4.0 * delta))
		if not _dragging and absf(target.speed_kmh) > 5.0:
			orbit_yaw = lerp_angle(orbit_yaw, 0.0, 1.0 - exp(-1.2 * delta))
		var yaw := _heading + orbit_yaw
		var dir := Vector3(sin(yaw), 0.0, cos(yaw))
		var focus := t.origin + Vector3.UP * 2.4
		var pos := focus - dir * cos(orbit_pitch) * distance + Vector3.UP * (sin(orbit_pitch) * distance)
		pos.y = maxf(pos.y, 0.6)
		global_position = pos
		look_at(focus, Vector3.UP)
	elif mode == Mode.TOP:
		fov = CHASE_FOV
		_heading = lerp_angle(_heading, heading, 1.0 - exp(-3.0 * delta))
		# look ahead when driving, back over the trailer when reversing
		var v := target.speed_kmh / 3.6
		var want := 0.0
		if v > 0.5:
			want = clampf(v * 0.6, 0.0, top_height * 0.3)
		elif v < -0.3:
			want = -(6.0 + _trailer_length())
		_top_shift = lerpf(_top_shift, want, 1.0 - exp(-1.5 * delta))
		var fw := Vector3(sin(_heading), 0.0, cos(_heading))
		var focus := t.origin + fw * _top_shift
		# in a tunnel or under a bridge: stay below the roof so the truck stays in view
		var h := top_height
		var from := t.origin + Vector3.UP * 4.3
		var q := PhysicsRayQueryParameters3D.create(from, t.origin + Vector3.UP * (top_height + 1.0))
		q.exclude = _exclude_rids()
		var hit := get_world_3d().direct_space_state.intersect_ray(q)
		if not hit.is_empty():
			h = clampf((hit.position as Vector3).y - t.origin.y - 0.4, 4.0, top_height)
		_top_h = h if h < _top_h else lerpf(_top_h, h, 1.0 - exp(-1.5 * delta))
		global_position = focus + Vector3.UP * _top_h
		# straight down, truck's forward at the top of the screen
		global_basis = Basis.looking_at(Vector3.DOWN, fw)
	else:
		fov = float(Settings.get_value("cab_fov", 72.0))
		if not _dragging:
			look_yaw = lerpf(look_yaw, 0.0, 1.0 - exp(-2.0 * delta))
			look_pitch = lerpf(look_pitch, CAB_PITCH, 1.0 - exp(-2.0 * delta))
		var b := t.basis * Basis(Vector3.UP, PI + CAB_YAW + look_yaw) * Basis(Vector3.RIGHT, look_pitch)
		global_transform = Transform3D(b, t * SEAT)


func _exclude_rids() -> Array[RID]:
	var out: Array[RID] = [target.get_rid()]
	for n in get_tree().get_nodes_in_group("trailer"):
		if n is CollisionObject3D:
			out.append((n as CollisionObject3D).get_rid())
	return out


## Length behind the fifth wheel of a coupled trailer (0 when solo), for the top-down view.
func _trailer_length() -> float:
	for n in get_tree().get_nodes_in_group("trailer"):
		var tr := n as Trailer
		if tr and tr.tractor == target:
			return Trailer.LENGTH * 0.6
	return 0.0
