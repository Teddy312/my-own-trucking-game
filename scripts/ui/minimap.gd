class_name Minimap
extends Control
## Heading-up road map around the truck with the GPS route, drawn from the road graph.
## Two looks: the dark minimap bottom-left on the outside cameras, and the sat nav screen in the cab
## (satnav = true): a day map like a real device - cased roads coloured by class, magenta route, a white
## arrow on the next turn, a green instruction banner (distance, turn icon, road name), speed + limit,
## distance and time to go, the name of the road you are on, and a junction view (lanes + sign) before
## exits and forks.
## Roads are drawn once into cached 400 m chunks (grid metres, north up) and the layers are
## only moved/rotated/scaled each frame; only the route, arrow and text are redrawn
## (20 Hz). Redrawing every road each time cost 20-40 ms per redraw at motorway zoom.

var nav: Navigator
var truck: Truck
var jobs: JobManager
var satnav := false               # sat nav look (see above)
var speed_limit := 0
var road_name := ""               # the road the truck is on (set by the Hud)
var road_cls := 99
var active := true                # false = not on screen (cab nav outside the cab): no work

var _t := 0.0
var _zoom := 300.0                # metres from the truck to the top edge
var _layers: Array[Node2D] = []   # casing, minor, mid, major (children = chunks), transformed each frame
var _over: Control                # route, arrow, signs, bands
var _chunks := {}                 # Vector2i -> [Node2D per layer]
var _jv := 0.0                    # junction view shown (0..1, eased): the map centre moves left
var _font: Font
var _bold: Font

const DARK := {"bg": Color(0.13, 0.16, 0.14), "minor": Color(0.62, 0.64, 0.66), "mid": Color(0.74, 0.72, 0.64),
	"major": Color(0.85, 0.80, 0.62), "route": Color(1.0, 0.55, 0.1), "w": [7.0, 9.0, 12.0], "case": 0.0}
const DAY := {"bg": Color(0.925, 0.92, 0.895), "minor": Color(1, 1, 1), "minor_case": Color(0.70, 0.72, 0.74),
	"mid": Color(1.0, 0.95, 0.66), "mid_case": Color(0.78, 0.70, 0.36), "major": Color(0.97, 0.72, 0.22),
	"major_case": Color(0.76, 0.52, 0.10), "route": Color(0.90, 0.12, 0.86), "route_case": Color(0.55, 0.05, 0.55),
	"w": [8.0, 11.0, 15.0], "case": 3.0}
const GREEN := Color(0.13, 0.50, 0.29)
const GREEN_DK := Color(0.09, 0.40, 0.23)
const SIGN_BLUE := Color(0.05, 0.30, 0.64)
const INK := Color(0.10, 0.11, 0.13)
const CHUNK := 400.0              # m
const KEEP := 4000.0              # free chunks further away than this
const JV_DIST := 900.0            # m before an exit / fork the junction view comes up


func _ready() -> void:
	clip_contents = true
	for i in 4:
		var n := Node2D.new()
		add_child(n)
		_layers.append(n)
	_over = Control.new()
	_over.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_over.set_anchors_preset(Control.PRESET_FULL_RECT)
	_over.draw.connect(_draw_overlay)
	add_child(_over)
	_font = ThemeDB.fallback_font
	_bold = _font
	if ResourceLoader.exists("res://assets/fonts/BarlowSemiCondensed-SemiBold.ttf"):
		_font = load("res://assets/fonts/BarlowSemiCondensed-SemiBold.ttf")
		_bold = load("res://assets/fonts/BarlowSemiCondensed-Bold.ttf")


## Switch between the sat nav look and the dark minimap (the road chunks are drawn per style).
func set_satnav(on: bool) -> void:
	if on == satnav:
		return
	satnav = on
	for nodes: Array in _chunks.values():
		for n: Node2D in nodes:
			n.queue_free()
	_chunks.clear()
	_jv = 0.0
	queue_redraw()


func _style() -> Dictionary:
	return DAY if satnav else DARK


func _process(delta: float) -> void:
	if not active or not is_visible_in_tree() or nav == null or truck == null:
		return
	_t += delta
	var want := clampf(220.0 + absf(truck.speed_kmh) * 4.0, 220.0, 650.0)
	var show_jv := false
	if satnav:
		want = clampf(170.0 + absf(truck.speed_kmh) * 3.4, 170.0, 520.0)
		var m := nav.next_maneuver() if nav.has_route() else {}
		if not m.is_empty():
			# zoom in on the turn as it comes closer
			if float(m.dist) < 450.0:
				want = minf(want, maxf(130.0, float(m.dist) * 1.25 + 70.0))
			show_jv = _wants_junction_view(m)
	_jv = move_toward(_jv, 1.0 if show_jv else 0.0, delta * 3.0)
	_zoom = lerpf(_zoom, want, 1.0 - exp(-1.5 * delta))
	var v := _view()
	var t2: Vector2 = v.t2
	# layer transform: grid metres (x east, y = -north) -> screen, heading up
	var xf := Transform2D(-float(v.a), Vector2(v.scale, v.scale), 0.0, Vector2.ZERO)
	xf.origin = v.c - xf.basis_xform(Vector2(t2.x, -t2.y))
	for n in _layers:
		n.transform = xf
	_update_chunks(t2, _zoom * 1.6)
	if _t > 1.0 / 20.0:
		_t = 0.0
		_over.queue_redraw()


## Screen centre (truck), scale (px per m), truck graph pos and heading for this frame.
func _view() -> Dictionary:
	var top_band := 0.0
	var bottom_band := size.y * 0.13
	var c := Vector2(size.x * 0.5, (size.y - bottom_band) * 0.72)
	if satnav:
		bottom_band = 0.0
		top_band = size.y * 0.25            # the banner: the zoom distance ends below it
		var e := smoothstep(0.0, 1.0, _jv)
		c = Vector2(size.x * lerpf(0.5, 0.31, e), size.y * 0.70)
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


## Every edge is drawn by the chunk its first point lies in. Tiers: 0 minor, 1 main (primary / secondary),
## 2 motorway / trunk; one casing layer under the three fill layers, so a junction never shows a casing
## across another road's fill.
func _build_chunk(k: Vector2i) -> void:
	var g := nav.graph
	var st := _style()
	var tiers: Array = [[], [], []]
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
				var cls := g.e_cls[e]
				tiers[2 if cls <= 3 else (1 if cls <= 7 else 0)].append(pl)
	var keys := ["minor", "mid", "major"]
	var widths: Array = st.w
	var nodes: Array = []
	var casing := _ChunkDraw.new()
	if float(st.case) > 0.0:
		for i in 3:
			casing.groups.append([tiers[i], st[keys[i] + "_case"], float(widths[i]) + float(st.case)])
	_layers[0].add_child(casing)
	nodes.append(casing)
	for i in 3:
		var d := _ChunkDraw.new()
		d.groups.append([tiers[i], st[keys[i]], float(widths[i])])
		d.caps = float(st.case) > 0.0
		_layers[i + 1].add_child(d)
		nodes.append(d)
	_chunks[k] = nodes


class _ChunkDraw extends Node2D:
	var groups: Array = []            # [[polylines, colour, width m]]
	var caps := true                  # round ends, so wide roads meet cleanly at junctions

	func _draw() -> void:
		for grp in groups:
			var col: Color = grp[1]
			var w: float = grp[2]
			for pl: PackedVector2Array in grp[0]:
				if pl.size() < 2:
					continue
				draw_polyline(pl, col, w)
				if caps:
					draw_circle(pl[0], w * 0.5, col)
					draw_circle(pl[pl.size() - 1], w * 0.5, col)


func _draw() -> void:
	var sb := StyleBoxFlat.new()
	var bg: Color = _style().bg
	sb.bg_color = bg if satnav else Color(bg, 0.85)
	sb.set_corner_radius_all(0 if satnav else 14)
	draw_style_box(sb, Rect2(Vector2.ZERO, size))


func _draw_overlay() -> void:
	if nav == null or truck == null:
		return
	var v := _view()
	var c: Vector2 = v.c
	var scale: float = v.scale
	var t2: Vector2 = v.t2
	var ca := cos(float(v.a))
	var sa := sin(float(v.a))
	var radius := _zoom * 1.6
	var st := _style()
	var m := nav.next_maneuver() if nav.has_route() else {}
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
			if satnav:
				var rw := maxf(7.0, 12.0 * scale)
				_over.draw_polyline(pl, st.route_case, rw + 3.0, true)
				_over.draw_polyline(pl, st.route, rw, true)
			else:
				_over.draw_polyline(pl, st.route, maxf(4.0, 7.0 * scale), true)
		var last: Vector3 = nav.path[nav.path.size() - 1]
		var dl := Vector2(last.x - t2.x, last.y - t2.y)
		var lp := c + Vector2(dl.x * ca - dl.y * sa, -(dl.x * sa + dl.y * ca)) * scale
		if Rect2(Vector2.ZERO, size).has_point(lp):
			_over.draw_circle(lp, 9.0 if satnav else 7.0, Color.WHITE)
			_over.draw_circle(lp, 7.0 if satnav else 5.5, Color(0.2, 0.75, 0.35))
		# the next turn: a white arrow along the route through the junction
		if satnav and not m.is_empty() and str(m.kind) != "arrive" and float(m.dist) < radius:
			var ap := PackedVector2Array()
			var s0 := maxf(nav.progress, float(m.s) - 30.0)
			var s1 := minf(float(m.s) + 34.0, nav.path_s[nav.path_s.size() - 1])
			var s := s0
			while s <= s1:
				var q2 := nav._point_at(s)
				var d2 := Vector2(q2.x - t2.x, q2.y - t2.y)
				ap.append(c + Vector2(d2.x * ca - d2.y * sa, -(d2.x * sa + d2.y * ca)) * scale)
				s += 4.0
			if ap.size() >= 3:
				var aw := clampf(9.0 * scale, 6.0, 12.0)
				var tip := ap[ap.size() - 1]
				var dir := (tip - ap[ap.size() - 3]).normalized()
				_over.draw_polyline(ap, INK, aw + 3.5, true)
				_head(tip + dir * aw * 1.9, dir, aw * 2.2 + 2.5, INK)
				_over.draw_polyline(ap, Color.WHITE, aw, true)
				_head(tip + dir * aw * 1.5, dir, aw * 1.9, Color.WHITE)
	# truck arrow
	var sz := 13.0 if satnav else 9.0
	var shape := PackedVector2Array([c + Vector2(0, -sz * 1.4), c + Vector2(sz, sz), c + Vector2(0, sz * 0.4), c + Vector2(-sz, sz)])
	_over.draw_colored_polygon(shape, Color(0.16, 0.50, 0.95) if satnav else Color(0.25, 0.65, 1.0))
	shape.append(shape[0])
	_over.draw_polyline(shape, Color.WHITE, 2.0 if satnav else 1.5, true)
	if satnav:
		_draw_satnav(m)
	else:
		_draw_hud_bands(v, m, sa, ca)


# --- the outside-camera minimap -------------------------------------------------------------------

func _draw_hud_bands(v: Dictionary, m: Dictionary, sa: float, ca: float) -> void:
	var font := ThemeDB.fallback_font
	var top_band: float = v.top
	var bottom_band: float = v.bottom
	# north marker
	var n_dir := Vector2(-sa, -ca)
	var np := Vector2(size.x - 22, top_band + 22)
	_over.draw_circle(np, 13.0, Color(0, 0, 0, 0.5))
	_text_c(font, np + n_dir * 6.0 + Vector2(0, 5), "N", 14, Color(1, 0.4, 0.35))
	# speed limit sign
	if speed_limit > 0:
		_limit_sign(Vector2(26, 78), 19.0)
	var dim := Color(0.04, 0.05, 0.06, 0.9)
	if nav.has_route():
		var dist_txt := "" if m.is_empty() else Hud._fmt_dist(m.dist)
		var text: String = "Follow the road" if m.is_empty() else str(m.text)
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
		var name := _fit(font, str(nav.dest_name), fs, room)
		_over.draw_string(font, Vector2(12, y), name, HORIZONTAL_ALIGNMENT_LEFT, room, fs, Color(1, 1, 1, 0.75))


# --- the sat nav screen ---------------------------------------------------------------------------

## Junction view: before motorway exits and forks, and before turns with a lane to pick.
func _wants_junction_view(m: Dictionary) -> bool:
	if m.is_empty() or float(m.dist) > JV_DIST:
		return false
	var kind := str(m.kind)
	if kind.begins_with("exit") or kind.begins_with("keep"):
		return true
	return m.has("lanes") and (kind.ends_with("left") or kind.ends_with("right"))


func _draw_satnav(m: Dictionary) -> void:
	var w := size.x
	var h := size.y
	var pad := h * 0.025
	var bh := h * 0.20                      # banner height
	var has := nav.has_route()
	# --- instruction banner: [distance + icon][Afrit | road name]
	if has:
		var kind := "straight" if m.is_empty() else str(m.kind)
		var dist_txt := Hud._fmt_dist(nav.remaining_m()) if m.is_empty() else Hud._fmt_dist(m.dist)
		var fs := int(bh * 0.50)
		var dw := _bold.get_string_size(dist_txt, HORIZONTAL_ALIGNMENT_LEFT, -1, fs).x
		var a := Rect2(pad, pad, dw + bh * 1.25, bh)
		var road := "" if m.is_empty() else str(m.get("road", ""))
		var label := ""
		if kind.begins_with("exit"):
			label = "Afrit"
		elif kind == "roundabout":
			label = "Exit %d" % int(m.get("exits", 1))
		if road == "":
			road = "Follow the road" if m.is_empty() else _action(kind)
		var fs2 := int(bh * 0.44)
		var lw := 0.0 if label == "" else _font.get_string_size(label, HORIZONTAL_ALIGNMENT_LEFT, -1, int(bh * 0.30)).x + bh * 0.36
		var room := w - pad - a.end.x - lw - bh * 0.45
		road = _fit(_font, road, fs2, room)
		var rw := _font.get_string_size(road, HORIZONTAL_ALIGNMENT_LEFT, -1, fs2).x
		var b := Rect2(a.end.x - bh * 0.16, pad, lw + rw + bh * 0.45 + bh * 0.16, bh)
		# (drawn under the first box's rounded end)
		_box(b, GREEN_DK, bh * 0.16)
		_box(a, GREEN, bh * 0.16)
		_txt(_bold, Vector2(a.position.x + bh * 0.2, a.position.y + bh * 0.68), dist_txt, fs, Color.WHITE)
		_icon(kind, Rect2(a.end.x - bh * 0.92, a.position.y + bh * 0.08, bh * 0.84, bh * 0.84), Color.WHITE, bh * 0.13)
		var x := a.end.x + bh * 0.16
		if label != "":
			_txt(_font, Vector2(x, pad + bh * 0.62), label, int(bh * 0.30), Color(1, 1, 1, 0.85))
			x += lw
			_over.draw_line(Vector2(x - bh * 0.18, pad + bh * 0.2), Vector2(x - bh * 0.18, pad + bh * 0.8), Color(1, 1, 1, 0.5), 2.0)
		_txt(_font, Vector2(x, pad + bh * 0.66), road, fs2, Color.WHITE)
	# --- bottom left: limit + speed (+ distance to go)
	var fh := h * 0.19
	var by := h - pad - fh
	var speed := str(roundi(absf(truck.speed_kmh)))
	var sfs := int(fh * 0.58)
	var sw := maxf(_bold.get_string_size(speed, HORIZONTAL_ALIGNMENT_LEFT, -1, sfs).x, fh * 0.75)
	var lx := pad
	var limit_w := fh * 0.95 if speed_limit > 0 else fh * 0.15
	var left_w := limit_w + sw + fh * 0.35
	var dist_all := Hud._fmt_dist(nav.remaining_m()) if has else ""
	var dfs := int(fh * 0.46)
	var daw := _bold.get_string_size(dist_all, HORIZONTAL_ALIGNMENT_LEFT, -1, dfs).x
	if has:
		left_w += daw + fh * 0.55
	var lb := Rect2(lx, by, left_w, fh)
	_box(lb, Color(1, 1, 1, 0.94), fh * 0.16, Color(0.72, 0.74, 0.76))
	var over_limit := speed_limit > 0 and absf(truck.speed_kmh) > speed_limit + 3.0
	if speed_limit > 0:
		_limit_sign(Vector2(lx + fh * 0.5, by + fh * 0.5), fh * 0.38)
	var sx := lx + limit_w + fh * 0.1
	_txt(_bold, Vector2(sx + (sw - _bold.get_string_size(speed, HORIZONTAL_ALIGNMENT_LEFT, -1, sfs).x) * 0.5, by + fh * 0.60), speed, sfs,
		Color(0.85, 0.1, 0.1) if over_limit else INK)
	_text_c(_font, Vector2(sx + sw * 0.5, by + fh * 0.90), "km/h", int(fh * 0.22), Color(0.35, 0.37, 0.4))
	if has:
		var dx := sx + sw + fh * 0.35
		_over.draw_line(Vector2(dx - fh * 0.16, by + fh * 0.18), Vector2(dx - fh * 0.16, by + fh * 0.82), Color(0.78, 0.8, 0.82), 2.0)
		_txt(_bold, Vector2(dx, by + fh * 0.58), dist_all, dfs, INK)
		_txt(_font, Vector2(dx, by + fh * 0.90), "to go", int(fh * 0.22), Color(0.35, 0.37, 0.4))
	# --- bottom right: time to go
	var rb_x := w - pad
	if has:
		var mins := roundi(nav.remaining_s() / 60.0)
		var ttxt := ("%d min" % mins) if mins < 60 else ("%d h %02d" % [mins / 60, mins % 60])
		var tw := _bold.get_string_size(ttxt, HORIZONTAL_ALIGNMENT_LEFT, -1, dfs).x
		var name := _fit(_font, str(nav.dest_name), int(fh * 0.22), maxf(tw, w * 0.22))
		var nw := _font.get_string_size(name, HORIZONTAL_ALIGNMENT_LEFT, -1, int(fh * 0.22)).x
		var bw := maxf(tw, nw) + fh * 0.5
		var rb := Rect2(w - pad - bw, by, bw, fh)
		rb_x = rb.position.x
		_box(rb, Color(1, 1, 1, 0.94), fh * 0.16, Color(0.72, 0.74, 0.76))
		_txt(_bold, Vector2(rb.position.x + fh * 0.25, by + fh * 0.58), ttxt, dfs, INK)
		_txt(_font, Vector2(rb.position.x + fh * 0.25, by + fh * 0.90), name, int(fh * 0.22), Color(0.35, 0.37, 0.4))
	# --- the road you are on, between the two boxes
	var room2 := rb_x - lb.end.x - pad * 2.0 - fh * 0.5
	if road_name != "" and room2 > fh:
		var nfs := int(fh * 0.34)
		var nm := _fit(_font, road_name, nfs, room2)
		var nw2 := _font.get_string_size(nm, HORIZONTAL_ALIGNMENT_LEFT, -1, nfs).x
		var mid := (lb.end.x + rb_x) * 0.5
		var pr := Rect2(mid - nw2 * 0.5 - fh * 0.25, h - pad - fh * 0.56, nw2 + fh * 0.5, fh * 0.56)
		var main := road_cls <= 3
		_box(pr, SIGN_BLUE if main else Color(1, 1, 1, 0.94), fh * 0.14, Color(1, 1, 1, 0.9) if main else Color(0.72, 0.74, 0.76))
		_txt(_font, Vector2(pr.position.x + fh * 0.25, pr.position.y + fh * 0.41), nm, nfs, Color.WHITE if main else INK)
	if not has:
		var t := "No destination  ·  N or J"
		var tfs := int(fh * 0.30)
		var tw2 := _font.get_string_size(t, HORIZONTAL_ALIGNMENT_LEFT, -1, tfs).x
		var r := Rect2(pad, pad, tw2 + fh * 0.5, fh * 0.6)
		_box(r, Color(1, 1, 1, 0.9), fh * 0.14, Color(0.72, 0.74, 0.76))
		_txt(_font, Vector2(r.position.x + fh * 0.25, r.position.y + fh * 0.42), t, tfs, Color(0.3, 0.32, 0.35))
	# --- junction view
	if _jv > 0.02 and not m.is_empty():
		var top := pad * 2.0 + bh
		var jh := by - pad - top
		var jw := w * 0.385
		var e := smoothstep(0.0, 1.0, _jv)
		_junction(Rect2(w - (jw + pad) * e, top, jw, jh), m)


## Lanes in perspective with the lane to take in magenta, and the blue sign over them.
func _junction(r: Rect2, m: Dictionary) -> void:
	var kind := str(m.kind)
	var right := not kind.ends_with("left")
	var fork := kind.begins_with("exit") or kind.begins_with("keep") or kind.begins_with("bear")
	var n := 2
	if m.has("lanes"):
		n = int(m.lanes[2])
	elif m.has("lanes_in"):
		n = int(m.lanes_in)
	n = clampi(n, 1, 5)
	var vh := 0.47                           # horizon
	var px := func(u: float, v2: float) -> Vector2:
		return r.position + Vector2((u if right else 1.0 - u) * r.size.x, v2 * r.size.y)
	_over.draw_rect(Rect2(r.position, Vector2(r.size.x, r.size.y * vh)), Color(0.60, 0.79, 0.95))
	_over.draw_rect(Rect2(r.position + Vector2(0, r.size.y * vh), Vector2(r.size.x, r.size.y * (1.0 - vh))), Color(0.40, 0.60, 0.33))
	_over.draw_rect(Rect2(r.position + Vector2(0, r.size.y * (vh - 0.035)), Vector2(r.size.x, r.size.y * 0.035)), Color(0.33, 0.50, 0.30))
	var asphalt := Color(0.27, 0.28, 0.30)
	# the main carriageway: bottom u 0.08 .. 0.70, at the horizon 0.31 .. 0.41
	var b0 := 0.08
	var b1 := 0.70
	var t0 := 0.31
	var t1 := 0.41
	_over.draw_colored_polygon(PackedVector2Array([px.call(b0, 1.0), px.call(b1, 1.0), px.call(t1, vh), px.call(t0, vh)]), asphalt)
	# the branch: one lane leaving on the side
	var c0 := b1
	var c1 := 0.93
	var d0 := 0.64 if fork else 0.90
	var d1 := 0.72 if fork else 1.02
	var dv := vh if fork else 0.60
	_over.draw_colored_polygon(PackedVector2Array([px.call(c0, 1.0), px.call(c1, 1.0), px.call(d1, dv), px.call(d0, dv)]), asphalt)
	# lines: solid edges, dashed between the lanes
	var white := Color(0.95, 0.95, 0.95)
	var lw := maxf(1.5, r.size.y * 0.012)
	_over.draw_line(px.call(b0, 1.0), px.call(t0, vh), white, lw, true)
	_over.draw_line(px.call(c1, 1.0), px.call(d1, dv), white, lw, true)
	_over.draw_line(px.call(lerpf(b1, t1, 0.42), lerpf(1.0, vh, 0.42)), px.call(t1, vh), white, lw, true)
	_over.draw_line(px.call(lerpf(c0, d0, 0.42), lerpf(1.0, dv, 0.42)), px.call(d0, dv), white, lw, true)
	for k in range(1, n + 1):
		var ub := lerpf(b0, b1, float(k) / n)
		var ut := lerpf(t0, t1, float(k) / n)
		var last := k == n                   # between the main lanes and the leaving lane: short block marks
		for j in 7:
			var f0 := pow(j / 7.0, 1.5)
			var f1 := pow((j + (0.75 if last else 0.5)) / 7.0, 1.5)
			if last and f0 > 0.42:
				break
			_over.draw_line(px.call(lerpf(ub, ut, f0), lerpf(1.0, vh, f0)), px.call(lerpf(ub, ut, f1), lerpf(1.0, vh, f1)), white,
				lw * (2.0 if last else 1.0), true)
	# the way to go
	var mag: Color = DAY.route
	var am := (c0 + c1) * 0.5
	var at := (d0 + d1) * 0.5
	var f_end := 0.80
	var e_u := lerpf(am, at, f_end)
	var e_v := lerpf(1.0, dv, f_end)
	_over.draw_colored_polygon(PackedVector2Array([px.call(am - 0.045, 1.0), px.call(am + 0.045, 1.0), px.call(e_u + 0.016, e_v),
		px.call(e_u - 0.016, e_v)]), mag)
	var tip: Vector2 = px.call(lerpf(am, at, 0.97), lerpf(1.0, dv, 0.97))
	var base: Vector2 = px.call(e_u, e_v)
	_head(tip, (tip - base).normalized(), r.size.y * 0.13, mag)
	# the sign
	var sr := Rect2(r.position + Vector2(r.size.x * 0.07, r.size.y * 0.06), Vector2(r.size.x * 0.86, r.size.y * 0.30))
	_over.draw_rect(Rect2(sr.position + Vector2(sr.size.x * 0.12, sr.size.y), Vector2(3, r.size.y * 0.10)), Color(0.5, 0.52, 0.55))
	_over.draw_rect(Rect2(sr.position + Vector2(sr.size.x * 0.88, sr.size.y), Vector2(3, r.size.y * 0.10)), Color(0.5, 0.52, 0.55))
	_box(sr, SIGN_BLUE, sr.size.y * 0.14, Color.WHITE, 2.0)
	var road := str(m.get("road", ""))
	if road == "":
		road = "Afrit" if kind.begins_with("exit") else _action(kind)
	var ih := sr.size.y * 0.62
	var fs := int(sr.size.y * 0.42)
	var room := sr.size.x - ih - sr.size.y * 0.5
	while fs > 9 and _bold.get_string_size(road, HORIZONTAL_ALIGNMENT_LEFT, -1, fs).x > room:
		fs -= 1
	road = _fit(_bold, road, fs, room)
	var tx := sr.position.x + sr.size.y * 0.22 + (0.0 if right else ih + sr.size.y * 0.1)
	_txt(_bold, Vector2(tx, sr.position.y + sr.size.y * 0.5 + fs * 0.36), road, fs, Color.WHITE)
	var ir := Rect2((sr.end.x - ih - sr.size.y * 0.16) if right else (sr.position.x + sr.size.y * 0.16), sr.position.y + (sr.size.y - ih) * 0.5, ih, ih)
	_icon("bear_right" if right else "bear_left", ir, Color.WHITE, ih * 0.15, false)
	_over.draw_rect(r, Color(0.16, 0.17, 0.19), false, 3.0)


# --- drawing helpers --------------------------------------------------------------------------------

func _action(kind: String) -> String:
	match kind:
		"left": return "Turn left"
		"right": return "Turn right"
		"bear_left": return "Bear left"
		"bear_right": return "Bear right"
		"keep_left": return "Keep left"
		"keep_right": return "Keep right"
		"exit_left", "exit_right": return "Take the exit"
		"uturn": return "Make a U-turn"
		"roundabout": return "Roundabout"
		"arrive": return "Destination"
	return "Straight on"


## Turn icon in rect r: an arrow from the bottom that bends the way to go.
func _icon(kind: String, r: Rect2, col: Color, lw: float, stub := true) -> void:
	var left := kind.ends_with("left")
	var pts: Array = []
	var ghost: Array = []
	match kind:
		"left", "right":
			pts = [Vector2(0.36, 0.95), Vector2(0.36, 0.42), Vector2(0.74, 0.42)]
		"bear_left", "bear_right", "keep_left", "keep_right", "exit_left", "exit_right":
			pts = [Vector2(0.38, 0.95), Vector2(0.38, 0.58), Vector2(0.68, 0.26)]
			if stub and not kind.begins_with("bear"):
				ghost = [Vector2(0.38, 0.58), Vector2(0.38, 0.12)]
		"uturn":
			pts = [Vector2(0.68, 0.95), Vector2(0.68, 0.38), Vector2(0.59, 0.24), Vector2(0.41, 0.24), Vector2(0.32, 0.38), Vector2(0.32, 0.62)]
		"roundabout":
			_over.draw_arc(r.position + Vector2(0.45, 0.48) * r.size, r.size.x * 0.2, 0.0, TAU, 24, col, lw * 0.8, true)
			_over.draw_line(r.position + Vector2(0.45, 0.95) * r.size, r.position + Vector2(0.45, 0.68) * r.size, col, lw, true)
			pts = [Vector2(0.60, 0.34), Vector2(0.76, 0.18)]
		"arrive":
			var cc := r.position + Vector2(0.5, 0.45) * r.size
			_over.draw_arc(cc, r.size.x * 0.26, 0.0, TAU, 24, col, lw * 0.8, true)
			_over.draw_circle(cc, r.size.x * 0.1, col)
			return
		_:
			pts = [Vector2(0.5, 0.95), Vector2(0.5, 0.30)]
	var to_px := func(p: Vector2) -> Vector2:
		return r.position + Vector2((1.0 - p.x) if left else p.x, p.y) * r.size
	if not ghost.is_empty():
		_over.draw_line(to_px.call(ghost[0]), to_px.call(ghost[1]), Color(col, 0.45), lw, true)
	var pl := PackedVector2Array()
	for p: Vector2 in pts:
		pl.append(to_px.call(p))
	_over.draw_polyline(pl, col, lw, true)
	for p2 in pl:
		_over.draw_circle(p2, lw * 0.5, col)
	var tip := pl[pl.size() - 1]
	var dir := (tip - pl[pl.size() - 2]).normalized()
	_head(tip + dir * lw * 1.5, dir, lw * 2.6, col)


## Arrow head with its tip at `tip`, pointing along dir.
func _head(tip: Vector2, dir: Vector2, s: float, col: Color) -> void:
	var nrm := Vector2(-dir.y, dir.x)
	_over.draw_colored_polygon(PackedVector2Array([tip, tip - dir * s + nrm * s * 0.62, tip - dir * s - nrm * s * 0.62]), col)


func _box(r: Rect2, col: Color, radius: float, border := Color(0, 0, 0, 0), bw := 1.5) -> void:
	var sb := StyleBoxFlat.new()
	sb.bg_color = col
	sb.set_corner_radius_all(int(radius))
	sb.anti_aliasing = true
	if border.a > 0.0:
		sb.border_color = border
		sb.set_border_width_all(int(ceil(bw)))
	_over.draw_style_box(sb, r)


## Dutch speed limit sign (A1): white disc, red ring, black number.
func _limit_sign(p: Vector2, rad: float) -> void:
	_over.draw_circle(p, rad, Color.WHITE)
	_over.draw_arc(p, rad * 0.88, 0, TAU, 32, Color(0.85, 0.1, 0.1), rad * 0.22, true)
	var fs := int(rad * (0.86 if speed_limit < 100 else 0.70))
	_text_c(_bold if satnav else ThemeDB.fallback_font, p + Vector2(0, fs * 0.36), str(speed_limit), fs, Color.BLACK)


func _txt(font: Font, p: Vector2, t: String, fs: int, col: Color) -> void:
	_over.draw_string(font, p, t, HORIZONTAL_ALIGNMENT_LEFT, -1, fs, col)


func _text_c(font: Font, p: Vector2, t: String, fs: int, col: Color) -> void:
	var tw := font.get_string_size(t, HORIZONTAL_ALIGNMENT_LEFT, -1, fs).x
	_over.draw_string(font, p - Vector2(tw / 2.0, 0), t, HORIZONTAL_ALIGNMENT_LEFT, -1, fs, col)


## t shortened with an ellipsis until it fits in `room` px.
func _fit(font: Font, t: String, fs: int, room: float) -> String:
	while t.length() > 3 and font.get_string_size(t, HORIZONTAL_ALIGNMENT_LEFT, -1, fs).x > room:
		t = t.substr(0, t.length() - 2).strip_edges() + "…"
	return t
