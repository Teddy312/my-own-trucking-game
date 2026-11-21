class_name TrafficLights
extends Node3D
## Traffic signals from map_data/<map>.signals.json (tools/map/signals.py): one fixed-time controller per
## intersection, phase groups from the map (approaches running parallel or opposite share a green).
## AI traffic asks stops_on(ref) for the stop lines on a road-graph ref; the lamps near the player are
## lit with three MultiMeshes (red / amber / green) laid over the kit's dark lamp discs.

enum { GREEN, AMBER, RED }

const GREEN_S := 16.0            # base green per phase
const GREEN_PER_LANE := 3.0      # + per inbound lane of the busiest approach in the phase (max 3)
const AMBER_S := 3.0
const CLEAR_S := 2.0             # all red between phases
const PED_S := 10.0              # a crossing with one group (pedestrian lights) gets an all-red phase
const NEAR := 500.0              # lamps drawn within this distance of the player (m)
const LAMP_NODES := ["traffic_light/LampRed", "traffic_light/LampAmber", "traffic_light/LampGreen"]
const LAMP_COLOURS := [Color(1.0, 0.12, 0.06), Color(1.0, 0.62, 0.05), Color(0.25, 1.0, 0.55)]

var graph: RoadGraph
var streamer: MapStreamer
var junctions: Array = []       # [{p: Vector2 grid, phases: [{group, green}], cycle, offset, apps: [...]}]
var _stops := {}                # ref -> Array of [s_stop, junction idx, group]
var _time := 0.0
var _mm: Array[MultiMesh] = []
var _near: Array = []           # [junction idx, group, Transform basis+grid pos] of heads near the player
var _near_at := Vector2(INF, INF)
var _last_key := ""
var _redraw := 0.0


static func load_for(map_dir: String, roads_file: String, road_graph: RoadGraph, map: MapStreamer) -> TrafficLights:
	var path := map_dir.path_join(roads_file.get_basename() + ".signals.json")
	if not FileAccess.file_exists(path):
		return null
	var data: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not data is Dictionary:
		return null
	var tl := TrafficLights.new()
	tl.graph = road_graph
	tl.streamer = map
	tl._build(data)
	return tl


func _init() -> void:
	name = "TrafficLights"


func _build(data: Dictionary) -> void:
	var t0 := Time.get_ticks_msec()
	var matched := 0
	var total := 0
	for j: Dictionary in data.get("junctions", []):
		var ji := junctions.size()
		var apps: Array = j.approaches
		var groups: Array = j.groups
		var phases := []
		for g in groups.size():
			var lanes := 1
			for ai: int in groups[g]:
				var a: Dictionary = apps[ai]
				lanes = maxi(lanes, clampi(int(round((float(a.hi) - float(a.lo)) / 3.2)), 1, 3))
			phases.append({"group": g, "green": GREEN_S + GREEN_PER_LANE * (lanes - 1)})
		if groups.size() == 1:
			phases.append({"group": -1, "green": PED_S})
		var cycle := 0.0
		for ph: Dictionary in phases:
			cycle += float(ph.green) + AMBER_S + CLEAR_S
		var jd := {"p": Vector2(j.p[0], j.p[1]), "phases": phases, "cycle": cycle,
			"offset": float(absi(hash(int(j.id) * 7919 + 13)) % 1000) / 1000.0 * cycle, "apps": apps}
		junctions.append(jd)
		for ai in apps.size():
			var a: Dictionary = apps[ai]
			total += 1
			var t := Vector2(a.t[0], a.t[1])
			var hit := graph.nearest(float(a.p[0]) - graph.base_e, float(a.p[1]) - graph.base_n, float(a.z), t, 12.0)
			if hit.is_empty() or float(hit.dist) > 8.0:
				continue
			var ref: int = hit.ref
			# the matched direction must run along the approach (not the opposite carriageway)
			var e: int = hit.edge
			var a0 := graph.point(graph.e_p0[e])
			var a1 := graph.point(graph.e_p0[e] + graph.e_np[e] - 1)
			var dir := Vector2(a1.x - a0.x, a1.y - a0.y) * (1.0 if int(hit.dir) == 0 else -1.0)
			if dir.length() > 1.0 and dir.normalized().dot(t) < -0.3:
				continue
			if not _stops.has(ref):
				_stops[ref] = []
			(_stops[ref] as Array).append([float(hit.along), ji, int(a.group)])
			matched += 1
	print("Traffic lights: %d intersections, %d of %d approaches on the road graph (%d ms)" % [
		junctions.size(), matched, total, Time.get_ticks_msec() - t0])


func _ready() -> void:
	for i in 3:
		var mm := MultiMesh.new()
		mm.transform_format = MultiMesh.TRANSFORM_3D
		mm.mesh = KitMeshes.mesh(LAMP_NODES[i])
		_mm.append(mm)
		var mmi := MultiMeshInstance3D.new()
		mmi.name = ["Red", "Amber", "Green"][i]
		mmi.multimesh = mm
		var m := StandardMaterial3D.new()
		m.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
		m.albedo_color = LAMP_COLOURS[i]
		mmi.material_override = m
		mmi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		add_child(mmi)


## Light state for one group of a junction at the current time (GREEN / AMBER / RED).
func state(ji: int, group: int) -> int:
	var j: Dictionary = junctions[ji]
	var t := fposmod(_time + float(j.offset), float(j.cycle))
	for ph: Dictionary in j.phases:
		var g := float(ph.green)
		if t < g + AMBER_S + CLEAR_S:
			if int(ph.group) != group:
				return RED
			return GREEN if t < g else (AMBER if t < g + AMBER_S else RED)
		t -= g + AMBER_S + CLEAR_S
	return RED


## Seconds until this group's light changes next (for AI and tests).
func time_left(ji: int, group: int) -> float:
	var j: Dictionary = junctions[ji]
	var st := state(ji, group)
	var dt := 0.0
	while dt < float(j.cycle) and state_at(ji, group, _time + dt) == st:
		dt += 0.5
	return dt


func state_at(ji: int, group: int, at: float) -> int:
	var keep := _time
	_time = at
	var s := state(ji, group)
	_time = keep
	return s


## Stop lines on a ref: Array of [s along the ref, junction idx, group] (empty when none).
func stops_on(ref: int) -> Array:
	return _stops.get(ref, [])


func has_stops(ref: int) -> bool:
	return _stops.has(ref)


func _process(delta: float) -> void:
	_time += delta
	_redraw -= delta
	var t: Node3D = streamer.target if streamer else null
	if t == null or _mm.is_empty():
		return
	var g := streamer.local_to_grid_precise(t.global_position)
	var pp := Vector2(g[0], g[1])
	if pp.distance_to(_near_at) > 100.0:
		_collect(pp)
	# redraw when any lamp near the player changes (or the origin moved: every second anyway)
	var key := ""
	for h: Array in _near:
		key += str(state(h[0], h[1]))
	if key != _last_key or _redraw <= 0.0:
		_last_key = key
		_redraw = 1.0
		_draw_lamps()


func _collect(pp: Vector2) -> void:
	_near_at = pp
	_near.clear()
	for ji in junctions.size():
		var j: Dictionary = junctions[ji]
		if (j.p as Vector2).distance_to(pp) > NEAR:
			continue
		for a: Dictionary in j.apps:
			for h: Array in a.heads:
				_near.append([ji, int(a.group), h])


func _draw_lamps() -> void:
	var lists := [[], [], []]
	for n: Array in _near:
		var h: Array = n[2]
		var b := Basis(Vector3.UP, float(h[3]))
		var pos := streamer.grid_to_local(float(h[0]), float(h[1]), float(h[2]))
		pos += b * Vector3(0, 0, -0.006)          # just in front of the dark lamp disc (faces -Z)
		var st := state(n[0], n[1])
		lists[[2, 1, 0][st]].append(Transform3D(b, pos))   # GREEN -> mesh 2, AMBER -> 1, RED -> 0
	for i in 3:
		var l: Array = lists[i]
		_mm[i].instance_count = l.size()
		for k in l.size():
			_mm[i].set_instance_transform(k, l[k])
