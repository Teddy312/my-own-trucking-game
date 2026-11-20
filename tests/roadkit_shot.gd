extends Node3D
## Road furniture + countryside kit preview (tools/models/build_roadkit.py -> assets/models/roadkit +
## data/road_kit.json): every part laid out in rows, a small town street (signal junction with a mast arm,
## lamps, bus stop, bike racks, fuel station, church tower, place-name sign), a polder (road with reflector
## posts and poplars, ditch, fences, hedge, gate, cattle grid, windmill, Donau + Wintrack power lines with
## catenary wires, wind turbines) and a motorway stretch (infra gantry with the direction panel, noise
## barrier, exit gore with crash cushion + exit number, hm posts, motorway lamps).
## Everything is assembled from the json (like tests/infra_shot.gd), so it doubles as reference code.
##   godot --path . --rendering-driver vulkan res://tests/roadkit_shot.tscn -- /tmp/roadkit [views]
## writes <prefix>_<view>.png for each view (default: all).

const STREET := Vector3(0, 0, 200)
const POLDER_X := 420.0
const MOTORWAY_X := -300.0

var kit: Dictionary
var infra: Dictionary
var out := "/tmp/roadkit"
var views: Array = []
var f := 0
var cam: Camera3D
var lp := LowPoly.new()
var _scenes := {}
var _glyphs := {}
var _glass: StandardMaterial3D

const VIEWS := {
	"signs": [Vector3(-1, 2.3, -10.5), Vector3(-1, 2.0, 0), 58.0],
	"small": [Vector3(40, 3.0, -14), Vector3(40, 1.6, 0), 60.0],
	"small2": [Vector3(80, 3.0, -15), Vector3(80, 1.2, 0), 60.0],
	"big": [Vector3(60, 22, -70), Vector3(60, 14, 80), 60.0],
	"trees": [Vector3(-31, 5, 54), Vector3(-31, 5.5, 80), 60.0],
	"street": [Vector3(-1.8, 1.7, 160), Vector3(1, 3.2, 215), 62.0],
	"street_top": [Vector3(30, 26, 150), Vector3(0, 0, 215), 55.0],
	"polder": [Vector3(POLDER_X - 2, 2.2, -30), Vector3(POLDER_X - 4, 6, 120), 62.0],
	"polder_wide": [Vector3(POLDER_X + 120, 45, -120), Vector3(POLDER_X + 60, 10, 260), 60.0],
	"motorway": [Vector3(MOTORWAY_X - 6.7, 2.4, -70), Vector3(MOTORWAY_X - 7.5, 4.8, 40), 58.0],
	"gore": [Vector3(MOTORWAY_X - 9, 2.6, 118), Vector3(MOTORWAY_X - 15, 1.0, 150), 50.0],
}


func _ready() -> void:
	var args := OS.get_cmdline_user_args()
	out = args[0] if args.size() > 0 else out
	views = args.slice(1) if args.size() > 1 else VIEWS.keys()
	kit = JSON.parse_string(FileAccess.get_file_as_string("res://data/road_kit.json"))
	infra = JSON.parse_string(FileAccess.get_file_as_string("res://data/infra_kit.json"))
	_glass = StandardMaterial3D.new()
	var g: Array = kit.materials.glass.albedo
	_glass.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	_glass.albedo_color = Color(g[0], g[1], g[2], g[3])
	_glass.roughness = 0.05
	_glass.metallic = 0.4
	_glass.metallic_specular = 0.9
	_glass.cull_mode = BaseMaterial3D.CULL_DISABLED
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
	sun.rotation_degrees = Vector3(-42, -150, 0)
	sun.light_energy = 1.2
	sun.shadow_enabled = true
	sun.directional_shadow_max_distance = 400.0
	add_child(sun)
	_ground()
	_lineup()
	_street()
	_polder()
	_motorway()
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

func _scene(part: String, k: Dictionary = {}) -> Node3D:
	var d: Dictionary = kit if k.is_empty() else k
	if not _scenes.has(part):
		_scenes[part] = load(d.parts[part].file)
	var n: Node3D = (_scenes[part] as PackedScene).instantiate()
	LowPoly.apply_material(n)
	for mi in n.find_children("Glass*", "MeshInstance3D", true, false):
		(mi as MeshInstance3D).material_override = _glass
		(mi as MeshInstance3D).cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	return n


func _c(root: Node, n: String) -> Node3D:
	return root.find_child(n, true, false) as Node3D


func _put(n: Node3D, xf: Transform3D) -> Node3D:
	add_child(n)
	n.transform = xf
	return n


static func yaw(deg: float) -> Basis:
	return Basis(Vector3.UP, deg_to_rad(deg))


## Edge frame: X = out, Y = up, Z = out x up.
static func edge_basis(o: Vector3) -> Basis:
	o.y = 0.0
	o = o.normalized()
	return Basis(o, Vector3.UP, o.cross(Vector3.UP))


## Light a lamp / lens node with its emissive colour (what a night system would do).
func _lit(n: Node3D, col: Array, energy := 1.3) -> void:
	var m := StandardMaterial3D.new()
	m.albedo_color = Color(col[0], col[1], col[2])
	m.emission_enabled = true
	m.emission = Color(col[0], col[1], col[2])
	m.emission_energy_multiplier = energy
	(n as MeshInstance3D).material_override = m


# --- glyphs (sign_digits) ---------------------------------------------------------------------------

func _glyph_mesh(name: String) -> Mesh:
	if _glyphs.is_empty():
		var root := _scene("sign_digits")
		for c in root.get_children():
			if c is MeshInstance3D:
				_glyphs[String(c.name)] = (c as MeshInstance3D).mesh
		root.free()
	return _glyphs.get(name)


## Write text on a number face (attach.number_face of a part) as children of 'parent' (the Sign node).
func text(parent: Node3D, face: Dictionary, txt: String, prefix := "") -> void:
	var p: String = prefix if prefix != "" else String(face.get("glyphs", "K"))
	var h: float = face.glyph_height
	var adv := 0.72 * h
	var total := 0.0
	for ch in txt:
		total += 0.3 * h if ch == "," else adv
	var u := -total / 2.0              # reading position; the faces look -Z, so the reader's right is -X
	var c: Array = face.centre
	for ch in txt:
		var w := 0.3 * h if ch == "," else adv
		var key := p + ("C" if ch == "," else ch.to_upper())
		var mi := MeshInstance3D.new()
		mi.mesh = _glyph_mesh(key)
		mi.material_override = LowPoly.material()
		mi.position = Vector3(c[0] - (u + w / 2.0), c[1] - h / 2.0, c[2] - 0.001)
		mi.scale = Vector3.ONE * h
		parent.add_child(mi)
		u += w


# --- assembly helpers (follow each part's json 'assembly') ------------------------------------------

## Pole-mounted sign: Y = sign centre height, s = size factor.
func put_sign(part: String, pos: Vector3, deg := 0.0, txt := "", s := 1.0, Y := -1.0) -> Node3D:
	var P: Dictionary = kit.parts[part]
	var root := _put(_scene(part), Transform3D(yaw(deg), pos))
	var y: float = Y if Y > 0.0 else float(P.dims.default_centre_y)
	var h: float = P.dims.sign_height
	var pole := _c(root, "Pole") if _c(root, "Pole") != null else _c(root, "Poles")
	pole.scale = Vector3(1, y + s * h / 2.0 - 0.05, 1)
	var sg := _c(root, "Sign")
	sg.position = Vector3(0, y, 0)
	sg.scale = Vector3.ONE * s
	var at: Dictionary = P.get("attach", {})
	if txt == "" and at.has("default_text"):
		txt = at.default_text
	if txt != "" and at.has("number_face"):
		text(sg, at.number_face, txt)
	return root


func sig(part: String, pos: Vector3, deg: float, lit: String, Y := -1.0) -> Node3D:
	var P: Dictionary = kit.parts[part]
	var root := _put(_scene(part), Transform3D(yaw(deg), pos))
	var y: float = Y if Y > 0.0 else float(P.dims.default_housing_y)
	_c(root, "Pole").scale = Vector3(1, y + float(P.dims.housing_height) - 0.05, 1)
	for n in ["Housing", "LampRed", "LampAmber", "LampGreen"]:
		var c := _c(root, n)
		if c != null:
			c.position = Vector3(0, y, 0)
	if lit != "":
		_lit(_c(root, lit), P.attach.emissive[lit])
	return root


## Mast arm: heads over local lane positions.
func signal_arm(pos: Vector3, deg: float, reach: float, lanes: Array, lit: String) -> Node3D:
	var P: Dictionary = kit.parts.traffic_light_arm
	var root := _put(_scene("traffic_light_arm"), Transform3D(yaw(deg), pos))
	_c(root, "Arm").scale = Vector3(reach, 1, 1)
	var hy: float = P.dims.head_hang_y
	for n in ["Housing", "LampRed", "LampAmber", "LampGreen"]:
		var c := _c(root, n)
		for k in lanes.size():
			var d := c if k == 0 else c.duplicate() as Node3D
			if k > 0:
				root.add_child(d)
			d.position = Vector3(lanes[k], hy, 0)
			if n == lit:
				_lit(d, P.attach.emissive[lit])
	# a pole-level head on the mast as well (attach.pole_head)
	var ph := sig("traffic_light", pos, deg, lit)
	_c(ph, "Pole").visible = false
	_c(ph, "Base").visible = false
	return root


## Street lamp in the edge frame (arm over the road = towards -out).
func street_lamp(part: String, pos: Vector3, out_dir: Vector3, H := -1.0, lit := false) -> void:
	var P: Dictionary = kit.parts[part]
	var h: float = H if H > 0.0 else float(P.dims.default_height)
	var root := _put(_scene(part), Transform3D(edge_basis(out_dir), pos))
	_c(root, "Pole").scale = Vector3(1, h, 1)
	for n in ["Arm", "Head", "Light"]:
		_c(root, n).position = Vector3(0, h, 0)
	if lit:
		_lit(_c(root, "Light"), P.attach.emissive)


## Run of a linear part from a to b (straight) on the side 'o'; seg = segment length; fn(root, k) sets nodes.
func run(part: String, a: Vector3, b: Vector3, o: Vector3, seg: float, fn: Callable) -> void:
	var bs := edge_basis(o)
	var L := Vector2(b.x - a.x, b.z - a.z).length()
	var d := (b - a) / L
	var n := int(round(L / seg))
	var sl := L / n
	var fwd := d.dot(bs.z) >= 0.0
	for k in n:
		var org := a + d * (k * sl if fwd else (k + 1) * sl)
		var root := _scene(part)
		_put(root, Transform3D(bs, org))
		fn.call(root, k, n, sl / seg)


func pylon(part: String, pos: Vector3, deg: float) -> Array:
	_put(_scene(part), Transform3D(yaw(deg), pos))
	var pts: Array = []
	for c in kit.parts[part].attach.conductors + kit.parts[part].attach.get("earth_wire", []):
		pts.append(pos + yaw(deg) * Vector3(c[0], c[1], c[2]))
	return pts


## Catenary wires between matching attachment points of two towers (thin cross ribbons).
func wires(p0: Array, p1: Array, sag_per: float, col := Color(0.30, 0.31, 0.32)) -> void:
	for i in mini(p0.size(), p1.size()):
		var a: Vector3 = p0[i]
		var b: Vector3 = p1[i]
		var span := a.distance_to(b)
		var sag := span * span / sag_per
		var prev := a
		var n := 16
		for k in range(1, n + 1):
			var t := float(k) / n
			var p := a.lerp(b, t) - Vector3.UP * sag * 4.0 * t * (1.0 - t)
			var d := (p - prev).normalized()
			var side := d.cross(Vector3.UP).normalized() * 0.04
			var up := Vector3.UP * 0.04
			lp.quad(prev - side, p - side, p + side, prev + side, col)
			lp.quad(prev + side, p + side, p - side, prev - side, col)
			lp.quad(prev - up, p - up, p + up, prev + up, col)
			lp.quad(prev + up, p + up, p - up, prev - up, col)
			prev = p


func turbine(pos: Vector3, hub: float, spin: float) -> void:
	var P: Dictionary = kit.parts.wind_turbine
	var s: float = hub / float(P.dims.hub_height)
	var root := _put(_scene("wind_turbine"), Transform3D(yaw(225.0), pos))
	for n in ["Tower", "Nacelle"]:
		_c(root, n).scale = Vector3.ONE * s
	var piv := Vector3(0, float(P.dims.hub_height) * s, float(P.dims.rotor_z) * s)
	var tilt := deg_to_rad(-float(P.dims.tilt_deg))
	var hubn := _c(root, "Hub")
	hubn.transform = Transform3D(Basis.from_euler(Vector3(tilt, 0, spin)) * Basis.from_scale(Vector3.ONE * s), piv)
	var bl := _c(root, "Blade")
	for k in 3:
		var d := bl if k == 0 else bl.duplicate() as Node3D
		if k > 0:
			root.add_child(d)
		d.transform = Transform3D(Basis.from_euler(Vector3(tilt, 0, spin + k * TAU / 3.0)) * Basis.from_scale(Vector3.ONE * s), piv)


func windmill(pos: Vector3, deg: float, spin: float) -> void:
	var P: Dictionary = kit.parts.windmill
	var root := _put(_scene("windmill"), Transform3D(yaw(deg), pos))
	var hub: Array = P.dims.hub
	_c(root, "Sails").transform = Transform3D(Basis.from_euler(Vector3(deg_to_rad(10.0), 0, spin)),
		Vector3(hub[0], hub[1], hub[2]))


func tree(kind: String, pos: Vector3, s := 1.0, deg := -1.0) -> void:
	var h := absi(hash(pos)) % 1000
	var d := deg if deg >= 0.0 else float(h % 360)
	var sc := s * (0.85 + 0.3 * float(h) / 1000.0)
	_put(_scene("tree_" + kind), Transform3D(yaw(d).scaled(Vector3.ONE * sc), pos))


func noise_run(a: Vector3, b: Vector3, o: Vector3, H: float, glass_every := 0) -> void:
	var plinth: float = kit.parts.noise_barrier.dims.plinth
	run("noise_barrier", a, b, o, 5.0, func(root: Node3D, k: int, n: int, zs: float) -> void:
		var glass := glass_every > 0 and k % glass_every == glass_every - 1
		for c in root.get_children():
			(c as Node3D).scale.z = zs
		_c(root, "Post").scale = Vector3(1, H, zs)
		for nm in ["Panel", "Glass", "GlassFrame"]:
			_c(root, nm).position.y = plinth
			_c(root, nm).scale = Vector3(1, H - plinth - 0.08, zs)
		_c(root, "Panel").visible = not glass
		_c(root, "Glass").visible = glass
		_c(root, "GlassFrame").visible = glass
		_c(root, "Cap").position.y = H - 0.08)


func fence(part: String, a: Vector3, b: Vector3, o: Vector3, seg: float) -> void:
	run(part, a, b, o, seg, func(root: Node3D, k: int, n: int, zs: float) -> void:
		for c in root.get_children():
			if String(c.name) not in ["Post", "EndCap"]:
				(c as Node3D).scale.z = zs
		var ec := _c(root, "EndCap")
		if ec != null:
			ec.visible = k == 0 or k == n - 1
			ec.scale.z = zs)


func house(c: Vector3, w: float, d: float, wall_h: float, roof_h: float, deg: float, wall: Color, roof: Color) -> void:
	lp.house(c, w, d, wall_h, roof_h, deg_to_rad(deg), wall, roof)


# --- scene -----------------------------------------------------------------------------------------

func _ground() -> void:
	lp.flat(-600, -400, POLDER_X - 120, 600, 0.0, Color(0.55, 0.56, 0.55))
	lp.flat(POLDER_X - 120, -400, 1400, 900, 0.0, Color(0.50, 0.60, 0.32))          # meadow (LANDUSE meadow-ish)


func _lineup() -> void:
	# row 1: signs (faces look -Z: the camera is at z < 0)
	var x := -14.0
	for s in [["sign_speed", "50", 1.0], ["sign_speed", "100", 1.5], ["sign_speed_end", "", 1.0],
			["sign_height", "", 1.0], ["sign_weight", "", 1.0], ["sign_stop", "", 1.0], ["sign_give_way", "", 1.0],
			["sign_priority", "", 1.0], ["sign_place", "", 1.0], ["sign_exit", "12", 1.0]]:
		var w := 2.6 if s[0] == "sign_place" else 2.0
		x += w / 2.0
		put_sign(s[0], Vector3(x, 0, 0), 0.0, s[1], s[2])
		x += w / 2.0 + 0.3
	# direction panel on a short stand
	var p := _scene("direction_panel")
	_put(p, Transform3D(Basis(), Vector3(x + 2.5, 1.0, 0)))
	_c(p, "Panel").scale = Vector3(4.0, 2.0, 1)
	_c(p, "Arrow").position = Vector3(-1.0, 0.35, 0)
	_c(p, "Shield").position = Vector3(1.55, 1.6, 0)
	_c(p, "EShield").position = Vector3(1.05, 1.6, 0)
	text(_c(p, "Shield"), kit.parts.direction_panel.attach.shield_number_face, "15")
	for sx in [-1.6, 1.6]:
		lp.box(Vector3(x + 2.5 + sx, 0.5, 0.06), Vector3(0.1, 1.0, 0.1), Color(0.42, 0.45, 0.46))
	# row 2: signals, lamps, posts, barriers, fences (x 26..)
	sig("traffic_light", Vector3(27, 0, 0), 0.0, "LampRed")
	signal_arm(Vector3(29, 0, 0), 0.0, 6.0, [4.0], "LampGreen")
	sig("signal_cycle", Vector3(37, 0, 0), 0.0, "LampGreen")
	sig("signal_ped", Vector3(38.5, 0, 0), 0.0, "LampRed")
	street_lamp("lamp_urban", Vector3(42, 0, 2), Vector3.RIGHT)
	street_lamp("lamp_motorway", Vector3(47, 0, 2), Vector3.RIGHT)
	_put(_scene("bollard"), Transform3D(Basis(), Vector3(49, 0, 0)))
	_put(_scene("reflector_post"), Transform3D(Basis(), Vector3(50, 0, 0)))
	var hm := _put(_scene("hm_post"), Transform3D(Basis(), Vector3(51, 0, 0)))
	text(_c(hm, "Plate"), kit.parts.hm_post.attach.number_face, "42,3")
	for k in 4:
		_put(_scene("bike_rack"), Transform3D(Basis(), Vector3(53, 0, -0.9 + k * 0.9)))
	_put(_scene("crash_cushion"), Transform3D(Basis(), Vector3(56, 0, -1)))
	noise_run(Vector3(60, 0, 1), Vector3(75, 0, 1), Vector3.BACK, 4.0, 3)
	fence("fence_farm", Vector3(77, 0, 0), Vector3(85, 0, 0), Vector3.BACK, 4.0)
	fence("fence_mesh", Vector3(87, 0, 0), Vector3(94.5, 0, 0), Vector3.BACK, 2.5)
	fence("fence_wood", Vector3(96, 0, 0), Vector3(102, 0, 0), Vector3.BACK, 3.0)
	fence("hedge", Vector3(104, 0, 0.5), Vector3(112, 0, 0.5), Vector3.BACK, 4.0)
	_put(_scene("farm_gate"), Transform3D(Basis(), Vector3(65, 0, 6)))
	var cg := _put(_scene("cattle_grid"), Transform3D(Basis(), Vector3(80, 0.0, 4)))
	lp.flat(77, 2, 83, 4, 0.0, Color(0.33, 0.33, 0.34))
	lp.flat(77, 6, 83, 9, 0.0, Color(0.33, 0.33, 0.34))
	_c(cg, "Frame").scale = Vector3(5.0, 1, 1)
	_c(cg, "Bars").scale = Vector3(5.0, 1, 1)
	_c(cg, "SideL").position = Vector3(2.0, 0, 0)
	_c(cg, "SideR").position = Vector3(-2.0, 0, 0)
	# row 3 (z 80): trees, poles, pylons, turbine, buildings
	var tx := -46.0
	for kind in ["oak", "lime", "poplar", "conifer", "willow", "birch"]:
		tree(kind, Vector3(tx, 0, 80), 1.0, 0.0)
		tx += 6.0
	_put(_scene("mv_pole"), Transform3D(Basis(), Vector3(-6, 0, 80)))
	pylon("pylon_wintrack", Vector3(10, 0, 90), 0.0)
	pylon("pylon_donau", Vector3(40, 0, 90), 0.0)
	turbine(Vector3(80, 0, 110), 95.0, 0.4)
	windmill(Vector3(115, 0, 80), 180.0, 0.3)
	_put(_scene("church_tower"), Transform3D(Basis(), Vector3(140, 0, 85)))
	_put(_scene("bus_stop"), Transform3D(Basis(), Vector3(156, 0, 78)))
	_fuel(Vector3(185, 0, 90), 0.0)


func _fuel(pos: Vector3, deg: float) -> void:
	var P: Dictionary = kit.parts.fuel_station
	var b := yaw(deg)
	var r := _put(_scene("fuel_station"), Transform3D(b, pos))
	for n in ["Kiosk", "GlassKiosk", "Totem", "PumpIsland"]:
		_c(r, n).visible = false
	_lit(_c(r, "Light"), P.nodes.Light.emissive, 1.5)
	for z in [-3.5, 0.0, 3.5]:
		var isl := _put(_scene("fuel_station"), Transform3D(b, pos + b * Vector3(0, 0, z)))
		for c in isl.get_children():
			(c as Node3D).visible = c.name == "PumpIsland"
	var k := _put(_scene("fuel_station"), Transform3D(b, pos + b * Vector3(0, 0, P.dims.canopy[1] / 2.0 + 6.0)))
	for c in k.get_children():
		(c as Node3D).visible = c.name in ["Kiosk", "GlassKiosk"]
	var t := _put(_scene("fuel_station"), Transform3D(b * yaw(90.0), pos + b * Vector3(-16, 0, -10)))
	for c in t.get_children():
		(c as Node3D).visible = c.name == "Totem"
	var prices := ["1,89", "1,95", "0,89"]
	for i in P.attach.price_faces.size():
		text(_c(t, "Totem"), P.attach.price_faces[i], prices[i], "W")


func _street() -> void:
	var o := STREET
	var asph := Color(0.27, 0.27, 0.29)
	var pave := Color(0.58, 0.55, 0.50)          # build_map C_PAVING-ish
	var white := Color(0.91, 0.91, 0.89)
	var cycle := Color(0.61, 0.29, 0.25)          # C_CYCLE
	# main street along Z (x -3.5..3.5), cross street along X at z 200
	lp.flat(o.x - 3.5, o.z - 120, o.x + 3.5, o.z + 120, 0.02, asph)
	lp.flat(o.x - 120, o.z - 4, o.x + 120, o.z + 4, 0.025, asph)
	for sx in [-1.0, 1.0]:
		lp.flat(minf(o.x + sx * 3.5, o.x + sx * 5.5), o.z - 120, maxf(o.x + sx * 3.5, o.x + sx * 5.5), o.z + 120, 0.03, cycle)
		lp.flat(minf(o.x + sx * 5.5, o.x + sx * 9.0), o.z - 120, maxf(o.x + sx * 5.5, o.x + sx * 9.0), o.z + 120, 0.12, pave)
	var z := o.z - 120
	while z < o.z + 120:
		if absf(z - o.z) > 6.0:
			lp.flat(o.x - 0.06, z, o.x + 0.06, z + 3.0, 0.03, white)
		z += 6.0
	lp.flat(o.x - 3.4, o.z - 8.4, o.x, o.z - 8.0, 0.035, white)                              # stop line
	for k in 6:                                                                               # zebra
		lp.flat(o.x - 3.3 + k * 1.1, o.z - 7.6, o.x - 2.8 + k * 1.1, o.z - 4.6, 0.035, white)
	# signals: northbound (+Z) mast arm on the right (-X), heads over the lane at x -1.75
	signal_arm(Vector3(o.x - 4.6, 0.12, o.z - 7.6), 0.0, 4.4, [2.85], "LampRed")
	sig("traffic_light", Vector3(o.x + 4.6, 0.12, o.z + 7.6), 180.0, "LampRed")
	sig("traffic_light", Vector3(o.x + 4.6, 0.12, o.z - 7.6), 270.0, "LampGreen")
	sig("signal_cycle", Vector3(o.x - 5.8, 0.12, o.z - 8.4), 0.0, "LampRed")
	sig("signal_ped", Vector3(o.x + 5.8, 0.12, o.z - 7.0), 90.0, "LampRed")
	# lamps both sides every 30 m (arm over the road)
	for zz in [o.z - 90, o.z - 60, o.z - 30, o.z + 30, o.z + 60]:
		street_lamp("lamp_urban", Vector3(o.x - 5.8, 0.12, zz), Vector3.LEFT)
		street_lamp("lamp_urban", Vector3(o.x + 5.8, 0.12, zz + 15), Vector3.RIGHT)
	# limes along the pavement, houses behind
	var bricks := [Color(0.604, 0.353, 0.267), Color(0.549, 0.310, 0.235), Color(0.639, 0.408, 0.306),
		Color(0.498, 0.290, 0.227), Color(0.690, 0.478, 0.361), Color(0.608, 0.541, 0.463)]
	var roofs := [Color(0.55, 0.24, 0.16), Color(0.21, 0.21, 0.23), Color(0.62, 0.30, 0.18), Color(0.30, 0.28, 0.27)]
	var k := 0
	for zz in range(-110, 110, 9):
		if absf(zz) < 14:
			continue
		for sx in [-1.0, 1.0]:
			house(Vector3(o.x + sx * 14.5, 0.0, o.z + zz + 4.5), 8.5, 8.0, 6.0, 3.5, 90.0, bricks[(k * 7 + int(sx)) % 6],
				roofs[k % 4])
			k += 1
		if zz % 18 == 0:
			tree("lime", Vector3(o.x - 7.5, 0.12, o.z + zz), 0.9)
			tree("lime", Vector3(o.x + 7.5, 0.12, o.z + zz + 9), 0.9)
	# bus stop on the right of northbound traffic, bike racks, bollards closing a cycle path
	_put(_scene("bus_stop"), Transform3D(Basis(), Vector3(o.x - 6.0, 0.12, o.z - 40)))
	for i in 6:
		_put(_scene("bike_rack"), Transform3D(Basis(), Vector3(o.x + 7.0, 0.12, o.z - 20 + i * 0.9)))
	for i in 3:
		_put(_scene("bollard"), Transform3D(Basis(), Vector3(o.x - 12.0 - i * 1.6, 0.03, o.z - 4.5)))
	# place-name sign and 50 sign at the start of the street, give way on the side street
	put_sign("sign_place", Vector3(o.x - 6.4, 0.12, o.z - 110), 0.0)
	put_sign("sign_speed", Vector3(o.x - 6.4, 0.12, o.z - 100), 0.0, "50")
	put_sign("sign_give_way", Vector3(o.x + 18, 0.03, o.z - 4.8), 90.0)
	# fuel station and church
	lp.flat(o.x + 22, o.z + 14, o.x + 60, o.z + 50, 0.03, Color(0.62, 0.61, 0.58))
	_fuel(Vector3(o.x + 40, 0.03, o.z + 25), 90.0)
	_put(_scene("church_tower"), Transform3D(yaw(0.0), Vector3(o.x - 30, 0, o.z + 60)))
	house(Vector3(o.x - 30, 0.0, o.z + 76), 22.0, 11.0, 9.0, 7.0, 90.0, Color(0.604, 0.353, 0.267), Color(0.24, 0.26, 0.29))


func _polder() -> void:
	var x0 := POLDER_X
	var asph := Color(0.33, 0.33, 0.35)          # C_ASPHALT_MINOR
	var white := Color(0.91, 0.91, 0.89)
	var water := Color(0.239, 0.435, 0.561)       # C_WATER
	lp.flat(x0 - 2.75, -300, x0 + 2.75, 800, 0.02, asph)
	var z := -300.0
	while z < 800.0:
		lp.flat(x0 - 2.55, z, x0 - 2.45, z + 3.0, 0.03, white)
		lp.flat(x0 + 2.45, z, x0 + 2.55, z + 3.0, 0.03, white)
		z += 6.0
	lp.flat(x0 - 12.0, -300, x0 - 8.0, 800, 0.01, water)                              # ditch (sloot)
	lp.flat(x0 + 60.0, -300, x0 + 63.0, 800, 0.01, water)
	# reflector posts every 50 m both sides (red on the traffic's right)
	z = -100.0
	while z < 600.0:
		_put(_scene("reflector_post"), Transform3D(Basis(), Vector3(x0 - 3.6, 0, z)))
		_put(_scene("reflector_post"), Transform3D(yaw(180.0), Vector3(x0 + 3.6, 0, z + 25)))
		z += 50.0
	# poplars on the east verge, willows along the ditch
	z = -60.0
	while z < 500.0:
		tree("poplar", Vector3(x0 + 7.0, 0, z))
		z += 14.0
	for zz in range(-40, 300, 22):
		tree("willow", Vector3(x0 - 13.5, 0, zz))
	fence("fence_farm", Vector3(x0 - 15.0, 0, -80), Vector3(x0 - 15.0, 0, 300), Vector3.LEFT, 4.0)
	# farm: house + barn, hedge, wooden fence, gate on the track, cattle grid on the road
	lp.flat(x0 + 2.75, 96, x0 + 40, 100, 0.02, Color(0.52, 0.46, 0.38))                # farm track
	_put(_scene("farm_gate"), Transform3D(yaw(90.0), Vector3(x0 + 30, 0, 100)))
	house(Vector3(x0 + 26, 0, 120), 10.0, 9.0, 4.5, 5.0, 0.0, Color(0.604, 0.353, 0.267), Color(0.42, 0.36, 0.24))
	house(Vector3(x0 + 46, 0, 116), 22.0, 14.0, 4.0, 6.0, 0.0, Color(0.36, 0.40, 0.38), Color(0.21, 0.21, 0.23))
	fence("hedge", Vector3(x0 + 12, 0, 104), Vector3(x0 + 12, 0, 140), Vector3.LEFT, 4.0)
	fence("fence_wood", Vector3(x0 + 14, 0, 145), Vector3(x0 + 50, 0, 145), Vector3.FORWARD, 3.0)
	var cg := _put(_scene("cattle_grid"), Transform3D(Basis(), Vector3(x0, 0.02, 180)))
	for n in ["Frame", "Bars"]:
		_c(cg, n).scale = Vector3(5.5, 1, 1)
	_c(cg, "SideL").position = Vector3(2.25, 0, 0)
	_c(cg, "SideR").position = Vector3(-2.25, 0, 0)
	put_sign("sign_priority", Vector3(x0 - 4.0, 0, 20), 0.0)
	put_sign("sign_weight", Vector3(x0 - 4.0, 0, 60), 0.0, "15T")
	windmill(Vector3(x0 - 40, 0, 150), 200.0, 0.6)
	# medium-voltage line along the farm track
	var prev: Array = []
	for i in 4:
		var pts := pylon("mv_pole", Vector3(x0 + 10 + i * 40, 0, 92), 90.0)
		if prev.size() > 0:
			wires(prev, pts, 2000.0, Color(0.35, 0.35, 0.36))
		prev = pts
	# Donau line (z 320) and Wintrack line (z 400) across the polder
	for line in [["pylon_donau", 320.0, 0.0], ["pylon_wintrack", 400.0, 150.0]]:
		prev = []
		var xs := -200.0 + float(line[2])
		while xs < 700.0:
			var pts2 := pylon(line[0], Vector3(x0 + xs, 0, line[1]), 90.0)
			if prev.size() > 0:
				wires(prev, pts2, 1600.0)
			prev = pts2
			xs += 300.0
	# wind farm
	for i in 4:
		turbine(Vector3(x0 + 120 + i * 240, 0, 560), 95.0, 0.3 + i * 0.7)


func _motorway() -> void:
	var cx := MOTORWAY_X
	var asph := Color(0.27, 0.27, 0.29)
	var white := Color(0.91, 0.91, 0.89)
	var verge := Color(0.45, 0.58, 0.33)
	# carriageways 1.0..14.5 m either side of the median (3 x 3.5 m lanes + hard shoulder), barrier at cx
	lp.flat(cx - 14.5, -300, cx - 1.0, 400, 0.02, asph)
	lp.flat(cx + 1.0, -300, cx + 14.5, 400, 0.02, asph)
	lp.flat(cx - 1.0, -300, cx + 1.0, 400, 0.015, verge)
	for sx in [-1.0, 1.0]:
		for e in [1.3, 11.95]:
			lp.flat(minf(cx + sx * e, cx + sx * (e + 0.15)), -300, maxf(cx + sx * e, cx + sx * (e + 0.15)), 400, 0.03, white)
		var z := -300.0
		while z < 400.0:
			for e in [4.95, 8.45]:
				lp.flat(minf(cx + sx * e, cx + sx * (e + 0.15)), z, maxf(cx + sx * e, cx + sx * (e + 0.15)), z + 9.0, 0.03, white)
			z += 21.0
	var z2 := -300.0
	while z2 < 400.0:
		_put(_scene("concrete_barrier", infra), Transform3D(Basis(), Vector3(cx, 0.02, z2)))
		z2 += 4.0
	# exit slip road diverging to the right (-X) from z 40; gore nose where the edges are 1.2 m apart
	var pts := PackedVector3Array()
	for i in 21:
		var t := float(i) / 20.0
		pts.append(Vector3(cx - 12.5 - 18.0 * t * t, 0.025, 40.0 + t * 200.0))
	lp.strip(pts, false, -2.0, 2.0, 0.025, asph)
	# gantry over the northbound carriageway (lanes at local x 4.9 / 1.3 / -2.2) with the direction panel
	var gp := Vector3(cx - 8.0, 0.02, 0.0)
	var g := _put(_scene("gantry", infra), Transform3D(Basis(), gp))
	var S := 17.0
	var span: float = infra.parts.gantry.dims.modelled_span
	_c(g, "LegL").position = Vector3(S / 2.0, 0, 0)
	_c(g, "LegR").position = Vector3(-S / 2.0, 0, 0)
	_c(g, "Truss").scale = Vector3(S / span, 1, 1)
	var ma: Array = infra.parts.gantry.assembly.Matrix.position
	var m := _c(g, "Matrix")
	var lanes := [4.9, 1.3, -2.2]
	for k in 3:
		var d := m if k == 0 else m.duplicate() as Node3D
		if k > 0:
			g.add_child(d)
		d.position = Vector3(lanes[k], ma[1], ma[2])
	_c(g, "Panel").visible = false
	var pa: Array = infra.parts.gantry.assembly.Panel.position
	var dp := _scene("direction_panel")
	_put(dp, Transform3D(Basis(), gp))
	var w := 8.0
	var h := 2.8
	var px := 1.3
	var py: float = pa[1]
	_c(dp, "Panel").position = Vector3(px, py, pa[2])
	_c(dp, "Panel").scale = Vector3(w, h, 1)
	_c(dp, "Arrow").position = Vector3(4.9, py + 0.3, pa[2])
	for lx in [1.3, -2.2]:
		var a2 := _c(dp, "Arrow").duplicate() as Node3D
		dp.add_child(a2)
		a2.position = Vector3(lx, py + 0.3, pa[2])
	_c(dp, "Shield").position = Vector3(px + w / 2.0 - 0.45, py + h - 0.4, pa[2])
	_c(dp, "EShield").position = Vector3(px + w / 2.0 - 0.95, py + h - 0.4, pa[2])
	text(_c(dp, "Shield"), kit.parts.direction_panel.attach.shield_number_face, "15")
	text(_c(dp, "EShield"), kit.parts.direction_panel.attach.shield_number_face, "31")
	# noise barrier on the right, glass every 4th bay; lamps, hm posts, speed sign
	noise_run(Vector3(cx - 17.0, 0, -200), Vector3(cx - 17.0, 0, 40), Vector3.LEFT, 4.5, 4)
	for zz in [-150.0, -100.0, -50.0, 0.0]:
		street_lamp("lamp_motorway", Vector3(cx - 15.6, 0, zz + 20), Vector3.LEFT)
	var hmv := 423
	for zz in [-200.0, -100.0, 0.0, 100.0]:
		var hp := _put(_scene("hm_post"), Transform3D(Basis(), Vector3(cx - 15.4, 0, zz)))
		text(_c(hp, "Plate"), kit.parts.hm_post.attach.number_face, "%d,%d" % [hmv / 10, hmv % 10])
		hmv += 1
	put_sign("sign_speed", Vector3(cx - 15.6, 0, -60), 0.0, "100", 1.5)
	# gore (left edge of the slip road = cx - 10.5 - 18 t^2 meets the main edge cx - 14.5 at 1.2 m: t 0.537)
	var nose := Vector3(cx - 15.1, 0.02, 147.5)
	var dirv := Vector3(-0.048, 0, 1).normalized()
	_put(_scene("crash_cushion"), Transform3D(Basis(Vector3.UP.cross(dirv), Vector3.UP, dirv), nose))
	put_sign("sign_exit", nose + dirv * 9.0, 0.0, "12")
