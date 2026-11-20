extends Node3D
## Infrastructure kit preview (tools/models/build_infra.py -> assets/models/infra + data/infra_kit.json):
## every part laid out on a grey ground plane, one assembled example viaduct (3 hammerhead piers, deck on a
## gentle curve with the swept viaduct_edge profile, abutments + cones, approach embankments with slopes and
## guardrails, a road below with a median barrier and two gantries) and a tunnel portal with its trough.
## Everything is assembled from the json, so this doubles as a reference for the generator.
##   godot --path . --rendering-driver vulkan res://tests/infra_shot.tscn -- /tmp/infra [views]
## writes <prefix>_<view>.png for each view (default: all of overview, under, abutment, tunnel, trough, kit,
## kit_small, kit_big, gantry).

const R := 400.0             # viaduct curve radius
const DECK_Y := 8.2          # road surface on the viaduct (deck underside 7.0)
const DECK_T := 1.2
const W := 12.0              # deck width between the edge beams' outer faces
const PAVED := 5.2           # half width of the paved deck (edge beams outside)
const S_END := 60.0          # abutments at s = +-60
const S_EMB := 92.0          # approach embankments to s = +-92
const BELOW_Z := -15.0       # road below, along x
const TUN := Vector3(230.0, -7.5, 40.0)   # tunnel portal origin (road level at the portal face)
const TROUGH := 150.0        # trough length (5 %)

var kit: Dictionary
var out := "/tmp/infra"
var views: Array = []
var f := 0
var cam: Camera3D
var lp := LowPoly.new()
var _scenes := {}

const VIEWS := {
	"overview": [Vector3(-70, 30, -95), Vector3(5, 4, -5), 50.0],
	"under": [Vector3(-95, 3.2, -9.5), Vector3(0, 6, -17), 55.0],
	"abutment": [Vector3(-30, 7, -30), Vector3(5, 3, -56), 50.0],
	"tunnel": [Vector3(233, -2.5, 78), Vector3(230, -4.5, 40), 55.0],
	"trough": [Vector3(250, 16, 78), Vector3(230, -3, 44), 50.0],
	"kit": [Vector3(-112, 11, 70), Vector3(-112, 3, 38), 62.0],
	"kit_small": [Vector3(-66, 2.6, 49), Vector3(-66, 0.7, 40), 50.0],
	"kit_big": [Vector3(-100, 9, -24), Vector3(-100, 4.5, -62), 62.0],
	"gantry": [Vector3(-75, 2.5, -7.5), Vector3(-45, 6, -14), 55.0],
}


func _ready() -> void:
	var args := OS.get_cmdline_user_args()
	out = args[0] if args.size() > 0 else out
	views = args.slice(1) if args.size() > 1 else VIEWS.keys()
	kit = JSON.parse_string(FileAccess.get_file_as_string("res://data/infra_kit.json"))
	var env := WorldEnvironment.new()
	var e := Environment.new()
	e.background_mode = Environment.BG_COLOR
	e.background_color = Color(0.70, 0.80, 0.90)
	e.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	e.ambient_light_color = Color(0.75, 0.78, 0.82)
	e.ambient_light_energy = 0.6
	e.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	e.ssao_enabled = true
	env.environment = e
	add_child(env)
	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-42, -30, 0)
	sun.light_energy = 1.2
	sun.shadow_enabled = true
	sun.directional_shadow_max_distance = 350.0
	add_child(sun)
	_ground()
	_viaduct()
	_road_below()
	_tunnel()
	_lineup()
	var mi := lp.instance("Built")
	add_child(mi)
	cam = Camera3D.new()
	cam.far = 2000.0
	add_child(cam)
	_set_view(0)


func _set_view(i: int) -> void:
	var v: Array = VIEWS[views[i]]
	cam.fov = v[2]
	cam.look_at_from_position(v[0], v[1], Vector3.UP)


func _process(_d: float) -> void:
	f += 1
	if f % 12 == 0:
		var i := f / 12 - 1
		var path := "%s_%s.png" % [out, views[i]]
		var img := get_viewport().get_texture().get_image()
		if img != null:
			img.save_png(path)
			print("saved ", path)
		if i + 1 >= views.size():
			get_tree().quit()
		else:
			_set_view(i + 1)


# --- kit access ---------------------------------------------------------------------------------

func _scene(part: String) -> Node3D:
	if not _scenes.has(part):
		_scenes[part] = load(kit.parts[part].file)
	var n: Node3D = (_scenes[part] as PackedScene).instantiate()
	LowPoly.apply_material(n)
	return n


## One node of a part (the others removed), as its own Node3D.
func _node(part: String, node: String) -> Node3D:
	var root := _scene(part)
	for c in root.get_children():
		if c.name != node:
			c.free()
	return root


func _put(n: Node3D, xf: Transform3D) -> Node3D:
	add_child(n)
	n.transform = xf
	return n


## Edge frame: X = out, Y = up, Z = out x up.
static func edge_basis(o: Vector3) -> Basis:
	o.y = 0.0
	o = o.normalized()
	return Basis(o, Vector3.UP, o.cross(Vector3.UP))


## Point frame with +Z along t.
static func axis_basis(t: Vector3) -> Basis:
	t.y = 0.0
	t = t.normalized()
	return Basis(Vector3.UP.cross(t), Vector3.UP, t)


func pier(part: String, H: float, xf: Transform3D) -> void:
	var top: float = kit.parts[part].dims.deck_seat_above_cap_origin
	var root := _scene(part)
	_put(root, xf)
	(root.find_child("Shaft", true, false) as Node3D).scale = Vector3(1, H - top, 1)
	(root.find_child("Cap", true, false) as Node3D).position = Vector3(0, H - top, 0)


func abutment(Wd: float, H: float, xf: Transform3D) -> void:
	var zc: float = kit.parts.abutment.dims.slope_origin_z
	var root := _scene("abutment")
	_put(root, xf)
	_c(root, "Seat").scale = Vector3(Wd, 1, 1)
	_c(root, "WingL").position = Vector3(Wd / 2, 0, 0)
	_c(root, "WingR").position = Vector3(-Wd / 2, 0, 0)
	_c(root, "Slope").position = Vector3(0, 0, zc)
	_c(root, "Slope").scale = Vector3(Wd + 0.9, H, H)
	_c(root, "ConeL").position = Vector3(Wd / 2 + 0.45, 0, zc)
	_c(root, "ConeL").scale = Vector3(H, H, H)
	_c(root, "ConeR").position = Vector3(-Wd / 2 - 0.45, 0, zc)
	_c(root, "ConeR").scale = Vector3(H, H, H)
	_c(root, "Toe").position = Vector3(0, -H, zc + 1.5 * H)
	_c(root, "Toe").scale = Vector3(Wd + 0.9, 1, 1)
	var b := _c(root, "Bearing")
	var n := int(floor((Wd - 1.2) / 2.5)) + 1
	for k in n:
		var x := -(n - 1) * 1.25 + k * 2.5
		if k == 0:
			b.position.x = x
		else:
			var c := b.duplicate() as Node3D
			c.position.x = x
			root.add_child(c)


func _c(root: Node, n: String) -> Node3D:
	return root.find_child(n, true, false) as Node3D


## Linear piece between edge points a and b on the side whose outward direction is o.
func linear(part: String, node: String, a: Vector3, b: Vector3, o: Vector3, sc := Vector3.ONE, by_length := 0.0) -> void:
	var bs := edge_basis(o)
	var org := a if (b - a).dot(bs.z) >= 0.0 else b
	var L := Vector2(b.x - a.x, b.z - a.z).length()
	if by_length > 0.0:
		sc.z *= L / by_length
	var n := _node(part, node) if node != "" else _scene(part)
	_put(n, Transform3D(bs * Basis.from_scale(sc), org))


# --- sweeping profiles --------------------------------------------------------------------------

## Sweep a profile along a polyline 'pts' (reference line) with outward directions 'outs'.
func sweep(profile: String, pts: Array, outs: Array) -> void:
	var P: Dictionary = kit.profiles[profile]
	for part in P.parts:
		var col := Color(part.colour[0], part.colour[1], part.colour[2])
		var q: Array = part.points
		var nr: Array = part.normals
		var nq := q.size()
		var edges := nq if part.closed else nq - 1
		for k in pts.size() - 1:
			var f0 := edge_basis(outs[k])
			var f1 := edge_basis(outs[k + 1])
			for i in edges:
				var p0: Array = q[i]
				var p1: Array = q[(i + 1) % nq]
				var a: Vector3 = pts[k] + f0.x * p0[0] + Vector3.UP * p0[1]
				var b: Vector3 = pts[k] + f0.x * p1[0] + Vector3.UP * p1[1]
				var c: Vector3 = pts[k + 1] + f1.x * p1[0] + Vector3.UP * p1[1]
				var d: Vector3 = pts[k + 1] + f1.x * p0[0] + Vector3.UP * p0[1]
				var n: Vector3 = f0.x * nr[i][0] + Vector3.UP * nr[i][1]
				oq(a, b, c, d, n, col)
		if part.closed:
			for end in [0, pts.size() - 1]:
				var fb := edge_basis(outs[end])
				var t: Vector3 = (pts[1] - pts[0]) if end == 0 else (pts[end] - pts[end - 1])
				var nrm := -t.normalized() if end == 0 else t.normalized()
				var poly := PackedVector2Array()
				for p in q:
					poly.append(Vector2(p[0], p[1]))
				var idx := Geometry2D.triangulate_polygon(poly)
				for j in range(0, idx.size(), 3):
					var v: Array[Vector3] = []
					for m in 3:
						var p2 := poly[idx[j + m]]
						v.append(pts[end] + fb.x * p2.x + Vector3.UP * p2.y)
					ot(v[0], v[1], v[2], nrm, col)


## Repeat pieces of a profile every spacing along the polyline (start half a spacing in).
func repeat(part: String, pts: Array, outs: Array, at: Array, spacing: float, extra_offset := 0.0) -> void:
	var dist := 0.0
	var nxt := spacing * 0.5 + extra_offset
	for k in pts.size() - 1:
		var a: Vector3 = pts[k]
		var b: Vector3 = pts[k + 1]
		var L := a.distance_to(b)
		while nxt <= dist + L:
			var t := (nxt - dist) / L
			var o: Vector3 = (outs[k] as Vector3).lerp(outs[k + 1], t).normalized()
			var p := a.lerp(b, t)
			var bs := edge_basis(o)
			_put(_scene(part), Transform3D(bs, p + bs.x * at[0] + Vector3.UP * at[1]))
			nxt += spacing
		dist += L


## Oriented quad / triangle: flipped so the face points along n.
func oq(a: Vector3, b: Vector3, c: Vector3, d: Vector3, n: Vector3, col: Color) -> void:
	if (b - a).cross(c - a).dot(n) < 0.0:
		lp.quad(d, c, b, a, col)
	else:
		lp.quad(a, b, c, d, col)


func ot(a: Vector3, b: Vector3, c: Vector3, n: Vector3, col: Color) -> void:
	if (b - a).cross(c - a).dot(n) < 0.0:
		lp.tri(c, b, a, col)
	else:
		lp.tri(a, b, c, col)


func flat(x0: float, z0: float, x1: float, z1: float, y: float, col: Color) -> void:
	oq(Vector3(x0, y, z0), Vector3(x1, y, z0), Vector3(x1, y, z1), Vector3(x0, y, z1), Vector3.UP, col)


## Strip along a polyline between lateral offsets (left positive), heights from the points (+ dy).
func band(pts: Array, lefts: Array, o0: float, o1: float, dy: float, col: Color, n := Vector3.UP, dash := 0.0) -> void:
	var dist := 0.0
	for k in pts.size() - 1:
		var L: float = (pts[k] as Vector3).distance_to(pts[k + 1])
		if dash > 0.0 and fmod(dist, dash * 2.0) >= dash:
			dist += L
			continue
		dist += L
		var up := Vector3.UP * dy
		oq(pts[k] + lefts[k] * o0 + up, pts[k] + lefts[k] * o1 + up, pts[k + 1] + lefts[k + 1] * o1 + up,
			pts[k + 1] + lefts[k + 1] * o0 + up, n, col)


# --- scene -----------------------------------------------------------------------------------------

func _ground() -> void:
	var g := Color(0.55, 0.56, 0.55)
	var hx := 5.8
	# big plane with a hole for the tunnel trough
	flat(-400, -400, 400, TUN.z + 0.3, 0.0, g)
	flat(-400, TUN.z + 0.3, TUN.x - hx, 400, 0.0, g)
	flat(TUN.x + hx, TUN.z + 0.3, 400, 400, 0.0, g)
	flat(TUN.x - hx, TUN.z + 0.3 + TROUGH, TUN.x + hx, 400, 0.0, g)


func _arc(s: float) -> Vector3:
	return Vector3(R - R * cos(s / R), DECK_Y, R * sin(s / R))


func _tan(s: float) -> Vector3:
	return Vector3(sin(s / R), 0, cos(s / R))


func _viaduct() -> void:
	var asphalt := Color(0.24, 0.24, 0.25)
	var white := Color(0.92, 0.92, 0.90)
	var verge := Color(0.45, 0.58, 0.33)
	var under := Color(0.435, 0.427, 0.408)
	# deck between the abutments
	var pts: Array = []
	var lefts: Array = []
	var s := -S_END
	while s <= S_END + 0.01:
		pts.append(_arc(s))
		lefts.append(Vector3.UP.cross(_tan(s)))
		s += 2.0
	band(pts, lefts, -PAVED, PAVED, 0.0, asphalt)
	band(pts, lefts, -PAVED - 0.15, PAVED + 0.15, -DECK_T, under, Vector3.DOWN)
	band(pts, lefts, PAVED - 0.45, PAVED - 0.3, 0.01, white)
	band(pts, lefts, -PAVED + 0.3, -PAVED + 0.45, 0.01, white)
	band(pts, lefts, -0.075, 0.075, 0.01, white, Vector3.UP, 3.0)
	for side: float in [1.0, -1.0]:
		var e: Array = []
		var o: Array = []
		var g: Array = []
		for k in pts.size():
			e.append(pts[k] + lefts[k] * side * PAVED)
			o.append(lefts[k] * side)
			g.append(pts[k] + lefts[k] * side * (PAVED - 0.35))
		sweep("viaduct_edge", e, o)
		for r in kit.profiles.viaduct_edge.repeat:
			if r.part == "lamp_bracket" and side < 0:
				continue
			repeat(r.part, e, o, r.at, r.spacing)
		sweep("w_beam", g, o)
		repeat("guardrail_post", g, o, [0.0, 0.0], 4.0)
	# piers (3, deck underside at 7 m)
	for sp in [-30.0, 0.0, 30.0]:
		var p := _arc(sp)
		p.y = 0.0
		pier("pier_hammerhead", DECK_Y - DECK_T, Transform3D(axis_basis(_tan(sp)), p))
	# abutments (+Z over the span) + approach embankments
	for end: float in [-1.0, 1.0]:
		var se: float = end * S_END
		var p := _arc(se)
		abutment(W, DECK_Y, Transform3D(axis_basis(-_tan(se) * end), p))
		var ep: Array = []
		var el: Array = []
		var ss := se
		while abs(ss) <= S_EMB + 0.01:
			ep.append(_arc(ss))
			el.append(Vector3.UP.cross(_tan(ss)))
			ss += 4.0 * end
		band(ep, el, -PAVED, PAVED, 0.0, asphalt, Vector3.UP)
		band(ep, el, -W / 2 - 0.45, -PAVED, 0.0, verge)
		band(ep, el, PAVED, W / 2 + 0.45, 0.0, verge)
		band(ep, el, PAVED - 0.45, PAVED - 0.3, 0.01, white)
		band(ep, el, -PAVED + 0.3, -PAVED + 0.45, 0.01, white)
		var zc: float = kit.parts.abutment.dims.slope_origin_z
		for side: float in [1.0, -1.0]:
			for k in ep.size() - 1:
				var off: float = W / 2 + 0.45
				var a: Vector3 = ep[k] + el[k] * side * off
				var b: Vector3 = ep[k + 1] + el[k + 1] * side * off
				if k == 0:          # start at the abutment's slope origin (behind the joint)
					a = a - _tan(se) * end * zc
				linear("embankment_slope", "Slope", a, b, el[k] * side, Vector3(DECK_Y, DECK_Y, 1.0), 1.0)
				var ta: Vector3 = a + el[k] * side * 2.0 * DECK_Y - Vector3(0, DECK_Y, 0)
				var tb: Vector3 = b + el[k + 1] * side * 2.0 * DECK_Y - Vector3(0, DECK_Y, 0)
				linear("embankment_slope", "Toe", ta, tb, el[k] * side, Vector3.ONE, 1.0)
				# guardrail segments (4 m chords), terminal at the far end
				var ga: Vector3 = ep[k] + el[k] * side * (PAVED + 0.6)
				var gb: Vector3 = ep[k + 1] + el[k + 1] * side * (PAVED + 0.6)
				if k < ep.size() - 2:
					linear("guardrail", "Beam", ga, gb, el[k] * side, Vector3.ONE, 4.0)
					linear("guardrail", "Post", ga, gb, el[k] * side, Vector3.ONE, 4.0)
				else:
					# runs along +Z of the piece frame: falling (Out) or rising (In) toward the far end
					var bs := edge_basis(el[k] * side)
					var falling := (gb - ga).dot(bs.z) > 0.0
					linear("guardrail", "TerminalOut" if falling else "TerminalIn", ga, gb, el[k] * side,
						Vector3.ONE, 4.0)
			# end slope
		var last: Vector3 = ep[ep.size() - 1]
		var lt: Vector3 = el[el.size() - 1]
		var o := _tan(se) * end
		linear("embankment_slope", "Slope", last - lt * (W / 2 + 0.45), last + lt * (W / 2 + 0.45), o,
			Vector3(DECK_Y, DECK_Y, 1.0), 1.0)


func _road_below() -> void:
	var asphalt := Color(0.24, 0.24, 0.25)
	var white := Color(0.92, 0.92, 0.90)
	var x0 := -150.0
	var x1 := 150.0
	for side: float in [1.0, -1.0]:
		var z0 := BELOW_Z + side * 0.5
		var z1 := BELOW_Z + side * 9.5
		flat(x0, minf(z0, z1), x1, maxf(z0, z1), 0.02, asphalt)
		for off: float in [0.8, 9.0]:
			var z := BELOW_Z + side * off
			flat(x0, z - 0.075, x1, z + 0.075, 0.03, white)
		var x := x0
		while x < x1:
			var z := BELOW_Z + side * 4.4
			flat(x, z - 0.075, x + 3.0, z + 0.075, 0.03, white)
			x += 12.0
	# median barrier segments
	var x := x0
	while x < x1:
		_put(_scene("concrete_barrier"), Transform3D(axis_basis(Vector3.RIGHT), Vector3(x, 0.02, BELOW_Z)))
		x += 4.0
	# gantry over both carriageways (traffic on +x reads the signs), legs 1.5 m outside the pavement
	var Sp := 19.0 + 3.0
	var g := _scene("gantry")
	_put(g, Transform3D(axis_basis(Vector3.RIGHT), Vector3(-45, 0.02, BELOW_Z)))
	var span: float = kit.parts.gantry.dims.modelled_span
	(g.find_child("LegL", true, false) as Node3D).position = Vector3(Sp / 2, 0, 0)
	(g.find_child("LegR", true, false) as Node3D).position = Vector3(-Sp / 2, 0, 0)
	(g.find_child("Truss", true, false) as Node3D).scale = Vector3(Sp / span, 1, 1)
	_gantry_signs(g, [-2.6, -6.6], -4.6, 7.0)
	# cantilever on the right edge of the +x carriageway (traffic's right = +z), arm over the lanes
	var c := _scene("gantry_cantilever")
	_put(c, Transform3D(axis_basis(Vector3.RIGHT), Vector3(55, 0.02, BELOW_Z + 9.5 + 1.5)))
	var reach: float = kit.parts.gantry_cantilever.dims.reach_modelled
	(c.find_child("Arm", true, false) as Node3D).scale = Vector3(9.5 / reach, 1, 1)
	_gantry_signs(c, [3.6, 7.2], 5.4, 6.0)


## Matrix signs over the lanes (local x) and one route panel w wide centred on px.
func _gantry_signs(g: Node3D, lanes: Array, px: float, w: float) -> void:
	var m := g.find_child("Matrix", true, false) as Node3D
	var a: Array = kit.parts.gantry.assembly.Matrix.position
	for k in lanes.size():
		var n := m if k == 0 else m.duplicate() as Node3D
		if k > 0:
			g.add_child(n)
		n.position = Vector3(lanes[k], a[1], a[2])
	var p := g.find_child("Panel", true, false) as Node3D
	var pa: Array = kit.parts.gantry.assembly.Panel.position
	p.position = Vector3(px, pa[1], pa[2])
	p.scale = Vector3(w, 2.6, 1)


func _tunnel() -> void:
	var asphalt := Color(0.24, 0.24, 0.25)
	var white := Color(0.92, 0.92, 0.90)
	var wall := Color(0.553, 0.545, 0.522)
	var hw := 5.2
	_put(_scene("tunnel_portal"), Transform3D(Basis(), TUN))
	# the tube behind the 20 m liner (generator walls) + a floor, closed at the far end
	var zb := TUN.z - 20.0
	var ze := TUN.z - 90.0
	var y0 := TUN.y
	var top := y0 + 5.6
	oq(Vector3(TUN.x - hw, y0, zb + 0.5), Vector3(TUN.x + hw, y0, zb + 0.5), Vector3(TUN.x + hw, y0, ze),
		Vector3(TUN.x - hw, y0, ze), Vector3.UP, asphalt)
	oq(Vector3(TUN.x - hw, y0, TUN.z + 0.3), Vector3(TUN.x + hw, y0, TUN.z + 0.3), Vector3(TUN.x + hw, y0, zb + 0.5),
		Vector3(TUN.x - hw, y0, zb + 0.5), Vector3.UP, asphalt)
	for sd: float in [1.0, -1.0]:
		var x: float = TUN.x + sd * hw
		oq(Vector3(x, y0, zb), Vector3(x, top, zb), Vector3(x, top, ze), Vector3(x, y0, ze), Vector3(-sd, 0, 0), wall)
	oq(Vector3(TUN.x - hw, top, zb), Vector3(TUN.x + hw, top, zb), Vector3(TUN.x + hw, top, ze),
		Vector3(TUN.x - hw, top, ze), Vector3.DOWN, wall.darkened(0.3))
	oq(Vector3(TUN.x - hw, y0, ze), Vector3(TUN.x + hw, y0, ze), Vector3(TUN.x + hw, top, ze),
		Vector3(TUN.x - hw, top, ze), Vector3.BACK, wall.darkened(0.5))
	# trough: road rising at 5 % to the ground, walls 0.6 m thick up to ground + 1, cap profile, barriers
	var pts: Array = []
	var lefts: Array = []
	var z := TUN.z + 0.3
	while z <= TUN.z + 0.3 + TROUGH + 0.01:
		var t := (z - TUN.z - 0.3) / TROUGH
		pts.append(Vector3(TUN.x, y0 * (1.0 - t), z))
		lefts.append(Vector3.RIGHT)
		z += 5.0
	band(pts, lefts, -hw, hw, 0.0, asphalt)
	band(pts, lefts, hw - 0.9, hw - 0.75, 0.01, white)
	band(pts, lefts, -hw + 0.75, -hw + 0.9, 0.01, white)
	band(pts, lefts, -0.075, 0.075, 0.01, white, Vector3.UP, 3.0)
	var cap: Dictionary = kit.profiles.trough_wall_cap
	var wt: float = cap.wall.thickness
	var above: float = cap.wall.above_ground
	for sd: float in [1.0, -1.0]:
		var o := Vector3.RIGHT * sd
		var tops: Array = []
		var outs: Array = []
		var bar: Array = []
		var bo: Array = []
		for k in pts.size():
			var p: Vector3 = pts[k]
			tops.append(Vector3(TUN.x + sd * hw, above, p.z))
			outs.append(o)
			bar.append(Vector3(TUN.x + sd * (hw - 0.45), p.y, p.z))
			bo.append(o)
		for k in pts.size() - 1:
			var p0: Vector3 = pts[k]
			var p1: Vector3 = pts[k + 1]
			var xi: float = TUN.x + sd * hw
			var xo: float = TUN.x + sd * (hw + wt)
			oq(Vector3(xi, p0.y - 0.1, p0.z), Vector3(xi, above - 0.05, p0.z), Vector3(xi, above - 0.05, p1.z),
				Vector3(xi, p1.y - 0.1, p1.z), -o, wall)
			oq(Vector3(xo, -0.1, p0.z), Vector3(xo, above - 0.05, p0.z), Vector3(xo, above - 0.05, p1.z),
				Vector3(xo, -0.1, p1.z), o, wall)
		sweep("trough_wall_cap", tops, outs)
		for r in cap.repeat:
			repeat(r.part, tops, outs, r.at, r.spacing)
		sweep("step_barrier_edge", bar, bo)


func _lineup() -> void:
	# row A (z 40): piers, abutment, slope and the linear / repeat pieces, all facing +Z (the camera)
	var row := 40.0
	var spots := [
		["pier_hammerhead", -140.0], ["pier_bent", -127.0], ["pier_wall", -114.0], ["pier_slender", -104.0],
		["abutment", -93.0], ["embankment_slope", -80.0], ["guardrail", -75.0], ["concrete_barrier", -72.0],
		["railing_post", -69.0], ["cycle_railing_bay", -67.5], ["lamp_bracket", -63.5], ["drain_spout", -60.5],
		["guardrail_post", -59.0],
	]
	for sp in spots:
		var name: String = sp[0]
		var p := Vector3(sp[1], 0, row)
		match kit.parts[name].kind:
			"pier":
				pier(name, 6.0, Transform3D(Basis(), p))
			"abutment":
				abutment(8.0, 5.0, Transform3D(Basis(), p + Vector3(0, 5.0, -6.0)))
			_:
				# edge frame with out = -X: the pieces run along -Z, their traffic side faces +X
				var n := _scene(name)
				_put(n, Transform3D(edge_basis(Vector3.LEFT), p + Vector3(0, 0, 2.0)))
				if name == "embankment_slope":
					n.scale = Vector3(2.0, 2.0, 4.0)
					n.position.y = 2.0
				if name == "guardrail":
					for c in n.get_children():
						if String(c.name).begins_with("Terminal"):
							(c as Node3D).position.z = 4.0 if c.name == "TerminalOut" else -4.0
	# row B (z -60): gantries + portal, signs / portal face towards +Z
	var g := _scene("gantry")
	_put(g, Transform3D(Basis(Vector3.UP, PI), Vector3(-135, 0, -60)))
	(g.find_child("LegL", true, false) as Node3D).position.x = 10.0
	(g.find_child("LegR", true, false) as Node3D).position.x = -10.0
	_gantry_signs(g, [-4.0, 0.0, 4.0], 0.0, 5.0)
	var c := _scene("gantry_cantilever")
	_put(c, Transform3D(Basis(Vector3.UP, PI), Vector3(-100, 0, -60)))
	_gantry_signs(c, [3.0, 6.5], 5.0, 4.0)
	_put(_scene("tunnel_portal"), Transform3D(Basis(), Vector3(-75, 0, -60)))
