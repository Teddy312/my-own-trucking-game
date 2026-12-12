extends CanvasLayer
## In-game bug reporter (autoload "BugReporter").
##
##   B        pause the game, take a screenshot and open the report form
##   Shift+B  teleport the truck to the state saved in the newest report
##   Ctrl+G   open Street View at this spot (Ctrl+Shift+G: aerial photo); see street_view.gd
##
## Each report is a folder in <project>/bug_reports/<timestamp>/ containing:
##   report.md       description, context, system info, recent errors
##   screenshot.png  the frame when B was pressed (without the form)
##   state.json      exact truck/camera state, for replaying with Shift+B
##   telemetry.csv   the last 60 s of driving data (10 samples/s)
##   log.txt         the last 400 engine/script log lines, incl. backtraces

const CATEGORIES := ["Driving / physics", "Graphics / visuals", "Camera", "Map / world", "UI / HUD", "Error / crash", "Performance", "Other"]
const TELEMETRY_INTERVAL := 0.1
const TELEMETRY_SECONDS := 60.0
const LOG_LINES := 400

var _logger: CaptureLogger
var _telemetry: Array[String] = []
var _telemetry_timer := 0.0
var _time := 0.0

var _panel: PanelContainer
var _category: OptionButton
var _text: TextEdit
var _status: Label
var _toast: Label
var _toast_time := 0.0
var _pending_shot: Image
var _pending_state: Dictionary
var _was_paused := false


# --- log capture -------------------------------------------------------------

class CaptureLogger extends Logger:
	var lines: PackedStringArray = []
	var error_count := 0
	var new_errors := 0
	var _mutex := Mutex.new()

	func _log_message(message: String, error: bool) -> void:
		_add(("[stderr] " if error else "") + message.strip_edges(false, true))

	func _log_error(function: String, file: String, line: int, code: String, rationale: String,
			_editor_notify: bool, error_type: int, script_backtraces: Array[ScriptBacktrace]) -> void:
		var kind: String = ["ERROR", "WARNING", "SCRIPT ERROR", "SHADER ERROR"][clampi(error_type, 0, 3)]
		var msg := "%s: %s\n    at %s (%s:%d)" % [kind, rationale if rationale != "" else code, function, file, line]
		for bt in script_backtraces:
			if not bt.is_empty():
				msg += "\n" + bt.format(4)
		_mutex.lock()
		if error_type != 1:
			error_count += 1
			new_errors += 1
		_mutex.unlock()
		_add(msg)

	func _add(s: String) -> void:
		var stamp := Time.get_time_string_from_system()
		_mutex.lock()
		lines.append("[%s] %s" % [stamp, s])
		if lines.size() > LOG_LINES:
			lines = lines.slice(lines.size() - LOG_LINES)
		_mutex.unlock()

	func snapshot() -> PackedStringArray:
		_mutex.lock()
		var copy := lines.duplicate()
		_mutex.unlock()
		return copy

	func errors_only() -> PackedStringArray:
		var out: PackedStringArray = []
		for l in snapshot():
			if l.contains("ERROR:"):
				out.append(l)
		return out

	func take_new_errors() -> int:
		_mutex.lock()
		var n := new_errors
		new_errors = 0
		_mutex.unlock()
		return n


# --- setup ---------------------------------------------------------------------

func _init() -> void:
	_logger = CaptureLogger.new()
	OS.add_logger(_logger)


func _ready() -> void:
	layer = 100
	process_mode = Node.PROCESS_MODE_ALWAYS
	_build_ui()


func _exit_tree() -> void:
	OS.remove_logger(_logger)


func _process(delta: float) -> void:
	var n := _logger.take_new_errors()
	if n > 0:
		_show_toast("⚠ %d error%s logged. Press B to report" % [n, "s" if n > 1 else ""], 4.0)
	if _toast_time > 0.0:
		_toast_time -= delta
		_toast.modulate.a = clampf(_toast_time, 0.0, 1.0)
		_toast.visible = _toast_time > 0.0


func _physics_process(delta: float) -> void:
	if get_tree().paused:
		return
	_time += delta
	_telemetry_timer += delta
	if _telemetry_timer < TELEMETRY_INTERVAL:
		return
	_telemetry_timer = 0.0
	var truck := _truck()
	if truck == null:
		return
	var p := truck.global_position
	var dt: Drivetrain = truck.drivetrain
	_telemetry.append("%.2f,%.2f,%.2f,%.2f,%.1f,%s,%d,%.2f,%.2f,%.3f,%.3f,%.1f,%.2f,%.2f,%d" % [
		_time, p.x, p.y, p.z, truck.speed_kmh, dt.gear_label(), roundi(dt.rpm),
		truck.throttle_input, truck.brake_input, truck.steer_angle, truck.global_basis.y.y,
		Engine.get_frames_per_second(), truck.clutch_input, dt.clutch_engagement, 1 if dt.running else 0])
	var max_rows := int(TELEMETRY_SECONDS / TELEMETRY_INTERVAL)
	if _telemetry.size() > max_rows:
		_telemetry = _telemetry.slice(_telemetry.size() - max_rows)


func _input(event: InputEvent) -> void:
	if _panel.visible:
		if event is InputEventKey and event.pressed and not event.echo:
			var k := event as InputEventKey
			if k.keycode == KEY_ESCAPE:
				_close()
				get_viewport().set_input_as_handled()
			elif k.keycode == KEY_ENTER and k.ctrl_pressed:
				_save()
				get_viewport().set_input_as_handled()
		return
	# Ctrl+Shift+G before Ctrl+G (exact match keeps them apart).
	if StreetView.enabled() and event.is_action_pressed("aerial_view", false, true):
		open_real_world(StreetView.AERIAL)
		get_viewport().set_input_as_handled()
		return
	if StreetView.enabled() and event.is_action_pressed("street_view", false, true):
		open_real_world(StreetView.STREET_VIEW)
		get_viewport().set_input_as_handled()
		return
	# Shift+B (replay) first: plain B also matches while Shift is held.
	if event.is_action_pressed("bug_replay", false, true):
		_replay_latest()
		get_viewport().set_input_as_handled()
	elif event.is_action_pressed("bug_report", false, true):
		_open()
		get_viewport().set_input_as_handled()


# --- real world (Street View) --------------------------------------------------------

## Where the real-world links point: the map screen's centre while it is open, else the truck;
## facing the way the current camera looks. {} when there is no map / truck.
func real_world_spot() -> Dictionary:
	var cam := get_viewport().get_camera_3d()
	var view := StreetView.camera_view(cam)
	if cam is TruckCamera and (cam as TruckCamera).mode != TruckCamera.Mode.CAB:
		view.pitch = 0.0              # chase / top cameras look down at the truck: look along the road instead
	var ms := get_tree().get_first_node_in_group("map_screen")
	if ms and ms.get("is_open") and ms.has_method("focus_grid"):
		var fg: Array = ms.focus_grid()
		if not fg.is_empty():
			return {"e": float(fg[0]), "n": float(fg[1]), "heading": view.heading, "pitch": 0.0, "fov": 90.0}
	var map := _map()
	var truck := _truck()
	if map == null or truck == null:
		return {}
	var g := map.local_to_grid_precise(truck.global_position)
	return {"e": float(g[0]), "n": float(g[1]), "heading": view.heading, "pitch": view.pitch, "fov": view.fov}


func open_real_world(kind: String) -> String:
	var s := real_world_spot()
	if s.is_empty():
		_show_toast("No map position here", 2.5)
		return ""
	var url := StreetView.open(kind, s.e, s.n, s.heading, s.pitch, s.fov)
	_show_toast("Opened %s in your browser" % ("Street View" if kind == StreetView.STREET_VIEW else "the aerial photo"), 2.5)
	return url


# --- report flow -----------------------------------------------------------------

func _open() -> void:
	# Capture before the form is drawn.
	_pending_shot = null
	if DisplayServer.get_name() != "headless":
		_pending_shot = get_viewport().get_texture().get_image()
	_pending_state = _collect_state()
	_was_paused = get_tree().paused
	get_tree().paused = true
	_text.text = ""
	_status.text = "Game paused. Ctrl+Enter to save, Esc to cancel."
	_panel.visible = true
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	_text.grab_focus()


func _close() -> void:
	_panel.visible = false
	get_tree().paused = _was_paused


func _save() -> void:
	var desc := _text.text.strip_edges()
	if desc.is_empty():
		_status.text = "Please describe what happened first."
		return
	var stamp := Time.get_datetime_string_from_system().replace(":", "-").replace("T", "_")
	var dir := reports_dir().path_join(stamp)
	DirAccess.make_dir_recursive_absolute(dir)
	# Keep Godot from importing report files (it turns .csv into translations).
	if not FileAccess.file_exists(reports_dir().path_join(".gdignore")):
		_write(reports_dir().path_join(".gdignore"), "")

	if _pending_shot:
		_pending_shot.save_png(dir.path_join("screenshot.png"))
	_write(dir.path_join("state.json"), JSON.stringify(_pending_state, "  "))
	_write(dir.path_join("telemetry.csv"),
		"time,x,y,z,speed_kmh,gear,rpm,throttle,brake,steer,up_y,fps,clutch_pedal,clutch_engaged,engine_on\n" + "\n".join(_telemetry) + "\n")
	_write(dir.path_join("log.txt"), "\n".join(_logger.snapshot()) + "\n")
	_write(dir.path_join("report.md"), _report_markdown(stamp, desc))

	_close()
	_show_toast("✓ Bug report saved: bug_reports/%s" % stamp, 5.0)
	print("Bug report saved to ", dir)


func _report_markdown(stamp: String, desc: String) -> String:
	var s := _pending_state
	var t: Dictionary = s.get("truck", {})
	var md := "# Bug report %s\n\n" % stamp
	md += "**Category:** %s\n\n" % CATEGORIES[_category.selected]
	md += "## What happened\n\n%s\n\n" % desc
	md += "## Context\n\n"
	md += "- Version: `%s`\n" % s.get("version", "?")
	md += "- Scene: `%s`\n" % s.get("scene", "?")
	if not t.is_empty():
		md += "- Truck position: local %s, heading %.0f°%s\n" % [str(t.position), t.heading_deg,
			(", grid E/N %s" % str(t.grid)) if t.has("grid") else ""]
		md += "- Speed %.1f km/h, gear %s, %d rpm, limiter %s\n" % [t.speed_kmh, t.gear, t.rpm, "on" if t.limiter_on else "off"]
		if t.has("gearbox"):
			md += "- Gearbox %s (%s), controller %s, engine %s, damage %s\n" % [t.gearbox, t.h_layout, t.controller,
				"on" if t.engine_on else "off", str(t.damage.get("cab", 0.0)).pad_decimals(2)]
		md += "- Inputs: throttle %.2f, brake %.2f, steer %.3f, upright %.3f\n" % [t.throttle, t.brake, t.steering, t.up_y]
	md += "- Camera: %s\n" % s.get("camera", "?")
	var rw: Dictionary = s.get("real_world", {})
	if not rw.is_empty():
		md += "- Real world (%.6f, %.6f, facing %.0f°): [Street View](%s) · [aerial photo](%s) · [Mapillary](%s)\n" % [
			rw.lat, rw.lon, rw.heading_true, rw[StreetView.STREET_VIEW], rw[StreetView.AERIAL], rw[StreetView.MAPILLARY]]
	md += "- Play time: %.1f s\n" % _time
	var perf: Dictionary = s.get("performance", {})
	md += "- FPS %s, frame %.1f ms, physics %.1f ms, %s draw calls, %s objects, %.0f MB\n\n" % [
		perf.get("fps"), perf.get("frame_ms"), perf.get("physics_ms"), perf.get("draw_calls"), perf.get("objects"), perf.get("memory_mb")]
	md += "## System\n\n"
	for k in s.get("system", {}):
		md += "- %s: %s\n" % [k, s.system[k]]
	var errs := _logger.errors_only()
	md += "\n## Errors this session (%d)\n\n" % _logger.error_count
	if errs.is_empty():
		md += "None.\n"
	else:
		md += "```\n" + "\n".join(errs.slice(maxi(0, errs.size() - 15))) + "\n```\n"
	md += "\nFiles: screenshot.png, state.json (Shift+B replays it), telemetry.csv, log.txt\n"
	return md


func _collect_state() -> Dictionary:
	var d := {
		"version": _git_version(),
		"scene": get_tree().current_scene.scene_file_path if get_tree().current_scene else "",
		"timestamp": Time.get_datetime_string_from_system(),
		"camera": "none",
		"performance": {
			"fps": Engine.get_frames_per_second(),
			"frame_ms": Performance.get_monitor(Performance.TIME_PROCESS) * 1000.0,
			"physics_ms": Performance.get_monitor(Performance.TIME_PHYSICS_PROCESS) * 1000.0,
			"draw_calls": Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME),
			"objects": Performance.get_monitor(Performance.RENDER_TOTAL_OBJECTS_IN_FRAME),
			"memory_mb": Performance.get_monitor(Performance.MEMORY_STATIC) / 1048576.0,
		},
		"system": {
			"OS": "%s %s" % [OS.get_name(), OS.get_version()],
			"CPU": "%s (%d threads)" % [OS.get_processor_name(), OS.get_processor_count()],
			"GPU": "%s (%s)" % [RenderingServer.get_video_adapter_name(), RenderingServer.get_video_adapter_vendor()],
			"Graphics API": RenderingServer.get_video_adapter_api_version(),
			"Renderer": ProjectSettings.get_setting("rendering/renderer/rendering_method", "?"),
			"Godot": Engine.get_version_info().string,
			"Window": str(get_viewport().get_visible_rect().size),
		},
	}
	var cam := get_viewport().get_camera_3d()
	if cam is TruckCamera:
		var tc := cam as TruckCamera
		d.camera = "%s (orbit yaw %.2f, pitch %.2f, distance %.1f)" % [TruckCamera.Mode.keys()[tc.mode], tc.orbit_yaw, tc.orbit_pitch, tc.distance]
	var truck := _truck()
	if truck:
		var fwd := truck.global_basis.z
		d.truck = {
			"position": _v3(truck.global_position),
			"basis": [_v3(truck.global_basis.x), _v3(truck.global_basis.y), _v3(truck.global_basis.z)],
			"linear_velocity": _v3(truck.linear_velocity),
			"angular_velocity": _v3(truck.angular_velocity),
			"heading_deg": fposmod(rad_to_deg(atan2(fwd.x, -fwd.z)), 360.0),   # compass bearing, 0 = north
			"speed_kmh": truck.speed_kmh,
			"gear": truck.drivetrain.gear_label(),
			"rpm": truck.drivetrain.rpm,
			"reverse": truck.drivetrain.reverse,
			"gearbox": truck.drivetrain.mode_name(),
			"h_layout": truck.drivetrain.h_layout,
			"controller": Settings.get_value("controller", "keyboard"),
			"engine_on": truck.drivetrain.running,
			"damage": truck.damage.to_dict(),
			"limiter_on": truck.limiter_on,
			"throttle": truck.throttle_input,
			"brake": truck.brake_input,
			"steering": truck.steer_angle,
			"up_y": truck.global_basis.y.y,
		}
		var map := _map()
		if map:
			var g := map.local_to_grid_precise(truck.global_position)
			d.truck.grid = [snappedf(g[0], 0.01), snappedf(g[1], 0.01), snappedf(truck.global_position.y, 0.01)]
			d.truck.crs = "etrs89-tm5.5"
	var spot := real_world_spot()
	if not spot.is_empty():
		d.real_world = StreetView.urls(spot.e, spot.n, spot.heading, spot.pitch, spot.fov)
	return d


func _replay_latest() -> void:
	var truck := _truck()
	var latest := _latest_report_dir()
	if truck == null or latest == "":
		_show_toast("No bug report to replay", 3.0)
		return
	var data = JSON.parse_string(FileAccess.get_file_as_string(latest.path_join("state.json")))
	if not (data is Dictionary) or not data.has("truck"):
		_show_toast("Report has no truck state", 3.0)
		return
	var t: Dictionary = data.truck
	var b: Array = t.basis
	var pos := _to_v3(t.position)
	var map := _map()
	if map and t.has("grid"):
		pos = map.grid_to_local(float(t.grid[0]), float(t.grid[1]), float(t.grid[2]))
	elif map and t.has("rd"):
		_show_toast("Report is from before the map grid change (RD); can't replay it", 4.0)
		return
	truck.global_transform = Transform3D(Basis(_to_v3(b[0]), _to_v3(b[1]), _to_v3(b[2])), pos)
	if map:
		map.load_around_now()
	truck.linear_velocity = _to_v3(t.linear_velocity)
	truck.angular_velocity = _to_v3(t.angular_velocity)
	truck.limiter_on = t.limiter_on
	truck.drivetrain.reverse = t.reverse
	if not t.reverse:
		truck.drivetrain.gear = String(t.gear).to_int()
	truck.drivetrain.running = t.get("engine_on", true)
	if t.has("damage"):
		truck.damage.from_dict(t.damage)
		truck.damage.update_meshes()
	truck.reset_physics_interpolation()
	_show_toast("Replayed state from %s" % latest.get_file(), 3.0)


# --- helpers -----------------------------------------------------------------------

static func reports_dir() -> String:
	if OS.has_feature("editor"):
		return ProjectSettings.globalize_path("res://bug_reports")
	return OS.get_executable_path().get_base_dir().path_join("bug_reports")


func _latest_report_dir() -> String:
	var base := reports_dir()
	if not DirAccess.dir_exists_absolute(base):
		return ""
	var dirs := DirAccess.get_directories_at(base)
	if dirs.is_empty():
		return ""
	var sorted := Array(dirs)
	sorted.sort()
	return base.path_join(sorted[-1])


func _map() -> MapStreamer:
	return get_tree().get_first_node_in_group("map_streamer") as MapStreamer


func _truck() -> Truck:
	return get_tree().get_first_node_in_group("player_truck") as Truck


func _git_version() -> String:
	var root := ProjectSettings.globalize_path("res://")
	var head := FileAccess.get_file_as_string(root.path_join(".git/HEAD")).strip_edges()
	if head.is_empty():
		return "unknown (not a git checkout)"
	if head.begins_with("ref: "):
		var ref := head.substr(5)
		var sha := FileAccess.get_file_as_string(root.path_join(".git").path_join(ref)).strip_edges()
		if sha.is_empty():  # packed refs
			for line in FileAccess.get_file_as_string(root.path_join(".git/packed-refs")).split("\n"):
				if line.ends_with(" " + ref):
					sha = line.get_slice(" ", 0)
		return "%s @ %s" % [sha.left(8), ref.get_file()]
	return head.left(8)


func _write(path: String, text: String) -> void:
	var f := FileAccess.open(path, FileAccess.WRITE)
	if f:
		f.store_string(text)


func _v3(v: Vector3) -> Array:
	return [snappedf(v.x, 0.0001), snappedf(v.y, 0.0001), snappedf(v.z, 0.0001)]


func _to_v3(a: Array) -> Vector3:
	return Vector3(a[0], a[1], a[2])


func _show_toast(text: String, seconds: float) -> void:
	_toast.text = text
	_toast_time = seconds
	_toast.visible = true


func _build_ui() -> void:
	_toast = Label.new()
	_toast.set_anchors_preset(Control.PRESET_CENTER_TOP)
	_toast.offset_top = 16.0
	_toast.grow_horizontal = Control.GROW_DIRECTION_BOTH
	_toast.add_theme_font_size_override("font_size", 18)
	_toast.add_theme_color_override("font_shadow_color", Color(0, 0, 0, 0.9))
	_toast.add_theme_constant_override("shadow_offset_x", 1)
	_toast.add_theme_constant_override("shadow_offset_y", 1)
	_toast.visible = false
	add_child(_toast)

	_panel = PanelContainer.new()
	_panel.set_anchors_preset(Control.PRESET_CENTER)
	_panel.grow_horizontal = Control.GROW_DIRECTION_BOTH
	_panel.grow_vertical = Control.GROW_DIRECTION_BOTH
	_panel.custom_minimum_size = Vector2(560, 320)
	var style := StyleBoxFlat.new()
	style.bg_color = Color(0.07, 0.08, 0.10, 0.95)
	style.set_corner_radius_all(10)
	style.set_content_margin_all(18)
	_panel.add_theme_stylebox_override("panel", style)
	_panel.visible = false
	add_child(_panel)

	var v := VBoxContainer.new()
	v.add_theme_constant_override("separation", 10)
	_panel.add_child(v)
	var title := Label.new()
	title.text = "Report a bug"
	title.add_theme_font_size_override("font_size", 24)
	v.add_child(title)
	_category = OptionButton.new()
	for c in CATEGORIES:
		_category.add_item(c)
	v.add_child(_category)
	_text = TextEdit.new()
	_text.placeholder_text = "What happened? What did you expect instead?\n(e.g. \"Truck bounced into the air when driving onto the bridge at 60 km/h\")"
	_text.custom_minimum_size = Vector2(0, 150)
	_text.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	v.add_child(_text)
	var h := HBoxContainer.new()
	v.add_child(h)
	_status = Label.new()
	_status.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_status.add_theme_color_override("font_color", Color(0.7, 0.72, 0.75))
	h.add_child(_status)
	var cancel := Button.new()
	cancel.text = "Cancel"
	cancel.pressed.connect(_close)
	h.add_child(cancel)
	var save := Button.new()
	save.text = "Save report"
	save.pressed.connect(_save)
	h.add_child(save)
