class_name SaveManager
extends Node
## Save games in user://saves/*.json (one file per save, versioned).
##   - autosave every N minutes (Settings "autosave_minutes", default 5) and after each
##     delivery, into 3 rotating slots; skipped while the truck is crashing, airborne or tipped
##   - manual saves (Esc menu, or F5 = quick save)
##   - on start the newest save is loaded ("Continue")
## A save is a snapshot taken on the main thread; the file is written on a worker thread to a
## temporary file and then renamed, so a crash mid-write never corrupts an existing save.
## Only active when the main scene runs as the game (not inside tests), unless forced.

signal message(text: String)

var dir := "user://saves"
const FORMAT := 1                # bump when the layout changes; add a step to _migrate()
const AUTO_SLOTS := 3

var main: Node3D
var enabled := true
var _timer := 0.0
var _calm := 0.0                 # seconds the truck has been driving normally
var _writing := false


func _ready() -> void:
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(dir))
	if main.jobs:
		main.jobs.saved.connect(func() -> void: autosave())


func _physics_process(delta: float) -> void:
	if not enabled or main.truck == null:
		return
	var t: Truck = main.truck
	var ok := t.global_basis.y.y > 0.95 and t.last_impact <= 0.0 and t.linear_velocity.y > -2.0
	_calm = _calm + delta if ok else 0.0
	t.last_impact = 0.0
	_timer += delta
	var every := float(Settings.get_value("autosave_minutes", 5)) * 60.0
	if every > 0.0 and _timer >= every and _calm > 3.0:
		autosave()


func _unhandled_input(event: InputEvent) -> void:
	if enabled and event is InputEventKey and event.pressed and not event.echo \
			and (event as InputEventKey).physical_keycode == KEY_F5:
		save_manual("Quick save")
		get_viewport().set_input_as_handled()


# --- saving -------------------------------------------------------------------

func autosave() -> void:
	if not enabled or main.truck == null or main.truck.global_basis.y.y < 0.9:
		return
	_timer = 0.0
	# rotate: overwrite the oldest of the auto slots
	var slot := 1
	var oldest := INF
	for k in range(1, AUTO_SLOTS + 1):
		var info := read_info("auto_%d" % k)
		var tm: float = info.get("time", 0.0)
		if tm < oldest:
			oldest = tm
			slot = k
	_write("auto_%d" % slot, snapshot("Autosave", "auto"), false)


func save_manual(label: String) -> String:
	var id := "manual_%d" % int(Time.get_unix_time_from_system())
	_write(id, snapshot(label, "manual"), true)
	return id


## Everything needed to continue: truck, career, job, GPS.
func snapshot(label: String, kind: String) -> Dictionary:
	var t: Truck = main.truck
	var d := {"format": FORMAT, "game_version": BugReporter._git_version(),
		"name": label, "kind": kind, "time": Time.get_unix_time_from_system(),
		"date": Time.get_datetime_string_from_system(false, true)}
	if main.map:
		var g: Array = (main.map as MapStreamer).local_to_grid_precise(t.global_position)
		d.map = main.map.pack.manifest.get("name", "")
		var b := t.global_basis
		d.truck = {"grid": [g[0], g[1], t.global_position.y],
			"heading": [b.z.x, b.z.z], "gear": t.drivetrain.gear, "engine_on": t.drivetrain.running,
			"limiter": t.limiter_on, "damage": t.damage.to_dict(), "fuel": t.fuel}
		d.where = _where(g[0], g[1])
	if main.jobs:
		d.career = main.jobs.career_to_dict()
		d.job = main.jobs.job_to_dict()
	if main.nav and main.nav.has_route() and (main.jobs == null or main.jobs.state == JobManager.State.IDLE):
		d.gps = {"e": main.nav.dest_e, "n": main.nav.dest_n, "name": main.nav.dest_name, "stops": main.nav.stops.duplicate(true)}
	return d


func _where(e: float, n: float) -> String:
	if main.jobs == null:
		return ""
	var best := ""
	var bd := INF
	for c in main.jobs.companies:
		var dd := Vector2(float(c.e) - e, float(c.n) - n).length()
		if dd < bd:
			bd = dd
			best = c.name
	return ("at " if bd < 300.0 else "near ") + best if best != "" else ""


func _write(id: String, data: Dictionary, announce: bool) -> void:
	if _writing:
		return
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(dir))
	_writing = true
	var text := JSON.stringify(data, "  ")
	var final := ProjectSettings.globalize_path(dir.path_join(id + ".json"))
	WorkerThreadPool.add_task(func() -> void:
		var tmp := final + ".tmp"
		var f := FileAccess.open(tmp, FileAccess.WRITE)
		var ok := f != null
		if f:
			f.store_string(text)
			f.close()
			if FileAccess.file_exists(final):
				DirAccess.remove_absolute(final)
			ok = DirAccess.rename_absolute(tmp, final) == OK
		_done.call_deferred(data.name, ok, announce))


func _done(label: String, ok: bool, announce: bool) -> void:
	_writing = false
	if not ok:
		message.emit("Saving failed")
	elif announce:
		message.emit("Saved: %s" % label)


# --- listing / loading ----------------------------------------------------------

## [{id, name, kind, time, date, money, where}] newest first.
func list_saves() -> Array:
	var out := []
	var da := DirAccess.open(dir)
	if da == null:
		return out
	for f in da.get_files():
		if not f.ends_with(".json"):
			continue
		var info := read_info(f.get_basename())
		if not info.is_empty():
			out.append(info)
	out.sort_custom(func(a, b) -> bool: return float(a.time) > float(b.time))
	return out


func read_info(id: String) -> Dictionary:
	var d := _read(id)
	if d.is_empty():
		return {}
	return {"id": id, "name": d.get("name", id), "kind": d.get("kind", ""), "time": float(d.get("time", 0.0)),
		"date": d.get("date", ""), "money": int(d.get("career", {}).get("money", 0)), "where": d.get("where", ""),
		"format": int(d.get("format", 0))}


func _read(id: String) -> Dictionary:
	var p := dir.path_join(id + ".json")
	if not FileAccess.file_exists(p):
		return {}
	var d: Variant = JSON.parse_string(FileAccess.get_file_as_string(p))
	return d if d is Dictionary else {}


func delete(id: String) -> void:
	DirAccess.remove_absolute(ProjectSettings.globalize_path(dir.path_join(id + ".json")))


## Saves from older versions are upgraded here step by step; newer ones are refused.
static func _migrate(d: Dictionary) -> Dictionary:
	var f := int(d.get("format", 0))
	if f > FORMAT:
		return {}
	# (no older formats yet)
	d.format = FORMAT
	return d


func load_newest() -> bool:
	var saves := list_saves()
	return not saves.is_empty() and load_save(saves[0].id)


func load_save(id: String) -> bool:
	var d := _migrate(_read(id))
	if d.is_empty():
		message.emit("This save is from a newer version of the game.")
		return false
	if main.jobs and d.has("career"):
		main.jobs.career_from_dict(d.career)
	var t: Truck = main.truck
	if main.map and d.has("truck"):
		var tr: Dictionary = d.truck
		var g: Array = tr.grid
		main.map.recentre(float(g[0]), float(g[1]))
		var hd: Array = tr.get("heading", [0.0, 1.0])
		var fwd := Vector3(float(hd[0]), 0.0, float(hd[1])).normalized()
		if fwd.length() < 0.5:
			fwd = Vector3.FORWARD
		t.global_transform = Transform3D(Basis.looking_at(-fwd, Vector3.UP),
			main.map.grid_to_local(float(g[0]), float(g[1]), float(g[2]) + 0.3))
		t.linear_velocity = Vector3.ZERO
		t.angular_velocity = Vector3.ZERO
		t.reset_physics_interpolation()
		main.map.load_around_now()
		t.drivetrain.gear = int(tr.get("gear", 1))
		t.drivetrain.running = bool(tr.get("engine_on", true))
		t.limiter_on = bool(tr.get("limiter", true))
		t.fuel = float(tr.get("fuel", Truck.FUEL_CAPACITY))
		t.damage.from_dict(tr.get("damage", {}))
		t.damage.update_meshes()
	if main.jobs:
		main.jobs.job_from_dict(d.get("job", {}))
	if main.nav and d.has("gps") and (main.jobs == null or main.jobs.state == JobManager.State.IDLE):
		main.nav.plan(float(d.gps.e), float(d.gps.n), str(d.gps.name), d.gps.get("stops", []))
	_timer = 0.0
	message.emit("Loaded: %s" % d.get("name", id))
	return true


## New game: no money, no job, truck at the map's spawn.
func new_game() -> void:
	if main.jobs:
		main.jobs.career_from_dict({})
		main.jobs.job_from_dict({})
	var t: Truck = main.truck
	if main.map:
		var sp: Dictionary = main.map.pack.manifest.spawn
		main.map.recentre(float(sp.e), float(sp.n))
	t.global_transform = main.world.spawn_transform()
	t.linear_velocity = Vector3.ZERO
	t.angular_velocity = Vector3.ZERO
	t.reset_physics_interpolation()
	t.damage.repair()
	t.damage.update_meshes()
	t.drivetrain.running = true
	t.fuel = Truck.FUEL_CAPACITY
	if main.map:
		main.map.load_around_now()
	if main.nav:
		main.nav.clear()
	message.emit("New game")
