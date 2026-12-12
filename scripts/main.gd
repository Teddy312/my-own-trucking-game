extends Node3D
## Entry point: builds the world (real map if map_data exists, else the test
## polder), spawns the truck, camera and HUD.
## Run with "-- --test-world" to force the test polder.

var world: Node3D
var map: MapStreamer
var truck: Truck
var cam: TruckCamera
var hud: Hud
var nav: Navigator
var jobs: JobManager
var saves: SaveManager
var traffic: TrafficManager
var lights: TrafficLights
var matrix: MatrixBoards
var map_screen: MapScreen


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
		var roads: RoadGraph = (world as MapWorld).roads
		if roads:
			nav = Navigator.new(roads, map)
			nav.truck = truck
			add_child(nav)
			map.origin_shifted.connect(func(_d: Vector3) -> void: nav._update_line())
			jobs = JobManager.new(roads, map, nav, (world as MapWorld).pack.manifest.get("yards", []))
			jobs.truck = truck
			add_child(jobs)
			map.origin_shifted.connect(jobs.shift_origin)
			truck.was_reset.connect(jobs.on_truck_reset)
			traffic = TrafficManager.new(roads, map)
			traffic.truck = truck
			traffic.jobs = jobs
			# like saves: only in the real game (tests that want traffic switch it on)
			traffic.enabled = get_tree().current_scene == self or OS.get_cmdline_user_args().has("--traffic")
			add_child(traffic)
			map.origin_shifted.connect(traffic.on_origin_shifted)
			lights = TrafficLights.load_for(MapWorld.MAP_DIR, str((world as MapWorld).pack.manifest.roads), roads, map)
			if lights:
				add_child(lights)
				traffic.lights = lights
			matrix = MatrixBoards.load_for(MapWorld.MAP_DIR, str((world as MapWorld).pack.manifest.roads), map)
			if matrix:
				matrix.traffic = traffic
				matrix.truck = truck
				add_child(matrix)

	cam = TruckCamera.new()
	cam.name = "Camera"
	cam.target = truck
	add_child(cam)
	cam.make_current()

	hud = Hud.new()
	hud.truck = truck
	hud.camera = cam
	hud.map = map
	hud.nav = nav
	hud.jobs = jobs
	if jobs:
		jobs.camera = cam
		jobs.message.connect(hud.show_message)
		jobs.delivered.connect(hud.show_results)
		jobs.prompt.connect(hud.show_prompt)
		jobs.changed.connect(hud.on_jobs_changed)
	add_child(hud)
	truck.notice.connect(hud.show_message)
	if jobs:
		var rt := RouteTester.new()
		rt.name = "RouteTester"
		rt.jobs = jobs
		add_child(rt)
	if map:
		var pb := ProblemBrowser.new()
		pb.name = "ProblemBrowser"
		pb.main = self
		add_child(pb)
	var ruler := DebugRuler.new()
	ruler.name = "DebugRuler"
	ruler.main = self
	add_child(ruler)
	var settings_panel := SettingsPanel.new()
	settings_panel.name = "SettingsPanel"
	add_child(settings_panel)
	if nav:
		nav.arrived.connect(hud.show_arrival)
		nav.stop_reached.connect(func(n: String) -> void: hud.show_message("Stop reached: %s. On to the next one." % n))
	if map and nav:
		map_screen = MapScreen.new()
		map_screen.name = "MapScreen"
		map_screen.main = self
		add_child(map_screen)
		if MapEditor.allowed():
			var editor := MapEditor.new()
			editor.name = "MapEditor"
			editor.main = self
			add_child(editor)

	# Saves: only when this scene is the game itself (tests run main.tscn inside their own scene).
	saves = SaveManager.new()
	saves.name = "Saves"
	saves.main = self
	saves.enabled = map != null and get_tree().current_scene == self and not OS.get_cmdline_user_args().has("--no-saves")
	add_child(saves)
	saves.message.connect(hud.show_message)
	var pause := PauseMenu.new()
	pause.name = "PauseMenu"
	pause.saves = saves
	pause.settings_panel = settings_panel
	add_child(pause)
	if saves.enabled and not OS.get_cmdline_user_args().has("--new-game"):
		saves.load_newest.call_deferred()


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("reset_truck"):
		truck.reset_upright()
	elif event.is_action_pressed("nav_next") and nav:
		nav.next_destination()
