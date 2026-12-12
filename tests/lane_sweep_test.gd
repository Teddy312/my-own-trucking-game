extends Node
## Lane sweep: slides a truck-sized box (2.4 m wide, 3.8 m high, 0.45 m above the road surface) along
## the centre of every lane of every road-graph edge and reports anything solid it touches that isn't
## the road surface: walls, bridge columns, guardrails, buildings, too little headroom, steps in the
## surface - and kit models (columns, signs, light masts, fences, ...) and tree trunks, which have no
## collision in the game, via temporary probe boxes from their mesh bounds. Also reports lanes with no
## road surface near the road graph's height (missing or misplaced road).
## The map is processed in CELL x CELL squares: load the tiles around the square, sweep the lanes
## inside it, move on.
##   -- [area=e0,n0,e1,n1 | tiles=tx0,ty0,tx1,ty1[;...]] [step=4] [main] [map=<name>] [out=<file>]
## Two-way streets narrower than 2 x NARROW_LANE get one centred box (a truck drives on the middle).
## Prints "SWEEP {json}" per problem and a summary; writes res://sweep_runs/<time>.json + latest.json
## (Ctrl+N in-game visits them after the map problems and the bot events).

const CELL := 2000.0
const BOX_W := 2.4
const BOX_H := 3.8
const LIFT := 0.45             # box bottom above the road surface (steps up to this pass)
const PROBE_LAYER := 1 << 19
const MERGE := 10.0            # hits closer than this (same kind) become one problem
const KIT_SKIP := ["sign_digits", "cattle_grid", "tunnel_portal", "/Light", "/Glass"]

var main: Node3D
var graph: RoadGraph
var map: MapStreamer
var step := 4.0
var main_only := false
var area := Rect2()            # grid E/N, empty = whole graph
var areas: Array[Rect2] = []   # several tile ranges (tiles=a;b;c): only points inside one of them
var cells: Array = []          # [Vector2i cell, Array of edges]
var ci := -1
var wait := 0
var problems: Array = []
var stats := {"samples": 0, "lane_km": 0.0, "cells": 0, "narrow_centre": 0}
const NARROW_LANE := 2.75      # m: a lane narrower than this can't carry the 2.4 m box with room to spare
const LANE_THERE := 2.2      # m: a lane narrower than this (opening / closing) is not swept
var out_path := ""             # out=<file>: also write the result there (tools/map/test_map.bat)
var t_start := 0
var probes: Array = []
var _off_now := 0.0            # lane centre offset (m right of the road centre line) being swept


func _ready() -> void:
	t_start = Time.get_ticks_msec()
	for a in OS.get_cmdline_user_args():
		if a.begins_with("area="):
			var v := a.substr(5).split(",")
			area = Rect2(float(v[0]), float(v[1]), float(v[2]) - float(v[0]), float(v[3]) - float(v[1]))
		elif a.begins_with("tiles="):
			# one range, or several separated by ";" (the same string as build_map --only)
			for part in a.substr(6).split(";", false):
				var v := part.split(",")
				areas.append(Rect2(float(v[0]) * 1000.0, float(v[1]) * 1000.0, (float(v[2]) - float(v[0]) + 1.0) * 1000.0,
					(float(v[3]) - float(v[1]) + 1.0) * 1000.0))
			area = areas[0]
			for r in areas:
				area = area.merge(r)
		elif a.begins_with("step="):
			step = float(a.substr(5))
		elif a == "main":
			main_only = true
		elif a.begins_with("out="):
			out_path = a.substr(4)
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)


func _physics_process(_d: float) -> void:
	if main.map == null:
		return
	if graph == null:
		map = main.map
		graph = main.nav.graph
		main.truck.freeze = true
		_plan()
		print("lane sweep: %d cells" % cells.size())
	if wait > 0:
		wait -= 1
		if wait == 0:
			_sweep_cell()
		return
	ci += 1
	if ci >= cells.size():
		_finish()
		return
	var c: Vector2i = cells[ci][0]
	var e := (c.x + 0.5) * CELL
	var n := (c.y + 0.5) * CELL
	map.recentre(e, n)
	main.truck.global_transform = Transform3D(Basis(), map.grid_to_local(e, n, 500.0))
	map.load_around_now()
	probes = _add_probes()
	wait = 3                   # let the physics space take the new bodies


func _in_area(p: Vector2) -> bool:
	if areas.is_empty():
		return not area.has_area() or area.has_point(p)
	for r in areas:
		if r.has_point(p):
			return true
	return false


# --- planning ----------------------------------------------------------------------

func _plan() -> void:
	var by := {}
	for e in graph.edge_count:
		if main_only and graph.e_cls[e] > 6:
			continue
		var p0 := graph.e_p0[e]
		for k in graph.e_np[e]:
			var x := graph.pts[(p0 + k) * 3] + graph.base_e
			var y := graph.pts[(p0 + k) * 3 + 1] + graph.base_n
			if area.has_area() and not _in_area(Vector2(x, y)):
				continue
			var c := Vector2i(floori(x / CELL), floori(y / CELL))
			if not by.has(c):
				by[c] = {}
			by[c][e] = true
	var keys := by.keys()
	keys.sort_custom(func(a: Vector2i, b: Vector2i) -> bool: return a.y < b.y or (a.y == b.y and a.x < b.x))
	for c in keys:
		cells.append([c, by[c].keys()])


# --- sweeping ----------------------------------------------------------------------

func _space() -> PhysicsDirectSpaceState3D:
	return main.get_world_3d().direct_space_state


func _sweep_cell() -> void:
	var c: Vector2i = cells[ci][0]
	var rect := Rect2(c.x * CELL, c.y * CELL, CELL, CELL)
	if area.has_area():
		rect = rect.intersection(area)
	var box := BoxShape3D.new()
	box.size = Vector3(BOX_W, BOX_H, step)
	var q := PhysicsShapeQueryParameters3D.new()
	q.shape = box
	q.exclude = [main.truck.get_rid()]
	var t0 := Time.get_ticks_msec()
	var n0: int = stats.samples
	if ci == 0 and not probes.is_empty():     # self-check: the probe layer answers queries
		var cs: CollisionShape3D = probes[0].get_child(0)
		var sq := PhysicsShapeQueryParameters3D.new()
		var sb := BoxShape3D.new()
		sb.size = Vector3(0.2, 0.2, 0.2)
		sq.shape = sb
		sq.transform = Transform3D(Basis(), cs.global_position)
		sq.collision_mask = PROBE_LAYER
		print("probe self-check: %s" % ("ok" if _space().get_rest_info(sq) else "FAILED (probes not in the space)"))
	for e in cells[ci][1]:
		var oneway: bool = graph.e_flags[e] & RoadGraph.ONEWAY != 0
		var lanes := maxi(1, graph.e_lanes[e])
		var per_dir := lanes if oneway else maxi(1, lanes / 2)
		var lw := graph.lane_width_of(e)
		if lw <= 0.0:
			lw = 3.2
		# a two-way street too narrow for two trucks side by side (< 2 x NARROW_LANE): a truck drives on its
		# middle, so one box on the centre line, not one per half (that only measured the kerbs / houses)
		var narrow := not oneway and per_dir == 1 and graph.width_of(e) > 0.0 and graph.width_of(e) < 2.0 * NARROW_LANE
		if narrow:
			stats.narrow_centre += 1
		for dir in ([0] if oneway or narrow else [0, 1]):
			var sh := graph.shape(e * 2 + dir)
			var pd := graph.lanes_dir(e * 2 + dir) if graph.has_lanes() and not narrow else per_dir
			for lane in pd:
				# metres right of the centre line
				var off := 0.0 if narrow else (((per_dir - 1) * 0.5 - lane) * lw if oneway else (lane + 0.5) * lw)
				_off_now = off
				_sweep_line(e, e * 2 + dir, lane, sh, off, rect, q, pd, oneway, narrow)
	stats.cells += 1
	for b in probes:
		b.queue_free()
	probes = []
	print("cell %d/%d (%d,%d): %d samples, %d problems so far, %d ms" % [ci + 1, cells.size(), c.x, c.y,
		stats.samples - n0, problems.size(), Time.get_ticks_msec() - t0])


func _sweep_line(e: int, ref: int, lane: int, sh: PackedVector3Array, off: float, rect: Rect2,
		q: PhysicsShapeQueryParameters3D, per_dir := 1, oneway := true, centre := false) -> void:
	var d := step * 0.5
	var seg := 0
	var acc := 0.0
	while seg < sh.size() - 1:
		var a := sh[seg]
		var b := sh[seg + 1]
		var L := Vector2(b.x - a.x, b.y - a.y).length()
		if acc + L < d:
			acc += L
			seg += 1
			continue
		var t := (d - acc) / maxf(L, 1e-6)
		var x := a.x + (b.x - a.x) * t + graph.base_e
		var y := a.y + (b.y - a.y) * t + graph.base_n
		var h := a.z + (b.z - a.z) * t
		var dir2 := Vector2(b.x - a.x, b.y - a.y) / maxf(L, 1e-6)
		var right := Vector2(dir2.y, -dir2.x)
		var o := off
		# graph v3: lanes share the half-width as built here (tapers, gore tips)
		var ha := graph.half_at(graph.shape_index(ref, seg))
		if graph.has_lanes() and not centre:
			# graph v6: the lane model - the middle of this lane as marked; a lane that is opening / closing
			# here (narrower than LANE_THERE) is not a lane yet
			var w0 := graph.lane_width(ref, lane, seg)
			var wl := w0 + (graph.lane_width(ref, lane, seg + 1) - w0) * t
			if wl < LANE_THERE:
				d += step
				continue
			var c0 := graph.lane_centre(ref, lane, seg)
			o = c0 + (graph.lane_centre(ref, lane, seg + 1) - c0) * t
			_off_now = o
		elif ha >= 0.0 and not centre:
			var hw := ha + (graph.half_at(graph.shape_index(ref, seg + 1)) - ha) * t
			var lw_here := (2.0 * hw / per_dir) if oneway else (hw / per_dir)
			o = ((per_dir - 1) * 0.5 - lane) * lw_here if oneway else (lane + 0.5) * lw_here
			_off_now = o
		x += right.x * o
		y += right.y * o
		if rect.has_point(Vector2(x, y)) and _in_area(Vector2(x, y)):
			_probe(e, ref, lane, x, y, h, dir2, (b.z - a.z) / maxf(L, 1e-6), q)
		d += step


func _probe(e: int, ref: int, lane: int, x: float, y: float, h: float, dir2: Vector2, grade: float,
		q: PhysicsShapeQueryParameters3D) -> void:
	stats.samples += 1
	stats.lane_km += step / 1000.0
	var surf := _surface(x, y, h)
	if is_nan(surf):
		_hit("no_surface", e, ref, lane, x, y, h, dir2, 0.0,
			"no road surface within 1.2 m of the road graph height %.1f" % h)
		return
	# the lane must have road surface under both sides of the box: at lane drops / tapers the graph
	# keeps its lane count to the end of the piece while the built road narrows (the box would run
	# into the road's own parapet) - those samples count as "narrow", not as obstacles
	var rgt2 := Vector2(dir2.y, -dir2.x)
	for sgn: float in [-1.0, 1.0]:
		var ex := x + rgt2.x * sgn * (BOX_W * 0.5 - 0.1)
		var ey := y + rgt2.y * sgn * (BOX_W * 0.5 - 0.1)
		var se := _surface(ex, ey, surf, 0.6)
		if is_nan(se):
			stats["narrow"] = int(stats.get("narrow", 0)) + 1
			_hit("narrow", e, ref, lane, x, y, surf, dir2, 0.0,
				"the road surface ends under the %s side of the lane (lane drop / taper, or the road is built narrower than its lanes)" % ("left" if sgn < 0 else "right"))
			return
	# box frame: +Z along the lane (pitched with the grade), +Y up
	var fwd := Vector3(dir2.x, grade, -dir2.y).normalized()
	var basis := Basis.looking_at(-fwd, Vector3.UP)
	var centre := map.grid_to_local(x, y, surf) + basis.y * (LIFT + BOX_H * 0.5)
	q.transform = Transform3D(basis, centre)
	q.collision_mask = 1
	var r := _space().get_rest_info(q)
	if r and not _is_water_bed(r):
		var p: Vector3 = r.point
		var nrm: Vector3 = r.normal
		var hrel := p.y - map.grid_to_local(x, y, surf).y
		var kind := "obstacle"
		var what := "something solid"
		if hrel > LIFT + BOX_H - 0.6 and nrm.y < -0.4:
			kind = "headroom"
			what = "a ceiling / deck only %.1f m above the road" % hrel
		elif hrel < LIFT + 0.5 and nrm.y > 0.5:
			kind = "surface_step"
			what = "the surface rises %.2f m within %.0f m (step, kink or another road)" % [hrel, step]
		elif hrel < 1.3:
			what = "a low obstacle %.1f m high (guardrail? kerb? wall top?)" % hrel
		else:
			what = "a wall / column / building face (contact at %.1f m)" % hrel
		# where on the box: + = right of the lane centre; also from the road's centre line
		var rgt := Vector3(dir2.y, 0.0, dir2.x)          # grid right (dy, -dx) in local x/z (z = -n)
		var side := (p - centre).dot(rgt)
		_hit(kind, e, ref, lane, x, y, surf, dir2, hrel, what, side, _off_now)
	q.collision_mask = PROBE_LAYER
	var rk := _space().get_rest_info(q)
	if rk:
		var col = instance_from_id(rk.collider_id)
		var part := "kit part"
		if col and col.has_meta("parts"):
			var parts: PackedStringArray = col.get_meta("parts")
			if rk.shape < parts.size():
				part = parts[rk.shape]
		_hit("kit" if not part.begins_with("tree") else "tree", e, ref, lane, x, y, surf, dir2,
			(rk.point as Vector3).y - map.grid_to_local(x, y, surf).y, "%s in the lane" % part)


func _is_water_bed(r: Dictionary) -> bool:
	var c = instance_from_id(r.collider_id)
	return c != null and c is Node and (c as Node).is_in_group("water_bed")


## Road surface below (x, y) nearest the graph height h (within tol), else NAN.
func _surface(x: float, y: float, h: float, tol := 1.2) -> float:
	var p := map.grid_to_local(x, y, h + 3.0)
	var bottom := map.grid_to_local(x, y, h - 3.0)
	var best := NAN
	for k in 6:
		var rq := PhysicsRayQueryParameters3D.create(p, bottom)
		rq.exclude = [main.truck.get_rid()]
		rq.hit_back_faces = false
		var r := _space().intersect_ray(rq)
		if not r:
			break
		var yy: float = (r.position as Vector3).y - map.grid_to_local(0, 0, 0).y
		if not _is_water_bed(r) and absf(yy - h) < tol and (is_nan(best) or absf(yy - h) < absf(best - h)):
			best = yy
		p = r.position + Vector3.DOWN * 0.05
	return best


func _hit(kind: String, e: int, ref: int, lane: int, x: float, y: float, h: float, dir2: Vector2,
		hrel: float, what: String, side := 0.0, lane_off := 0.0) -> void:
	# merge with a hit of the same kind that ends near here (the same obstacle seen by the next box,
	# a neighbouring lane, or a run along the lane)
	for k in range(problems.size() - 1, maxi(-1, problems.size() - 60), -1):
		var p: Dictionary = problems[k]
		if p.kind == "sweep_" + kind and Vector2(float(p._le) - x, float(p._ln) - y).length() < MERGE:
			p["count"] = int(p.count) + 1
			p["length"] = snappedf(float(p.length) + (step if p.get("_lr", -1) == ref * 64 + lane else 0.0), 0.1)
			p["_le"] = x
			p["_ln"] = y
			p["_lr"] = ref * 64 + lane
			if not (p["lanes"] as Array).has("%d:%d" % [ref, lane]):
				(p["lanes"] as Array).append("%d:%d" % [ref, lane])
			return
	var cls := graph.cls_of(e)
	var main_road := graph.e_cls[e] <= 6
	var sev := "error" if main_road and kind != "tree" and kind != "narrow" else "warn"
	var heading := fmod(rad_to_deg(atan2(dir2.x, dir2.y)) + 360.0, 360.0)
	var p := {"kind": "sweep_" + kind, "sev": sev, "e": snappedf(x, 0.1), "n": snappedf(y, 0.1),
		"h": snappedf(h, 0.01), "heading": snappedf(heading, 0.1), "ways": [],
		"msg": "%s: %s (%s, lane %d)" % [graph.name_of(e) if graph.name_of(e) != "" else cls, what, cls, lane],
		"road": graph.name_of(e), "cls": cls, "hrel": snappedf(hrel, 0.01), "count": 1,
		"lanes": ["%d:%d" % [ref, lane]], "length": step, "side": snappedf(side, 0.01),
		"from_centre": snappedf(lane_off + side, 0.01), "width": snappedf(graph.width_of(e), 0.1),
		"n_lanes": int(graph.e_lanes[e]), "oneway": graph.e_flags[e] & RoadGraph.ONEWAY != 0, "_le": x, "_ln": y, "_lr": ref * 64 + lane}
	problems.append(p)


# --- probes for things without collision (kit models, tree trunks) ------------------

func _add_probes() -> Array:
	var out := []
	for tile in map._tiles.values():
		var body := StaticBody3D.new()
		body.collision_layer = PROBE_LAYER
		body.collision_mask = 0
		var parts := PackedStringArray()
		for mmi in (tile as Node).find_children("*", "MultiMeshInstance3D", true, false):
			var nm := String(mmi.name)
			var is_tree := nm.begins_with("Trees_")
			if not nm.begins_with("Kit_") and not is_tree:
				continue
			var part: String = str(mmi.get_meta("kit", nm.substr(4))) if not is_tree else "tree (%s)" % nm.substr(6)
			if not is_tree and KIT_SKIP.any(func(s: String) -> bool: return part.contains(s)):
				continue
			var mm: MultiMesh = mmi.multimesh
			if mm == null or mm.mesh == null:
				continue
			var ab := mm.mesh.get_aabb()
			if is_tree:                    # trunk only: crowns may hang over the road
				ab = AABB(Vector3(-0.35, 0.0, -0.35), Vector3(0.7, 3.0, 0.7))
			if ab.size.x < 0.02 and ab.size.z < 0.02:
				continue
			var gx: Transform3D = (mmi as Node3D).global_transform
			# big open models (crane portals, pylons, pier caps over a road) as their real triangles:
			# one box around them would block the lanes that pass between their legs
			var big := not is_tree and ab.size.x * ab.size.y * ab.size.z > 40.0
			var tri: Shape3D = _trimesh(mm.mesh) if big else null
			for i in mm.instance_count:
				var xf := gx * mm.get_instance_transform(i)
				var sc := xf.basis.get_scale().abs()
				var size := ab.size * sc
				if size.x < 0.01 or size.y < 0.01 or size.z < 0.01:
					continue
				var cs := CollisionShape3D.new()
				if tri != null and (sc - Vector3.ONE).abs().length() < 0.02:
					cs.shape = tri
					cs.transform = Transform3D(xf.basis.orthonormalized(), xf.origin)
				else:
					var bs := BoxShape3D.new()
					bs.size = size
					cs.shape = bs
					cs.transform = Transform3D(xf.basis.orthonormalized(), xf * ab.get_center())
				body.add_child(cs)
				parts.append(part)
		if parts.is_empty():
			body.free()
			continue
		body.set_meta("parts", parts)
		stats["probe_shapes"] = int(stats.get("probe_shapes", 0)) + parts.size()
		add_child(body)
		out.append(body)
	return out


var _tri_cache := {}


func _trimesh(m: Mesh) -> Shape3D:
	if not _tri_cache.has(m):
		var sh := m.create_trimesh_shape()
		if sh is ConcavePolygonShape3D:
			(sh as ConcavePolygonShape3D).backface_collision = true
		_tri_cache[m] = sh
	return _tri_cache[m]


# --- results -------------------------------------------------------------------------

func _finish() -> void:
	var by := {}
	for p in problems:
		var k := "%s %s" % [p.kind, p.sev]
		by[k] = int(by.get(k, 0)) + 1
	problems.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		return (a.sev == "error" and b.sev != "error") or (a.sev == b.sev and int(a.count) > int(b.count)))
	for p in problems:
		p.erase("_le")
		p.erase("_ln")
		p.erase("_lr")
		p["msg"] = "%s · %.0f m" % [p.msg, float(p.length)] if float(p.length) > step else p.msg
		print("SWEEP " + JSON.stringify(p))
	var secs := (Time.get_ticks_msec() - t_start) / 1000.0
	print("lane sweep: %d cells, %d samples (%.0f lane-km), %d problems %s, %.0f s" % [stats.cells,
		stats.samples, stats.lane_km, problems.size(), JSON.stringify(by), secs])
	var doc := {"time": Time.get_datetime_string_from_system(), "step": step, "area": [area.position.x,
		area.position.y, area.end.x, area.end.y] if area.has_area() else "all", "stats": stats, "counts": by,
		"problems": problems}
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path("res://sweep_runs"))
	var name := Time.get_datetime_string_from_system().replace(":", "-")
	doc["map"] = MapWorld.map_name()
	var paths := ["res://sweep_runs/%s.json" % name, "res://sweep_runs/latest.json"]
	if out_path != "":
		paths.append(out_path)
	for path in paths:
		var f := FileAccess.open(path, FileAccess.WRITE)
		if f:
			f.store_string(JSON.stringify(doc, " "))
	print("RESULT %s" % ("ok" if problems.is_empty() else "FAIL %d" % problems.size()))
	get_tree().quit(0)
