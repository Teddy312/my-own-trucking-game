extends Node
## Renders preview screenshots: godot --path . res://tests/screenshot.tscn -- <out_dir>
var main: Node3D
var frame := 0
var out_dir := "user://"
func _ready() -> void:
	var args := OS.get_cmdline_user_args()
	if args.size() > 0:
		out_dir = args[0]
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
func _process(_delta: float) -> void:
	frame += 1
	if frame < 200:
		Input.action_press("throttle")
	else:
		Input.action_release("throttle")
	if frame == 240:
		_shot("chase.png")
		main.cam.orbit_yaw = 2.4
		main.cam.orbit_pitch = 0.12
		main.cam.distance = 11.0
	if frame == 250:
		_shot("front.png")
		main.cam.set_mode(TruckCamera.Mode.CAB)
	if frame == 260:
		_shot("cab.png")
		main.cam.set_mode(TruckCamera.Mode.CHASE)
		main.cam.orbit_yaw = 0.9
		main.cam.orbit_pitch = 0.9
		main.cam.distance = 45.0
	if frame == 275:
		_shot("overview.png")
		main.cam.orbit_yaw = 0.6
		main.cam.orbit_pitch = 0.55
		main.cam.distance = 600.0
	if frame == 290:
		_shot("aerial.png")
		get_tree().quit()
func _shot(name: String) -> void:
	var img := get_viewport().get_texture().get_image()
	img.save_png(out_dir.path_join(name))
	print("saved ", name)
