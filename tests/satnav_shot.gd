extends Node
## Renders the cab sat nav screen before a manoeuvre: -- <out.png> [kind prefix = exit] [metres before = 250] [map=<name>]
## Tries routes to far graph nodes until one has a manoeuvre of that kind (exit, keep, left, right, bear,
## roundabout ...), puts the truck on the route before it and saves the sat nav's own texture.
var main: Node3D
var f := 0
var shot_at := -1
var place_s := 0.0

func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)

func _process(_d: float) -> void:
	f += 1
	var args := OS.get_cmdline_user_args()
	var want := "exit"
	var before := 250.0
	if args.size() > 1 and not args[1].begins_with("map="):
		want = args[1]
	if args.size() > 2 and args[2].is_valid_float():
		before = float(args[2])
	if f == 5:
		main.cam.set_mode(TruckCamera.Mode.CAB)
		var nav: Navigator = main.nav
		var g := nav.graph
		var found := {}
		var n_nodes := g.out_refs.size()
		for t in 60:
			var node := (t * 7919 + 13) % n_nodes
			var p := g.node_xy(node)
			if not nav.set_destination(p.x + g.base_e, p.y + g.base_n, "Havenbedrijf Test bv"):
				continue
			for m in nav.maneuvers:
				if str(m.kind).begins_with(want) and float(m.s) > before + 20.0:
					found = m
					break
			if not found.is_empty():
				break
		if found.is_empty():
			print("RESULT FAIL no route with a '%s' manoeuvre" % want)
			get_tree().quit(1)
			return
		print("manoeuvre: ", found)
		place_s = float(found.s) - before
		var a0 := nav._point_at(place_s)
		main.map.recentre(a0.x + g.base_e, a0.y + g.base_n)
		shot_at = f + 100
	if shot_at > 0 and f == shot_at - 95:
		# (a few frames after the origin shift: its handlers move the truck too)
		var nav2: Navigator = main.nav
		var g2 := nav2.graph
		var a := nav2._point_at(place_s)
		var b := nav2._point_at(place_s + 6.0)
		var fw := Vector3(b.x - a.x, 0.0, -(b.y - a.y)).normalized()
		var pos: Vector3 = main.map.grid_to_local(a.x + g2.base_e, a.y + g2.base_n, a.z + 0.8)
		main.truck.global_transform = Transform3D(Basis.looking_at(-fw, Vector3.UP), pos)
		main.truck.linear_velocity = fw * 20.0
		main.truck.angular_velocity = Vector3.ZERO
		main.truck.reset_physics_interpolation()
		main.map.load_around_now()
	if shot_at > 0 and f == shot_at - 85:
		main.nav.reroute()          # (the tracker only looks near its last progress)
	if f == shot_at:
		var img: Image = main.hud._cab_nav.get_viewport().get_texture().get_image()
		img.save_png(args[0])
		print("RESULT ok ", args[0])
		get_tree().quit()
