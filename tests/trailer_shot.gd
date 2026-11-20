extends Node3D
## Renders one trailer (optionally coupled behind the player truck) in a plain studio scene.
##   godot --path . --rendering-driver vulkan res://tests/trailer_shot.tscn -- out.png [yaw_deg] [pitch_deg] [dist]
##       [kind:<KIND>] [truck] [colour:<html>] [focus:<x,y,z>] [fov:<deg>]
## KIND = BOX | TANK | CONTAINER | REEFER | CURTAIN. The trailer stands on its legs (not frozen, so its
## wheels settle); yaw 0 looks at the rear.

var f := 0
var out := "trailer.png"
var cam: Camera3D


func _ready() -> void:
	var args := OS.get_cmdline_user_args()
	out = args[0] if args.size() > 0 else out
	var yaw := deg_to_rad(float(args[1]) if args.size() > 1 else 35.0)
	var pitch := deg_to_rad(float(args[2]) if args.size() > 2 else 12.0)
	var dist := float(args[3]) if args.size() > 3 else 20.0
	var kind := Trailer.Kind.BOX
	var colour := Color(0.85, 0.15, 0.12)
	var focus := Vector3(0, 2.0, -5.2)
	var fov := 40.0
	var with_truck := false
	for a in args:
		if a.begins_with("kind:"):
			kind = Trailer.Kind.get(a.substr(5), Trailer.Kind.BOX)
		elif a.begins_with("colour:"):
			colour = Color.html(a.substr(7))
		elif a.begins_with("focus:"):
			var p := a.substr(6).split(",")
			focus = Vector3(float(p[0]), float(p[1]), float(p[2]))
		elif a.begins_with("fov:"):
			fov = float(a.substr(4))
		elif a == "truck":
			with_truck = true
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
	var t := Trailer.new()
	t.setup(kind, colour, 15000.0)
	add_child(t)
	t.set_frame(Transform3D(Basis(), Vector3(0, 0.02, 0)))
	if with_truck:
		var truck := Truck.new()
		truck.read_devices = false
		add_child(truck)
		truck.global_position = Vector3(0, 0.05, 1.25)
		truck.freeze = true
		t.freeze = true
		t.set_coupled(truck)
	cam = Camera3D.new()
	cam.fov = fov
	add_child(cam)
	var dir := Vector3(sin(yaw) * cos(pitch), sin(pitch), -cos(yaw) * cos(pitch))
	cam.look_at_from_position(focus + dir * dist, focus, Vector3.UP)


func _process(_d: float) -> void:
	f += 1
	if f == 90:
		get_viewport().get_texture().get_image().save_png(out)
		print("saved ", out)
		get_tree().quit()
