extends Node
## Renders the dented truck (and the F2 settings panel with "panel" as 2nd arg):
##   godot --path . res://tests/damage_shot.tscn -- <out.png> [panel] --test-world
var main: Node3D
var f := 0
func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
func _process(_d: float) -> void:
	f += 1
	var args := OS.get_cmdline_user_args()
	if f == 5:
		var tr: Truck = main.truck
		tr.damage.hit(Vector3(0.9, 1.8, 3.1), Vector3(-0.3, 0, -1).normalized(), 9.0)
		tr.damage.hit(Vector3(1.25, 2.6, 2.0), Vector3(-1, 0, 0), 7.0)
		tr.damage.update_meshes()
		main.cam.orbit_yaw = 2.6
		main.cam.orbit_pitch = 0.25
		main.cam.distance = 9.0
		if args.has("panel"):
			Settings.set_value("controller", "wheel", false)
			Settings.set_value("gearbox", "h_shifter", false)
			var p: SettingsPanel = main.get_node("SettingsPanel")
			p._toggle()
	if f == 40:
		get_viewport().get_texture().get_image().save_png(args[0])
		get_tree().quit()
