extends Node3D
## Entry point: builds the test world, spawns the truck, camera and HUD.

var world: TestWorld
var truck: Truck
var cam: TruckCamera
var hud: Hud


func _ready() -> void:
	world = TestWorld.new()
	world.name = "World"
	add_child(world)

	truck = Truck.new()
	truck.name = "Truck"
	add_child(truck)
	truck.global_transform = world.spawn_transform()
	truck.reset_physics_interpolation()

	cam = TruckCamera.new()
	cam.name = "Camera"
	cam.target = truck
	add_child(cam)
	cam.make_current()

	hud = Hud.new()
	hud.truck = truck
	hud.camera = cam
	add_child(hud)


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("reset_truck"):
		truck.reset_upright()
	elif event.is_action_pressed("ui_cancel"):
		get_tree().quit()
