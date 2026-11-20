extends Node
## Renders a screenshot from a given spot:
##   godot --path . res://tests/view_shot.tscn -- <out.png> <route> <point_index> <orbit_yaw> <pitch> <distance>
##   godot --path . res://tests/view_shot.tscn -- <out.png> grid <e,n,h,heading_deg> <orbit_yaw> <pitch> <distance>
##   extra argument traffic: AI traffic on (spawned close, shot after 8 s)
##   optional 7th argument nav:<n> shows the GPS route to destination n (data/destinations.json)
var main: Node3D
var f := 0
var shot_frame := 40
var args: PackedStringArray
func _ready() -> void:
	args = OS.get_cmdline_user_args()
	var route: Array
	var i := 0
	if args[1] == "grid" or args[1] == "rd":
		# grid e,n,h,heading_deg  -> a two-point "route" heading that way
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
	main.truck.global_transform = Transform3D(Basis.looking_at(-dir, Vector3.UP), map.grid_to_local(p0[0], p0[1], p0[2] + 0.7))
	main.truck.reset_physics_interpolation()
	map.load_around_now()
	for a in args:
		if a.begins_with("trailer:") and main.jobs:
			# trailer:<cargo key> couples a loaded trailer for the shot
			var key := a.substr(8)
			main.jobs.job = {"cargo": key, "tonnes": 20, "colour": main.jobs.cargo[key].colours[0]}
			var tr: Trailer = main.jobs._make_trailer()
			main.add_child(tr)
			main.jobs._place_behind_truck(tr)
			main.jobs.couple(tr)
	if "traffic" in args and main.traffic:
		# traffic: AI traffic on, spawned close by, shot after 8 s of driving
		main.traffic.enabled = true
		main.traffic.initial_min = 15.0
		Engine.time_scale = 4.0      # 8 s of traffic in 120 rendered frames
		Engine.max_physics_steps_per_frame = 10
		shot_frame = 120
	if "ruler" in args:
		main.get_node("DebugRuler").toggle()
	if "board" in args and main.jobs:
		main.hud._board.visible = true
		main.hud._help.visible = false
		main.hud._refresh_board()
	if args.size() > 6 and args[6].begins_with("nav:") and main.nav:
		# show the GPS: route to destination n, HUD visible except the help text
		main.nav.dest_index = int(args[6].substr(4)) - 2
		main.nav.next_destination()
		main.hud._help.visible = false
	elif not "board" in args:
		main.hud.visible = false
		for c in main.hud.get_children():
			if c is CanvasItem: c.visible = false
	main.cam.orbit_yaw = float(args[3])
	main.cam.orbit_pitch = float(args[4])
	main.cam.distance = float(args[5])
	main.cam._initialised = false
func _process(_d: float) -> void:
	f += 1
	if f == shot_frame:
		get_viewport().get_texture().get_image().save_png(args[0])
		print("saved ", args[0])
		get_tree().quit()
