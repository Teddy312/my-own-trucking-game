extends Node3D
## Renders the player truck (optionally with a trailer) in a plain studio scene, for judging models.
##   godot --path . --rendering-driver vulkan res://tests/model_shot.tscn -- out.png [yaw_deg] [pitch_deg] [dist] [trailer:<KIND>] [cab]
## KIND = BOX | TANK | CONTAINER | REEFER | CURTAIN. "cab" shows the interior view instead.

var f := 0
var out := "model.png"


func _ready() -> void:
	var args := OS.get_cmdline_user_args()
	out = args[0] if args.size() > 0 else out
	var yaw := deg_to_rad(float(args[1]) if args.size() > 1 else 35.0)
	var pitch := deg_to_rad(float(args[2]) if args.size() > 2 else 12.0)
	var dist := float(args[3]) if args.size() > 3 else 12.0
	# studio: grey floor, sky light, sun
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
	add_child(sun)
	var floor := MeshInstance3D.new()
	var pm := PlaneMesh.new()
	pm.size = Vector2(200, 200)
	var fm := StandardMaterial3D.new()
	fm.albedo_color = Color(0.72, 0.72, 0.73)
	pm.material = fm
	floor.mesh = pm
	add_child(floor)
	var body := StaticBody3D.new()
	var cs := CollisionShape3D.new()
	cs.shape = WorldBoundaryShape3D.new()
	body.add_child(cs)
	add_child(body)
	for a in args:
		for k in ["brand", "axles", "colour"]:
			if a.begins_with(k + "="):
				Settings.set_value("truck_" + k, a.substr(k.length() + 1), false)
	var truck := Truck.new()
	truck.read_devices = false
	add_child(truck)
	truck.global_position = Vector3(0, 0.05, 0)
	var focus := Vector3(0, 1.8, 0)
	for a in args:
		if a.begins_with("trailer:"):
			var t := Trailer.new()
			t.setup(Trailer.Kind.get(a.substr(8), Trailer.Kind.BOX), Color(0.9, 0.9, 0.88), 15000.0)
			add_child(t)
			var fw := truck.global_transform * JobManager.FIFTH_WHEEL
			t.set_frame(Transform3D(Basis(), fw - Vector3(0, Trailer.KINGPIN_Y, 0) + Vector3(0, 0.02, 0)))
			t.freeze = true
			focus = Vector3(0, 1.8, -4.0)
			dist = maxf(dist, 20.0)
	var cam := Camera3D.new()
	cam.fov = 40.0
	add_child(cam)
	var dir := Vector3(sin(yaw) * cos(pitch), sin(pitch), cos(yaw) * cos(pitch))
	cam.look_at_from_position(focus + dir * dist, focus, Vector3.UP)
	if "cab" in args:
		cam.queue_free()
		var tc := Camera3D.new()
		tc.fov = 72.0
		truck.add_child(tc)
		tc.position = Vector3(0.55, 2.55, 2.05)
		tc.rotation = Vector3(0, PI, 0)
		truck.set_cab_view(true)


func _process(_d: float) -> void:
	f += 1
	if f == 30:
		get_viewport().get_texture().get_image().save_png(out)
		print("saved ", out)
		get_tree().quit()
