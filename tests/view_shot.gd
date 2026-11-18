extends Node
## Renders a screenshot from a given spot:
##   godot --path . res://tests/view_shot.tscn -- <out.png> <route> <point_index> <orbit_yaw> <pitch> <distance>
##   godot --path . res://tests/view_shot.tscn -- <out.png> rd <e,n,h,heading_deg> <orbit_yaw> <pitch> <distance>
##   optional 7th argument nav:<n> shows the GPS route to destination n (data/destinations.json)
var main: Node3D
var f := 0
var args: PackedStringArray
func _ready() -> void:
	args = OS.get_cmdline_user_args()
	var route: Array
	var i := 0
	if args[1] == "rd":
		# rd e,n,h,heading_deg  -> a two-point "route" heading that way
		var v := args[2].split(",")
		var e := float(v[0]); var n := float(v[1]); var h := float(v[2]); var hd := deg_to_rad(float(v[3]))
		route = [[e, n, h], [e + sin(hd), n + cos(hd), h], [e + 2 * sin(hd), n + 2 * cos(hd), h]]
	else:
		route = JSON.parse_string(FileAccess.get_file_as_string("res://tests/data/routes.json"))[args[1]]
		i = int(args[2])
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	var map: MapStreamer = main.map
	var p0: Array = route[i]
	var p1: Array = route[i + 2]
	map.set_origin(p0[0], p0[1])
	for t in map._tiles.values(): t.queue_free()
	map._tiles.clear()
	var dir := Vector3(p1[0] - p0[0], 0.0, -(p1[1] - p0[1])).normalized()
	main.truck.global_transform = Transform3D(Basis.looking_at(-dir, Vector3.UP), map.rd_to_local(p0[0], p0[1], p0[2] + 0.7))
	main.truck.reset_physics_interpolation()
	map.load_around_now()
	if args.size() > 6 and args[6].begins_with("nav:") and main.nav:
		# show the GPS: route to destination n, HUD visible except the help text
		main.nav.dest_index = int(args[6].substr(4)) - 2
		main.nav.next_destination()
		main.hud._help.visible = false
	else:
		main.hud.visible = false
		for c in main.hud.get_children(): c.visible = false
	main.cam.orbit_yaw = float(args[3])
	main.cam.orbit_pitch = float(args[4])
	main.cam.distance = float(args[5])
	main.cam._initialised = false
func _process(_d: float) -> void:
	f += 1
	if f == 40:
		get_viewport().get_texture().get_image().save_png(args[0])
		print("saved ", args[0])
		get_tree().quit()
