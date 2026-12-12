class_name Navigator
extends Node3D
## GPS: plans the fastest route over the RoadGraph to a destination, follows the
## truck along it (rerouting when it leaves the route), works out turn instructions
## and draws the route on the road ahead.

signal route_changed
signal arrived(dest_name: String)
signal stop_reached(stop_name: String)

const LINE_AHEAD := 2500.0       # m of route drawn in front of the truck
const LINE_WIDTH := 1.1
const LINE_LIFT := 0.35
const OFF_ROUTE_DIST := 35.0
const ARRIVE_DIST := 40.0

var graph: RoadGraph
var streamer: MapStreamer
var truck: Node3D
var destinations: Array = []      # [{name, e, n}]
var dest_index := -1
var dest_name := ""
var dest_e := 0.0                 # grid E/N of the final destination (for saves)
var dest_n := 0.0
## Stops on the way (map screen), driven in order before the destination: [{e, n, name}].
## The active route (path) always runs to the first stop, or to the destination when there is none;
## later_legs are the rest of the trip (stop -> stop -> destination), planned for the map only.
var stops: Array = []
var later_legs: Array = []        # [PackedVector3Array] graph coordinates
var later_m := 0.0
var later_s := 0.0

# The active route: polyline in graph coordinates (x, y, h) with cumulative distance
# and time, and maneuvers [{s, text, kind}] sorted by s.
var path := PackedVector3Array()
var path_s := PackedFloat32Array()
var path_t := PackedFloat32Array()
var maneuvers: Array = []
var progress := 0.0               # m along path
var off_route := 0.0              # m from the path
var _off_timer := 0.0
var _update_timer := 0.0
var _goal := {}
var _line: MeshInstance3D
var show_line := false            # orange route line on the road; off: the route shows on the minimap / sat nav only
var _mat: StandardMaterial3D


func _init(road_graph: RoadGraph, map: MapStreamer) -> void:
	graph = road_graph
	streamer = map
	name = "Navigator"


func _ready() -> void:
	var f := FileAccess.open("res://data/companies.json", FileAccess.READ)
	if f:
		destinations = JSON.parse_string(f.get_as_text())
	_mat = StandardMaterial3D.new()
	_mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	_mat.albedo_color = Color(1.0, 0.55, 0.1, 0.85)
	_mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	_mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	_line = MeshInstance3D.new()
	_line.name = "RouteLine"
	_line.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	add_child(_line)


func has_route() -> bool:
	return path.size() >= 2


func remaining_m() -> float:
	return maxf(0.0, path_s[path_s.size() - 1] - progress) if has_route() else 0.0


func remaining_s() -> float:
	if not has_route():
		return 0.0
	var t_now := _sample(path_t, progress)
	return maxf(0.0, path_t[path_t.size() - 1] - t_now)


## Next instruction: {text, dist, kind, s, road (name it leads onto, may be ""), lanes [lo, hi, n] (optional)} or {}.
func next_maneuver() -> Dictionary:
	for m in maneuvers:
		if m.s > progress + 5.0:
			var out: Dictionary = m.duplicate()
			out["dist"] = m.s - progress
			return out
	return {}


# --- destinations ----------------------------------------------------------------

## Cycle through the destination list (and "off" after the last one).
func next_destination() -> void:
	dest_index += 1
	if dest_index >= destinations.size():
		clear()
		return
	var d: Dictionary = destinations[dest_index]
	set_destination(float(d.e), float(d.n), d.name)


func set_destination(e: float, n: float, label: String, keep_stops := false) -> bool:
	if not keep_stops:
		stops = []
	dest_name = label
	dest_e = e
	dest_n = n
	return _retarget()


## Destination plus stops in one go (saves, map screen).
func plan(e: float, n: float, label: String, stop_list: Array) -> bool:
	stops = stop_list.duplicate(true)
	return set_destination(e, n, label, true)


## Add a stop before the destination (or make it the destination when there is none).
func add_stop(e: float, n: float, label: String) -> bool:
	if not has_destination():
		return set_destination(e, n, label)
	stops.append({"e": e, "n": n, "name": label})
	return _retarget()


func remove_stop(i: int) -> void:
	if i < 0 or i >= stops.size():
		return
	stops.remove_at(i)
	_retarget()


func has_destination() -> bool:
	return dest_name != "" or has_route()


## Name of where the active route goes (the first stop, else the destination).
func target_name() -> String:
	return str(stops[0].name) if not stops.is_empty() else dest_name


func _retarget() -> bool:
	var t: Dictionary = {"e": dest_e, "n": dest_n, "name": dest_name} if stops.is_empty() else stops[0]
	_goal = graph.nearest(float(t.e) - graph.base_e, float(t.n) - graph.base_n, NAN, Vector2.ZERO, 300.0)
	if _goal.is_empty():
		push_warning("No road near destination %s" % t.name)
		clear()
		return false
	var ok := reroute()
	_plan_later()
	route_changed.emit()
	return ok


## The rest of the trip after the active route, for the map screen and the total distance.
func _plan_later() -> void:
	later_legs = []
	later_m = 0.0
	later_s = 0.0
	if stops.is_empty():
		return
	var pts: Array = []
	for st in stops:
		pts.append(Vector2(float(st.e), float(st.n)))
	pts.append(Vector2(dest_e, dest_n))
	for i in range(pts.size() - 1):
		var a := graph.nearest(pts[i].x - graph.base_e, pts[i].y - graph.base_n, NAN, Vector2.ZERO, 300.0)
		var b := graph.nearest(pts[i + 1].x - graph.base_e, pts[i + 1].y - graph.base_n, NAN, Vector2.ZERO, 300.0)
		if a.is_empty() or b.is_empty():
			continue
		var refs := graph.route(a, b)
		var line := PackedVector3Array()
		for ref in refs:
			var sh := graph.shape(ref)
			for k in sh.size():
				if line.size() > 0 and k == 0:
					continue
				line.append(sh[k])
			later_m += graph.e_len[ref >> 1]
			later_s += graph.cost(ref >> 1)
		if line.size() >= 2:
			later_legs.append(line)


## Distance and time to the destination including the stops.
func total_remaining_m() -> float:
	return remaining_m() + later_m


func total_remaining_s() -> float:
	return remaining_s() + later_s


func clear() -> void:
	dest_index = -1
	dest_name = ""
	_goal = {}
	stops = []
	later_legs = []
	later_m = 0.0
	later_s = 0.0
	path = PackedVector3Array()
	maneuvers = []
	_line.mesh = null
	route_changed.emit()


## Plan from the truck's current position and heading.
func reroute() -> bool:
	if _goal.is_empty() or truck == null:
		return false
	var p := _truck_graph_pos()
	var fwd := truck.global_basis.z
	var heading := Vector2(fwd.x, -fwd.z).normalized()
	var start := graph.nearest(p.x, p.y, p.z, heading, 80.0)
	if start.is_empty():
		return false
	var refs := graph.route(start, _goal)
	if refs.is_empty():
		push_warning("No route to %s" % target_name())
		return false
	_build_path(refs, start, _goal)
	progress = 0.0
	_off_timer = 0.0
	_update_line()
	route_changed.emit()
	return true


# --- following ----------------------------------------------------------------

func _physics_process(delta: float) -> void:
	if not has_route() or truck == null:
		return
	_update_timer -= delta
	if _update_timer > 0.0:
		return
	_update_timer = 0.25
	var p := _truck_graph_pos()
	_track(Vector2(p.x, p.y), p.z)
	if remaining_m() < ARRIVE_DIST:
		if not stops.is_empty():
			var st: Dictionary = stops.pop_front()
			stop_reached.emit(str(st.name))
			_retarget()
			return
		var n := dest_name
		clear()
		arrived.emit(n)
		return
	if off_route > OFF_ROUTE_DIST:
		_off_timer += 0.25
		if _off_timer > 2.0:
			reroute()
			return
	else:
		_off_timer = 0.0
	_update_line()


## Find the closest point on the path near the current progress.
func _track(p: Vector2, h: float) -> void:
	var best := INF
	var best_s := progress
	var i := maxi(0, _index_at(progress) - 2)
	var n := path.size()
	while i < n - 1 and path_s[i] < progress + 400.0:
		var a := Vector2(path[i].x, path[i].y)
		var b := Vector2(path[i + 1].x, path[i + 1].y)
		var ab := b - a
		var l2 := ab.length_squared()
		var t := 0.0 if l2 < 1e-6 else clampf((p - a).dot(ab) / l2, 0.0, 1.0)
		var d := (a + ab * t).distance_to(p)
		d += maxf(0.0, absf(lerpf(path[i].z, path[i + 1].z, t) - h) - 3.0) * 5.0
		if d < best:
			best = d
			best_s = lerpf(path_s[i], path_s[i + 1], t)
		i += 1
	off_route = best
	if best < OFF_ROUTE_DIST:
		progress = maxf(progress, best_s) if best_s > progress - 30.0 else best_s


func _index_at(s: float) -> int:
	var lo := 0
	var hi := path_s.size() - 1
	while lo < hi:
		var mid := (lo + hi + 1) >> 1
		if path_s[mid] <= s:
			lo = mid
		else:
			hi = mid - 1
	return lo


func _sample(arr: PackedFloat32Array, s: float) -> float:
	var i := _index_at(s)
	if i >= path_s.size() - 1:
		return arr[arr.size() - 1]
	var t := (s - path_s[i]) / maxf(path_s[i + 1] - path_s[i], 1e-3)
	return lerpf(arr[i], arr[i + 1], t)


func _truck_graph_pos() -> Vector3:
	var rd := streamer.local_to_grid_precise(truck.global_position)
	return Vector3(rd[0] - graph.base_e, rd[1] - graph.base_n, truck.global_position.y)


## Route points as [E, N, h] in grid metres (used by the autopilot test), every <= step metres.
func path_grid(step := 5.0) -> Array:
	var out: Array = []
	for i in path.size():
		if i > 0:
			var a := path[i - 1]
			var b := path[i]
			var d := Vector2(b.x - a.x, b.y - a.y).length()
			var k := int(d / step)
			for j in range(1, k + 1):
				var t := float(j) / float(k + 1)
				out.append([a.x + (b.x - a.x) * t + graph.base_e, a.y + (b.y - a.y) * t + graph.base_n, lerpf(a.z, b.z, t)])
		out.append([path[i].x + graph.base_e, path[i].y + graph.base_n, path[i].z])
	return out


# --- building the route ----------------------------------------------------------

func _build_path(refs: PackedInt32Array, start: Dictionary, goal: Dictionary) -> void:
	# 1. points of all pieces; remember where each piece starts and how far its start
	#    jumps sideways from the previous piece's end (slip roads don't share a centreline)
	var pts := PackedVector3Array()
	var spm := PackedFloat32Array()          # seconds per metre of the segment ending at each point
	var joins: Array = []                    # [index of first point of piece i+1, jump m, ref index]
	for i in refs.size():
		var ref := refs[i]
		var e := ref >> 1
		var lo := float(start.along) if i == 0 else 0.0
		var hi := graph.e_len[e]
		if i == refs.size() - 1:
			hi = float(goal.along) if goal.dir == (ref & 1) else graph.e_len[e] - float(goal.along)
		var pieces := _cut(graph.shape(ref), lo, hi)
		var secs_per_m := graph.cost(e, 1.0)
		for k in pieces.size():
			var q: Vector3 = pieces[k]
			if k == 0 and i > 0:
				var jump := Vector2(q.x - pts[pts.size() - 1].x, q.y - pts[pts.size() - 1].y).length()
				# pieces that meet exactly share this point (it is skipped below): the junction is the
				# point already there, not the next one (that put instructions a whole segment late)
				joins.append([pts.size() - 1 if jump < 0.05 else pts.size(), jump, i - 1])
			if pts.size() > 0 and Vector2(q.x - pts[pts.size() - 1].x, q.y - pts[pts.size() - 1].y).length() < 0.05:
				continue
			pts.append(q)
			spm.append(secs_per_m)
	# 2. smooth sideways jumps: drop points around the join so the line cuts across gently
	var keep := PackedByteArray()
	keep.resize(pts.size())
	keep.fill(1)
	for j in joins:
		var idx: int = j[0]
		var jump: float = j[1]
		if jump < 0.5 or idx <= 0 or idx >= pts.size():
			continue
		var reach := clampf(jump * 8.0, 10.0, 40.0)
		var acc := 0.0
		var k := idx - 1
		while k > 0:
			acc += Vector2(pts[k].x - pts[k - 1].x, pts[k].y - pts[k - 1].y).length()
			if acc >= reach:
				break
			keep[k] = 0
			k -= 1
		acc = 0.0
		k = idx
		while k < pts.size() - 1:
			acc += Vector2(pts[k + 1].x - pts[k].x, pts[k + 1].y - pts[k].y).length()
			if acc >= reach:
				break
			keep[k] = 0
			k += 1
	# 3. the final polyline with distance and time
	path = PackedVector3Array()
	path_s = PackedFloat32Array()
	path_t = PackedFloat32Array()
	maneuvers = []
	var s_at := PackedFloat32Array()         # s for every original point (dropped ones: where they'd be)
	s_at.resize(pts.size())
	var s := 0.0
	var t := 0.0
	for k in pts.size():
		if keep[k] == 1:
			if path.size() > 0:
				var d := Vector2(pts[k].x - path[path.size() - 1].x, pts[k].y - path[path.size() - 1].y).length()
				s += d
				t += d * spm[k]
			path.append(pts[k])
			path_s.append(s)
			path_t.append(t)
		s_at[k] = s
	var junctions: Array = []
	for j in joins:
		var idx: int = mini(j[0], pts.size() - 1)
		junctions.append([s_at[idx], j[2]])
	_make_maneuvers(refs, junctions)


## Part of a polyline between distances lo and hi along it.
func _cut(sh: PackedVector3Array, lo: float, hi: float) -> PackedVector3Array:
	var out := PackedVector3Array()
	var acc := 0.0
	for k in range(1, sh.size()):
		var a := sh[k - 1]
		var b := sh[k]
		var l := Vector2(b.x - a.x, b.y - a.y).length()
		var s0 := acc
		var s1 := acc + l
		if s1 >= lo and s0 <= hi:
			var ta := clampf((lo - s0) / maxf(l, 1e-6), 0.0, 1.0)
			var tb := clampf((hi - s0) / maxf(l, 1e-6), 0.0, 1.0)
			if out.is_empty():
				out.append(a.lerp(b, ta))
			out.append(a.lerp(b, tb))
		acc = s1
	if out.is_empty():
		out.append(sh[0])
		out.append(sh[sh.size() - 1])
	return out


func _dir_out(ref: int) -> Vector2:
	var sh := graph.shape(ref)
	var a := Vector2(sh[0].x, sh[0].y)
	for k in range(1, sh.size()):
		var b := Vector2(sh[k].x, sh[k].y)
		if a.distance_to(b) > 8.0 or k == sh.size() - 1:
			return (b - a).normalized()
	return Vector2.RIGHT


func _dir_in(ref: int) -> Vector2:
	var sh := graph.shape(ref)
	var n := sh.size()
	var b := Vector2(sh[n - 1].x, sh[n - 1].y)
	for k in range(n - 2, -1, -1):
		var a := Vector2(sh[k].x, sh[k].y)
		if a.distance_to(b) > 8.0 or k == 0:
			return (b - a).normalized()
	return Vector2.RIGHT


func _make_maneuvers(refs: PackedInt32Array, junctions: Array) -> void:
	var i := 0
	while i < junctions.size():
		var s: float = junctions[i][0]
		var k: int = junctions[i][1]
		var r_in := refs[k]
		var r_out := refs[k + 1]
		var e_in := r_in >> 1
		var e_out := r_out >> 1
		var node := graph.to_node(r_in)
		var options: Array[int] = []
		for r: int in graph.out_refs[node]:
			if r != (r_in ^ 1):
				options.append(r)
		var in_round := graph.e_flags[e_in] & RoadGraph.ROUNDABOUT != 0
		var out_round := graph.e_flags[e_out] & RoadGraph.ROUNDABOUT != 0
		var onto := graph.name_of(e_out)
		var onto_txt := (" onto " + onto) if onto != "" and onto != graph.name_of(e_in) else ""
		if out_round and not in_round:
			# count the exits until we leave the roundabout
			var exits := 0
			var j := i + 1
			var leave_name := ""
			while j < junctions.size():
				var rj := refs[junctions[j][1]]
				var rn := refs[junctions[j][1] + 1]
				var nd := graph.to_node(rj)
				for r: int in graph.out_refs[nd]:
					if graph.e_flags[r >> 1] & RoadGraph.ROUNDABOUT == 0:
						exits += 1
						break
				if graph.e_flags[rn >> 1] & RoadGraph.ROUNDABOUT == 0:
					leave_name = graph.name_of(rn >> 1)
					break
				j += 1
			var txt := "At the roundabout, take the %s exit" % _ordinal(maxi(1, exits))
			if leave_name != "":
				txt += " onto " + leave_name
			maneuvers.append({"s": s, "text": txt, "kind": "roundabout", "road": leave_name, "exits": maxi(1, exits)})
			i = j + 1
			continue
		# one intersection = one instruction: a junction box (dual carriageways, turn lanes) is many
		# nodes in the graph, but the driver makes one turn there
		var bt := {} if in_round else graph.box_turn(r_in, Array(refs.slice(k + 1, k + 14)))
		if not bt.is_empty():
			var j2 := i
			while j2 + 1 < junctions.size() and int(junctions[j2 + 1][1]) <= k + int(bt.count):
				j2 += 1
			var side: int = bt.side
			var ex: int = bt.exit
			var nm := graph.name_of(ex >> 1)
			var onto2 := (" onto " + nm) if nm != "" and nm != graph.name_of(e_in) else ""
			var m := {}
			var soft := absf(float(bt.angle)) < 60.0
			var n_l := graph.lanes_dir(r_in)
			var lr := graph.lanes_for(r_in, side)
			match side:
				RoadGraph.SIDE_LEFT: m = {"s": s, "text": ("Bear left" if soft else "Turn left") + onto2, "kind": "bear_left" if soft else "left"}
				RoadGraph.SIDE_RIGHT: m = {"s": s, "text": ("Bear right" if soft else "Turn right") + onto2, "kind": "bear_right" if soft else "right"}
				RoadGraph.SIDE_UTURN: m = {"s": s, "text": "Make a U-turn", "kind": "uturn"}
				_:
					# straight over: only worth saying when the mapped lanes send some lanes elsewhere
					if graph.turn_lanes(r_in).size() == n_l and lr.y - lr.x + 1 < n_l:
						m = {"s": s, "text": "Go straight on", "kind": "straight"}
			if not m.is_empty():
				m["road"] = nm
				if n_l >= 2 and lr.y - lr.x + 1 < n_l:
					m["lanes"] = [lr.x, lr.y, n_l]
					m["hint"] = _lane_hint(lr, n_l)
					m.text += " (" + m.hint + ")"
				maneuvers.append(m)
			i = j2 + 1
			continue
		if in_round or options.size() <= 1:
			i += 1
			continue
		var din := _dir_in(r_in)
		var dout := _dir_out(r_out)
		var ang := rad_to_deg(atan2(din.cross(dout), din.dot(dout)))   # + = left
		var c_in := graph.cls_of(e_in)
		var c_out := graph.cls_of(e_out)
		var text := ""
		var kind := ""
		if c_out.ends_with("_link") and not c_in.ends_with("_link") and c_in in ["motorway", "trunk"]:
			text = "Take the exit" + (" towards " + _next_major_name(refs, k + 1) if _next_major_name(refs, k + 1) != "" else "")
			kind = "exit_left" if ang > 0.0 else "exit_right"
		elif absf(ang) < 25.0:
			# straight on: only worth saying when another road also goes (almost) straight
			# (not when we simply stay on the main road past a slip road)
			var rival := 999.0
			var out_is_link := c_out.ends_with("_link")
			for r in options:
				if r == r_out:
					continue
				if not out_is_link and graph.cls_of(r >> 1).ends_with("_link") and not c_in.ends_with("_link"):
					continue
				var d := _dir_out(r)
				var a2 := rad_to_deg(atan2(din.cross(d), din.dot(d)))
				if absf(a2) < 40.0:
					rival = a2
			if rival != 999.0:
				text = ("Keep left" if ang > rival else "Keep right") + onto_txt
				kind = "keep_left" if ang > rival else "keep_right"
		elif absf(ang) < 60.0:
			text = ("Bear left" if ang > 0.0 else "Bear right") + onto_txt
			kind = "bear_left" if ang > 0.0 else "bear_right"
		elif absf(ang) < 150.0:
			text = ("Turn left" if ang > 0.0 else "Turn right") + onto_txt
			kind = "left" if ang > 0.0 else "right"
		else:
			text = "Make a U-turn"
			kind = "uturn"
		if text != "":
			maneuvers.append({"s": s, "text": text, "kind": kind, "lanes_in": graph.lanes_dir(r_in),
				"road": _next_major_name(refs, k + 1) if kind.begins_with("exit") else onto})
		i += 1
	maneuvers.append({"s": path_s[path_s.size() - 1], "text": "Arrive at " + dest_name, "kind": "arrive", "road": dest_name})
	# instructions close together are said as one ("Turn left, then turn right")
	var merged: Array = []
	for m in maneuvers:
		if not merged.is_empty() and m.s - merged[-1].s < 60.0 and merged[-1].kind != "arrive":
			var t: String = m.text
			merged[-1].text += ", then " + t.substr(0, 1).to_lower() + t.substr(1)
		else:
			merged.append(m)
	maneuvers = merged


## "left lane", "2 right lanes", "middle lane" for lanes lr (0 = rightmost) out of n.
static func _lane_hint(lr: Vector2i, n: int) -> String:
	var cnt := lr.y - lr.x + 1
	var side := "left" if lr.y == n - 1 else ("right" if lr.x == 0 else "middle")
	return ("%s lane" % side) if cnt == 1 else ("%d %s lanes" % [cnt, side])


func _next_major_name(refs: PackedInt32Array, from: int) -> String:
	for j in range(from, mini(refs.size(), from + 8)):
		var e := refs[j] >> 1
		if not graph.cls_of(e).ends_with("_link") and graph.name_of(e) != "":
			return graph.name_of(e)
	return ""


static func _ordinal(n: int) -> String:
	match n:
		1: return "1st"
		2: return "2nd"
		3: return "3rd"
	return "%dth" % n


# --- drawing -----------------------------------------------------------------------

func _update_line() -> void:
	if not show_line or not has_route():
		_line.mesh = null
		return
	var verts := PackedVector3Array()
	var i0 := _index_at(progress)
	var s_end := progress + LINE_AHEAD
	var pts := PackedVector3Array()
	pts.append(_point_at(progress))
	var i := i0 + 1
	while i < path.size() and path_s[i] < s_end:
		pts.append(path[i])
		i += 1
	if i < path.size():
		pts.append(_point_at(s_end))
	if pts.size() < 2:
		_line.mesh = null
		return
	var ge := graph.base_e - streamer.origin_e
	var gn := graph.base_n - streamer.origin_n
	var local := PackedVector3Array()
	for q in pts:
		local.append(Vector3(q.x + ge, q.z + LINE_LIFT, -(q.y + gn)))
	for k in local.size() - 1:
		var a := local[k]
		var b := local[k + 1]
		var d := Vector3(b.x - a.x, 0.0, b.z - a.z)
		if d.length_squared() < 1e-6:
			continue
		var side := Vector3(-d.z, 0.0, d.x).normalized() * (LINE_WIDTH * 0.5)
		verts.append_array([a - side, a + side, b + side, a - side, b + side, b - side])
	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = verts
	var mesh := ArrayMesh.new()
	if verts.size() > 0:
		mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
		mesh.surface_set_material(0, _mat)
	_line.mesh = mesh
	_line.global_transform = Transform3D.IDENTITY


func _point_at(s: float) -> Vector3:
	var i := _index_at(s)
	if i >= path.size() - 1:
		return path[path.size() - 1]
	var t := (s - path_s[i]) / maxf(path_s[i + 1] - path_s[i], 1e-3)
	return path[i].lerp(path[i + 1], t)
