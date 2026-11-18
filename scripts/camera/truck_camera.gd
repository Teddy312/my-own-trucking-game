class_name TruckCamera
extends Camera3D
## Chase camera and cab camera. Hold right mouse button to look around,
## mouse wheel to zoom (chase), C to switch.

enum Mode { CHASE, CAB }

const SEAT := Vector3(0.55, 2.62, 2.30)   # driver's eyes (left-hand drive)

var target: Truck
var mode := Mode.CHASE
var distance := 15.0
var orbit_yaw := 0.0
var orbit_pitch := 0.20
var look_yaw := 0.0
var look_pitch := -0.05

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
		set_mode(Mode.CAB if mode == Mode.CHASE else Mode.CHASE)


func set_mode(m: Mode) -> void:
	mode = m
	if target:
		target.set_cab_view(mode == Mode.CAB)
	look_yaw = 0.0
	look_pitch = -0.05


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
	else:
		if not _dragging:
			look_yaw = lerpf(look_yaw, 0.0, 1.0 - exp(-2.0 * delta))
		var b := t.basis * Basis(Vector3.UP, PI + look_yaw) * Basis(Vector3.RIGHT, look_pitch)
		global_transform = Transform3D(b, t * SEAT)
