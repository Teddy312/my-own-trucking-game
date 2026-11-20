extends Node3D
## Port + industry kit preview (tools/models/build_port.py -> assets/models/port + data/port_kit.json):
## a container terminal (quay wall swept with quay_edge + bollards / fenders / ladders, crane rails, three STS
## cranes - one with its boom raised - a moored container ship with deck cargo and a container barge alongside,
## an RMG block of MultiMesh containers with per-instance colours, an RTG block of 20 ft boxes and far-LOD
## stacks, straddle carriers) and a refinery corner (pipe racks, columns, process units, spheres, bullet tanks,
## chimney, flare) with a tanker and a barge at the quay. Everything is assembled from the json, so this is also
## the reference code for the generator (sts(), stacking(), ship(), column(), ...).
##   godot --path . --rendering-driver vulkan res://tests/port_shot.tscn -- /tmp/port [views]
## writes <prefix>_<view>.png for each view (default: all).

const QUAY_Y := 4.5          # quay surface above the water (y 0)
const FENDER := 2.3          # fender depth: ship side at x = FENDER
const STS_RAIL_X := -3.0     # waterside crane rail (quay edge at x 0, water at x > 0)

var kit: Dictionary
var out := "/tmp/port"
var views: Array = []
var f := 0
var cam: Camera3D
var lp := LowPoly.new()
var _scenes := {}
var rnd := RandomNumberGenerator.new()

const VIEWS := {
	"overview": [Vector3(230, 150, -330), Vector3(-50, 0, 40), 55.0],
	"terminal": [Vector3(75, 22, -250), Vector3(-5, 28, -70), 55.0],
	"crane": [Vector3(-58, 8, -168), Vector3(5, 30, -70), 60.0],
	"yard": [Vector3(-40, 32, -185), Vector3(-95, 4, -70), 55.0],
	"ship": [Vector3(125, 14, 130), Vector3(30, 8, -20), 50.0],
	"quay": [Vector3(13, 2.2, -228), Vector3(0, 3.5, -196), 55.0],
	"refinery": [Vector3(-8, 14, 168), Vector3(-80, 22, 280), 60.0],
	"refinery_high": [Vector3(70, 110, 160), Vector3(-70, 5, 300), 55.0],
	"tanker": [Vector3(105, 24, 345), Vector3(24, 6, 300), 50.0],
	"kit": [Vector3(-30, 8, -272), Vector3(-30, 6, -246), 70.0],
	"flare": [Vector3(-105, 25, 320), Vector3(-140, 45, 380), 60.0],
}


func _ready() -> void:
	rnd.seed = 42
	var args := OS.get_cmdline_user_args()
	out = args[0] if args.size() > 0 else out
	views = args.slice(1) if args.size() > 1 else VIEWS.keys()
	kit = JSON.parse_string(FileAccess.get_file_as_string("res://data/port_kit.json"))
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
	sun.directional_shadow_max_distance = 700.0
	add_child(sun)
	_ground()
	_quay()
	_terminal()
	_yard()
	_refinery()
	_lineup()
	add_child(lp.instance("Built"))
	cam = Camera3D.new()
	cam.far = 3000.0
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


func _c(root: Node, n: String) -> Node3D:
	return root.find_child(n, true, false) as Node3D


func _put(n: Node3D, xf: Transform3D) -> Node3D:
	add_child(n)
	n.transform = xf
	return n


## A copy of node `node` of `root` (same parent), at position p.
func _dup(root: Node3D, node: String, p: Vector3) -> Node3D:
	var c := _c(root, node).duplicate() as Node3D
	root.add_child(c)
	c.position = p
	return c


func _mesh(part: String, node: String) -> Mesh:
	return (_c(_scene(part), node) as MeshInstance3D).mesh


static func edge_basis(o: Vector3) -> Basis:
	o.y = 0.0
	o = o.normalized()
	return Basis(o, Vector3.UP, o.cross(Vector3.UP))


static func axis_basis(t: Vector3) -> Basis:
	t.y = 0.0
	t = t.normalized()
	return Basis(Vector3.UP.cross(t), Vector3.UP, t)


## Rotate a node about its part frame's +Z axis through `pivot` (x, y) by `deg` (STS boom raising).
static func rotate_about_z(n: Node3D, pivot: Array, deg: float) -> void:
	var b := Basis(Vector3(0, 0, 1), deg_to_rad(deg))
	var p := Vector3(pivot[0], pivot[1], 0)
	n.transform = Transform3D(b, p - b * p)


# --- assembly helpers (the reference for the generator) -------------------------------------------

## STS crane on the quay: xf = edge frame at the waterside rail. t = trolley x, s = spreader top y.
func sts(xf: Transform3D, t: float, s: float, boom_deg := 0.0, box_colour = null) -> Node3D:
	var P: Dictionary = kit.parts.sts_crane
	var root := _put(_scene("sts_crane"), xf)
	var rope_top: float = P.dims.rope_top_y
	_c(root, "Trolley").position = Vector3(t, 0, 0)
	_c(root, "Ropes").position = Vector3(t, rope_top, 0)
	_c(root, "Ropes").scale = Vector3(1, rope_top - s, 1)
	_c(root, "Spreader").position = Vector3(t, s, 0)
	if boom_deg > 0.0:
		rotate_about_z(_c(root, "Boom"), P.dims.hinge, boom_deg)
		_c(root, "Forestays").visible = false
	if box_colour != null:
		_container(root, "container_40", Transform3D(Basis(), Vector3(t, s - 1.0 - 2.591, 0)), box_colour)
	return root


## Stacking crane (RMG with rails, RTG with tyres) of span S.
func stacking(xf: Transform3D, S: float, t: float, s: float, rtg := false, box_colour = null) -> Node3D:
	var P: Dictionary = kit.parts.stacking_crane
	var root := _put(_scene("stacking_crane"), xf)
	var rope_top: float = P.dims.rope_top_y
	_c(root, "Leg").position = Vector3(S / 2, 0, 0)
	_dup(root, "Leg", Vector3(-S / 2, 0, 0))
	var keep := "TyreBogies" if rtg else "RailBogies"
	_c(root, "RailBogies" if rtg else "TyreBogies").free()
	_c(root, keep).position = Vector3(S / 2, 0, 0)
	_dup(root, keep, Vector3(-S / 2, 0, 0))
	_c(root, "Girder").scale = Vector3(S / float(P.dims.modelled_span), 1, 1)
	_c(root, "EHouse").position = Vector3(-S / 2, 0, 0)
	_c(root, "Trolley").position = Vector3(t, 0, 0)
	_c(root, "Ropes").position = Vector3(t, rope_top, 0)
	_c(root, "Ropes").scale = Vector3(1, rope_top - s, 1)
	_c(root, "Spreader").position = Vector3(t, s, 0)
	if box_colour != null:
		_container(root, "container_40", Transform3D(Basis(), Vector3(t, s - 1.0 - 2.591, 0)), box_colour)
	return root


func straddle(xf: Transform3D, s: float, box_colour = null) -> void:
	var P: Dictionary = kit.parts.straddle_carrier
	var root := _put(_scene("straddle_carrier"), xf)
	var rope_top: float = P.dims.rope_top_y
	_c(root, "Ropes").position = Vector3(0, rope_top, 0)
	_c(root, "Ropes").scale = Vector3(1, rope_top - s, 1)
	_c(root, "Spreader").position = Vector3(0, s, 0)
	if box_colour != null:
		_container(root, "container_40", Transform3D(Basis(), Vector3(0, s - 1.0 - 2.591, 0)), box_colour)


## One container as a plain node tree (Body tinted through a per-instance-like material colour).
func _container(parent: Node3D, part: String, xf: Transform3D, col: Color) -> void:
	var n := _scene(part)
	parent.add_child(n)
	n.transform = xf
	var mat := LowPoly.material().duplicate() as StandardMaterial3D
	mat.albedo_color = col
	(_c(n, "Body") as MeshInstance3D).material_override = mat


## Ship: n mid units; extra = {"house": bay, "cargo": true, "hatch": true, "bays": true, "dy": 0}.
func ship(part: String, n: int, xf: Transform3D, extra := {}) -> Node3D:
	var P: Dictionary = kit.parts[part]
	var unit: float = P.dims.mid_unit
	var dy: float = extra.get("dy", 0.0)
	var root := _put(_scene(part), xf)
	_c(root, "Stern").position = Vector3(0, dy, 0)
	_c(root, "Bow").position = Vector3(0, dy, n * unit)
	var mid := _c(root, "Mid")
	mid.position = Vector3(0, dy, 0)
	for k in range(1, n):
		_dup(root, "Mid", Vector3(0, dy, k * unit))
	match part:
		"container_ship":
			var kh: int = extra.get("house", int(round(0.65 * n)))
			_c(root, "Deckhouse").position = Vector3(0, dy, kh * unit)
			_c(root, "Funnel").position = Vector3(0, dy, (kh - 1) * unit + 6.5)
			var a := _c(root, "CargoA")
			var b := _c(root, "CargoB")
			for k in n:
				if k == kh or k == kh - 1 or not extra.get("cargo", true):
					continue
				var c := _dup(root, "CargoA" if (k * 7) % 3 != 0 else "CargoB", Vector3.ZERO)
				# flip every other bay 180 deg about Y around the bay centre for variety
				var bs := Basis(Vector3.UP, PI) if (k * 5) % 2 == 1 else Basis()
				c.transform = Transform3D(bs, Vector3(0, dy, k * unit + 6.5) - bs * Vector3(0, 0, 6.5))
			a.free()
			b.free()
		"tanker":
			_c(root, "Manifold").position = Vector3(0, dy, round(n / 2.0) * unit)
		"barge":
			var hatch := _c(root, "Hatch")
			var bay := _c(root, "ContainerBay")
			if extra.get("bays", false):
				hatch.free()
				var nb := int(floor(n * unit / 13.0))
				bay.position = Vector3(0, dy, 0)
				for j in range(1, nb):
					_dup(root, "ContainerBay", Vector3(0, dy, j * 13.0))
			else:
				bay.free()
				hatch.position = Vector3(0, dy, 0)
				for k in range(1, n):
					_dup(root, "Hatch", Vector3(0, dy, k * unit))
	return root


func column(p: Vector3, H: float) -> void:
	var root := _put(_scene("distillation_column"), Transform3D(Basis(Vector3.UP, rnd.randf() * TAU), p))
	_c(root, "Shell").position = Vector3(0, 4.0, 0)
	_c(root, "Shell").scale = Vector3(1, H - 5.7, 1)
	_c(root, "Top").position = Vector3(0, H - 1.7, 0)
	_c(root, "Ladder").position = Vector3(0, 1.0, 0)
	_c(root, "Ladder").scale = Vector3(1, H - 3.0, 1)
	_c(root, "Pipe").scale = Vector3(1, H - 8.0, 1)
	var y := 4.0
	var first := true
	while y < H - 4.0:
		if first:
			_c(root, "Platform").position = Vector3(0, y, 0)
			first = false
		else:
			_dup(root, "Platform", Vector3(0, y, 0))
		y += 7.0


func chimney(p: Vector3, H: float) -> void:
	var root := _put(_scene("chimney"), Transform3D(Basis(), p))
	_c(root, "Shaft").position = Vector3(0, 3.0, 0)
	_c(root, "Shaft").scale = Vector3(1, H - 18.6, 1)
	_c(root, "Top").position = Vector3(0, H - 15.6, 0)
	_c(root, "Ladder").position = Vector3(0, 0.6, 0)
	_c(root, "Ladder").scale = Vector3(1, H - 0.6, 1)


func vessel(p: Vector3, L: float, yaw: float) -> void:
	var root := _put(_scene("horizontal_vessel"), Transform3D(Basis(Vector3.UP, yaw), p + Vector3(0, 2.65, 0)))
	_c(root, "Shell").position = Vector3(0, 0, -L / 2)
	_c(root, "Shell").scale = Vector3(1, 1, L)
	_c(root, "HeadFront").position = Vector3(0, 0, L / 2)
	_c(root, "HeadBack").position = Vector3(0, 0, -L / 2)
	_c(root, "Saddle").position = Vector3(0, 0, 0.3 * L)
	_dup(root, "Saddle", Vector3(0, 0, -0.3 * L))
	_c(root, "Fittings").position = Vector3(0, 0, 0.2 * L)


## Pipe rack from a to b (horizontal), whole bays.
func rack(a: Vector3, b: Vector3) -> void:
	var bay: float = kit.parts.pipe_rack.dims.bay
	var n := maxi(1, int(round(a.distance_to(b) / bay)))
	var root := _put(_scene("pipe_rack"), Transform3D(axis_basis(b - a), a))
	_c(root, "Pipes").scale = Vector3(1, 1, n)
	for k in range(1, n + 1):
		_dup(root, "Bent", Vector3(0, 0, k * bay))


# --- sweeping (as infra_shot.gd) -------------------------------------------------------------------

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
				oq(a, b, c, d, f0.x * nr[i][0] + Vector3.UP * nr[i][1], col)


func repeat(part: String, pts: Array, outs: Array, at: Array, spacing: float) -> void:
	var dist := 0.0
	var nxt := spacing * 0.5
	for k in pts.size() - 1:
		var a: Vector3 = pts[k]
		var b: Vector3 = pts[k + 1]
		var L := a.distance_to(b)
		while nxt <= dist + L:
			var t := (nxt - dist) / L
			var bs := edge_basis((outs[k] as Vector3).lerp(outs[k + 1], t))
			_put(_scene(part), Transform3D(bs, a.lerp(b, t) + bs.x * at[0] + Vector3.UP * at[1]))
			nxt += spacing
		dist += L


func oq(a: Vector3, b: Vector3, c: Vector3, d: Vector3, n: Vector3, col: Color) -> void:
	if (b - a).cross(c - a).dot(n) < 0.0:
		lp.quad(d, c, b, a, col)
	else:
		lp.quad(a, b, c, d, col)


func flat(x0: float, z0: float, x1: float, z1: float, y: float, col: Color) -> void:
	oq(Vector3(x0, y, z0), Vector3(x1, y, z0), Vector3(x1, y, z1), Vector3(x0, y, z1), Vector3.UP, col)


# --- scene -----------------------------------------------------------------------------------------

func _ground() -> void:
	flat(-600, -600, -2.0, 700, QUAY_Y, Color(0.55, 0.56, 0.55))          # behind the coping (2 m)
	flat(0, -600, 600, 700, 0.0, Color(0.22, 0.34, 0.42))                  # water


func _quay() -> void:
	var pts: Array = []
	var outs: Array = []
	var z := -300.0
	while z <= 460.0:
		pts.append(Vector3(0, QUAY_Y, z))
		outs.append(Vector3.RIGHT)
		z += 20.0
	sweep("quay_edge", pts, outs)
	for r in kit.profiles.quay_edge.repeat:
		repeat(r.part, pts, outs, r.at, r.spacing)
	# crane rails of the STS berth
	for x: float in [STS_RAIL_X, STS_RAIL_X - float(kit.parts.sts_crane.dims.rail_gauge)]:
		var rp: Array = []
		var ro: Array = []
		for zz: float in [-300.0, -150.0, 0.0, 150.0]:
			rp.append(Vector3(x, QUAY_Y, zz))
			ro.append(Vector3.RIGHT)
		sweep("crane_rail", rp, ro)


func _colour() -> Color:
	var cc: Dictionary = kit.container_colours
	var total := 0.0
	for k in cc:
		total += float(cc[k].weight)
	var r := rnd.randf() * total
	for k in cc:
		r -= float(cc[k].weight)
		if r <= 0.0:
			var c: Array = cc[k].rgb
			var j := rnd.randf_range(0.9, 1.05)
			return Color(c[0] * j, c[1] * j, c[2] * j)
	return Color.WHITE


func _terminal() -> void:
	var base := Vector3(STS_RAIL_X, QUAY_Y, 0)
	var dims: Dictionary = kit.parts.container_ship.dims
	var ship_x: float = FENDER + float(dims.beam) / 2.0
	# container ship (14 bays, 264 m) moored bow +Z, and a container barge alongside it (feeder)
	ship("container_ship", 14, Transform3D(Basis(), Vector3(ship_x, 0, -150)), {"dy": 0.6})
	var barge_x: float = ship_x + float(dims.beam) / 2.0 + float(kit.parts.barge.dims.beam) / 2.0 + 0.3
	ship("barge", 7, Transform3D(Basis(), Vector3(barge_x, 0, -100)), {"bays": true})
	# three STS cranes (edge frame with out = +X is the identity basis here)
	var deck_rel: float = float(dims.deck_y) + 0.6 - QUAY_Y
	sts(Transform3D(edge_basis(Vector3.RIGHT), base + Vector3(0, 0, -95)), ship_x - STS_RAIL_X + 6.0,
		deck_rel + 1.6 + 7 * 2.591 + 2.0, 0.0, _colour())
	sts(Transform3D(edge_basis(Vector3.RIGHT), base + Vector3(0, 0, -35)), -14.0, 7.5, 0.0, _colour())
	sts(Transform3D(edge_basis(Vector3.RIGHT), base + Vector3(0, 0, 60)), -25.0, 30.0, 78.0)
	# straddle carriers between the cranes and the yard
	straddle(Transform3D(Basis(), Vector3(-44, QUAY_Y, -70)), 4.5, _colour())
	straddle(Transform3D(Basis(Vector3.UP, PI / 2), Vector3(-50, QUAY_Y, -125)), 9.0)


func _yard() -> void:
	# RMG block: 9 rows across x, 40 ft bays along z, 1-5 high; MultiMesh with per-instance colours
	var xs: Array = []
	var row_pitch: float = kit.parts.container_40.dims.row_pitch_x
	var bay_pitch: float = kit.parts.container_40.dims.bay_pitch_z
	var span := 31.0
	var cx := -80.0
	for r in 9:
		xs.append(cx - 4 * row_pitch + r * row_pitch)
	var xfs: Array = []
	var cols: Array = []
	var z := -160.0
	while z < 60.0:
		for x in xs:
			var h := rnd.randi_range(0, 5)
			for tier in h:
				var tr := Transform3D(Basis(), Vector3(x, QUAY_Y + tier * 2.591, z))
				if rnd.randf() < 0.3:
					tr = tr.scaled_local(Vector3(1, 1.118, 1))          # high cube
					tr.origin.y = QUAY_Y + tier * 2.591
				xfs.append(tr)
				cols.append(_colour())
		z += bay_pitch
	_multimesh("container_40", xfs, cols)
	for x: float in [cx - span / 2, cx + span / 2]:
		sweep("crane_rail", [Vector3(x, QUAY_Y, -175), Vector3(x, QUAY_Y, 75)], [Vector3.RIGHT, Vector3.RIGHT])
	stacking(Transform3D(Basis(), Vector3(cx, QUAY_Y, -60)), span, 5.0, 5 * 2.591 + 2.5, false, _colour())
	stacking(Transform3D(Basis(), Vector3(cx, QUAY_Y, 20)), span, -9.0, 9.0)
	# RTG block: 6 rows + truck lane; 20 ft boxes near the quay end, far-LOD 4-high stacks further on
	var S := 23.5
	var cx2 := -128.0
	var rows: Array = []
	for r in 6:
		rows.append(cx2 - S / 2 + 2.5 + r * row_pitch)
	var xf20: Array = []
	var c20: Array = []
	var zz := -160.0
	while zz < -80.0:
		for x in rows:
			for tier in rnd.randi_range(1, 4):
				xf20.append(Transform3D(Basis(), Vector3(x, QUAY_Y + tier * 2.591 - 2.591, zz)))
				c20.append(_colour())
		zz += 6.66
	_multimesh("container_20", xf20, c20)
	for v in ["StackA", "StackB", "StackC"]:
		var xfv: Array = []
		var zv := -75.0 + 12.8 * ["StackA", "StackB", "StackC"].find(v)
		while zv < 70.0:
			for x in rows:
				var yaw := PI if rnd.randf() < 0.5 else 0.0
				xfv.append(Transform3D(Basis(Vector3.UP, yaw), Vector3(x, QUAY_Y, zv)))
			zv += 12.8 * 3
		_multimesh_node("container_stack", v, xfv)
	stacking(Transform3D(Basis(), Vector3(cx2, QUAY_Y, -110)), S, -2.0, 4 * 2.591 + 2.0, true)


func _multimesh(part: String, xfs: Array, cols: Array) -> void:
	for node in ["Body", "Fixed"]:
		var mm := MultiMesh.new()
		mm.transform_format = MultiMesh.TRANSFORM_3D
		mm.use_colors = node == "Body"
		mm.mesh = _mesh(part, node)
		mm.instance_count = xfs.size()
		for i in xfs.size():
			mm.set_instance_transform(i, xfs[i])
			if node == "Body":
				mm.set_instance_color(i, cols[i])
		var mmi := MultiMeshInstance3D.new()
		mmi.multimesh = mm
		mmi.material_override = LowPoly.material()
		add_child(mmi)


func _multimesh_node(part: String, node: String, xfs: Array) -> void:
	var mm := MultiMesh.new()
	mm.transform_format = MultiMesh.TRANSFORM_3D
	mm.use_colors = true
	mm.mesh = _mesh(part, node)
	mm.instance_count = xfs.size()
	for i in xfs.size():
		mm.set_instance_transform(i, xfs[i])
		var g := rnd.randf_range(0.85, 1.0)
		mm.set_instance_color(i, Color(g, g, g))
	var mmi := MultiMeshInstance3D.new()
	mmi.multimesh = mm
	mmi.material_override = LowPoly.material()
	add_child(mmi)


func _refinery() -> void:
	var y := QUAY_Y
	# tanker at the jetty quay (manifold midships) and a dry-bulk barge further along
	var tb: float = kit.parts.tanker.dims.beam
	ship("tanker", 16, Transform3D(Basis(), Vector3(FENDER + tb / 2.0, 0, 230)), {})
	ship("barge", 6, Transform3D(Basis(), Vector3(float(kit.parts.barge.dims.beam) / 2.0 + 0.3, 0, 110)), {"dy": 0.8})
	# pipe racks: one along the quay, one into the plant
	rack(Vector3(-22, y, 190), Vector3(-22, y, 420))
	rack(Vector3(-25, y, 300), Vector3(-160, y, 300))
	# process units with columns
	for p in [Vector3(-60, y, 225), Vector3(-60, y, 255)]:
		_put(_scene("process_unit"), Transform3D(Basis(), p))
	column(Vector3(-38, y, 215), 55.0)
	column(Vector3(-38, y, 228), 40.0)
	column(Vector3(-38, y, 240), 28.0)
	column(Vector3(-82, y, 240), 65.0)
	# bullet tanks in a row
	for k in 5:
		vessel(Vector3(-40 - k * 4.6, y, 275), 18.0, 0.0)
	# spheres
	var d := [16.0, 16.0, 14.0, 18.0]
	for k in d.size():
		var s: float = d[k] / 16.0
		var sp := _put(_scene("sphere_tank"), Transform3D(Basis().scaled(Vector3(s, s, s)), Vector3(-115 - (k % 2) * 26, y,
			200 + (k / 2) * 26)))
		sp.rotate_y(PI * 0.5 * k)
	chimney(Vector3(-95, y, 335), 110.0)
	var fl := _put(_scene("flare_stack"), Transform3D(Basis(), Vector3(-150, y, 390)))
	fl.scale = Vector3.ONE
	var flame := _c(fl, "Flame") as MeshInstance3D
	var m := StandardMaterial3D.new()
	m.vertex_color_use_as_albedo = true
	m.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	flame.material_override = m


func _lineup() -> void:
	# small pieces on the quay south of the terminal, doors / fronts facing the camera (-Z)
	var y := QUAY_Y
	var z := -246.0
	var c20 := _scene("container_20")
	_put(c20, Transform3D(Basis(), Vector3(-8, y, z + 3.0)))
	(_c(c20, "Body") as MeshInstance3D).material_override = _tint(Color(0.90, 0.42, 0.10))
	var c40 := _scene("container_40")
	_put(c40, Transform3D(Basis(), Vector3(-12, y, z)))
	(_c(c40, "Body") as MeshInstance3D).material_override = _tint(Color(0.33, 0.62, 0.78))
	var hc := _scene("container_40")
	_put(hc, Transform3D(Basis().scaled(Vector3(1, 1.118, 1)), Vector3(-12, y + 2.591, z)))
	(_c(hc, "Body") as MeshInstance3D).material_override = _tint(Color(0.20, 0.45, 0.25))
	var k := 0
	for v in ["StackA", "StackB", "StackC"]:
		_put(_node("container_stack", v), Transform3D(Basis(), Vector3(-17 - k * 3.0, y, z)))
		k += 1
	vessel(Vector3(-31, y, z), 8.0, 0.0)
	straddle(Transform3D(Basis(), Vector3(-42, y, z)), 6.0)
	_put(_scene("bollard"), Transform3D(edge_basis(Vector3.LEFT), Vector3(-50, y, z - 6.0)))
	_put(_scene("fender"), Transform3D(edge_basis(Vector3.LEFT), Vector3(-53, y + 4.0, z - 6.0)))


func _node(part: String, node: String) -> Node3D:
	var root := _scene(part)
	for c in root.get_children():
		if c.name != node:
			c.free()
	return root


func _tint(c: Color) -> StandardMaterial3D:
	var mat := LowPoly.material().duplicate() as StandardMaterial3D
	mat.albedo_color = c
	return mat
