class_name ProblemBrowser
extends CanvasLayer
## Ctrl+N: jump to the next problem the map builder's checking pass found
## (map_data/<name>.problems.json, written by tools/map/checks.py), then the events of the newest
## test-driving bot run (bot_runs/latest.json) and the newest lane sweep (sweep_runs/latest.json);
## Ctrl+Shift+N goes back.
## Puts the truck on the spot, facing along the road, and shows what is wrong there.
## Errors come first in the file. Any job or trailer is cancelled.
## Ctrl+M marks the current problem as fine: it goes into data/map_patches.json "ignore" (editor runs
## only; the next map build leaves it out of the list).

var main: Node
var problems: Array = []
var index := -1
var _card: PanelContainer
var _label: RichTextLabel
var _hide_at := 0.0


static func problems_path(name := "") -> String:
	return MapWorld.MAP_DIR.path_join((name if name != "" else MapWorld.map_name()) + ".problems.json")


func _ready() -> void:
	layer = 15
	var data = null
	if FileAccess.file_exists(problems_path()):
		data = JSON.parse_string(FileAccess.get_file_as_string(problems_path()))
	if data is Dictionary:
		problems = data.get("problems", [])
	# then the newest test-driving bot run (tests/drive_bot.tscn), if there is one
	if FileAccess.file_exists("res://bot_runs/latest.json"):
		var bot = JSON.parse_string(FileAccess.get_file_as_string("res://bot_runs/latest.json"))
		if bot is Dictionary:
			problems.append_array(bot.get("problems", []))
	# then the newest lane sweep (tests/lane_sweep_test.tscn)
	if FileAccess.file_exists("res://sweep_runs/latest.json"):
		var sw = JSON.parse_string(FileAccess.get_file_as_string("res://sweep_runs/latest.json"))
		if sw is Dictionary:
			problems.append_array(sw.get("problems", []))
	# a hand-picked tour (sweep_runs/visit.json, git-ignored; delete the file to get the full list back):
	# Ctrl+N then visits only these spots
	if FileAccess.file_exists("res://sweep_runs/visit.json"):
		var tour = JSON.parse_string(FileAccess.get_file_as_string("res://sweep_runs/visit.json"))
		if tour is Dictionary and not (tour.get("problems", []) as Array).is_empty():
			problems = tour.get("problems", [])
	_card = PanelContainer.new()
	_card.theme = UiTheme.get_theme()
	_card.set_anchors_preset(Control.PRESET_CENTER_TOP)
	_card.offset_left = -360.0
	_card.offset_right = 360.0
	_card.offset_top = 90.0
	_card.offset_bottom = 190.0
	_label = RichTextLabel.new()
	_label.bbcode_enabled = true
	_label.fit_content = true
	_label.scroll_active = false
	_label.add_theme_font_size_override("normal_font_size", 17)
	_card.add_child(_label)
	_card.visible = false
	add_child(_card)


func _input(event: InputEvent) -> void:
	if not (event is InputEventKey) or not event.pressed or event.echo:
		return
	var k := event as InputEventKey
	if k.physical_keycode == KEY_M and k.ctrl_pressed and index >= 0 and index < problems.size():
		get_viewport().set_input_as_handled()
		_ignore_current()
		return
	if k.physical_keycode != KEY_N or not k.ctrl_pressed:
		return
	get_viewport().set_input_as_handled()
	if problems.is_empty():
		_show("[b]No map problems listed[/b]\n[color=#aaaaaa]Rebuild the map to run the checking pass.[/color]")
		return
	index = (index + (-1 if k.shift_pressed else 1) + problems.size()) % problems.size()
	go_to(index)


## Teleport to problem i and describe it.
func go_to(i: int) -> void:
	var p: Dictionary = problems[i]
	var map: MapStreamer = main.map
	var truck: Truck = main.truck
	if main.jobs and (main.jobs.state != JobManager.State.IDLE or main.jobs.trailer):
		main.jobs.cancel()
	var e := float(p.e)
	var n := float(p.n)
	map.recentre(e, n)
	var yaw := PI - deg_to_rad(float(p.get("heading", 0.0)))
	truck.global_transform = Transform3D(Basis(Vector3.UP, yaw), map.grid_to_local(e, n, float(p.h) + 0.6))
	truck.linear_velocity = Vector3.ZERO
	truck.angular_velocity = Vector3.ZERO
	truck.reset_physics_interpolation()
	map.load_around_now()
	var col := "#ff6b5b" if str(p.sev) == "error" else "#ffb347"
	var ways := ""
	for w in p.get("ways", []):
		ways += " %d" % int(w)
	_show("[b]Map problem %d / %d[/b]   [color=%s]%s · %s[/color]\n%s\n[color=#aaaaaa]E %.0f  N %.0f · OSM way%s · Ctrl+N next, Ctrl+Shift+N back, Ctrl+M it's fine · B to report[/color]" % [
		i + 1, problems.size(), col, p.kind, p.sev, p.msg, e, n, ways])


func _show(text: String) -> void:
	_label.text = text
	_card.visible = true
	_hide_at = Time.get_ticks_msec() / 1000.0 + 8.0


func _process(_d: float) -> void:
	if _card.visible and Time.get_ticks_msec() / 1000.0 > _hide_at:
		_card.visible = false


const PATCHES := "res://data/map_patches.json"


## Add the current problem to the patches file's ignore list (only where res:// is writable).
func _ignore_current() -> void:
	var p: Dictionary = problems[index]
	var path := ProjectSettings.globalize_path(PATCHES)
	var data = JSON.parse_string(FileAccess.get_file_as_string(PATCHES)) if FileAccess.file_exists(PATCHES) else {}
	if not (data is Dictionary):
		data = {}
	if not data.has("ignore"):
		data["ignore"] = []
	data["ignore"].append({"kind": p.kind, "e": roundf(float(p.e)), "n": roundf(float(p.n)), "r": 10,
		"note": str(p.msg)})
	var f := FileAccess.open(path, FileAccess.WRITE)
	if f == null:
		_show("[b]Can't write %s[/b]\n[color=#aaaaaa]Marking problems as fine works when the game runs from the Godot editor.[/color]" % PATCHES)
		return
	f.store_string(JSON.stringify(data, "  "))
	f.close()
	problems.remove_at(index)
	index -= 1
	_show("[b]Marked as fine[/b] (data/map_patches.json)\n[color=#aaaaaa]%d problems left · Ctrl+N next[/color]" % problems.size())
