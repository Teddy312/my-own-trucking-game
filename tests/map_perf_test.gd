extends Node
## Map screen frame times while zooming 3 -> 80 km and back (one step per frame) and while holding
## still at 45 km. Needs a renderer: xvfb-run godot --path . --rendering-driver opengl3 res://tests/map_perf_test.tscn
var main: Node3D
var ms
var frame := 0
var t_last := 0
var times: Array = []
var hold: Array = []
var proc: Array = []

func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	main.process_mode = Node.PROCESS_MODE_PAUSABLE
	add_child(main)

func _process(_d: float) -> void:
	frame += 1
	if frame == 5:
		main.truck.freeze = true
		ms = main.map_screen
		ms.open()
	if frame < 70:
		return
	var now := Time.get_ticks_usec()
	var k := frame - 70
	if k > 0:
		(times if k <= 240 else hold).append(now - t_last)
		if k > 240:
			proc.append(Performance.get_monitor(Performance.TIME_PROCESS) * 1000.0)
	t_last = now
	var hh := 3000.0 * pow(80000.0 / 3000.0, (k if k <= 120 else maxi(0, 240 - k)) / 120.0) if k <= 240 else 45000.0
	ms._want_h = hh
	ms._h = hh
	if k >= 360:
		for arr in [["zoom sweep", times], ["still at 45 km", hold]]:
			var a: Array = arr[1]
			a.sort()
			var avg := 0.0
			for t in a:
				avg += t
			print("PERF %s: avg %.1f ms, p95 %.1f ms" % [arr[0], avg / a.size() / 1000.0, a[int(a.size() * 0.95)] / 1000.0])
		var pa := 0.0
		for v in proc:
			pa += v
		print("PERF still: script/process %.2f ms per frame, draw calls %d, primitives %d" % [pa / proc.size(),
			Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME), Performance.get_monitor(Performance.RENDER_TOTAL_PRIMITIVES_IN_FRAME)])
		get_tree().quit()
