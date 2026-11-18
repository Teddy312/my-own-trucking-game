extends Node3D
## Entry point: builds the world (real map if map_data exists, else the test
## polder), spawns the truck, camera and HUD.
## Run with "-- --test-world" to force the test polder.

var world: Node3D
var map: MapStreamer
var truck: Truck
var cam: TruckCamera
var hud: Hud


func _ready() -> void:
	var force_test := OS.get_cmdline_user_args().has("--test-world")
	var pack: MapPack = null
	if not force_test and MapWorld.available():
		pack = MapPack.open(MapWorld.manifest_path())
	if pack:
		world = MapWorld.new(pack)
	else:
		if not force_test:
			print("No map data in res://map_data, using the test polder.")
		world = TestWorld.new()
	world.name = "World"
	add_child(world)

	truck = Truck.new()
	truck.name = "Truck"
	add_child(truck)
	truck.global_transform = world.spawn_transform()
	truck.reset_physics_interpolation()

	if world is MapWorld:
		map = (world as MapWorld).streamer
		map.target = truck
		map.origin_shifted.connect(truck.shift_origin)
		map.load_around_now()

	cam = TruckCamera.new()
	cam.name = "Camera"
	cam.target = truck
	add_child(cam)
	cam.make_current()

	hud = Hud.new()
	hud.truck = truck
	hud.camera = cam
	hud.map = map
	add_child(hud)


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("reset_truck"):
		truck.reset_upright()
	elif event.is_action_pressed("ui_cancel"):
		get_tree().quit()
