extends Node
## Automated test drive. Run headless:
##   godot --headless --path . --fixed-fps 60 res://tests/drive_test.tscn
## Accelerates, holds the limiter, brakes, then reverses. Prints telemetry.

var main: Node3D
var t := 0.0
var _next_log := 0.0
var _phase := ""


func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)


func _physics_process(delta: float) -> void:
	t += delta
	var truck: Truck = main.truck
	var phase := ""
	_release_all()
	if t < 2.0:
		phase = "settle"
	elif t < 50.0:
		phase = "full throttle"
		Input.action_press("throttle")
	elif t < 62.0:
		phase = "full brake"
		Input.action_press("brake")
	elif t < 66.0:
		phase = "hold brake -> reverse"
		Input.action_press("brake")
	elif t < 70.0:
		phase = "stop"
		Input.action_press("throttle")
	elif t < 90.0:
		phase = "throttle + steer left"
		Input.action_press("throttle", 0.5)
		Input.action_press("steer_left")
	else:
		print("DONE  pos=%s  up.y=%.2f" % [truck.global_position, truck.global_basis.y.y])
		get_tree().quit()
		return
	if phase != _phase:
		print("--- %s" % phase)
		_phase = phase
	if t >= _next_log:
		_next_log += 2.0
		print("t=%5.1f  %6.1f km/h  gear %s  %4d rpm  y=%.2f  up.y=%.3f" % [t, truck.speed_kmh, truck.drivetrain.gear_label(), truck.drivetrain.rpm, truck.global_position.y, truck.global_basis.y.y])


func _release_all() -> void:
	for a in ["throttle", "brake", "steer_left", "steer_right"]:
		Input.action_release(a)
