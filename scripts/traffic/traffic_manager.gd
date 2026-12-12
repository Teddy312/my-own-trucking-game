class_name TrafficManager
extends Node3D
## AI traffic, simple version: cars, vans and lorries drive the road graph in a bubble around
## the player. Each keeps to a lane (right-hand traffic, lane offsets from the edge's lane
## count), follows the vehicle ahead with the Intelligent Driver Model, slows for bends, and
## gives way at junctions when coming from a smaller road or onto a roundabout. At the end of
## an edge it picks a plausible next edge (no U-turns unless it's a dead end).
## Vehicles are kinematic bodies: the player can hit them; they stop for the player.
## Density: Settings "traffic_density" (0 off, 0.5 quiet, 1 normal, 1.5 busy).

const BUBBLE := 1100.0           # despawn beyond this (m)
const SPAWN_MIN := 380.0         # spawn this far away or more (not in your face)...
const SPAWN_MAX := 950.0         # ...but within this
const BASE_COUNT := 170          # vehicles at density 1 (busy 1.5 = 255)
const DECIDE_EVERY := 4         # physics ticks per traffic decision (120 Hz physics -> 30 Hz)
const GRID := 50.0               # m, spatial hash of vehicle positions (rebuilt every tick)
const LANE_W := 3.4
const A_MAX := 1.4               # IDM acceleration (m/s²), scaled per kind
const B_COMF := 2.0              # comfortable braking
const S0 := 2.5                  # standstill gap (m)
const LAT_ACC := 2.2             # m/s² in bends
const PLAYER_LEN := 7.0          # the tractor (bumper to frame end); a trailer adds its own length

var graph: RoadGraph
var streamer: MapStreamer
var truck: Truck
var jobs: JobManager             # to see the player's trailer
var lights: TrafficLights        # traffic signals (null on maps without them)
var ignore_player := false       # tests: the truck is parked out of the way and isn't an obstacle
var vehicles: Array[TrafficVehicle] = []
var enabled := true
var initial_min := 120.0         # first fill (start / teleport): this close, later spawns stay out of sight

var _rng := RandomNumberGenerator.new()
var _next_id := 1
var _geo := {}                   # ref -> {pts: PackedVector3Array, s: PackedFloat32Array}
var _spawn_t := 0.0
var _by_ref := {}                # ref -> Array of vehicles on it (rebuilt each tick)
var _initial := true
var _last_pp := Vector2(INF, INF)  # player graph pos last tick (to spot teleports)
var _zip := {}                   # Vector3i(lo id, hi id, merge ref) -> first id: sticky merge order
var _tick := 0
var cost_ms := 0.0               # smoothed time per physics tick spent on traffic
var prof := {}                   # tests: accumulated usec per part (step, lane, move)
var _decide_dt := 0.0
var _grid := {}                  # Vector2i cell -> Array of [vehicle, Vector2 pos]
var _upcoming := {}              # ref -> Array of [vehicle, dist to its start, lane on it, ref before, lane before]
var _turn_cache := {}            # Vector2i(ref, next ref) -> indicator side (1 left, -1 right, 0)
var _time := 0.0
const LOOK := 230.0              # how far ahead vehicles plan / look for leaders and merges


func _init(road_graph: RoadGraph, map: MapStreamer) -> void:
	graph = road_graph
	_has_lanes = graph != null and graph.has_lanes()
	if graph != null:
		_nl.resize(graph.edge_count * 2)
		for r in graph.edge_count * 2:
			_nl[r] = graph.lanes_dir(r)
		if _has_lanes:
			_flat.resize(graph.edge_count * 2)
			_flat_c.resize(graph.edge_count * 16)
	streamer = map
	name = "Traffic"


func _ready() -> void:
	_rng.randomize()
	process_physics_priority = 100   # after anything that teleports the truck this frame


func target_count() -> int:
	if not enabled:
		return 0
	return int(BASE_COUNT * float(Settings.get_value("traffic_density", 1.0)))


# --- geometry ------------------------------------------------------------------

func _geom(ref: int) -> Dictionary:
	var g: Variant = _geo.get(ref)
	if g != null:
		return g
	var pts := graph.shape(ref)
	var s := PackedFloat32Array()
	s.resize(pts.size())
	var acc := 0.0
	for i in pts.size():
		if i > 0:
			acc += Vector2(pts[i].x - pts[i - 1].x, pts[i].y - pts[i - 1].y).length()
		s[i] = acc
	var d := {"pts": pts, "s": s, "len": acc}
	if graph.has_lanes():
		# lane centres per shape point (m right of the shape line), and whether they change along the edge
		var nl := graph.lanes_dir(ref)
		var lc := PackedFloat32Array()
		lc.resize(pts.size() * nl)
		var flat := true
		for i in pts.size():
			for ln in nl:
				var c := graph.lane_centre(ref, ln, i)
				lc[i * nl + ln] = c
				if absf(c - lc[ln]) > 0.03:
					flat = false
		d["lc"] = lc
		d["nl"] = nl
		d["flat"] = flat
		_flat[ref] = 1 if flat and nl <= 8 else 2
		if flat and nl <= 8:
			for ln in nl:
				_flat_c[ref * 8 + ln] = lc[ln]
	_geo[ref] = d
	return d


func lanes_of(ref: int) -> int:
	return _nl[ref]


const LANE_THERE := 2.0     # m: a lane narrower than this is opening / closing, not a lane to pick

## Lateral offset (+ = right of the drawn centreline, in travel direction) of a lane at distance s along
## ref. Graph v6: the middle of the lane as marked (the lane model: lanes carry on across the joins of
## road pieces, a lane that opens / closes does so on its own side). s < 0 = the start of the edge.
## Older maps: lanes of LANE_W spread round the centre line.
func lane_offset(ref: int, lane: int, s := -1.0) -> float:
	var e := ref >> 1
	var n := lanes_of(ref)
	lane = clampi(lane, 0, n - 1)
	if _has_lanes:
		var fl := _flat[ref]
		if fl == 1:
			return _flat_c[ref * 8 + lane]      # (most edges: the lanes keep their place along the edge)
		var g := _geom(ref)
		if fl == 0 and _flat[ref] == 1:
			return _flat_c[ref * 8 + lane]
		var lc: PackedFloat32Array = g.lc
		if s <= 0.0:
			return lc[lane]
		var ss: PackedFloat32Array = g.s
		var m := ss.size()
		if s >= ss[m - 1]:
			return lc[(m - 1) * n + lane]
		var i := clampi(ss.bsearch(s), 1, m - 1)
		var t := (s - ss[i - 1]) / maxf(ss[i] - ss[i - 1], 1e-4)
		var a := lc[(i - 1) * n + lane]
		return a + (lc[i * n + lane] - a) * t
	if graph.e_flags[e] & RoadGraph.ONEWAY != 0:
		return ((n - 1) / 2.0 - lane) * LANE_W
	return (n - lane - 0.5) * LANE_W


## Width of a lane at the start (at_end = false) or end of ref; LANE_W on older maps.
func lane_width_at(ref: int, lane: int, at_end: bool) -> float:
	if not graph.has_lanes():
		return LANE_W
	return graph.lane_width(ref, clampi(lane, 0, lanes_of(ref) - 1), graph.e_np[ref >> 1] - 1 if at_end else 0)


var _carry_cache := {}
var _has_lanes := false      # graph v6 (set when the graph is known)
var _nl := PackedByteArray()          # lanes per ref in its travel direction
var _flat := PackedByteArray()        # per ref: 0 not looked at, 1 lanes keep their offset along the edge, 2 they move
var _flat_c := PackedFloat32Array()   # per ref x 8 lanes: that offset

## The lane on ref r that lane `lane` of the ref before it (prev) runs on into. Graph v6: where the two
## carry straight on, the lane of r whose middle lies nearest (the lanes are pinned to each other at the
## join, so that is the same lane; an opening lane has no width there and is never picked by accident);
## at a corner, or on older maps: the same index from the right.
func carry_lane(prev: int, lane: int, r: int) -> int:
	var n_new := lanes_of(r)
	if not graph.has_lanes() or n_new == 1:
		return clampi(lane, 0, n_new - 1)
	var key := ((prev << 24) | r) << 3 | (lane & 7)
	var hit: int = _carry_cache.get(key, -1)
	if hit >= 0:
		return hit
	var out := clampi(lane, 0, n_new - 1)
	var gp := _geom(prev)
	var ea: Array = sample(prev, gp.len)
	var eb: Array = sample(r, 0.0)
	var da: Vector2 = ea[1]
	var db: Vector2 = eb[1]
	if da.dot(db) > 0.82:
		var pa: Vector3 = ea[0]
		var pb: Vector3 = eb[0]
		var a := Vector2(pa.x, pa.y) + Vector2(da.y, -da.x) * lane_offset(prev, lane, gp.len)
		var best := INF
		for ln in n_new:
			var b := Vector2(pb.x, pb.y) + Vector2(db.y, -db.x) * lane_offset(r, ln, 0.0)
			var d := a.distance_to(b)
			# a lane with no width yet (it opens further on) only wins when nothing else is near
			if lane_width_at(r, ln, false) < LANE_THERE:
				d += 1.0
			if d < best:
				best = d
				out = ln
	_carry_cache[key] = out
	return out


## Point (graph x, y, h) and unit direction on a ref at distance s.
func sample(ref: int, s: float) -> Array:
	var g := _geom(ref)
	var pts: PackedVector3Array = g.pts
	var ss: PackedFloat32Array = g.s
	var n := pts.size()
	if n < 2:
		return [pts[0] if n > 0 else Vector3.ZERO, Vector2.UP]
	s = clampf(s, 0.0, ss[n - 1])
	var i := ss.bsearch(s)
	i = clampi(i, 1, n - 1)
	var a := pts[i - 1]
	var b := pts[i]
	var seg := maxf(ss[i] - ss[i - 1], 1e-4)
	var t := (s - ss[i - 1]) / seg
	var dir := Vector2(b.x - a.x, b.y - a.y).normalized()
	return [a.lerp(b, t), dir]


## Curvature-limited speed ahead on a ref from s (looks ~60 m ahead within the edge).
func _bend_speed(ref: int, s: float, v_cap: float) -> float:
	var g := _geom(ref)
	var pts: PackedVector3Array = g.pts
	var ss: PackedFloat32Array = g.s
	var i := clampi(ss.bsearch(s), 1, pts.size() - 1)
	var v := v_cap
	var k := i
	while k < pts.size() - 1 and ss[k] - s < 70.0:
		var d0 := Vector2(pts[k].x - pts[k - 1].x, pts[k].y - pts[k - 1].y)
		var d1 := Vector2(pts[k + 1].x - pts[k].x, pts[k + 1].y - pts[k].y)
		var ang := absf(d0.angle_to(d1))
		var seg := (d0.length() + d1.length()) * 0.5
		if ang > 0.01 and seg > 0.1:
			var r := seg / ang
			var vb := sqrt(LAT_ACC * r)
			# allow braking distance to it
			var dist := maxf(0.0, ss[k] - s)
			v = minf(v, sqrt(vb * vb + 2.0 * B_COMF * dist))
		k += 1
	return v


func _pick_next(ref: int) -> int:
	var node := graph.to_node(ref)
	var outs: Array = graph.out_refs[node]
	var back := ref ^ 1
	var din := _dir_end(ref)
	var best := -1
	var cands: Array = []
	var weights: Array = []
	for r: int in outs:
		if r == back:
			continue
		var dout := _dir_start(r)
		var straight := din.dot(dout)          # 1 = straight on
		var w := 0.3 + maxf(0.0, straight) * 2.0
		# stay on the same kind of road a little more often
		if graph.e_cls[r >> 1] == graph.e_cls[ref >> 1]:
			w *= 1.6
		if graph.e_cls[r >> 1] >= 12:          # living streets / service
			w *= 0.3
		cands.append(r)
		weights.append(w)
	if cands.is_empty():
		return back if graph.e_flags[ref >> 1] & RoadGraph.ONEWAY == 0 else -1
	var total := 0.0
	for w in weights:
		total += w
	var x := _rng.randf() * total
	for i in cands.size():
		x -= weights[i]
		if x <= 0.0:
			best = cands[i]
			break
	return best if best >= 0 else cands[0]


## Keep ~LOOK m of route planned ahead; next_ref = path[0] (-1 at a one-way dead end).
func _extend_path(v: TrafficVehicle) -> void:
	var ahead: float = _geom(v.ref).len - v.s
	for r in v.path:
		ahead += _geom(r).len
	var last: int = v.path[v.path.size() - 1] if not v.path.is_empty() else v.ref
	while ahead < LOOK and v.path.size() < 10:
		var r := _pick_next(last)
		if r < 0:
			break
		v.path.append(r)
		ahead += _geom(r).len
		last = r
	v.next_ref = v.path[0] if not v.path.is_empty() else -1


func _dir_start(ref: int) -> Vector2:
	var p0: Array = sample(ref, 0.0)
	var p1: Array = sample(ref, minf(8.0, _geom(ref).len))
	return Vector2((p1[0] as Vector3).x - (p0[0] as Vector3).x, (p1[0] as Vector3).y - (p0[0] as Vector3).y).normalized()


func _dir_end(ref: int) -> Vector2:
	var L: float = _geom(ref).len
	var p0: Array = sample(ref, maxf(0.0, L - 8.0))
	var p1: Array = sample(ref, L)
	return Vector2((p1[0] as Vector3).x - (p0[0] as Vector3).x, (p1[0] as Vector3).y - (p0[0] as Vector3).y).normalized()


# --- spawning ------------------------------------------------------------------

func _player_graph_pos() -> Vector2:
	var g := streamer.local_to_grid_precise(truck.global_position)
	return Vector2(g[0] - graph.base_e, g[1] - graph.base_n)


func _spawn_one(pp: Vector2, rmin: float, rmax: float, attempts := 12) -> void:
	for attempt in attempts:
		var ang := _rng.randf() * TAU
		var rad := sqrt(_rng.randf_range(rmin * rmin, rmax * rmax))
		var p := pp + Vector2(cos(ang), sin(ang)) * rad
		var cell: Variant = graph._grid.get(Vector2i(floori(p.x / RoadGraph.CELL), floori(p.y / RoadGraph.CELL)))
		if cell == null or (cell as Array).is_empty():
			continue
		var e: int = cell[_rng.randi() % (cell as Array).size()]
		var cls := graph.e_cls[e]
		var w: float = [4.0, 1.5, 3.0, 1.5, 2.5, 1.0, 2.0, 1.0, 1.5, 0.8, 0.8, 0.4, 0.1, 0.15, 0.4][mini(cls, 14)]
		if _rng.randf() * 4.0 > w:
			continue
		var dir := 0
		if graph.e_flags[e] & RoadGraph.ONEWAY == 0 and _rng.randf() < 0.5:
			dir = 1
		var ref := e * 2 + dir
		var L: float = _geom(ref).len
		if L < 10.0:
			continue
		var s := _rng.randf_range(0.0, L)
		var lane := _rng.randi() % lanes_of(ref)
		if not _free(ref, lane, s, 25.0):
			continue
		var pos: Vector3 = sample(ref, s)[0]
		if Vector2(pos.x, pos.y).distance_to(pp) < rmin:
			continue
		_add(ref, s, lane)
		return


func _free(ref: int, lane: int, s: float, gap: float) -> bool:
	var p: Vector3 = sample(ref, s)[0]
	var q := Vector2(p.x, p.y)
	for v in vehicles:
		if v.ref == ref and v.lane == lane and absf(v.s - s) < gap + v.length:
			return false
	# also across edge ends (the edge before/after) and other lanes close by
	for e: Array in _near(q, gap + 17.0):
		var v: TrafficVehicle = e[0]
		if (e[1] as Vector2).distance_to(q) < gap + v.length:
			return false
	return true


## Vehicles (as [vehicle, pos]) in the grid cells within r of p (positions from this tick).
func _near(p: Vector2, r: float) -> Array:
	var out: Array = []
	var c0 := Vector2i(floori((p.x - r) / GRID), floori((p.y - r) / GRID))
	var c1 := Vector2i(floori((p.x + r) / GRID), floori((p.y + r) / GRID))
	for gy in range(c0.y, c1.y + 1):
		for gx in range(c0.x, c1.x + 1):
			var cell: Variant = _grid.get(Vector2i(gx, gy))
			if cell == null:
				continue
			# the grid is rebuilt on decision ticks only: skip vehicles removed since then
			# (freed ones made a typed assignment fail and froze the game)
			for e: Array in cell:
				var o: Object = e[0]
				if is_instance_valid(o) and not o.is_queued_for_deletion():
					out.append(e)
	return out


func _add(ref: int, s: float, lane: int) -> void:
	var cls := graph.e_cls[ref >> 1]
	var k := TrafficVehicle.Kind.CAR
	var x := _rng.randf()
	var heavy := 0.35 if cls <= 3 else 0.12
	if x < heavy * 0.6:
		k = TrafficVehicle.Kind.SEMI
	elif x < heavy:
		k = TrafficVehicle.Kind.RIGID
	elif x < heavy + 0.12:
		k = TrafficVehicle.Kind.VAN
	var palette := [Color(0.85, 0.85, 0.86), Color(0.12, 0.12, 0.13), Color(0.55, 0.57, 0.6), Color(0.7, 0.1, 0.1),
		Color(0.1, 0.25, 0.55), Color(0.92, 0.92, 0.9), Color(0.2, 0.4, 0.25), Color(0.6, 0.5, 0.3)]
	var v := TrafficVehicle.new()
	v.setup(k, palette[_rng.randi() % palette.size()], _next_id)
	_next_id += 1
	v.ref = ref
	v.s = s
	v.lane = lane
	v.offset = lane_offset(ref, lane, s)
	v.desired_factor = _rng.randf_range(0.9, 1.08) if k == TrafficVehicle.Kind.CAR else _rng.randf_range(0.95, 1.0)
	v.gap_time = _rng.randf_range(1.1, 1.8)
	v.speed = _limit(ref, k) * 0.8
	_place(v)                             # sets its transform before it enters the world
	add_child(v)
	if v.trailer != null:
		add_child(v.trailer)
	vehicles.append(v)
	var vp: Vector3 = sample(ref, s)[0]       # visible to _free() for the rest of this tick
	var cell := Vector2i(floori(vp.x / GRID), floori(vp.y / GRID))
	if not _grid.has(cell):
		_grid[cell] = []
	(_grid[cell] as Array).append([v, Vector2(vp.x, vp.y)])


func _limit(ref: int, k: TrafficVehicle.Kind) -> float:
	var kmh := float(graph.e_speed[ref >> 1])
	if kmh <= 0.0:
		kmh = 50.0
	if k == TrafficVehicle.Kind.SEMI or k == TrafficVehicle.Kind.RIGID:
		kmh = minf(kmh, 80.0)
	return kmh / 3.6


# --- simulation ----------------------------------------------------------------

func _physics_process(delta: float) -> void:
	if truck == null or graph == null:
		return
	# Decisions (spawning, leaders, merging, giving way -> acceleration) run at ~30 Hz;
	# motion and placement every physics tick. Traffic cost 4.5 ms/tick at 150 vehicles before.
	var t0 := Time.get_ticks_usec()
	_physics_tick(delta)
	cost_ms = lerpf(cost_ms, (Time.get_ticks_usec() - t0) / 1000.0, 0.02)


func _physics_tick(delta: float) -> void:
	_tick += 1
	_decide_dt += delta
	if _tick % DECIDE_EVERY != 0:
		var tm := Time.get_ticks_usec()
		_move_all(delta)
		prof["move"] = int(prof.get("move", 0)) + Time.get_ticks_usec() - tm
		return
	var ddt := _decide_dt
	_decide_dt = 0.0
	var pp := _player_graph_pos()
	var want := target_count()
	if _last_pp.x != INF and pp.distance_to(_last_pp) > 40.0:
		_clear_around_player(40.0)       # teleported: don't leave the truck inside a car
	_last_pp = pp
	# despawn far / stuck ones, spawn up to the target
	for v in vehicles.duplicate():
		var p: Vector3 = sample(v.ref, v.s)[0]
		if Vector2(p.x, p.y).distance_to(pp) > BUBBLE or (v.waiting > 60.0 and Vector2(p.x, p.y).distance_to(pp) > 150.0):
			_remove(v)
	while vehicles.size() > want:
		_remove(vehicles[vehicles.size() - 1])
	_spawn_t -= ddt
	if vehicles.size() < want and _spawn_t <= 0.0:
		var n := mini(want - vehicles.size(), want if _initial else 10)
		for i in n:
			_spawn_one(pp, initial_min if _initial else SPAWN_MIN, SPAWN_MAX, 40 if _initial else 20)
		_initial = false
		_spawn_t = 0.5
	# index by ref for leader search, and who is heading into which ref
	_by_ref.clear()
	_upcoming.clear()
	_grid.clear()
	for v in vehicles:
		var vp: Vector3 = sample(v.ref, v.s)[0]
		var dpl := Vector2(vp.x, vp.y).distance_to(pp)
		v.place_every = 1 if dpl < 250.0 else (2 if dpl < 600.0 else 4)
		var cell := Vector2i(floori(vp.x / GRID), floori(vp.y / GRID))
		if not _grid.has(cell):
			_grid[cell] = []
		(_grid[cell] as Array).append([v, Vector2(vp.x, vp.y)])
	for v in vehicles:
		_extend_path(v)
		if not _by_ref.has(v.ref):
			_by_ref[v.ref] = []
		(_by_ref[v.ref] as Array).append(v)
		var d: float = _geom(v.ref).len - v.s
		var lane := v.lane
		var prev := v.ref
		for r in v.path:
			if d > LOOK:
				break
			var ln := carry_lane(prev, lane, r)
			if not _upcoming.has(r):
				_upcoming[r] = []
			(_upcoming[r] as Array).append([v, d, ln, prev, lane])
			d += _geom(r).len
			prev = r
			lane = ln
	if _zip.size() > 300:
		_prune_zip()
	var obstacles := _player_obstacles()
	_time += ddt
	var tp := Time.get_ticks_usec()
	var half := (_tick / DECIDE_EVERY) % 2
	for v in vehicles:
		if v.place_every >= 4 and (v.id + half) % 2 == 1:
			continue                # > 600 m away: decides at 15 Hz (keeps its last acceleration)
		_step(v, ddt * (2.0 if v.place_every >= 4 else 1.0), obstacles)
		v.indicator = _signal(v)
		v.braking = v.acc < -0.7 or (v.speed < 0.5 and v.acc <= 0.05)
		var on := v.indicator != 0 and fmod(_time + float(v.id % 97) * 0.0131, 0.8) < 0.45
		v.set_lamps(v.indicator, on, v.braking)
	prof["decide"] = int(prof.get("decide", 0)) + Time.get_ticks_usec() - tp
	tp = Time.get_ticks_usec()
	_move_all(delta)
	prof["move_decide_tick"] = int(prof.get("move_decide_tick", 0)) + Time.get_ticks_usec() - tp


func _move_all(delta: float) -> void:
	var gone: Array = []
	for v in vehicles:
		if not _advance(v, delta):
			gone.append(v)
	for v in gone:
		_remove(v)
	for v in vehicles:
		# far away the body is placed less often (can't be seen; ~half the traffic cost was placing)
		if v.place_every == 1 or (_tick + v.id) % v.place_every == 0 or v.guard > 0:
			_place(v)


func _remove(v: TrafficVehicle) -> void:
	vehicles.erase(v)
	if v.trailer != null:
		if v.trailer.get_parent():
			v.trailer.get_parent().remove_child(v.trailer)
		v.trailer.queue_free()
	if v.get_parent():
		v.get_parent().remove_child(v)   # out of the physics space right away
	v.queue_free()


func _clear_around_player(r: float) -> void:
	for ob in _player_obstacles():
		var c: Vector2 = ob[0]
		for v in vehicles.duplicate():
			var p: Vector3 = sample(v.ref, v.s)[0]
			if Vector2(p.x, p.y).distance_to(c) < r + float(ob[2]) * 0.5:
				_remove(v)


## The player's truck (and trailer) as obstacles: [graph pos, heading, half length, speed].
func _player_obstacles() -> Array:
	var out := []
	if ignore_player:
		return out
	var parts: Array = [[truck, PLAYER_LEN]]
	if jobs and jobs.trailer:
		parts.append([jobs.trailer, Trailer.LENGTH])
	for part in parts:
		var n: Node3D = part[0]
		var g := streamer.local_to_grid_precise(n.global_position)
		var fw := n.global_basis.z
		out.append([Vector2(g[0] - graph.base_e, g[1] - graph.base_n), Vector2(fw.x, -fw.z).normalized(),
			float(part[1]), truck.speed_kmh / 3.6])
	return out


## Returns false when the vehicle should go (dead end of a one-way road).
func _step(v: TrafficVehicle, delta: float, obstacles: Array) -> bool:
	var L: float = _geom(v.ref).len
	var v0 := _limit(v.ref, v.kind) * v.desired_factor
	v0 = minf(v0, _bend_speed(v.ref, v.s, v0))
	# gap to the leader: same lane on this edge, else the first one in our lane further along the path
	var gap := INF
	var lead_v := 0.0
	for o in _by_ref.get(v.ref, []):
		if o != v and o.s > v.s and (o.lane == v.lane or (o.changing > 0.0 and o.lane_from == v.lane)):
			var d: float = o.s - v.s - (o.length + v.length) * 0.5
			if d < gap:
				gap = d
				lead_v = o.speed
	var dist := L - v.s
	var lane := v.lane
	var prev := v.ref
	var window := maxf(70.0, v.speed * 5.0 + 25.0)
	for r in v.path:
		if dist > LOOK or dist > gap:
			break
		var ln := carry_lane(prev, lane, r)
		var found := false
		for o in _by_ref.get(r, []):
			if o.lane == ln or (o.changing > 0.0 and o.lane_from == ln):
				found = true
				var d: float = dist + o.s - (o.length + v.length) * 0.5
				if d < gap:
					gap = d
					lead_v = o.speed
		# merging: others heading into the same lane of r from another edge or lane go one
		# after the other (zip). The order is decided once per pair and kept, so two cars side
		# by side don't keep swapping who goes first; a minor road gives way to the main one.
		if dist < window:
			for e: Array in _upcoming.get(r, []):
				var o: TrafficVehicle = e[0]
				if o == v or int(e[2]) != ln:
					continue
				if int(e[3]) == prev and int(e[4]) == lane:
					continue                   # same chain as us: a normal leader / follower
				var o_to: float = e[1]
				if _zip_first(v, o, r, prev, int(e[3]), dist, o_to) == o.id:
					var d: float = dist - o_to - (o.length + v.length) * 0.5
					if d < gap:
						gap = d
						lead_v = o.speed
		if found:
			break
		dist += _geom(r).len
		prev = r
		lane = ln
	# the player: anything within half a lane of our path ahead
	var me: Array = sample(v.ref, v.s)
	var mp: Vector3 = me[0]
	var mdir: Vector2 = me[1]
	var right := Vector2(mdir.y, -mdir.x)
	var mpos := Vector2(mp.x, mp.y) + right * v.offset
	var to_lane := lane_offset(v.ref, v.lane, v.s) - v.offset      # still sliding into the target lane
	for ob in obstacles:
		var rel: Vector2 = ob[0] - mpos
		var ahead := rel.dot(mdir)
		var lat := minf(absf(rel.dot(right)), absf(rel.dot(right) - to_lane))
		if ahead > 0.0 and ahead < 80.0 and lat < 2.6:
			var d: float = ahead - (float(ob[2]) * 0.5 + v.length * 0.5) - 1.0
			if d < gap:
				gap = d
				lead_v = maxf(0.0, ob[3])
	# traffic lights: stop at a red (or an amber it can still stop for) on this edge or the path ahead
	var signalled := false
	if lights:
		var sd := 0.0                      # distance from v to the start of the ref being checked
		var r := v.ref
		var k := -1
		while sd - v.s < 120.0 and sd - v.s < gap:
			for st: Array in lights.stops_on(r):
				var d: float = sd + float(st[0]) - v.s
				if k == -1:
					signalled = true          # approaching, or just past, a stop line: no give-way here
				if d < -1.0:
					continue
				var light := lights.state(int(st[1]), int(st[2]))
				var stop := light == TrafficLights.RED or (light == TrafficLights.AMBER and d > v.speed * v.speed / 6.0 + 2.0)
				if stop and d > -0.5:
					var dd := d - v.length * 0.5 - 1.0
					if dd < gap:
						gap = maxf(dd, 0.0)
						lead_v = 0.0
			sd += _geom(r).len
			k += 1
			if k >= v.path.size():
				break
			r = v.path[k]
	if lights and not signalled and v.prev_ref >= 0 and v.s < 40.0 and lights.has_stops(v.prev_ref):
		signalled = true                   # crossing the junction on its inner connectors
	v.at_light = signalled
	# give way: coming off a smaller road into a junction, or onto a roundabout
	var to_end := L - v.s
	v.yielding = to_end < 30.0 and v.next_ref >= 0 and not signalled and _must_yield(v)
	if v.yielding:
		var d := to_end - 4.0 - v.length * 0.5
		if d < gap:
			gap = maxf(d, 0.0)
			lead_v = 0.0
	# IDM
	v.v0 = v0
	v.acc = _idm(v, v0, gap, lead_v)
	v.lc_timer -= delta
	v.lc_cooldown -= delta
	if v.lc_timer <= 0.0:
		v.lc_timer = 1.0 + float(v.id % 5) * 0.1
		var tl := Time.get_ticks_usec()
		_lane_change(v, gap, lead_v, obstacles, signalled)
		prof["lane"] = int(prof.get("lane", 0)) + Time.get_ticks_usec() - tl
	return true


func _idm(v: TrafficVehicle, v0: float, gap: float, lead_v: float) -> float:
	var a := A_MAX * (0.6 if v.kind >= TrafficVehicle.Kind.RIGID else 1.0)
	var free := 1.0 - pow(v.speed / maxf(v0, 0.5), 4.0)
	var inter := 0.0
	if gap < INF:
		var s_star := S0 + maxf(0.0, v.speed * v.gap_time + v.speed * (v.speed - lead_v) / (2.0 * sqrt(a * B_COMF)))
		inter = pow(s_star / maxf(gap, 0.3), 2.0)
	return clampf(a * (free - inter), -8.0, a)


## o occupies lane ln (also its old lane while it is still sliding across).
static func _in_lane(o: TrafficVehicle, ln: int) -> bool:
	return o.lane == ln or (o.changing > 0.0 and o.lane_from == ln)


# --- lane changes ----------------------------------------------------------------------------------
# Rules of thumb after MOBIL (Kesting/Treiber): change when the new lane lets you accelerate clearly more
# and the new follower doesn't have to brake hard. Dutch keep-right: back right as soon as that lane lets
# you keep about the same pace. Route lanes first: exits / splits / turns / lane drops ahead.
const LC_GAIN := 0.45             # m/s2 better in the left lane to overtake
const LC_SAFE := -2.2             # the new follower may not need to brake harder than this
const LC_SAFE_MUST := -3.5        # ...for a change the route needs
const LC_TIME := 3.2              # s the body takes to slide over

## [lowest, highest] lane the route allows on this edge: exits/turns right -> rightmost, splits/turns
## left -> leftmost, a lane drop ahead -> the lanes that carry on.
func _route_lanes(v: TrafficVehicle) -> Vector2i:
	var n := lanes_of(v.ref)
	var reach := clampf(v.speed * 14.0 + 120.0, 150.0, 500.0)
	var dist: float = _geom(v.ref).len - v.s
	var prev := v.ref
	var k := 0
	for r in v.path:
		if dist > reach:
			break
		var m := lanes_of(r)
		# a junction box ahead: one turn for the whole intersection, lanes from the mapped turn lanes
		var bt := _box_turn(prev, v.path, k)
		k += 1
		if not bt.is_empty():
			var lr := graph.lanes_for(prev, bt.side)
			var np := lanes_of(prev)
			if np == n:
				return lr
			# the approach has another lane count than where we are: keep to that side
			if lr.x == 0 and lr.y == np - 1:
				return Vector2i(0, n - 1)
			if lr.y == np - 1:
				return Vector2i(maxi(0, n - (lr.y - lr.x + 1)), n - 1) if np > n else Vector2i(n - 1, n - 1)
			if lr.x == 0:
				return Vector2i(0, mini(n - 1, lr.y)) if np > n else Vector2i(0, 0)
			return Vector2i(0, n - 1)
		if graph.box_of(graph.to_node(prev)) >= 0 and graph.box_of(graph.from_node(prev)) == graph.box_of(graph.to_node(prev)):
			# inside a box: no lane changes
			return Vector2i(v.lane, v.lane) if prev == v.ref else Vector2i(0, n - 1)
		if _choices(prev) >= 2:
			var side := _turn_side(prev, r)
			if side == -1:
				return Vector2i(0, 0)
			if side == 1:
				return Vector2i(n - 1, n - 1)
			return Vector2i(0, mini(n, m) - 1) if dist < 200.0 else Vector2i(0, n - 1)
		if m < n and dist < 300.0:
			if graph.has_lanes() and prev == v.ref:
				# the lanes that still have their width at the end of this piece carry on
				var lo := n
				var hi := -1
				for l in n:
					if lane_width_at(prev, l, true) >= LANE_THERE:
						lo = mini(lo, l)
						hi = maxi(hi, l)
				if hi >= lo:
					return Vector2i(lo, hi)
			return Vector2i(0, m - 1)
		dist += _geom(r).len
		prev = r
	return Vector2i(0, lanes_of(v.ref) - 1)


## Leader in lane ln (this edge, then along the path): [gap, speed].
func _lane_leader(v: TrafficVehicle, ln: int) -> Array:
	var gap := INF
	var sp := 0.0
	for o in _by_ref.get(v.ref, []):
		if o != v and _in_lane(o, ln) and o.s > v.s - (o.length + v.length) * 0.5:
			var d: float = o.s - v.s - (o.length + v.length) * 0.5
			if d < gap:
				gap = d
				sp = o.speed
	if gap < INF:
		return [gap, sp]
	var dist: float = _geom(v.ref).len - v.s
	var pr := v.ref
	var l2 := ln
	for r in v.path:
		if dist > 150.0:
			break
		l2 = carry_lane(pr, l2, r)
		pr = r
		for o in _by_ref.get(r, []):
			if _in_lane(o, l2):
				var d: float = dist + o.s - (o.length + v.length) * 0.5
				if d < gap:
					gap = d
					sp = o.speed
		if gap < INF:
			break
		dist += _geom(r).len
	return [gap, sp]


## Follower in lane ln (this edge, and the end of the edge we came from): [gap, vehicle or null].
func _lane_follower(v: TrafficVehicle, ln: int) -> Array:
	var gap := INF
	var fol: TrafficVehicle = null
	for o in _by_ref.get(v.ref, []):
		if o != v and _in_lane(o, ln) and o.s <= v.s + (o.length + v.length) * 0.5:
			var d: float = v.s - o.s - (o.length + v.length) * 0.5
			if d < gap:
				gap = d
				fol = o
	if fol == null and v.prev_ref >= 0 and v.s < 120.0:
		var lp: float = _geom(v.prev_ref).len
		for o in _by_ref.get(v.prev_ref, []):
			if _in_lane(o, clampi(ln, 0, lanes_of(v.prev_ref) - 1)):
				var d: float = v.s + lp - o.s - (o.length + v.length) * 0.5
				if d < gap:
					gap = d
					fol = o
	return [gap, fol]


## Is the slot in lane ln safe to move into? (gaps, the new follower's braking, the player's rig)
func _lc_safe(v: TrafficVehicle, ln: int, must: bool, obstacles: Array) -> bool:
	var ld := _lane_leader(v, ln)
	var fl := _lane_follower(v, ln)
	var gl: float = ld[0]
	var gf: float = fl[0]
	if gl < S0 + v.speed * (0.35 if must else 0.6) or gf < S0 + 1.0:
		return false
	if _idm(v, v.v0, gl, float(ld[1])) < (-3.0 if must else -1.5):
		return false
	var f: TrafficVehicle = fl[1]
	if f != null:
		if gf < S0 + f.speed * (0.3 if must else 0.5):
			return false
		if _idm(f, maxf(f.v0, 1.0), gf, v.speed) < (LC_SAFE_MUST if must else LC_SAFE):
			return false
	# the player's truck/trailer near the target lane
	if not obstacles.is_empty():
		var me: Array = sample(v.ref, v.s)
		var mp: Vector3 = me[0]
		var mdir: Vector2 = me[1]
		var right := Vector2(mdir.y, -mdir.x)
		var target := lane_offset(v.ref, ln, v.s)
		var mpos := Vector2(mp.x, mp.y)
		for ob in obstacles:
			var rel: Vector2 = ob[0] - mpos
			var along := rel.dot(mdir)
			var lat := rel.dot(right) - target
			var reach := float(ob[2]) * 0.5 + v.length * 0.5 + 6.0
			if absf(lat) < 2.8 and along > -(reach + maxf(0.0, float(ob[3]) - v.speed) * 3.0) and along < reach + maxf(25.0, v.speed * 3.0):
				return false
	return true


func _lane_change(v: TrafficVehicle, gap: float, lead_v: float, obstacles: Array, signalled: bool) -> void:
	var n := lanes_of(v.ref)
	if n < 2 or v.changing > 0.0 or v.lc_cooldown > 0.0 or v.age < 2.0:
		return
	if not v.turn.is_empty() and float(v.turn.base) + v.s <= float(v.turn.len) + 2.0:
		return                                # on its junction curve: the curve ends in its lane
	if graph.e_flags[v.ref >> 1] & RoadGraph.ROUNDABOUT != 0:
		return
	var blocked := lead_v < 0.5 and gap < 25.0 and v.waiting > 2.0 and not signalled and not v.yielding
	if v.speed < 2.0 and not signalled and not blocked:
		return                                # in a queue: stay put (no zig-zag through a jam)
	var allowed := _route_lanes(v)
	var heavy := v.kind >= TrafficVehicle.Kind.RIGID
	var top := allowed.y
	if heavy:
		top = mini(top, maxi(allowed.x, 1))   # trucks keep to the two right lanes
	var cur := v.lane
	var target := cur
	var must := false
	if cur > top:
		target = cur - 1
		must = true
	elif cur < allowed.x:
		target = cur + 1
		must = true
	else:
		var a_cur := _idm(v, v.v0, gap, lead_v)
		# overtake: the left lane lets us go clearly faster than the one we're in (or around something standing)
		if cur + 1 <= top and gap < 120.0 and lead_v < v.v0 - 1.5 and not signalled:
			var ld := _lane_leader(v, cur + 1)
			if _idm(v, v.v0, float(ld[0]), float(ld[1])) - a_cur > LC_GAIN:
				target = cur + 1
		# keep right: back as soon as the right lane lets us keep roughly the same pace
		if target == cur and cur - 1 >= allowed.x:
			var ldr := _lane_leader(v, cur - 1)
			var a_r := _idm(v, v.v0, float(ldr[0]), float(ldr[1]))
			if a_r >= minf(a_cur, 0.15) - 0.1 and (float(ldr[0]) > 60.0 + v.speed * 2.0 or float(ldr[1]) > v.v0 - 1.0):
				target = cur - 1
	if target == cur or not _lc_safe(v, target, must, obstacles):
		return
	v.lane_from = cur
	v.lane = target
	v.lc_side = 1 if target > cur else -1
	v.changing = LC_TIME
	v.lc_cooldown = (10.0 if heavy else 5.0) if not must else 2.0
	v.lane_changes += 1


## Motion, every physics tick: speed from the last decision, along the lane, onto the next edge.
## Returns false when the vehicle should go (end of a one-way dead end).
func _advance(v: TrafficVehicle, delta: float) -> bool:
	if v.guard > 0:
		v.guard -= 1
		if v.guard == 0:
			v.cs.disabled = false
			if v.trailer_cs != null:
				v.trailer_cs.disabled = false
	v.speed = maxf(0.0, v.speed + v.acc * delta)
	if v.speed <= 0.0 and v.acc < 0.0:
		v.acc = 0.0
	v.waiting = v.waiting + delta if v.speed < 0.3 else 0.0
	v.age += delta
	v.s += v.speed * delta
	# lane offset moves smoothly to its target (lane counts change along the road)
	if v.changing > 0.0:
		v.changing = maxf(0.0, v.changing - delta)
	var off0 := v.offset
	var lat_v := clampf(0.7 + v.speed * 0.035, 0.7, 1.5)
	var ds := v.speed * delta
	# (the lane itself can move against the line - lanes opening, pieces welded together at a join: that
	# part is the road's shape, not a lane change, and is followed as it is)
	var tgt := lane_offset(v.ref, v.lane, v.s)
	var shape := 0.0
	if _has_lanes and _flat[v.ref] != 1:
		shape = absf(tgt - lane_offset(v.ref, v.lane, maxf(v.s - ds, 0.0)))
	v.offset = move_toward(v.offset, tgt, lat_v * delta + shape)
	var slope := (v.offset - off0) / ds if ds > 0.01 else 0.0
	v.off_slope = lerpf(v.off_slope, slope, clampf(delta * 4.0, 0.0, 1.0))
	var L: float = _geom(v.ref).len
	if v.turn.is_empty():
		if v.turn_ref != v.ref and v.s > L - TURN_PLAN:
			v.turn_ref = v.ref
			_plan_turn(v)
	elif float(v.turn.base) + v.s > float(v.turn.len) + TURN_PLAN:
		v.turn = {}
	while v.s >= L:
		if v.next_ref < 0:
			return false
		v.s -= L
		if not v.turn.is_empty():
			v.turn.base = float(v.turn.base) + L
		var n_old := lanes_of(v.ref)
		var bt := _box_turn(v.ref, v.path, 0)
		if not bt.is_empty():
			v.box_side = bt.side
			v.box_exit = bt.exit
		v.prev_ref = v.ref
		v.ref = v.path.pop_front()
		var n_new := lanes_of(v.ref)
		if v.box_side == RoadGraph.SIDE_LEFT or v.box_side == RoadGraph.SIDE_UTURN:
			# turning left: lanes count from the left (left lane -> left lane)
			v.lane = clampi(n_new - 1 - (n_old - 1 - v.lane), 0, n_new - 1)
			v.lane_from = clampi(n_new - 1 - (n_old - 1 - v.lane_from), 0, n_new - 1)
		else:
			v.lane = carry_lane(v.prev_ref, v.lane, v.ref)
			v.lane_from = carry_lane(v.prev_ref, v.lane_from, v.ref)
		if v.box_exit >= 0 and v.prev_ref == v.box_exit:
			v.box_side = 0
			v.box_exit = -1
		_extend_path(v)
		L = _geom(v.ref).len
	if v.box_exit == v.ref and v.s > 12.0:
		v.box_side = 0
		v.box_exit = -1
	if not v.turn.is_empty() and v.ref == int(v.turn.exit):
		# on the exit: already in its lane (the curve ends there), no sliding over
		# (a lane change that started after the curve slides over as usual)
		if v.changing <= 0.0:
			v.lane = clampi(int(v.turn.lane), 0, lanes_of(v.ref) - 1)
			v.lane_from = v.lane
			v.offset = lane_offset(v.ref, v.lane, v.s)
			v.off_slope = 0.0
	return true


const TURN_PLAN := 14.0     # m before the end of the approach: plan the lane path through the junction
const TURN_LEAD := 4.0      # the curve starts this far before the approach's end ...
const TURN_OUT := 6.0       # ... and ends this far into the exit

## Lane path through a junction box (2026-11-28, Jessie: "lanes on junctions got a bit weird for the AI to
## follow"): the box's connectors are short mapped pieces with corners, and the lane offset slid sideways
## as their lane counts changed. Now one smooth curve (cubic Bezier) from the vehicle's lane point
## TURN_LEAD m before the approach's end to its lane point TURN_OUT m into the exit; _pose follows it.
func _plan_turn(v: TrafficVehicle) -> void:
	var bt := _box_turn(v.ref, v.path, 0)
	if bt.is_empty() or int(bt.side) == RoadGraph.SIDE_UTURN:
		return
	var exit: int = bt.exit
	var la: float = _geom(v.ref).len
	var le: float = _geom(exit).len
	if la < TURN_LEAD + 1.0 or le < TURN_OUT + 1.0:
		return
	# the lane it will have on the exit: the same rule _advance applies at every piece
	var lane := v.lane
	var prev := v.ref
	var inner := 0.0
	for k in v.path.size():
		var r: int = v.path[k]
		var n_old := lanes_of(prev)
		var n_new := lanes_of(r)
		if int(bt.side) == RoadGraph.SIDE_LEFT:
			lane = clampi(n_new - 1 - (n_old - 1 - lane), 0, n_new - 1)
		else:
			lane = carry_lane(prev, lane, r)
		if r == exit:
			break
		inner += _geom(r).len
		prev = r
	if absf(v.offset - lane_offset(v.ref, v.lane, v.s)) > 0.25:
		if v.s < la - TURN_LEAD - 6.0:
			v.turn_ref = -1          # still sliding into its lane: look again next tick
		return
	# the two ends as _pose places a body there (rear and front axle on the centre line): the polyline's
	# own segment direction can kink in the last metres before a junction (welded road ends), which put
	# the curve's start up to 0.5 m beside the vehicle
	var hw := (TrafficVehicle.TRACTOR_WHEELBASE if v.trailer != null else TrafficVehicle.wheelbase(v.kind)) * 0.5
	var ra: Vector3 = sample(v.ref, la - TURN_LEAD - hw)[0]
	var fa: Vector3 = sample(v.ref, la - TURN_LEAD + hw)[0]
	var da := Vector2(fa.x - ra.x, fa.y - ra.y).normalized()
	var pa := (ra + fa) * 0.5
	var a := Vector2(pa.x, pa.y) + Vector2(da.y, -da.x) * lane_offset(v.ref, v.lane, la - TURN_LEAD)
	var rb: Vector3 = sample(exit, TURN_OUT - hw)[0]
	var fb: Vector3 = sample(exit, TURN_OUT + hw)[0]
	var db := Vector2(fb.x - rb.x, fb.y - rb.y).normalized()
	var pb := (rb + fb) * 0.5
	var b := Vector2(pb.x, pb.y) + Vector2(db.y, -db.x) * lane_offset(exit, lane, TURN_OUT)
	var chord := a.distance_to(b)
	if chord < 5.0 or chord > 140.0 or (b - a).dot(da) < -2.0:
		return
	var k1 := chord * 0.38
	v.turn = {"a": a, "b": b, "c1": a + da * k1, "c2": b - db * k1, "ha": pa.z, "hb": pb.z,
		"len": inner + TURN_LEAD + TURN_OUT, "base": -(la - TURN_LEAD), "exit": exit, "lane": lane}


## Point and direction on v's junction curve for the route position s (on its current ref); empty when
## s lies outside the curve.
func _turn_pose(v: TrafficVehicle, s: float) -> Array:
	var t: Dictionary = v.turn
	var u := (float(t.base) + s) / maxf(float(t.len), 0.1)
	if u < 0.0 or u > 1.0:
		return []
	var a: Vector2 = t.a
	var b: Vector2 = t.b
	var c1: Vector2 = t.c1
	var c2: Vector2 = t.c2
	var w := 1.0 - u
	var p := a * (w * w * w) + c1 * (3.0 * w * w * u) + c2 * (3.0 * w * u * u) + b * (u * u * u)
	var d := (c1 - a) * (3.0 * w * w) + (c2 - c1) * (6.0 * w * u) + (b - c2) * (3.0 * u * u)
	if d.length() < 1e-3:
		d = b - a
	var hh := lerpf(float(t.ha), float(t.hb), u)
	return [p, hh, d.normalized(), (float(t.hb) - float(t.ha)) / maxf(float(t.len), 1.0)]


## Indicator for v: the first turn on its planned path within signalling distance (stopping at a
## junction it goes straight over), or the turn it is just making. Roundabouts: none going in,
## right for the exit (only once it is close). Slip roads: towards the slip road when it leaves,
## left when merging onto the main road.
func _signal(v: TrafficVehicle) -> int:
	if v.changing > 0.6:
		return v.lc_side
	if v.box_exit >= 0:
		# inside a junction box (or 12 m past it): the indicator of the whole turn
		return 1 if v.box_side == RoadGraph.SIDE_UTURN else v.box_side
	if v.prev_ref >= 0 and v.s < 12.0:
		var now := _turn_side(v.prev_ref, v.ref)
		if now != 0:
			return now
	var reach := clampf(v.speed * 4.0 + 25.0, 30.0, 90.0)
	var dist: float = _geom(v.ref).len - v.s
	var prev := v.ref
	var k := 0
	for r in v.path:
		if dist > reach:
			break
		var bt := _box_turn(prev, v.path, k)
		k += 1
		if not bt.is_empty():
			return 1 if bt.side == RoadGraph.SIDE_UTURN else int(bt.side)
		var side := _turn_side(prev, r)
		if side != 0:
			var rb_exit := (graph.e_flags[prev >> 1] & RoadGraph.ROUNDABOUT) != 0
			return side if not rb_exit or dist < 25.0 else 0
		if _choices(prev) >= 2:
			break
		dist += _geom(r).len
		prev = r
	return 0


## graph.box_turn for ref followed by path[k:], cached per (ref, exit) in the vehicle-independent
## cache (the exit decides the turn).
func _box_turn(ref: int, path: Array, k: int) -> Dictionary:
	var b := graph.box_of(graph.to_node(ref))
	if b < 0 or graph.box_of(graph.from_node(ref)) == b:
		return {}
	return graph.box_turn(ref, path.slice(k, k + 12))


func _choices(ref: int) -> int:
	var n := 0
	for r: int in graph.out_refs[graph.to_node(ref)]:
		if r != (ref ^ 1):
			n += 1
	return n


static func _is_link(cls: int) -> bool:
	return cls in [1, 3, 5, 7, 9]


func _turn_side(a: int, b: int) -> int:
	var key := Vector2i(a, b)
	if _turn_cache.has(key):
		return _turn_cache[key]
	var side := 0
	var rb_a := (graph.e_flags[a >> 1] & RoadGraph.ROUNDABOUT) != 0
	var rb_b := (graph.e_flags[b >> 1] & RoadGraph.ROUNDABOUT) != 0
	var din := _dir_end(a)
	var dout := _dir_start(b)
	var cross := din.x * dout.y - din.y * dout.x       # grid x east, y north: > 0 = to the left
	var ca := int(graph.e_cls[a >> 1])
	var cb := int(graph.e_cls[b >> 1])
	if rb_a or rb_b:
		side = -1 if rb_a and not rb_b else 0
	elif _choices(a) >= 2:
		if din.dot(dout) < 0.9 and absf(cross) > 0.42:          # > ~25 deg: a turn
			side = 1 if cross > 0.0 else -1
		else:
			# a fork: signal when this branch is the one leaving the straight line (exit, split)
			var best := -INF
			var alt := Vector2.ZERO
			for r: int in graph.out_refs[graph.to_node(a)]:
				if r == (a ^ 1) or r == b:
					continue
				var d := _dir_start(r)
				if din.dot(d) > best:
					best = din.dot(d)
					alt = d
			if alt != Vector2.ZERO and best > din.dot(dout) and alt.dot(dout) < 0.996:
				var c2 := alt.x * dout.y - alt.y * dout.x
				side = 1 if c2 > 0.0 else -1
	elif _is_link(ca) and not _is_link(cb) and cb <= 4:
		side = 1                                             # merging from a slip road
	_turn_cache[key] = side
	return side


func _prune_zip() -> void:
	var live := {}
	for r in _upcoming:
		for e: Array in _upcoming[r]:
			live[Vector2i((e[0] as TrafficVehicle).id, r)] = true
	for key: Vector3i in _zip.keys():
		if not live.has(Vector2i(key.x, key.z)) or not live.has(Vector2i(key.y, key.z)):
			_zip.erase(key)


## Which of two vehicles merging into the same lane of ref r goes first (decided once per pair).
func _zip_first(v: TrafficVehicle, o: TrafficVehicle, r: int, v_prev: int, o_prev: int, v_to: float, o_to: float) -> int:
	var key := Vector3i(mini(v.id, o.id), maxi(v.id, o.id), r)
	var e: Variant = _zip.get(key)
	if e != null:
		return int(e)
	var first: int
	var v_minor := _minor_approach(v_prev, r)
	var o_minor := _minor_approach(o_prev, r)
	if v_minor != o_minor:
		first = o.id if v_minor else v.id
	else:
		# whose front gets to the merge first at the current speeds
		var tv := (v_to - v.length * 0.5) / maxf(v.speed, 3.0)
		var t_o := (o_to - o.length * 0.5) / maxf(o.speed, 3.0)
		first = o.id if (t_o < tv or (is_equal_approx(t_o, tv) and o.id < v.id)) else v.id
	_zip[key] = first
	return first


## Static rule: does this approach give way at the end of ref (minor road into a bigger one,
## or entering a roundabout)?
func _minor_approach(ref: int, next_ref: int) -> bool:
	if next_ref < 0:
		return false
	var node := graph.to_node(ref)
	var outs: Array = graph.out_refs[node]
	var entering_rb := (graph.e_flags[next_ref >> 1] & RoadGraph.ROUNDABOUT) != 0 and (graph.e_flags[ref >> 1] & RoadGraph.ROUNDABOUT) == 0
	if entering_rb:
		return true
	if outs.size() <= 2:
		return false
	var my_cls := graph.e_cls[ref >> 1]
	for r: int in outs:
		if r != (ref ^ 1) and graph.e_cls[r >> 1] < my_cls - 1:
			return true
	return false


## Minor road into a bigger one, or entering a roundabout: wait while the junction is busy.
func _must_yield(v: TrafficVehicle) -> bool:
	if not _minor_approach(v.ref, v.next_ref):
		return false
	var node := graph.to_node(v.ref)
	var np := graph.node_xy(node)
	for e: Array in _near(np, 16.0 + 2.0 * 36.0):
		var o: TrafficVehicle = e[0]
		if o == v:
			continue
		if (e[1] as Vector2).distance_to(np) < 16.0 + o.speed * 2.0 and o.ref != v.ref:
			# only traffic that is approaching or crossing the node; other give-way approaches
			# (another side street, the next roundabout entry) don't hold us up
			if graph.from_node(o.ref) == node:
				return true
			if graph.to_node(o.ref) == node and not o.yielding and not _minor_approach(o.ref, o.next_ref):
				return true
	return false


## Centreline point (graph x, y, h) d metres from the start of v.ref along v's route: negative d runs
## back onto the edge it came from, d past the end runs on along the planned path.
func _centre_at(v: TrafficVehicle, d: float) -> Vector3:
	if d < 0.0:
		if v.prev_ref >= 0 and v.prev_ref != (v.ref ^ 1):
			var lp: float = _geom(v.prev_ref).len
			return sample(v.prev_ref, maxf(0.0, lp + d))[0]
		var s0: Array = sample(v.ref, 0.0)
		var dir0: Vector2 = s0[1]
		var p0: Vector3 = s0[0]
		return Vector3(p0.x + dir0.x * d, p0.y + dir0.y * d, p0.z)
	var ref := v.ref
	var i := 0
	while d > _geom(ref).len and i < v.path.size():
		if v.path[i] == (ref ^ 1):
			break                       # U-turn ahead: carry straight on (the turn arc is in _pose)
		d -= _geom(ref).len
		ref = v.path[i]
		i += 1
	var L: float = _geom(ref).len
	if d > L:
		var se: Array = sample(ref, L)
		var de: Vector2 = se[1]
		var pe: Vector3 = se[0]
		return Vector3(pe.x + de.x * (d - L), pe.y + de.y * (d - L), pe.z)
	return sample(ref, d)[0]


## Pose like a real vehicle: rear and front axle both on the centreline, heading = rear -> front.
## (The polyline's own segment direction jumps at every shape point: that made AI cars turn in steps.)
## Returns [Vector2 centre, float h, Vector2 dir, float grade]; centre includes the lane offset.
func _pose(v: TrafficVehicle, s: float, wheelbase: float) -> Array:
	if not v.turn.is_empty():
		var tp := _turn_pose(v, s)
		if not tp.is_empty():
			return tp
	var half := wheelbase * 0.5
	var r := _centre_at(v, s - half)
	var f := _centre_at(v, s + half)
	var dir := Vector2(f.x - r.x, f.y - r.y)
	if dir.length() < 0.05:
		dir = sample(v.ref, clampf(s, 0.0, _geom(v.ref).len))[1]
	dir = dir.normalized()
	# a lane change / lane-offset shift turns the body a little into the move
	var lat := clampf(v.off_slope, -0.2, 0.2)
	var right := Vector2(dir.y, -dir.x)
	var off := v.offset
	var c := Vector2((r.x + f.x) * 0.5, (r.y + f.y) * 0.5) + right * off
	dir = (dir + right * lat).normalized()
	# U-turn at a dead end: swing round to the left over a half circle (was a 180 deg flip on the spot)
	if v.prev_ref == (v.ref ^ 1) and v.offset > 0.3:
		var arc := PI * v.offset
		if s < arc:
			var phi := PI * clampf(s / arc, 0.0, 1.0)
			var c0: Vector3 = sample(v.ref, 0.0)[0]
			var cs: Vector3 = sample(v.ref, maxf(s, 0.0))[0]
			var d_old := -dir
			var right_old := Vector2(d_old.y, -d_old.x)
			c = Vector2(cs.x, cs.y) + right_old.rotated(phi) * v.offset
			dir = d_old.rotated(phi)
			return [c, c0.z, dir, 0.0]
	return [c, (r.z + f.z) * 0.5, dir, (f.z - r.z) / maxf(wheelbase, 0.1)]


## Lane position and direction d metres along v's route from its edge start (continues onto the
## planned path past the end of the current edge): [Vector3 graph pos (x, y, h), Vector2 dir].
func _sample_route(v: TrafficVehicle, d: float) -> Array:
	var ref := v.ref
	var i := 0
	while d > _geom(ref).len and i < v.path.size():
		d -= _geom(ref).len
		ref = v.path[i]
		i += 1
	var smp: Array = sample(ref, d)
	var dir: Vector2 = smp[1]
	var p: Vector3 = smp[0]
	var q := Vector2(p.x, p.y) + Vector2(dir.y, -dir.x) * v.offset
	return [Vector3(q.x, q.y, p.z), dir]


func _grid_xf(q: Vector2, h: float, dir: Vector2, dh: float) -> Transform3D:
	var pos := streamer.grid_to_local(q.x + graph.base_e, q.y + graph.base_n, h + 0.02)
	var fwd := Vector3(dir.x, dh, -dir.y).normalized()
	return Transform3D(Basis.looking_at(-fwd, Vector3.UP), pos)


## Articulated semi: the body is the tractor (ahead of the rig centre), the trailer's axle follows
## the kingpin at a fixed distance, so in a turn it cuts inside like a real trailer.
func _place_semi(v: TrafficVehicle) -> void:
	var pose := _pose(v, v.s + TrafficVehicle.TRACTOR_AHEAD, TrafficVehicle.TRACTOR_WHEELBASE)
	var tc2: Vector2 = pose[0]
	var tp := Vector3(tc2.x, tc2.y, float(pose[1]))
	var dir: Vector2 = pose[2]
	var kp := Vector2(tp.x, tp.y) - dir * TrafficVehicle.KINGPIN_BEHIND
	if v.trl_axle == Vector2.INF or v.trl_axle.distance_to(kp) > TrafficVehicle.KINGPIN_AXLE + 5.0:
		v.trl_axle = kp - dir * TrafficVehicle.KINGPIN_AXLE          # spawn / jump: lined up
	var ut := (kp - v.trl_axle).normalized()
	if ut == Vector2.ZERO:
		ut = dir
	v.trl_axle = kp - ut * TrafficVehicle.KINGPIN_AXLE
	var tc := kp + ut * (TrafficVehicle.TRAILER_FRONT - TrafficVehicle.TRAILER_LEN * 0.5)
	var hr: Vector3 = sample(v.ref, maxf(0.0, v.s - 3.0))[0]
	var xt := _grid_xf(Vector2(tp.x, tp.y), tp.z, dir, float(pose[3]))
	var xr := _grid_xf(tc, lerpf(tp.z, hr.z, 0.7), ut, 0.0)
	if not v.is_inside_tree():
		v.transform = xt
		v.trailer.transform = xr
		return
	if v.global_position.distance_to(xt.origin) > 5.0:
		v.cs.disabled = true
		v.trailer_cs.disabled = true
		v.guard = 2
	v.global_transform = xt
	v.trailer.global_transform = xr


## Put the body at its lane position (graph coords -> current floating origin).
func _place(v: TrafficVehicle) -> void:
	if v.trailer != null:
		_place_semi(v)
		return
	var pose := _pose(v, v.s, TrafficVehicle.wheelbase(v.kind))
	var q: Vector2 = pose[0]
	var dir: Vector2 = pose[2]
	var pos := streamer.grid_to_local(q.x + graph.base_e, q.y + graph.base_n, float(pose[1]) + 0.02)
	var fwd := Vector3(dir.x, float(pose[3]), -dir.y).normalized()
	var xf := Transform3D(Basis.looking_at(-fwd, Vector3.UP), pos)
	if not v.is_inside_tree():
		v.transform = xf                  # before it enters the world (the manager sits at the origin)
		return
	if v.global_position.distance_to(pos) > 5.0:
		# A jump (floating-origin shift, teleport): Jolt would sweep the kinematic body along
		# the way at a huge speed and throw anything it passes (the truck after a hitched start:
		# new cars appeared at the origin, right where the truck was). No collision for 2 ticks.
		v.cs.disabled = true
		v.guard = 2
	v.global_transform = xf


## After a teleport (loading a save, hitched start) fill the new area at once.
func on_origin_shifted(delta: Vector3) -> void:
	if delta.length() > 2500.0:
		clear_all()
		return
	# keep the bodies where they belong in the new frame right away
	for v in vehicles:
		_place(v)


func clear_all() -> void:
	for v in vehicles.duplicate():
		_remove(v)
	_initial = true
	_spawn_t = 1.5                   # let the truck (and trailer) settle first
