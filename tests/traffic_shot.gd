extends Node3D
## Renders all AI traffic models (tools/models/build_traffic.py) lined up in a studio scene.
##   godot --path . --rendering-driver vulkan res://tests/traffic_shot.tscn -- out.png [yaw_deg] [pitch_deg] [dist] [cars|trucks|rear]
## one:<model> shows one model; "cars" frames the cars + van, "trucks" the rigid + semis; "rear" looks from behind.

var f := 0
var out := "traffic.png"


func _ready() -> void:
	var args := OS.get_cmdline_user_args()
	out = args[0] if args.size() > 0 else out
	var yaw := deg_to_rad(float(args[1]) if args.size() > 1 and args[1].is_valid_float() else 40.0)
	var pitch := deg_to_rad(float(args[2]) if args.size() > 2 and args[2].is_valid_float() else 14.0)
	var dist := float(args[3]) if args.size() > 3 and args[3].is_valid_float() else 0.0
	var env := WorldEnvironment.new()
	var e := Environment.new()
	e.background_mode = Environment.BG_COLOR
	e.background_color = Color(0.80, 0.81, 0.82)
	e.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	e.ambient_light_color = Color(0.78, 0.80, 0.84)
	e.ambient_light_energy = 0.75
	e.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	e.ssao_enabled = true
	env.environment = e
	add_child(env)
	var sun := DirectionalLight3D.new()
	sun.rotation = Vector3(deg_to_rad(-50), deg_to_rad(-35), 0)
	sun.light_energy = 1.2
	sun.shadow_enabled = true
	sun.directional_shadow_max_distance = 120.0
	add_child(sun)
	var floor := MeshInstance3D.new()
	var pm := PlaneMesh.new()
	pm.size = Vector2(300, 300)
	var fm := StandardMaterial3D.new()
	fm.albedo_color = Color(0.72, 0.72, 0.73)
	pm.material = fm
	floor.mesh = pm
	add_child(floor)
	var cols := [Color(0.7, 0.1, 0.1), Color(0.1, 0.25, 0.55), Color(0.85, 0.85, 0.86), Color(0.12, 0.12, 0.13),
		Color(0.2, 0.4, 0.25), Color(0.55, 0.57, 0.6), Color(0.6, 0.5, 0.3), Color(0.92, 0.92, 0.9)]
	var focus := Vector3.ZERO
	var one := ""
	for a in args:
		if a.begins_with("one:"):
			one = a.substr(4)
	if one != "":
		var m := TrafficVehicle.trailer_model(one.substr(8), cols[7]) if one.begins_with("trailer_") else TrafficVehicle.build_model(one, cols[0])
		add_child(m)
		if not one.begins_with("trailer_"):
			_lit(m, one, TrafficVehicle.model_meshes(one)[1], Vector3.ZERO, 0)
		var big := not one.begins_with("car")
		focus = Vector3(0, 1.6 if big else 0.8, 0)
		if dist == 0.0:
			dist = 22.0 if one.begins_with("trailer") else (13.0 if big else 8.0)
	elif "trucks" in args:
		# rigid + two semis (each tractor with a trailer behind it), side by side along x
		var x := 0.0
		var rig := TrafficVehicle.build_model("rigid_box", cols[0])
		rig.position = Vector3(x, 0, 0)
		add_child(rig)
		var tl := ["box", "curtain", "reefer"]
		for i in 2:
			x -= 5.0
			var t := TrafficVehicle.tractor_model(cols[1 + i], 3 + i * 5)
			t.position = Vector3(x, 0, 0)
			add_child(t)
			var tk := TrafficVehicle.tractor_key(3 + i * 5)
			_lit(t, "tractor:" + tk, TrafficVehicle._tractors[tk][1], Vector3(0, 0, JobManager.FIFTH_WHEEL.z + TrafficVehicle.KINGPIN_BEHIND), i)
			var kp := TrafficVehicle.TRACTOR_LEN * 0.0 - TrafficVehicle.KINGPIN_BEHIND
			var trl := TrafficVehicle.trailer_model(tl[i], [Color(0.93, 0.93, 0.91), Color(0.12, 0.25, 0.55)][i])
			trl.position = Vector3(x, 0, kp - (TrafficVehicle.TRAILER_LEN * 0.5 - TrafficVehicle.TRAILER_FRONT))
			add_child(trl)
			_lit(trl, "trailer:" + tl[i], TrafficVehicle._trailers[tl[i]][1], Vector3(0, 0, TrafficVehicle.TRAILER_LEN * 0.5 - TrafficVehicle.TRAILER_FRONT), i)
		x -= 5.0
		var rf := TrafficVehicle.trailer_model("tank", Color(0.93, 0.93, 0.91))
		rf.position = Vector3(x, 0, -6.5)
		add_child(rf)
		focus = Vector3(-6.0, 1.8, -2.0)
		if dist == 0.0:
			dist = 30.0
	else:
		var names := ["car_hatch", "car_estate", "car_suv", "car_city", "van"]
		for i in names.size():
			var m := TrafficVehicle.build_model(names[i], cols[i])
			m.position = Vector3(-i * 2.8, 0, 0)
			add_child(m)
			_lit(m, names[i], TrafficVehicle.model_meshes(names[i])[1], Vector3.ZERO, i)
		focus = Vector3(-5.6, 0.9, 0)
		if dist == 0.0:
			dist = 17.0
	if "rear" in args:
		yaw += PI
	var cam := Camera3D.new()
	cam.fov = 40.0
	add_child(cam)
	var dir := Vector3(sin(yaw) * cos(pitch), sin(pitch), cos(yaw) * cos(pitch))
	cam.look_at_from_position(focus + dir * dist, focus, Vector3.UP)


## "lamps" argument: brake lamps on, even vehicles indicating left, odd ones right.
func _lit(root: Node3D, key: String, mesh: Mesh, offset: Vector3, i: int) -> void:
	if not "lamps" in OS.get_cmdline_user_args():
		return
	var g := TrafficVehicle.add_lamps(root, key, mesh, offset)
	for n: Node3D in g[i % 2] + g[2]:
		n.visible = true


func _process(_d: float) -> void:
	f += 1
	if f == 20:
		get_viewport().get_texture().get_image().save_png(out)
		print("saved ", out)
		get_tree().quit()
