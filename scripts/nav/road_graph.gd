class_name RoadGraph
extends RefCounted
## The drivable road network (map_data/<name>.roads, written by tools/map/road_graph.py):
## nodes at junctions, edges with their shape, one-way flag, class, lanes and speed limit.
## Coordinates are RD metres relative to (base_e, base_n); heights are m NAP.
##
## An edge is travelled in a direction: ref = edge * 2 + dir (dir 0 = a -> b, 1 = b -> a).

const ONEWAY := 1
const ROUNDABOUT := 2
const BRIDGE := 4
const TUNNEL := 8
const CLASSES := ["motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary",
		"secondary_link", "tertiary", "tertiary_link", "unclassified", "residential", "living_street",
		"service", "road"]
const XF_TOLL := 1                 # truck toll (toll:hgv)
const XF_KOM := 2                  # inside a built-up area
const CELL := 100.0
const TRUCK_HEIGHT := 4.0          # m; the GPS keeps away from roads signed lower than this + 0.1
const LOW_PENALTY := 3600.0        # s added to such a road (avoided, but still a way out of a dead end)
const TRUCK_MAX_KMH := 85.0

var base_e := 0.0
var base_n := 0.0
var node_count := 0
var edge_count := 0
var nodes: PackedFloat32Array      # x, y, h per node
var e_a: PackedInt32Array
var e_b: PackedInt32Array
var e_p0: PackedInt32Array
var e_np: PackedInt32Array
var e_name: PackedInt32Array
var e_len: PackedFloat32Array
var e_flags: PackedByteArray
var e_cls: PackedByteArray
var e_lanes: PackedByteArray
var e_speed: PackedByteArray
var e_width: PackedByteArray       # paved width in dm (version 2+, else empty)
var e_lane_w: PackedByteArray      # lane width in dm (version 2+)
var pts: PackedFloat32Array        # x, y, h
var pt_half: PackedByteArray       # per point: half the width of the lanes as built, 0.1 m (version 3+)
var node_box: PackedInt32Array     # per node: junction box id (one intersection = one box), -1 = none (version 4+)
var e_turn_f: PackedInt32Array     # per edge: names index of its turn lanes in the stored direction (version 4+)
var e_turn_b: PackedInt32Array     # ... and against it
var e_maxh: PackedByteArray        # per edge: signed max height in 0.1 m, 0 = none (version 5+)
var e_maxw: PackedByteArray        # per edge: max weight in t, 0 = none (version 5+)
var e_xflags: PackedByteArray      # per edge: XF_TOLL | XF_KOM (version 5+)
var e_lane_nb: PackedByteArray     # per edge: lanes left of the centre divider in the stored direction (version 6+)
var e_lane0: PackedInt32Array      # per edge: its first value in lane_off
var lane_off: PackedFloat32Array   # lane boundaries per shape point: m left of the shape line, left to right
var version := 0
var names: Array = []
var out_refs: Array = []           # per node: Array of refs leaving it
var _grid := {}                    # Vector2i -> Array of edges


static func load_file(path: String) -> RoadGraph:
	var f := FileAccess.open(path, FileAccess.READ)
	if f == null:
		push_error("Road graph not found: " + path)
		return null
	var g := RoadGraph.new()
	if f.get_buffer(4).get_string_from_ascii() != "NLRG":
		push_error("Not a road graph: " + path)
		return null
	var version := f.get_32()
	g.version = version
	g.base_e = f.get_double()
	g.base_n = f.get_double()
	g.node_count = f.get_32()
	g.edge_count = f.get_32()
	var npts := f.get_32()
	var names_len := f.get_32()
	var n := g.edge_count
	g.nodes = f.get_buffer(g.node_count * 12).to_float32_array()
	g.e_a = f.get_buffer(n * 4).to_int32_array()
	g.e_b = f.get_buffer(n * 4).to_int32_array()
	g.e_p0 = f.get_buffer(n * 4).to_int32_array()
	g.e_np = f.get_buffer(n * 4).to_int32_array()
	g.e_name = f.get_buffer(n * 4).to_int32_array()
	g.e_len = f.get_buffer(n * 4).to_float32_array()
	g.e_flags = f.get_buffer(n)
	g.e_cls = f.get_buffer(n)
	g.e_lanes = f.get_buffer(n)
	g.e_speed = f.get_buffer(n)
	if version >= 2:
		g.e_width = f.get_buffer(n)
		g.e_lane_w = f.get_buffer(n)
	g.pts = f.get_buffer(npts * 12).to_float32_array()
	g.names = JSON.parse_string(f.get_buffer(names_len).get_string_from_utf8())
	if version >= 3:
		g.pt_half = f.get_buffer(npts)
	if version >= 4:
		g.node_box = f.get_buffer(g.node_count * 4).to_int32_array()
		g.e_turn_f = f.get_buffer(n * 4).to_int32_array()
		g.e_turn_b = f.get_buffer(n * 4).to_int32_array()
	if version >= 5:
		g.e_maxh = f.get_buffer(n)
		g.e_maxw = f.get_buffer(n)
		g.e_xflags = f.get_buffer(n)
	if version >= 6:
		g.e_lane_nb = f.get_buffer(n)
		g.e_lane0 = f.get_buffer(n * 4).to_int32_array()
		var total := 0
		for e in n:
			total += g.e_np[e] * (maxi(1, g.e_lanes[e]) + 1)
		g.lane_off = f.get_buffer(total * 4).to_float32_array()
	g._weld_joints()
	g._index()
	return g


const WELD_BLEND := 25.0          # m over which a road end is bent onto its junction point
const WELD_MAX := 12.0            # gaps larger than this are left alone (not the same place)

## Road pieces don't always meet: the generator shifts carriageways apart and smooths each way on its own,
## so a piece can end metres beside the next (15 % of joints > 0.3 m, ~1,700 > 2.5 m on Rotterdam). AI
## traffic, GPS and the bot follow these lines, so they jumped sideways there. Per node the end point of
## the biggest road (class, then lanes) is the junction point; every other end bends onto it over
## WELD_BLEND m (the big road's own surface is where traffic really is at that point).
var welded := 0

func _weld_joints() -> void:
	var best_e := PackedInt32Array()
	best_e.resize(node_count)
	best_e.fill(-1)
	for e in edge_count:
		for v in [e_a[e], e_b[e]]:
			var b := best_e[v]
			if b < 0 or e_cls[e] < e_cls[b] or (e_cls[e] == e_cls[b] and e_lanes[e] > e_lanes[b]):
				best_e[v] = e
	var target := PackedVector3Array()
	target.resize(node_count)
	for v in node_count:
		var b := best_e[v]
		if b < 0:
			target[v] = Vector3(nodes[v * 3], nodes[v * 3 + 1], nodes[v * 3 + 2])
			continue
		var k := e_p0[b] if e_a[b] == v else e_p0[b] + e_np[b] - 1
		target[v] = point(k)
		nodes[v * 3] = target[v].x
		nodes[v * 3 + 1] = target[v].y
		nodes[v * 3 + 2] = target[v].z
	for e in edge_count:
		var p0 := e_p0[e]
		var np := e_np[e]
		if np < 2:
			continue
		var d0 := target[e_a[e]] - point(p0)
		var d1 := target[e_b[e]] - point(p0 + np - 1)
		var use0 := Vector2(d0.x, d0.y).length() > 0.02 and Vector2(d0.x, d0.y).length() < WELD_MAX
		var use1 := Vector2(d1.x, d1.y).length() > 0.02 and Vector2(d1.x, d1.y).length() < WELD_MAX
		if not use0 and not use1:
			continue
		welded += 1
		# distance along the piece for each point, then blend both end corrections in
		var along := PackedFloat32Array()
		along.resize(np)
		var acc := 0.0
		for k in np:
			if k > 0:
				var a := point(p0 + k - 1)
				var b := point(p0 + k)
				acc += Vector2(b.x - a.x, b.y - a.y).length()
			along[k] = acc
		var total := acc
		var blend := minf(WELD_BLEND, total * 0.5) if use0 and use1 else minf(WELD_BLEND, total)
		blend = maxf(blend, 0.01)
		# the lanes (version 6: m left of the shape line) stay where they are in the world: what the line
		# moves sideways is taken off their offsets (the generator already made the LANES of two pieces meet)
		var has_l := e < e_lane0.size() and not lane_off.is_empty()
		var nl1 := maxi(1, e_lanes[e]) + 1
		var lefts := PackedVector2Array()
		if has_l:
			lefts.resize(np)
			for k in np:
				var a := point(p0 + maxi(k - 1, 0))
				var b := point(p0 + mini(k + 1, np - 1))
				var t := Vector2(b.x - a.x, b.y - a.y)
				lefts[k] = Vector2(-t.y, t.x).normalized() if t.length() > 1e-6 else Vector2.ZERO
		for k in np:
			var off := Vector3.ZERO
			if use0:
				off += d0 * maxf(0.0, 1.0 - along[k] / blend)
			if use1:
				off += d1 * maxf(0.0, 1.0 - (total - along[k]) / blend)
			if off != Vector3.ZERO:
				var i := (p0 + k) * 3
				pts[i] += off.x
				pts[i + 1] += off.y
				pts[i + 2] += off.z
				if has_l:
					var side := off.x * lefts[k].x + off.y * lefts[k].y
					var o := e_lane0[e] + k * nl1
					for q in nl1:
						lane_off[o + q] -= side


func _index() -> void:
	out_refs.resize(node_count)
	for v in node_count:
		out_refs[v] = []
	for e in edge_count:
		(out_refs[e_a[e]] as Array).append(e * 2)
		if e_flags[e] & ONEWAY == 0:
			(out_refs[e_b[e]] as Array).append(e * 2 + 1)
	for e in edge_count:
		var seen := {}
		var p0 := e_p0[e]
		for k in e_np[e]:
			var i := (p0 + k) * 3
			var c := Vector2i(floori(pts[i] / CELL), floori(pts[i + 1] / CELL))
			if not seen.has(c):
				seen[c] = true
		# also cells crossed between far-apart points (long straight edges)
		for k in range(1, e_np[e]):
			var i0 := (p0 + k - 1) * 3
			var i1 := (p0 + k) * 3
			var d := Vector2(pts[i1] - pts[i0], pts[i1 + 1] - pts[i0 + 1])
			var steps := int(d.length() / (CELL * 0.5))
			for s in range(1, steps + 1):
				var t := float(s) / float(steps + 1)
				var c := Vector2i(floori((pts[i0] + d.x * t) / CELL), floori((pts[i0 + 1] + d.y * t) / CELL))
				seen[c] = true
		for c in seen:
			if not _grid.has(c):
				_grid[c] = []
			(_grid[c] as Array).append(e)


# --- geometry ------------------------------------------------------------------

func point(i: int) -> Vector3:
	return Vector3(pts[i * 3], pts[i * 3 + 1], pts[i * 3 + 2])


func node_xy(v: int) -> Vector2:
	return Vector2(nodes[v * 3], nodes[v * 3 + 1])


func from_node(ref: int) -> int:
	return e_a[ref >> 1] if ref & 1 == 0 else e_b[ref >> 1]


func to_node(ref: int) -> int:
	return e_b[ref >> 1] if ref & 1 == 0 else e_a[ref >> 1]


## Shape of an edge in travel direction, as (x, y, h) points.
func shape(ref: int) -> PackedVector3Array:
	var e := ref >> 1
	var out := PackedVector3Array()
	var p0 := e_p0[e]
	var n := e_np[e]
	out.resize(n)
	for k in n:
		out[k] = point(p0 + (k if ref & 1 == 0 else n - 1 - k))
	return out


## Half the width of the lanes as built at shape point i (narrower at lane-drop tapers and slip-road
## gore tips); -1 when the map is older than graph version 3.
func half_at(i: int) -> float:
	return pt_half[i] * 0.1 if i < pt_half.size() else -1.0


## Point indices of an edge's shape in travel direction (pairs with shape()).
func shape_index(ref: int, k: int) -> int:
	var e := ref >> 1
	return e_p0[e] + (k if ref & 1 == 0 else e_np[e] - 1 - k)


# --- junction boxes + turn lanes (graph version 4) ---------------------------------------------

## Junction box of a node: all the nodes of one intersection (dual carriageways, turn lanes, slip
## lanes) share an id; -1 = an ordinary node or an older map.
func box_of(node: int) -> int:
	return node_box[node] if node < node_box.size() else -1


## Lanes in the travel direction of ref (two-way roads: its side of the centre divider).
func lanes_dir(ref: int) -> int:
	var e := ref >> 1
	var n := maxi(1, e_lanes[e])
	if e_flags[e] & ONEWAY == 0:
		if e < e_lane_nb.size() and n >= 2:
			var nb := int(e_lane_nb[e])
			return maxi(1, nb if ref & 1 == 1 else n - nb)
		n = maxi(1, n / 2)
	return n


# --- the lane model (graph version 6; tools/map/lanes.py) ----------------------------------------
# One set of lane boundaries per road that the markings are drawn from and that carries on across the
# joins between road pieces; AI traffic, the lane sweep and the bot drive the middle of these lanes.

func has_lanes() -> bool:
	return not lane_off.is_empty()


## [left, right] boundary of lane `lane` (0 = rightmost in the travel direction of ref) at shape point k
## (travel order), in metres to the RIGHT of the shape line in the travel direction.
func lane_edges(ref: int, lane: int, k: int) -> Vector2:
	var e := ref >> 1
	var n := maxi(1, e_lanes[e])
	var np := e_np[e]
	var rev := ref & 1 == 1
	var i := (np - 1 - k) if rev else k
	var sl := clampi(lane if rev else n - 1 - lane, 0, n - 1)        # stored lane, counted from the stored left
	var o := e_lane0[e] + i * (n + 1) + sl
	if rev:
		return Vector2(lane_off[o + 1], lane_off[o])       # stored left = travel right
	return Vector2(-lane_off[o], -lane_off[o + 1])


## Middle of a lane at shape point k, m right of the shape line in the travel direction.
func lane_centre(ref: int, lane: int, k: int) -> float:
	var b := lane_edges(ref, lane, k)
	return (b.x + b.y) * 0.5


func lane_width(ref: int, lane: int, k: int) -> float:
	var b := lane_edges(ref, lane, k)
	return b.y - b.x


## OSM turn lanes in the travel direction of ref, left to right ("left", "through;right", ...);
## empty when not mapped.
func turn_lanes(ref: int) -> PackedStringArray:
	var e := ref >> 1
	if e >= e_turn_f.size():
		return PackedStringArray()
	var i := e_turn_f[e] if ref & 1 == 0 else e_turn_b[e]
	var s: String = names[i] if i < names.size() else ""
	return s.split("|") if s != "" else PackedStringArray()


## Direction of travel over the last / first d metres of ref (grid x east, y north).
func dir_end(ref: int, d := 12.0) -> Vector2:
	var e := ref >> 1
	var n := e_np[e]
	var b := point(shape_index(ref, n - 1))
	for k in range(n - 2, -1, -1):
		var a := point(shape_index(ref, k))
		if Vector2(a.x, a.y).distance_to(Vector2(b.x, b.y)) > d or k == 0:
			return Vector2(b.x - a.x, b.y - a.y).normalized()
	return Vector2.RIGHT


func dir_start(ref: int, d := 12.0) -> Vector2:
	var e := ref >> 1
	var n := e_np[e]
	var a := point(shape_index(ref, 0))
	for k in range(1, n):
		var b := point(shape_index(ref, k))
		if Vector2(a.x, a.y).distance_to(Vector2(b.x, b.y)) > d or k == n - 1:
			return Vector2(b.x - a.x, b.y - a.y).normalized()
	return Vector2.RIGHT


const SIDE_LEFT := 1
const SIDE_RIGHT := -1
const SIDE_THROUGH := 0
const SIDE_UTURN := 2

## The turn a route makes through the junction box that ref runs into: one decision per
## intersection, however many nodes and short connectors it is made of. `after` = the refs that
## follow ref on the route. {} when ref doesn't enter a box (or the route ends inside it), else
## {box, side (SIDE_*), angle (deg, + = left), exit (ref leaving the box), count (refs inside)}.
func box_turn(ref: int, after: Array) -> Dictionary:
	var b := box_of(to_node(ref))
	if b < 0 or box_of(from_node(ref)) == b:
		return {}
	var k := 0
	while k < after.size():
		var r: int = after[k]
		if box_of(to_node(r)) != b:
			var din := dir_end(ref)
			var dout := dir_start(r)
			var ang := rad_to_deg(atan2(din.cross(dout), din.dot(dout)))
			var side := SIDE_THROUGH
			if absf(ang) > 150.0:
				side = SIDE_UTURN
			elif absf(ang) > 35.0:
				side = SIDE_LEFT if ang > 0.0 else SIDE_RIGHT
			# a gentle bend the mapped turn lanes call straight on (no lane for that side, but
			# through lanes): the road itself bends there
			if (side == SIDE_LEFT or side == SIDE_RIGHT) and absf(ang) < 60.0 and _has_turn(ref, SIDE_THROUGH) \
					and not _has_turn(ref, side):
				side = SIDE_THROUGH
			return {"box": b, "side": side, "angle": ang, "exit": r, "count": k}
		k += 1
	return {}


## True when ref's mapped turn lanes (fitting its lane count) have a lane for `side`.
func _has_turn(ref: int, side: int) -> bool:
	var tl := turn_lanes(ref)
	if tl.size() != lanes_dir(ref):
		return false
	for l: String in tl:
		for w: String in l.split(";"):
			if _turn_word(w, side):
				return true
	return false


static func _turn_word(w: String, side: int) -> bool:
	match side:
		SIDE_LEFT: return w.ends_with("left") and not w.begins_with("merge")
		SIDE_RIGHT: return w.ends_with("right") and not w.begins_with("merge")
		SIDE_UTURN: return w == "reverse"
	return w == "through" or w == "" or w == "none" or w.begins_with("merge")


## Lanes of ref (0 = rightmost) to be in for a turn to `side` at its end, as (lowest, highest):
## from the mapped turn lanes when they fit the lane count, else left turns from the left lane,
## right turns from the right lane, straight on from any lane.
func lanes_for(ref: int, side: int) -> Vector2i:
	var n := lanes_dir(ref)
	if n <= 1:
		return Vector2i(0, 0)
	var tl := turn_lanes(ref)
	if tl.size() == n:
		var lo := -1
		var hi := -1
		for i in n:
			var ok := false
			for w: String in tl[i].split(";"):
				ok = ok or _turn_word(w, side)
			if ok:
				var ln := n - 1 - i
				lo = ln if lo < 0 else mini(lo, ln)
				hi = maxi(hi, ln)
		if lo >= 0:
			return Vector2i(lo, hi)
		if side == SIDE_UTURN:
			return lanes_for(ref, SIDE_LEFT)
	match side:
		SIDE_LEFT, SIDE_UTURN: return Vector2i(n - 1, n - 1)
		SIDE_RIGHT: return Vector2i(0, 0)
	return Vector2i(0, n - 1)


func name_of(e: int) -> String:
	return names[e_name[e]] if e_name[e] < names.size() else ""


## Paved width (m, incl. shoulders) and lane width of an edge; 0 when the map is older than v2.
func width_of(e: int) -> float:
	return e_width[e] * 0.1 if e < e_width.size() else 0.0


func lane_width_of(e: int) -> float:
	return e_lane_w[e] * 0.1 if e < e_lane_w.size() else 0.0


## Signed headroom in m (0 = none / unknown map version).
func max_height_of(e: int) -> float:
	return e_maxh[e] * 0.1 if e < e_maxh.size() else 0.0


## Signed weight limit in t (0 = none).
func max_weight_of(e: int) -> int:
	return e_maxw[e] if e < e_maxw.size() else 0


func is_toll(e: int) -> bool:
	return e < e_xflags.size() and (e_xflags[e] & XF_TOLL) != 0


## Extra routing cost for a truck: signed headroom too low for a 4 m truck.
func truck_penalty(e: int) -> float:
	if e < e_maxh.size() and e_maxh[e] > 0 and e_maxh[e] < int((TRUCK_HEIGHT + 0.1) * 10.0):
		return LOW_PENALTY
	return 0.0


func cls_of(e: int) -> String:
	return CLASSES[e_cls[e]]


## Seconds to drive an edge; minor roads cost a bit extra so trucks stay on main roads.
func cost(e: int, length := -1.0) -> float:
	var l := e_len[e] if length < 0.0 else length
	var v := minf(float(e_speed[e]), TRUCK_MAX_KMH) / 3.6
	var c: int = e_cls[e]
	var f := 1.0
	if c >= 11:          # residential, living_street, service, road
		f = 1.6
	elif c >= 8:         # tertiary, unclassified
		f = 1.2
	return l / maxf(v, 1.0) * f


## Nearest point on the network to (x, y) at height h (graph coordinates).
## heading (unit 2D, optional) prefers edges and a travel direction that match it.
## min_cls skips bigger road classes (index in CLASSES, e.g. 4 = primary and smaller).
## Returns {} or {edge, dir, ref, along (m from the ref's start), dist, pos}.
func nearest(x: float, y: float, h := NAN, heading := Vector2.ZERO, radius := 80.0, min_cls := 0) -> Dictionary:
	var best := {}
	var best_score := INF
	var cx := floori(x / CELL)
	var cy := floori(y / CELL)
	var r := int(ceil(radius / CELL))
	var seen := {}
	var p := Vector2(x, y)
	for gy in range(cy - r, cy + r + 1):
		for gx in range(cx - r, cx + r + 1):
			var cell: Variant = _grid.get(Vector2i(gx, gy))
			if cell == null:
				continue
			for e: int in cell:
				if seen.has(e):
					continue
				seen[e] = true
				if e_cls[e] < min_cls:
					continue
				var p0 := e_p0[e]
				var along := 0.0
				for k in range(1, e_np[e]):
					var a := point(p0 + k - 1)
					var b := point(p0 + k)
					var ab := Vector2(b.x - a.x, b.y - a.y)
					var l2 := ab.length_squared()
					var t := 0.0 if l2 < 1e-6 else clampf((p - Vector2(a.x, a.y)).dot(ab) / l2, 0.0, 1.0)
					var q := Vector2(a.x, a.y) + ab * t
					var d := q.distance_to(p)
					var seg_len := sqrt(l2)
					if d < radius:
						var qh := lerpf(a.z, b.z, t)
						var score := d
						if not is_nan(h):
							var dh := absf(qh - h)
							if dh > 4.0:
								score += 100.0 + dh * 10.0        # a road above/below us
						var dir := 0
						if heading != Vector2.ZERO and seg_len > 0.01:
							var c := heading.dot(ab / seg_len)
							var oneway := e_flags[e] & ONEWAY != 0
							if c < 0.0 and not oneway:
								dir = 1
								c = -c
							score += (1.0 - c) * 25.0
						if score < best_score:
							best_score = score
							var at := along + seg_len * t
							best = {"edge": e, "dir": dir, "ref": e * 2 + dir,
								"along": at if dir == 0 else e_len[e] - at, "dist": d,
								"pos": Vector3(q.x, q.y, qh)}
					along += seg_len
	return best


# --- routing -------------------------------------------------------------------

## Fastest route from a position on a ref to a position on another edge.
## start/goal are results of nearest(). Returns refs in order ([] if none):
## the first is the start ref, the last the ref that reaches the goal.
func route(start: Dictionary, goal: Dictionary) -> PackedInt32Array:
	var result := PackedInt32Array()
	if start.is_empty() or goal.is_empty():
		return result
	var s_ref: int = start.ref
	var g_edge: int = goal.edge
	var g_along_a: float = goal.along if goal.dir == 0 else e_len[g_edge] - goal.along   # from node a
	# same edge, ahead of us
	if s_ref >> 1 == g_edge:
		var s_along: float = start.along
		var ahead: float = (g_along_a - s_along) if s_ref & 1 == 0 else ((e_len[g_edge] - g_along_a) - s_along)
		if ahead >= 0.0:
			result.append(s_ref)
			return result
	var goal_xy := Vector2(goal.pos.x, goal.pos.y)
	var dist := {}
	var prev := {}
	var heap := _Heap.new()
	var first := to_node(s_ref)
	dist[first] = cost(s_ref >> 1, e_len[s_ref >> 1] - float(start.along))
	prev[first] = s_ref
	heap.push(dist[first] + node_xy(first).distance_to(goal_xy) / 27.0, first)
	var best_total := INF
	var best_last := -1
	var done := {}
	while not heap.empty():
		var item := heap.pop()
		var v: int = item[1]
		if done.has(v):
			continue
		done[v] = true
		var dv: float = dist[v]
		if float(item[0]) >= best_total:
			break
		for ref: int in out_refs[v]:
			var e := ref >> 1
			if prev.get(v, -1) == (ref ^ 1) and e_a[e] != e_b[e]:
				continue        # no U-turn back along the edge we came from
			if e == g_edge:
				var part := g_along_a if ref & 1 == 0 else e_len[e] - g_along_a
				var tot := dv + cost(e, part) + _switch_penalty(prev.get(v, -1), e) + truck_penalty(e)
				if tot < best_total:
					best_total = tot
					best_last = ref
					prev[-1] = v
			var u := to_node(ref)
			var du := dv + cost(e) + _switch_penalty(prev.get(v, -1), e) + truck_penalty(e)
			if du < float(dist.get(u, INF)):
				dist[u] = du
				prev[u] = ref
				heap.push(du + node_xy(u).distance_to(goal_xy) / 27.0, u)
	if best_last < 0:
		return result
	var refs: Array[int] = [best_last]
	var v: int = prev[-1]
	while true:
		var ref: int = prev[v]
		refs.append(ref)
		if ref == s_ref and v == first:
			break
		v = from_node(ref)
		if refs.size() > 100000:
			return PackedInt32Array()
	refs.reverse()
	for r in refs:
		result.append(r)
	return result


const SWITCH_PENALTY := 15.0      # s for leaving or joining a main road via a slip road


## Taking an exit / slip road (or merging back) costs time and attention: without this a
## parallel slip road that is a few metres shorter would win over staying on the motorway.
func _switch_penalty(prev_ref: int, e: int) -> float:
	if prev_ref < 0:
		return 0.0
	var a: int = e_cls[prev_ref >> 1]
	var b: int = e_cls[e]
	var link_a := a in [1, 3, 5, 7, 9]
	var link_b := b in [1, 3, 5, 7, 9]
	return SWITCH_PENALTY if link_a != link_b else 0.0


## Binary min-heap of [priority, value].
class _Heap:
	var a: Array = []

	func empty() -> bool:
		return a.is_empty()

	func push(p: float, v: int) -> void:
		a.append([p, v])
		var i := a.size() - 1
		while i > 0:
			var parent := (i - 1) >> 1
			if a[parent][0] <= a[i][0]:
				break
			var t: Array = a[parent]
			a[parent] = a[i]
			a[i] = t
			i = parent

	func pop() -> Array:
		var top: Array = a[0]
		var last: Array = a.pop_back()
		if not a.is_empty():
			a[0] = last
			var i := 0
			var n := a.size()
			while true:
				var l := i * 2 + 1
				var r := l + 1
				var m := i
				if l < n and a[l][0] < a[m][0]:
					m = l
				if r < n and a[r][0] < a[m][0]:
					m = r
				if m == i:
					break
				var t: Array = a[m]
				a[m] = a[i]
				a[i] = t
				i = m
		return top
