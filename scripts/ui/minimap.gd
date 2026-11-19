class_name Minimap
extends Control
## Heading-up road map around the truck with the GPS route, drawn from the road graph.
## Used bottom-left on the outside cameras, and as the sat nav screen in the cab.

var nav: Navigator
var truck: Truck
var jobs: JobManager
var satnav := false               # sat nav look: instruction band on top, info band below
var speed_limit := 0

var _t := 0.0
var _zoom := 300.0                # metres from the truck to the top edge

const BG := Color(0.13, 0.16, 0.14)
const ROAD := Color(0.62, 0.64, 0.66)
const ROAD_MAJOR := Color(0.85, 0.80, 0.62)
const ROUTE := Color(1.0, 0.55, 0.1)


func _ready() -> void:
	clip_contents = true


func _process(delta: float) -> void:
	_t += delta
	var want := clampf(220.0 + absf(truck.speed_kmh if truck else 0.0) * 4.0, 220.0, 650.0)
	_zoom = lerpf(_zoom, want, 1.0 - exp(-1.5 * delta))
	if _t > 1.0 / 20.0:
		_t = 0.0
		queue_redraw()


func _draw() -> void:
	if nav == null or truck == null:
		return
	var g := nav.graph
	var font := ThemeDB.fallback_font
	var sb := StyleBoxFlat.new()
	sb.bg_color = BG if satnav else Color(BG, 0.85)
	sb.set_corner_radius_all(0 if satnav else 14)
	draw_style_box(sb, Rect2(Vector2.ZERO, size))
	var top_band := size.y * (0.20 if satnav else 0.0)
	var bottom_band := size.y * 0.13
	var c := Vector2(size.x * 0.5, top_band + (size.y - top_band - bottom_band) * 0.72)
	var scale := (c.y - top_band) / _zoom
	var tp := nav._truck_graph_pos()
	var t2 := Vector2(tp.x, tp.y)
	var fw := truck.global_basis.z
	var a := atan2(fw.x, -fw.z)          # compass heading
	var ca := cos(a)
	var sa := sin(a)
	var to_screen := func(p: Vector2) -> Vector2:
		var d := p - t2
		return c + Vector2(d.x * ca - d.y * sa, -(d.x * sa + d.y * ca)) * scale
	# roads
	var radius := _zoom * 1.6
	var r := int(ceil(radius / RoadGraph.CELL))
	var cx := floori(t2.x / RoadGraph.CELL)
	var cy := floori(t2.y / RoadGraph.CELL)
	var seen := {}
	var majors: Array = []
	for gy in range(cy - r, cy + r + 1):
		for gx in range(cx - r, cx + r + 1):
			var cell: Variant = g._grid.get(Vector2i(gx, gy))
			if cell == null:
				continue
			for e: int in cell:
				if seen.has(e):
					continue
				seen[e] = true
				var pl := PackedVector2Array()
				var p0 := g.e_p0[e]
				for k in g.e_np[e]:
					var i := (p0 + k) * 3
					pl.append(to_screen.call(Vector2(g.pts[i], g.pts[i + 1])))
				if g.e_cls[e] <= 3:
					majors.append(pl)
				else:
					draw_polyline(pl, ROAD, maxf(2.0, 5.0 * scale), true)
	for pl in majors:
		draw_polyline(pl, ROAD_MAJOR, maxf(3.0, 9.0 * scale), true)
	# route ahead
	if nav.has_route():
		var i0 := maxi(0, nav._index_at(nav.progress))
		var pl := PackedVector2Array()
		pl.append(to_screen.call(t2))
		for i in range(i0 + 1, nav.path.size()):
			var q: Vector3 = nav.path[i]
			pl.append(to_screen.call(Vector2(q.x, q.y)))
			if Vector2(q.x, q.y).distance_to(t2) > radius:
				break
		if pl.size() >= 2:
			draw_polyline(pl, ROUTE, maxf(4.0, 7.0 * scale), true)
		var last: Vector3 = nav.path[nav.path.size() - 1]
		var lp: Vector2 = to_screen.call(Vector2(last.x, last.y))
		if Rect2(Vector2.ZERO, size).has_point(lp):
			draw_circle(lp, 7.0, Color(0.2, 0.85, 0.35))
	# truck arrow
	var s := 9.0
	draw_colored_polygon(PackedVector2Array([c + Vector2(0, -s * 1.4), c + Vector2(s, s), c + Vector2(0, s * 0.4),
		c + Vector2(-s, s)]), Color(0.25, 0.65, 1.0))
	draw_polyline(PackedVector2Array([c + Vector2(0, -s * 1.4), c + Vector2(s, s), c + Vector2(0, s * 0.4),
		c + Vector2(-s, s), c + Vector2(0, -s * 1.4)]), Color.WHITE, 1.5, true)
	# north marker
	var n_dir := Vector2(-sa, -ca)
	var np := Vector2(size.x - 22, top_band + 22)
	draw_circle(np, 13.0, Color(0, 0, 0, 0.5))
	_text_c(font, np + n_dir * 6.0 + Vector2(0, 5), "N", 14, Color(1, 0.4, 0.35))
	# speed limit sign
	if speed_limit > 0:
		var sp := Vector2(26, (top_band if satnav else 50.0) + 28)
		draw_circle(sp, 19.0, Color.WHITE)
		draw_arc(sp, 17.0, 0, TAU, 24, Color(0.85, 0.1, 0.1), 4.0, true)
		_text_c(font, sp + Vector2(0, 6), str(speed_limit), 15, Color.BLACK)
	# bands
	var dim := Color(0.04, 0.05, 0.06, 0.9)
	if nav.has_route():
		var m := nav.next_maneuver()
		var dist_txt := "" if m.is_empty() else Hud._fmt_dist(m.dist)
		var text: String = "Follow the road" if m.is_empty() else str(m.text)
		if satnav:
			draw_rect(Rect2(0, 0, size.x, top_band), Color(0.12, 0.35, 0.22))
			draw_string(font, Vector2(14, top_band * 0.48), dist_txt, HORIZONTAL_ALIGNMENT_LEFT, -1, int(top_band * 0.36), Color.WHITE)
			draw_string(font, Vector2(14, top_band * 0.86), text, HORIZONTAL_ALIGNMENT_LEFT, size.x - 28, int(top_band * 0.22), Color(1, 1, 1, 0.9))
		else:
			var bh := 50.0
			draw_rect(Rect2(0, 0, size.x, bh), Color(0.12, 0.35, 0.22, 0.92))
			draw_string(font, Vector2(12, 22), dist_txt, HORIZONTAL_ALIGNMENT_LEFT, -1, 20, Color.WHITE)
			draw_string(font, Vector2(12, 42), text, HORIZONTAL_ALIGNMENT_LEFT, size.x - 24, 14, Color(1, 1, 1, 0.9))
		draw_rect(Rect2(0, size.y - bottom_band, size.x, bottom_band), dim)
		var eta := "%s  ·  %s  ·  %d min" % [nav.dest_name, Hud._fmt_dist(nav.remaining_m()), roundi(nav.remaining_s() / 60.0)]
		draw_string(font, Vector2(12, size.y - bottom_band * 0.32), eta, HORIZONTAL_ALIGNMENT_LEFT, size.x - 24,
			int(clampf(bottom_band * 0.45, 11, 18)), Color(1, 1, 1, 0.85))
	elif satnav:
		draw_rect(Rect2(0, size.y - bottom_band, size.x, bottom_band), dim)
		draw_string(font, Vector2(12, size.y - bottom_band * 0.32), "No destination  ·  N or J", HORIZONTAL_ALIGNMENT_LEFT,
			size.x - 24, int(clampf(bottom_band * 0.45, 11, 18)), Color(1, 1, 1, 0.6))


func _text_c(font: Font, p: Vector2, t: String, fs: int, col: Color) -> void:
	var tw := font.get_string_size(t, HORIZONTAL_ALIGNMENT_LEFT, -1, fs).x
	draw_string(font, p - Vector2(tw / 2.0, 0), t, HORIZONTAL_ALIGNMENT_LEFT, -1, fs, col)
