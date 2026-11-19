extends Node
## Headless map test: drive straight from the spawn for 70 s, logging streaming,
## origin shifts and ground contact.  godot --headless --path . --fixed-fps 60 res://tests/map_drive_test.tscn
var main: Node3D
var t := 0.0
var _next := 0.0
var shifts := 0
func _ready() -> void:
	var t0 := Time.get_ticks_msec()
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	print("startup %d ms, tiles %d" % [Time.get_ticks_msec() - t0, main.map.loaded_count() if main.map else -1])
	if main.map:
		main.map.origin_shifted.connect(func(d): shifts += 1; print("  origin shift ", d))
func _physics_process(delta: float) -> void:
	t += delta
	var tr: Truck = main.truck
	Input.action_press("throttle")
	if t >= _next:
		_next += 5.0
		var rd: Array = main.map.local_to_grid_precise(tr.global_position) if main.map else [0, 0]
		print("t=%4.0f %5.1f km/h y=%.2f up=%.3f E/N %.0f,%.0f tiles=%d pending=%d" % [t, tr.speed_kmh, tr.global_position.y, tr.global_basis.y.y, rd[0], rd[1], main.map.loaded_count(), main.map.pending_count()])
	if t > 70.0:
		print("DONE shifts=%d" % shifts)
		get_tree().quit()
