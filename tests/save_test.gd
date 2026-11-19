extends Node
## Save games: manual save, new game, load (truck, money, damage, job + coupled trailer),
## autosave rotation, newer-format refusal. Uses user://saves_test.
##   godot --headless --path . --fixed-fps 60 res://tests/save_test.tscn
var main: Node3D
var saves: SaveManager
var f := 0
var fails: Array[String] = []
var _id := ""
var _pos := Vector2.ZERO
var _step := 0
var _t := 0.0


func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	saves = main.saves
	saves.dir = "user://saves_test"
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(saves.dir))
	for s in saves.list_saves():
		saves.delete(s.id)
	saves.enabled = true


func _check(ok: bool, what: String) -> void:
	print("   %s %s" % ["ok  " if ok else "FAIL", what])
	if not ok:
		fails.append(what)


func _physics_process(delta: float) -> void:
	_t += delta
	var jobs: JobManager = main.jobs
	var truck: Truck = main.truck
	match _step:
		0:
			if _t > 1.0:
				jobs._rng.seed = 3
				jobs.make_offers()
				jobs.accept(0, true)
				jobs.money = 1234
				truck.damage.hit(Vector3(0.9, 1.8, 3.1), Vector3(0, 0, -1), 6.0)
				truck.damage.update_meshes()
				_step = 1
				_t = 0.0
		1:
			if _t > 3.0:
				var g: Array = main.map.local_to_grid_precise(truck.global_position)
				_pos = Vector2(g[0], g[1])
				_id = saves.save_manual("test save")
				_step = 2
				_t = 0.0
		2:
			if _t > 1.0:
				_check(saves.list_saves().size() == 1, "manual save written")
				saves.new_game()
				_check(jobs.money == 0 and jobs.state == JobManager.State.IDLE and jobs.trailer == null, "new game resets money and job")
				_step = 3
				_t = 0.0
		3:
			if _t > 2.0:
				_check(saves.load_save(_id), "load returns ok")
				_step = 4
				_t = 0.0
		4:
			if _t > 3.0:
				var g: Array = main.map.local_to_grid_precise(truck.global_position)
				var d := Vector2(g[0], g[1]).distance_to(_pos)
				_check(d < 2.0, "truck back where it was saved (%.2f m)" % d)
				_check(jobs.money == 1234, "money restored (%d)" % jobs.money)
				_check(truck.damage.total() > 0.0, "damage restored")
				_check(jobs.state == JobManager.State.TO_DELIVERY and jobs.trailer != null, "job and coupled trailer restored")
				_check(truck.global_basis.y.y > 0.98 and jobs.trailer.global_basis.y.y > 0.98, "truck and trailer upright after loading")
				for k in 4:
					saves._writing = false
					saves.autosave()
					OS.delay_msec(300)
				_step = 5
				_t = 0.0
		5:
			if _t > 1.0:
				var autos := saves.list_saves().filter(func(s): return s.kind == "auto")
				_check(autos.size() == 3, "3 rotating autosave slots (%d)" % autos.size())
				_check(saves.list_saves()[0].time >= saves.list_saves()[-1].time, "list is newest first")
				var fa := FileAccess.open(ProjectSettings.globalize_path(saves.dir.path_join("future.json")), FileAccess.WRITE)
				fa.store_string(JSON.stringify({"format": 99, "name": "future", "time": 1}))
				fa.close()
				_check(not saves.load_save("future"), "refuses a save from a newer version")
				for s in saves.list_saves():
					saves.delete(s.id)
				print("RESULT ok" if fails.is_empty() else "RESULT FAIL " + "; ".join(fails))
				get_tree().quit(0 if fails.is_empty() else 1)
