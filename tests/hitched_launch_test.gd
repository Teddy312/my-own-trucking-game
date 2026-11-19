extends Node
## Hitched start at a far-away yard with traffic on: the rig must stay put (bug report
## 2026-11-19 21:05: launched ~1.5 s after the teleport, when traffic refilled).
##   godot --headless --path . --fixed-fps 60 res://tests/hitched_launch_test.tscn [-- company_id]
var main: Node3D
var t := 0.0
var step := 0
var max_v := 0.0
var min_up := 1.0
func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	main.traffic.enabled = not OS.get_cmdline_user_args().has("--no-traffic")
func _physics_process(delta: float) -> void:
	t += delta
	var jobs: JobManager = main.jobs
	var truck: Truck = main.truck
	if step == 0 and t > 3.0:
		var from := "pernis"
		for a in OS.get_cmdline_user_args():
			if not a.begins_with("--"):
				from = a
		jobs.make_offers()
		var k := -1
		for i in jobs.offers.size():
			if str(jobs.offers[i].from) == from:
				k = i
		if k < 0:
			jobs.offers[0].from = from
			k = 0
		jobs.accept(k, true)
		step = 1
		t = 0.0
		return
	if step == 1:
		if t > 0.5:                      # after the teleport has settled
			max_v = maxf(max_v, truck.linear_velocity.length())
		min_up = minf(min_up, truck.global_basis.y.y)
		if jobs.trailer and t > 0.5:
			max_v = maxf(max_v, jobs.trailer.linear_velocity.length())
		if fmod(t, 0.5) < delta:
			print("t=%.1f truck v %.2f y %.2f up %.3f  trailer v %.2f  traffic %d" % [t, truck.linear_velocity.length(), truck.global_position.y, truck.global_basis.y.y, jobs.trailer.linear_velocity.length() if jobs.trailer else -1.0, main.traffic.vehicles.size()])
		if t > 6.0:
			var ok := max_v < 3.0 and min_up > 0.95
			print("RESULT %s max speed %.1f m/s, min up %.3f" % ["ok" if ok else "FAIL", max_v, min_up])
			get_tree().quit(0 if ok else 1)
