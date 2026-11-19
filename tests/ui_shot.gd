extends Node
## Renders the HUD (outside) or the cab instruments: -- <out.png> [cab] [top] [reverse]
var main: Node3D
var f := 0
func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
func _process(_d: float) -> void:
	f += 1
	var args := OS.get_cmdline_user_args()
	if f == 3:
		main.nav.dest_index = 0
		main.nav.next_destination()
		main.truck.indicator = 1
		main.truck.fuel = 80.0
		if args.has("cab"):
			main.cam.set_mode(TruckCamera.Mode.CAB)
		if args.has("top"):
			main.cam.set_mode(TruckCamera.Mode.TOP)
		if args.has("down"):
			main.cam.look_pitch = -0.4
			main.cam.look_yaw = -0.25
	if f > 3 and args.has("down"):
		main.cam.look_pitch = -0.4
		main.cam.look_yaw = -0.25
	if f > 3 and f < 60:
		Input.action_press("brake" if args.has("reverse") else "throttle")
	if f == 60:
		Input.action_release("throttle")
		Input.action_release("brake")
	if f == 70:
		get_viewport().get_texture().get_image().save_png(args[0])
		get_tree().quit()
