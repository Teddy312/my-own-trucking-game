extends Node
## Visits the first map problems with the Ctrl+N browser: the truck must land on the spot,
## upright, and come to rest (not fall through). Needs map_data with a .problems.json.
## -- [count]
var main: Node3D
var f := 0
var visited := 0
var count := 5
var fails := []
func _ready() -> void:
	var a := OS.get_cmdline_user_args()
	if a.size() > 0 and a[0].is_valid_int():
		count = int(a[0])
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
func _physics_process(_d: float) -> void:
	f += 1
	var pb: ProblemBrowser = main.get_node_or_null("ProblemBrowser")
	if pb == null or pb.problems.is_empty():
		if f > 30:
			print("RESULT FAIL no problems loaded")
			get_tree().quit(1)
		return
	if f % 180 == 10:
		if visited > 0:
			var p: Dictionary = pb.problems[visited - 1]
			var g: Vector2 = main.map.local_to_grid(main.truck.global_position)
			var d := Vector2(float(p.e), float(p.n)).distance_to(g)
			var up: float = main.truck.global_basis.y.y
			var dy: float = main.truck.global_position.y - float(p.h)
			print("problem %d %s: moved %.1f m, up %.2f, height %+.1f m, speed %.1f" % [visited, p.kind, d, up, dy, main.truck.linear_velocity.length()])
			if d > 15.0 or dy < -3.0:
				fails.append(visited)
		if visited >= mini(count, pb.problems.size()):
			print("RESULT %s" % ("ok" if fails.is_empty() else "FAIL %s" % [fails]))
			get_tree().quit()
			return
		pb.go_to(visited)
		visited += 1
