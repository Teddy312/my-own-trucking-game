extends Node
## Street View link (scripts/debug/street_view.gd, scripts/map/geo_grid.gd): grid -> lat/lon against pyproj,
## true-north headings, URLs, camera headings, the Ctrl+G keys, and the link in a B report.
##   godot --headless --path . res://tests/street_view_test.tscn
## Prints RESULT ok / FAIL.

# [E, N, lat, lon, true bearing of grid north] from pyproj (+proj=tmerc +lon_0=5.5 +x_0=500000 +ellps=GRS80)
const REF := [
	[420000.0, 5750000.0, 51.874341461, 4.338374772, -0.91386],
	[428811.0, 5753561.0, 51.907534212, 4.465554877, -0.81416],
	[438199.0, 5747788.0, 51.856775313, 4.602985363, -0.70550],
	[398464.0, 5758791.0, 51.949822354, 4.023176187, -1.16306],
	[500000.0, 5800000.0, 52.329435535, 5.500000000, 0.00000],
	[560000.0, 5900000.0, 53.224667081, 6.398372645, 0.71961],
	[350000.0, 5650000.0, 50.961733503, 3.364831231, -1.65876],
]

var fails := 0
var main: Node
var t := 0.0
var done := false
var ms: Node
var map_t := -1.0
var _opened_ms := 0


func check(ok: bool, what: String) -> void:
	print(("  ok    " if ok else "  FAIL  ") + what)
	if not ok:
		fails += 1


func _ready() -> void:
	print("GeoGrid vs pyproj:")
	for r in REF:
		var ll := GeoGrid.to_lat_lon(r[0], r[1])
		var dn: float = (float(ll[0]) - r[2]) * 111320.0
		var de: float = (float(ll[1]) - r[3]) * 111320.0 * cos(deg_to_rad(r[2]))
		var dg := absf(GeoGrid.convergence_deg(r[0], r[1]) - r[4])
		check(Vector2(de, dn).length() < 0.05 and dg < 0.005,
			"E %d N %d: %.3f m off, convergence %.4f deg off" % [r[0], r[1], Vector2(de, dn).length(), dg])

	print("URLs:")
	var u := StreetView.urls(428811.0, 5753561.0, 90.0, -5.0, 120.0)
	var sv: String = u[StreetView.STREET_VIEW]
	print("  ", sv)
	check(sv.begins_with("https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=51.9075342,4.4655549"), "street view viewpoint")
	check(sv.contains("&heading=89&") and sv.contains("&pitch=-5&") and sv.ends_with("&fov=100"), "heading turned to true north, pitch, fov clamped")
	check(str(u[StreetView.AERIAL]).contains("@51.9075342,4.4655549,") and str(u[StreetView.AERIAL]).ends_with("!1e3"), "aerial link")
	check(str(u[StreetView.MAPILLARY]).contains("lat=51.9075342&lng=4.4655549"), "mapillary link")
	check(StreetView.urls(420000.0, 5750000.0, 0.5)["heading_true"] > 359.0, "heading wraps to 0..360")

	print("Camera headings:")
	var cam := Camera3D.new()
	add_child(cam)
	cam.look_at_from_position(Vector3.ZERO, Vector3(0, 0, -10))          # north
	check(absf(StreetView.camera_view(cam).heading) < 0.01, "looking -Z = 0 deg")
	cam.look_at_from_position(Vector3.ZERO, Vector3(10, -3, 0))          # east, looking down
	var cv := StreetView.camera_view(cam)
	check(absf(cv.heading - 90.0) < 0.01 and cv.pitch < -14.9 and cv.pitch > -15.1, "looking +X = 90 deg, pitch limited to -15")
	cam.look_at_from_position(Vector3(0, 50, 0), Vector3(0, 0, 0), Vector3(-1, 0, 0))   # straight down, top = west
	check(absf(StreetView.camera_view(cam).heading - 270.0) < 0.01, "straight down: top of the screen = heading")
	cam.queue_free()

	print("Keys:")
	var k := InputEventKey.new()
	k.physical_keycode = KEY_G
	k.ctrl_pressed = true
	k.pressed = true
	check(k.is_action_pressed("street_view", false, true) and not k.is_action_pressed("aerial_view", false, true), "Ctrl+G = Street View")
	k.shift_pressed = true
	check(k.is_action_pressed("aerial_view", false, true) and not k.is_action_pressed("street_view", false, true), "Ctrl+Shift+G = aerial photo")
	var plain := InputEventKey.new()
	plain.physical_keycode = KEY_G
	plain.pressed = true
	check(not plain.is_action_pressed("street_view", false, true), "plain G does nothing")
	check(StreetView.enabled(), "enabled in debug builds")

	process_mode = Node.PROCESS_MODE_ALWAYS
	main = load("res://scenes/main.tscn").instantiate()
	main.process_mode = Node.PROCESS_MODE_PAUSABLE
	add_child(main)


func _physics_process(delta: float) -> void:
	t += delta
	if done or t < 3.0:
		return
	done = true
	print("Bug report:")
	var spot := BugReporter.real_world_spot()
	var map: MapStreamer = get_tree().get_first_node_in_group("map_streamer")
	if map == null:
		print("  (no map in this run: report link not checked)")
	else:
		check(not spot.is_empty(), "spot at the truck")
		var st := BugReporter._collect_state()
		check(st.has("real_world"), "state.json has the real-world links")
		BugReporter._pending_state = st
		var md := BugReporter._report_markdown("test", "street view test")
		check(md.contains("[Street View](https://www.google.com/maps/@?api=1&map_action=pano"), "report.md has the Street View link")
		var g := map.local_to_grid_precise(main.truck.global_position)
		var ll := GeoGrid.to_lat_lon(g[0], g[1])
		check(absf(float(st.real_world.lat) - float(ll[0])) < 1e-9, "link is at the truck")
		for line in md.split("\n"):
			if line.contains("Real world"):
				print("  ", line)
	ms = main.get_node_or_null("MapScreen")
	if ms == null or map == null:
		_finish()
		return
	print("Map screen:")
	ms.open()
	map_t = t
	_opened_ms = Time.get_ticks_msec()


func _process(_delta: float) -> void:
	if map_t >= 0.0 and Time.get_ticks_msec() - _opened_ms > 1500:
		_map_checks()


func _map_checks() -> void:
	map_t = -1.0
	ms._fx += 250.0
	ms._fy -= 120.0
	var fg: Array = ms.focus_grid()
	check(fg.size() == 2, "focus_grid while open")
	var spot := BugReporter.real_world_spot()
	check(not spot.is_empty() and absf(spot.e - float(fg[0])) < 0.01 and absf(spot.n - float(fg[1])) < 0.01,
		"Ctrl+G with the map open points at the map centre")
	ms._open_menu(Vector2(200, 200), Vector2(ms._fx, ms._fy), -1)
	var labels: Array = []
	for c in ms._menu_box.get_children():
		if c is Button:
			labels.append((c as Button).text)
	print("  menu: ", labels)
	check(labels.has("Street View here") and labels.has("Aerial photo here"), "map menu has Street View / aerial photo")
	ms._close_menu()
	ms.close()
	check(ms.focus_grid().is_empty(), "focus_grid empty after closing")
	_finish()


func _finish() -> void:
	print("RESULT %s (%d failed)" % ["ok" if fails == 0 else "FAIL", fails])
	get_tree().quit(1 if fails else 0)
