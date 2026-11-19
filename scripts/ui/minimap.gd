class_name Minimap
extends Control
## Heading-up road map around the truck with the GPS route, drawn from the road graph.
## Used bottom-left on the outside cameras, and as the sat nav screen in the cab.
## Roads are drawn once into cached 400 m chunks (grid metres, north up) and the layer is
## only moved/rotated/scaled each frame; only the route, arrow and text are redrawn
## (20 Hz). Redrawing every road each time cost 20-40 ms per redraw at motorway zoom.

var nav: Navigator
var truck: Truck
var jobs: JobManager
var satnav := false               # sat nav look: instruction band on top, info band below
var speed_limit := 0
var active := true                # false = not on screen (cab nav outside the cab): no work

var _t := 0.0
var _zoom := 300.0                # metres from the truck to the top edge
var _minor: Node2D                # road layers (children = chunks), transformed each frame
var _major: Node2D
var _over: Control                # route, arrow, signs, bands
var _chunks := {}                 # Vector2i -> [minor Node2D, major Node2D]

const BG := Color(0.13, 0.16, 0.14)
const ROAD := Color(0.62, 0.64, 0.66)
const ROAD_MAJOR := Color(0.85, 0.80, 0.62)
const ROUTE := Color(1.0, 0.55, 0.1)
const CHUNK := 400.0              # m
const ROAD_W := 7.0               # line widths in metres (2-6 px depending on zoom)
const MAJOR_W := 12.0
const KEEP := 4000.0              # free chunks further away than this


func _ready() -> void:
	clip_contents = true
	_minor = Node2D.new()
	_major = Node2D.new()
	add_child(_minor)
	add_child(_major)
	_over = Control.new()
	_over.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_over.set_anchors_preset(Control.PRESET_FULL_RECT)
	_over.draw.connect(_draw_overlay)
	add_child(_over)


func _process(delta: float) -> void:
	if not active or not is_visible_in_tree() or nav == null or truck == null:
		return
	_t += delta
	var want := clampf(220.0 + absf(truck.speed_kmh) * 4.0, 220.0, 650.0)
	_zoom = lerpf(_zoom, want, 1.0 - exp(-1.5 * delta))
	var v := _view()
	var t2: Vector2 = v.t2
	# layer transform: grid metres (x east, y = -north) -> screen, heading up
	var xf := Transform2D(-float(v.a), Vector2(v.scale, v.scale), 0.0, Vector2.ZERO)
	xf.origin = v.c - xf.basis_xform(Vector2(t2.x, -t2.y))
	_minor.transform = xf
	_major.transform = xf
	_update_chunks(t2, _zoom * 1.6)
	if _t > 1.0 / 20.0:
		_t = 0.0
		_over.queue_redraw()


## Screen centre (truck), scale (px per m), truck graph pos and heading for this frame.
func _view() -> Dictionary:
	var top_band := size.y * (0.20 if satnav else 0.0)
	var bottom_band := size.y * 0.13
	var c := Vector2(size.x * 0.5, top_band + (size.y - top_band - bottom_band) * 0.72)
	var tp := nav._truck_graph_pos()
	var fw := truck.global_basis.z
	return {"c": c, "scale": (c.y - top_band) / _zoom, "t2": Vector2(tp.x, tp.y), "a": atan2(fw.x, -fw.z),
		"top": top_band, "bottom": bottom_band}


func _update_chunks(t2: Vector2, radius: float) -> void:
	var r := int(ceil(radius / CHUNK))
	var cx := floori(t2.x / CHUNK)
	var cy := floori(t2.y / CHUNK)
	var built := 0
	for gy in range(cy - r, cy + r + 1):
		for gx in range(cx - r, cx + r + 1):
			var k := Vector2i(gx, gy)
			if _chunks.has(k):
				continue
			if built >= 2:
				return                      # spread the work over frames
			_build_chunk(k)
			built += 1
	if built == 0 and _chunks.size() > 60:
		for k: Vector2i in _chunks.keys():
			var mid := (Vector2(k) + Vector2(0.5, 0.5)) * CHUNK
			if mid.distance_to(t2) > KEEP:
				for n: Node2D in _chunks[k]:
					n.queue_free()
				_chunks.erase(k)


## Every edge is drawn by the chunk its first point lies in.
func _build_chunk(k: Vector2i) -> void:
	var g := nav.graph
	var minor := _ChunkDraw.new()
	var major := _ChunkDraw.new()
	var per := int(CHUNK / RoadGraph.CELL)
	var seen := {}
	for gy in range(k.y * per - 1, (k.y + 1) * per + 1):
		for gx in range(k.x * per - 1, (k.x + 1) * per + 1):
			var cell: Variant = g._grid.get(Vector2i(gx, gy))
			if cell == null:
				continue
			for e: int in cell:
				if seen.has(e):
					continue
				seen[e] = true
				var p0 := g.e_p0[e]
				var i0 := p0 * 3
				if Vector2i(floori(g.pts[i0] / CHUNK), floori(g.pts[i0 + 1] / CHUNK)) != k:
					continue
				var pl := PackedVector2Array()
				pl.resize(g.e_np[e])
				for j in g.e_np[e]:
					var i := (p0 + j) * 3
					pl[j] = Vector2(g.pts[i], -g.pts[i + 1])
				if g.e_cls[e] <= 3:
					major.lines.append(pl)
				else:
					minor.lines.append(pl)
	minor.colour = ROAD
	minor.width = ROAD_W
	major.colour = ROAD_MAJOR
	major.width = MAJOR_W
	_minor.add_child(minor)
	_major.add_child(major)
	_chunks[k] = [minor, major]


class _ChunkDraw extends Node2D:
	var lines: Array[PackedVector2Array] = []
	var colour := Color.WHITE
	var width := 5.0

	func _draw() -> void:
		for pl in lines:
			draw_polyline(pl, colour, width)


func _draw() -> void:
	var sb := StyleBoxFlat.new()
	sb.bg_color = BG if satnav else Color(BG, 0.85)
	sb.set_corner_radius_all(0 if satnav else 14)
	draw_style_box(sb, Rect2(Vector2.ZERO, size))


func _draw_overlay() -> void:
	if nav == null or truck == null:
		return
	var font := ThemeDB.fallback_font
	var v := _view()
	var c: Vector2 = v.c
	var scale: float = v.scale
	var t2: Vector2 = v.t2
	var top_band: float = v.top
	var bottom_band: float = v.bottom
	var ca := cos(float(v.a))
	var sa := sin(float(v.a))
	var radius := _zoom * 1.6
	# route ahead
	if nav.has_route():
		var i0 := maxi(0, nav._index_at(nav.progress))
		var pl := PackedVector2Array()
		pl.append(c)
		for i in range(i0 + 1, nav.path.size()):
			var q: Vector3 = nav.path[i]
			var d := Vector2(q.x - t2.x, q.y - t2.y)
			pl.append(c + Vector2(d.x * ca - d.y * sa, -(d.x * sa + d.y * ca)) * scale)
			if d.length() > radius:
				break
		if pl.size() >= 2:
			_over.draw_polyline(pl, ROUTE, maxf(4.0, 7.0 * scale), true)
		var last: Vector3 = nav.path[nav.path.size() - 1]
		var dl := Vector2(last.x - t2.x, last.y - t2.y)
		var lp := c + Vector2(dl.x * ca - dl.y * sa, -(dl.x * sa + dl.y * ca)) * scale
		if Rect2(Vector2.ZERO, size).has_point(lp):
			_over.draw_circle(lp, 7.0, Color(0.2, 0.85, 0.35))
	# truck arrow
	var s := 9.0
	_over.draw_colored_polygon(PackedVector2Array([c + Vector2(0, -s * 1.4), c + Vector2(s, s), c + Vector2(0, s * 0.4),
		c + Vector2(-s, s)]), Color(0.25, 0.65, 1.0))
	_over.draw_polyline(PackedVector2Array([c + Vector2(0, -s * 1.4), c + Vector2(s, s), c + Vector2(0, s * 0.4),
		c + Vector2(-s, s), c + Vector2(0, -s * 1.4)]), Color.WHITE, 1.5, true)
	# north marker
	var n_dir := Vector2(-sa, -ca)
	var np := Vector2(size.x - 22, top_band + 22)
	_over.draw_circle(np, 13.0, Color(0, 0, 0, 0.5))
	_text_c(font, np + n_dir * 6.0 + Vector2(0, 5), "N", 14, Color(1, 0.4, 0.35))
	# speed limit sign
	if speed_limit > 0:
		var sp := Vector2(26, (top_band if satnav else 50.0) + 28)
		_over.draw_circle(sp, 19.0, Color.WHITE)
		_over.draw_arc(sp, 17.0, 0, TAU, 24, Color(0.85, 0.1, 0.1), 4.0, true)
		_text_c(font, sp + Vector2(0, 6), str(speed_limit), 15, Color.BLACK)
	# bands
	var dim := Color(0.04, 0.05, 0.06, 0.9)
	if nav.has_route():
		var m := nav.next_maneuver()
		var dist_txt := "" if m.is_empty() else Hud._fmt_dist(m.dist)
		var text: String = "Follow the road" if m.is_empty() else str(m.text)
		if satnav:
			_over.draw_rect(Rect2(0, 0, size.x, top_band), Color(0.12, 0.35, 0.22))
			_over.draw_string(font, Vector2(14, top_band * 0.48), dist_txt, HORIZONTAL_ALIGNMENT_LEFT, -1, int(top_band * 0.36), Color.WHITE)
			_over.draw_string(font, Vector2(14, top_band * 0.86), text, HORIZONTAL_ALIGNMENT_LEFT, size.x - 28, int(top_band * 0.22), Color(1, 1, 1, 0.9))
		else:
			var bh := 50.0
			_over.draw_rect(Rect2(0, 0, size.x, bh), Color(0.12, 0.35, 0.22, 0.92))
			_over.draw_string(font, Vector2(12, 22), dist_txt, HORIZONTAL_ALIGNMENT_LEFT, -1, 20, Color.WHITE)
			_over.draw_string(font, Vector2(12, 42), text, HORIZONTAL_ALIGNMENT_LEFT, size.x - 24, 14, Color(1, 1, 1, 0.9))
		_over.draw_rect(Rect2(0, size.y - bottom_band, size.x, bottom_band), dim)
		# distance and time on the right, always visible; the destination name gets what's left
		var fs := int(clampf(bottom_band * 0.45, 11, 18))
		var y := size.y - bottom_band * 0.32
		var eta := "%s  ·  %d min" % [Hud._fmt_dist(nav.remaining_m()), roundi(nav.remaining_s() / 60.0)]
		var ew := font.get_string_size(eta, HORIZONTAL_ALIGNMENT_LEFT, -1, fs).x
		_over.draw_string(font, Vector2(size.x - 12 - ew, y), eta, HORIZONTAL_ALIGNMENT_LEFT, -1, fs, Color.WHITE)
		var room := size.x - 24 - ew - 14
		var name := str(nav.dest_name)
		while name.length() > 3 and font.get_string_size(name, HORIZONTAL_ALIGNMENT_LEFT, -1, fs).x > room:
			name = name.substr(0, name.length() - 2).strip_edges() + "…"
		_over.draw_string(font, Vector2(12, y), name, HORIZONTAL_ALIGNMENT_LEFT, room, fs, Color(1, 1, 1, 0.75))
	elif satnav:
		_over.draw_rect(Rect2(0, size.y - bottom_band, size.x, bottom_band), dim)
		_over.draw_string(font, Vector2(12, size.y - bottom_band * 0.32), "No destination  ·  N or J", HORIZONTAL_ALIGNMENT_LEFT,
			size.x - 24, int(clampf(bottom_band * 0.45, 11, 18)), Color(1, 1, 1, 0.6))


func _text_c(font: Font, p: Vector2, t: String, fs: int, col: Color) -> void:
	var tw := font.get_string_size(t, HORIZONTAL_ALIGNMENT_LEFT, -1, fs).x
	_over.draw_string(font, p - Vector2(tw / 2.0, 0), t, HORIZONTAL_ALIGNMENT_LEFT, -1, fs, col)
