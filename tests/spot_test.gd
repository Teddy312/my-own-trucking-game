extends Node
## Checks the fixed test spots in tests/data/spots.json on the built map (tricky places + fixed bug
## reports). Per spot: the truck is put on the road (the surface nearest the spot's height h), must
## settle upright on it; the road surface is sampled every metre along the heading (back..ahead,
## following the same deck) and must not kink by more than max_kink within 2 m; nothing may hang
## lower than `headroom` above it. Prints one "SPOT {json}" line per spot and "RESULT ok|FAIL n".
## -- [spot id substring | group:<buildings|clearance|slope|overlap|junction|other> ...]
var main: Node3D
var spots: Array = []
var i := -1
var f := 0
var t0 := 0
var fails := 0
var results: Array = []


func _ready() -> void:
	var doc = JSON.parse_string(FileAccess.get_file_as_string("res://tests/data/spots.json"))
	var only: Array = Array(OS.get_cmdline_user_args())
	for s in doc.spots:
		if only.is_empty() or only.any(func(a: String) -> bool:
				return str(s.get("group", "")) == a.substr(6) if a.begins_with("group:") else str(s.id).contains(a)):
			spots.append(s)
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)


func _physics_process(_d: float) -> void:
	f += 1
	if f < 5:
		return
	if i >= 0 and f - t0 == 40:
		_drop(spots[i])             # tile collision is added in pieces over a few frames: wait first
	if i < 0 or f - t0 >= 190:
		if i >= 0:
			_finish(spots[i])
		i += 1
		if i >= spots.size():
			print("RESULT %s" % ("ok (%d spots)" % spots.size() if fails == 0 else "FAIL %d of %d spots" % [fails, spots.size()]))
			get_tree().quit(1 if fails else 0)
			return
		_place(spots[i])
		t0 = f


func _space() -> PhysicsDirectSpaceState3D:
	return main.get_world_3d().direct_space_state


## All surface heights straight below (e, n), top first (the water bed is skipped).
func _hits(e: float, n: float, top := 150.0) -> Array:
	var map: MapStreamer = main.map
	var p := map.grid_to_local(e, n, top)
	var bottom := p + Vector3.DOWN * (top + 60.0)
	var ex: Array[RID] = [main.truck.get_rid()]
	if main.jobs and main.jobs.trailer:
		ex.append(main.jobs.trailer.get_rid())
	var out := []
	# one tile's collision holds every deck at a place, so step down past each hit instead of
	# excluding the body (that hid the road under a bridge)
	for k in 12:
		var q := PhysicsRayQueryParameters3D.create(p, bottom)
		q.exclude = ex
		q.hit_back_faces = false
		var r := _space().intersect_ray(q)
		if not r:
			break
		var c: Node = r.collider
		if c and not c.is_in_group("water_bed"):
			out.append(r.position.y)
		p = r.position + Vector3.DOWN * 0.05
	return out


func _nearest(hs: Array, h: float) -> float:
	var best := NAN
	for y in hs:
		if is_nan(best) or absf(y - h) < absf(best - h):
			best = y
	return best


func _place(s: Dictionary) -> void:
	var map: MapStreamer = main.map
	var e := float(s.e)
	var n := float(s.n)
	map.recentre(e, n)
	# the streamer loads around the truck: move it there first (high up, still)
	var truck0: Truck = main.truck
	truck0.global_transform = Transform3D(Basis(), map.grid_to_local(e, n, float(s.get("h", 0.0)) + 60.0))
	truck0.freeze = true
	map.load_around_now()


func _drop(s: Dictionary) -> void:
	var map: MapStreamer = main.map
	var e := float(s.e)
	var n := float(s.n)
	main.truck.freeze = false
	var hs := _hits(e, n)
	var h := _nearest(hs, float(s.get("h", hs[0] if hs.size() else 0.0))) if hs.size() else float(s.get("h", 0.0))
	var yaw := PI - deg_to_rad(float(s.heading))
	var truck: Truck = main.truck
	truck.global_transform = Transform3D(Basis(Vector3.UP, yaw), map.grid_to_local(e, n, h + 0.4))
	truck.linear_velocity = Vector3.ZERO
	truck.angular_velocity = Vector3.ZERO
	truck.reset_physics_interpolation()
	s["_surface"] = h


func _finish(s: Dictionary) -> void:
	var map: MapStreamer = main.map
	var truck: Truck = main.truck
	var e := float(s.e)
	var n := float(s.n)
	var h0: float = s.get("_surface", 0.0)
	var probs := []
	# settled upright on that surface
	var up := truck.global_basis.y.y
	var y := truck.global_position.y - map.grid_to_local(e, n, 0.0).y
	if up < 0.95:
		probs.append("not upright (up %.2f)" % up)
	if absf(y - h0) > 1.5:
		probs.append("truck ended %.1f m from the road surface" % (y - h0))
	if s.has("h") and absf(h0 - float(s.h)) > 3.0:
		probs.append("road surface at %.1f, expected about %.1f" % [h0, float(s.h)])
	# profile + headroom along the heading, following the same deck
	var worst_kink := 0.0
	var kink_at := 0.0
	var low_roof := 99.0
	var roof_at := 0.0
	if not s.get("skip_profile", false):
		var hd := deg_to_rad(float(s.heading))
		var back := float(s.get("back", 40.0))
		var ahead := float(s.get("ahead", 60.0))
		var max_kink := float(s.get("max_kink", 0.3))
		var need_room := float(s.get("headroom", 4.5))
		var prof := {}
		for dir in [1.0, -1.0]:
			var prev := h0
			var d := 0.0
			while d <= (ahead if dir > 0 else back):
				var pe: float = e + sin(hd) * d * dir
				var pn: float = n + cos(hd) * d * dir
				var hs := _hits(pe, pn, prev + 40.0)
				var hh := _nearest(hs, prev)
				if is_nan(hh) or absf(hh - prev) > 2.5:
					break                       # the road ends / leaves the line
				prof[int(roundf(d * dir))] = hh
				# anything overhead lower than the room a truck needs
				if need_room > 0.0:
					for yy in hs:
						if yy > hh + 0.3 and yy - hh < low_roof:
							low_roof = yy - hh
							roof_at = d * dir
				prev = hh
				d += 1.0
		var ks := prof.keys()
		ks.sort()
		for k in ks:
			if prof.has(k - 2) and prof.has(k + 2):
				var kink := absf(prof[k + 2] - 2.0 * prof[k] + prof[k - 2])
				if kink > worst_kink:
					worst_kink = kink
					kink_at = k
		if worst_kink > max_kink:
			probs.append("road kinks %.2f m at %+.0f m" % [worst_kink, kink_at])
		if need_room > 0.0 and low_roof < need_room:
			probs.append("only %.1f m headroom at %+.0f m" % [low_roof, roof_at])
		s["_checked_m"] = ks.size()
	var ok := probs.is_empty()
	if not ok:
		fails += 1
	var out := {"id": s.id, "ok": ok, "problems": probs, "surface": snappedf(h0, 0.01), "kink": snappedf(worst_kink, 0.01),
		"headroom": snappedf(low_roof, 0.1), "checked_m": s.get("_checked_m", 0), "up": snappedf(up, 0.01)}
	print("SPOT " + JSON.stringify(out))
