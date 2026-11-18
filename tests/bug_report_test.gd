extends Node
## Headless check of the bug reporter: drive, log an error, save a report, replay it.
var main: Node3D
var t := 0.0
var step := 0
func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
func _physics_process(delta: float) -> void:
	t += delta
	if t < 6.0:
		Input.action_press("throttle")
		return
	Input.action_release("throttle")
	match step:
		0:
			push_error("Test error from bug_report_test")
			var arr := []
			print("deliberate script error next:")
			arr.get(5)  # out of bounds -> engine error
			step = 1
		1:
			BugReporter._open()
			BugReporter._text.text = "Automated test report"
			BugReporter._category.select(0)
			BugReporter._save()
			print("paused after save: ", get_tree().paused)
			main.truck.global_position += Vector3(0, 0, 500)
			step = 2
		2:
			BugReporter._replay_latest()
			print("truck z after replay: %.1f" % main.truck.global_position.z)
			get_tree().quit()
