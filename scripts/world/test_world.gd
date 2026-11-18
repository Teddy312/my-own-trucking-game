class_name TestWorld
extends Node3D
## Milestone 1 test area: a polder with a 3.7 km test loop, poplar rows,
## ditches, farms, a windmill and wind turbines. Replaced by real OSM tiles
## in milestone 2.

const LOOP_RADIUS := 220.0
const LOOP_STRAIGHT := 1400.0
const ROAD_HALF_WIDTH := 4.0

const C_GRASS := Color(0.42, 0.62, 0.28)
const C_FIELDS: Array[Color] = [Color(0.45, 0.66, 0.30), Color(0.52, 0.70, 0.32), Color(0.38, 0.58, 0.26), Color(0.72, 0.68, 0.36), Color(0.55, 0.47, 0.30)]
const C_WATER := Color(0.22, 0.38, 0.52)
const C_ASPHALT := Color(0.24, 0.24, 0.26)
const C_LINE := Color(0.92, 0.92, 0.90)
const C_TRUNK := Color(0.35, 0.27, 0.20)
const C_LEAF: Array[Color] = [Color(0.22, 0.42, 0.18), Color(0.26, 0.48, 0.20), Color(0.20, 0.38, 0.17)]
const C_BRICK := Color(0.58, 0.27, 0.19)
const C_ROOF := Color(0.26, 0.23, 0.22)
const C_BARN := Color(0.20, 0.23, 0.20)
const C_WHITE := Color(0.92, 0.92, 0.90)

var _rotors: Array[Node3D] = []
var _rng := RandomNumberGenerator.new()


func _ready() -> void:
	_rng.seed = 1953  # deterministic layout
	_build_environment()
	_build_ground()
	var loop := _loop_points(2.0)
	_build_road(loop)
	_build_poplars()
	for i in 5:
		_build_turbine(Vector3(0.0, 0.0, -500.0 + i * 250.0), i * 0.7)
	_build_windmill(Vector3(LOOP_RADIUS + 70.0, 0.0, LOOP_STRAIGHT * 0.5 + 60.0))
	_build_farm(Vector3(LOOP_RADIUS + 70.0, 0.0, -300.0), 0.0)
	_build_farm(Vector3(LOOP_RADIUS + 55.0, 0.0, 260.0), PI * 0.5)
	_build_farm(Vector3(-LOOP_RADIUS - 65.0, 0.0, 20.0), PI)
	_build_farm(Vector3(-LOOP_RADIUS - 80.0, 0.0, -460.0), 0.3)


func _process(delta: float) -> void:
	for r in _rotors:
		r.rotate_object_local(Vector3.FORWARD, delta * 1.1)


## Where the truck starts: right-hand lane of the east straight, facing north (+Z).
func spawn_transform() -> Transform3D:
	return Transform3D(Basis.IDENTITY, Vector3(LOOP_RADIUS - 1.9, 0.6, -LOOP_STRAIGHT * 0.5 + 40.0))


# --- environment ----------------------------------------------------------

func _build_environment() -> void:
	var sky_mat := ProceduralSkyMaterial.new()
	sky_mat.sky_top_color = Color(0.30, 0.50, 0.82)
	sky_mat.sky_horizon_color = Color(0.74, 0.82, 0.90)
	sky_mat.ground_horizon_color = Color(0.74, 0.82, 0.90)
	sky_mat.ground_bottom_color = Color(0.35, 0.42, 0.35)
	var sky := Sky.new()
	sky.sky_material = sky_mat

	var env := Environment.new()
	env.background_mode = Environment.BG_SKY
	env.sky = sky
	env.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
	env.ambient_light_energy = 0.9
	env.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	env.fog_enabled = true
	env.fog_light_color = Color(0.74, 0.82, 0.90)
	env.fog_density = 0.00035
	env.fog_aerial_perspective = 0.6
	env.ssao_enabled = true

	var we := WorldEnvironment.new()
	we.environment = env
	add_child(we)

	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-42.0, 35.0, 0.0)
	sun.light_energy = 1.25
	sun.light_color = Color(1.0, 0.97, 0.90)
	sun.shadow_enabled = true
	sun.directional_shadow_max_distance = 250.0
	add_child(sun)


# --- ground, fields, ditches ---------------------------------------------

func _build_ground() -> void:
	var g := LowPoly.new()
	g.flat(-4000.0, -4000.0, 4000.0, 4000.0, 0.0, C_GRASS)
	# Long strip parcels (typical polder verkaveling) separated by ditches.
	var x := -1500.0
	while x < 1500.0:
		var z := -1500.0
		while z < 1500.0:
			var c: Color = C_FIELDS[_rng.randi() % C_FIELDS.size()]
			g.flat(x + 1.5, z + 1.5, x + 70.0 - 1.5, z + 300.0 - 1.5, 0.01, c)
			z += 300.0
		g.flat(x - 1.0, -1500.0, x + 1.0, 1500.0, 0.015, C_WATER)  # sloot
		x += 70.0
	var z2 := -1500.0
	while z2 <= 1500.0:
		g.flat(-1500.0, z2 - 1.5, 1500.0, z2 + 1.5, 0.016, C_WATER)  # tocht
		z2 += 300.0
	add_child(g.instance("Ground"))

	var body := StaticBody3D.new()
	body.name = "GroundCollision"
	var cs := CollisionShape3D.new()
	cs.shape = WorldBoundaryShape3D.new()
	body.add_child(cs)
	add_child(body)


# --- road -----------------------------------------------------------------

func _loop_points(step: float) -> PackedVector3Array:
	var pts := PackedVector3Array()
	var r := LOOP_RADIUS
	var h := LOOP_STRAIGHT * 0.5
	var z := -h
	while z < h:                                  # east straight, northbound
		pts.append(Vector3(r, 0.0, z)); z += step
	var arc_steps := int(PI * r / step)
	for i in arc_steps:                           # north curve
		var a := PI * i / arc_steps
		pts.append(Vector3(r * cos(a), 0.0, h + r * sin(a)))
	z = h
	while z > -h:                                 # west straight, southbound
		pts.append(Vector3(-r, 0.0, z)); z -= step
	for i in arc_steps:                           # south curve
		var a := PI + PI * i / arc_steps
		pts.append(Vector3(r * cos(a), 0.0, -h + r * sin(a)))
	return pts


func _build_road(pts: PackedVector3Array) -> void:
	var m := LowPoly.new()
	m.strip(pts, true, -ROAD_HALF_WIDTH, ROAD_HALF_WIDTH, 0.03, C_ASPHALT)
	m.strip(pts, true, -3.75, -3.6, 0.04, C_LINE)
	m.strip(pts, true, 3.6, 3.75, 0.04, C_LINE)
	m.strip(pts, true, -0.07, 0.07, 0.04, C_LINE, 3.0, 9.0)
	add_child(m.instance("Road"))


# --- vegetation -------------------------------------------------------------

func _poplar_mesh() -> ArrayMesh:
	var m := LowPoly.new()
	m.prism(Vector3.ZERO, 0.22, 0.18, 3.0, 5, C_TRUNK, false)
	m.prism(Vector3(0, 2.5, 0), 1.0, 1.7, 4.0, 6, C_LEAF[0], false)
	m.prism(Vector3(0, 6.5, 0), 1.7, 0.0, 9.0, 6, C_LEAF[1], false)
	m.prism(Vector3(0, 2.5, 0), 1.0, 0.0, 0.01, 6, C_LEAF[2], true)
	return m.commit()


func _build_poplars() -> void:
	var xforms: Array[Transform3D] = []
	var h := LOOP_STRAIGHT * 0.5
	for x in [LOOP_RADIUS + 12.0, LOOP_RADIUS - 12.0, -LOOP_RADIUS + 12.0, -LOOP_RADIUS - 12.0]:
		var z := -h + 20.0
		while z < h - 20.0:
			var s := _rng.randf_range(0.85, 1.15)
			var b := Basis(Vector3.UP, _rng.randf() * TAU).scaled(Vector3(s, s * _rng.randf_range(0.9, 1.1), s))
			xforms.append(Transform3D(b, Vector3(x, 0.0, z)))
			z += 11.0 + _rng.randf() * 2.0
	var mm := MultiMesh.new()
	mm.transform_format = MultiMesh.TRANSFORM_3D
	mm.mesh = _poplar_mesh()
	mm.instance_count = xforms.size()
	for i in xforms.size():
		mm.set_instance_transform(i, xforms[i])
	var mmi := MultiMeshInstance3D.new()
	mmi.name = "Poplars"
	mmi.multimesh = mm
	add_child(mmi)


# --- structures -------------------------------------------------------------

func _add_static_box(pos: Vector3, size: Vector3, yaw := 0.0) -> void:
	var body := StaticBody3D.new()
	var cs := CollisionShape3D.new()
	var bs := BoxShape3D.new()
	bs.size = size
	cs.shape = bs
	body.add_child(cs)
	body.position = pos + Vector3.UP * size.y * 0.5
	body.rotation.y = yaw
	add_child(body)


func _build_turbine(pos: Vector3, phase: float) -> void:
	var root := Node3D.new()
	root.name = "Turbine"
	root.position = pos
	root.rotation.y = -0.6  # facing the prevailing south-west wind
	add_child(root)
	var t := LowPoly.new()
	t.prism(Vector3.ZERO, 2.4, 1.4, 95.0, 10, C_WHITE)
	t.box(Vector3(0, 96.5, 1.5), Vector3(3.2, 3.2, 9.0), C_WHITE)
	root.add_child(t.instance("Tower"))

	var rotor := Node3D.new()
	rotor.position = Vector3(0, 96.5, 6.4)
	rotor.rotation.z = phase
	root.add_child(rotor)
	var r := LowPoly.new()
	r.box(Vector3(0, 0, 0.5), Vector3(2.0, 2.0, 2.4), C_WHITE)
	for i in 3:
		var a := TAU * i / 3.0
		var bl := LowPoly.new()
		bl.box(Vector3(0, 22.0, 0), Vector3(2.2, 42.0, 0.4), C_WHITE)
		var blade := bl.instance("Blade")
		blade.rotation.z = a
		rotor.add_child(blade)
	rotor.add_child(r.instance("Hub"))
	_rotors.append(rotor)

	var body := StaticBody3D.new()
	var cs := CollisionShape3D.new()
	var cyl := CylinderShape3D.new()
	cyl.radius = 2.4
	cyl.height = 95.0
	cs.shape = cyl
	cs.position.y = 47.5
	body.add_child(cs)
	root.add_child(body)


func _build_windmill(pos: Vector3) -> void:
	var root := Node3D.new()
	root.name = "Windmill"
	root.position = pos
	root.rotation.y = 0.4
	add_child(root)
	var m := LowPoly.new()
	m.prism(Vector3.ZERO, 6.0, 6.0, 3.5, 8, C_BRICK)              # brick base
	m.prism(Vector3(0, 3.5, 0), 5.5, 3.2, 14.0, 8, Color(0.25, 0.28, 0.26))  # thatched body
	m.prism(Vector3(0, 7.0, 0), 7.5, 7.5, 0.4, 8, Color(0.42, 0.32, 0.22))   # stage (balie)
	m.prism(Vector3(0, 17.5, 0), 3.6, 1.6, 3.0, 8, Color(0.30, 0.20, 0.15))  # cap
	add_child_mesh(root, m)

	var rotor := Node3D.new()
	rotor.position = Vector3(0, 18.5, 3.8)
	root.add_child(rotor)
	var hub := LowPoly.new()
	hub.box(Vector3.ZERO, Vector3(0.8, 0.8, 1.4), Color(0.2, 0.2, 0.2))
	rotor.add_child(hub.instance("Hub"))
	for i in 4:
		var s := LowPoly.new()
		s.box(Vector3(0, 6.5, 0), Vector3(0.35, 13.0, 0.3), Color(0.30, 0.22, 0.16))   # stock
		s.box(Vector3(1.0, 8.0, 0.05), Vector3(1.8, 9.5, 0.1), C_WHITE)             # sail cloth
		var sail := s.instance("Sail")
		sail.rotation.z = TAU * i / 4.0
		rotor.add_child(sail)
	_rotors.append(rotor)
	_add_static_box(pos, Vector3(11.0, 15.0, 11.0))


func add_child_mesh(parent: Node3D, m: LowPoly) -> void:
	parent.add_child(m.instance())


func _build_farm(pos: Vector3, yaw: float) -> void:
	var root := Node3D.new()
	root.name = "Farm"
	root.position = pos
	root.rotation.y = yaw
	add_child(root)
	var m := LowPoly.new()
	m.house(Vector3(0, 0, 0), 11.0, 8.0, 3.2, 4.5, 0.0, C_BRICK, C_ROOF)
	m.house(Vector3(-4.0, 0, -20.0), 26.0, 15.0, 5.0, 6.0, 0.0, C_BARN, Color(0.55, 0.30, 0.20))
	m.flat(-12.0, -6.0, 8.0, 6.0, 0.02, Color(0.55, 0.55, 0.52))   # yard
	for i in 6:
		var p := Vector3(_rng.randf_range(-18, 14), 0, _rng.randf_range(-32, 12))
		if absf(p.x) < 7.0 and p.z > -6.0:
			continue
		m.prism(p, 0.25, 0.2, 2.5, 5, C_TRUNK, false)
		m.prism(p + Vector3.UP * 2.0, 2.6, 0.0, 6.0, 7, C_LEAF[_rng.randi() % 3], true)
	root.add_child(m.instance())
	_add_static_box(pos, Vector3(11.0, 6.0, 8.0), yaw)
	var barn_pos := pos + Basis(Vector3.UP, yaw) * Vector3(-4.0, 0, -20.0)
	_add_static_box(barn_pos, Vector3(26.0, 9.0, 15.0), yaw)
