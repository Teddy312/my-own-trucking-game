class_name Yard
extends Node3D
## A company yard from the map manifest ("yards", built by tools/map/yards.py): a flat paved
## area beside the road with a warehouse at the back. This node adds the dock doors, bay
## markings, the easy-parking box and the company sign, and answers "is this trailer parked
## right?".
## Node frame: origin = middle of the yard's front edge at yard height, +X = along the road (u),
## -Z = into the yard (v), so a trailer facing the road has the yard's own basis.

const BAYS := 6
const BAY_SPACING := 5.0
const BAY_LEN := 17.0
const EASY_U := 24.0            # middle of the easy-parking box (u)
const EASY_V := 24.0            # (v)
const EASY_SIZE := Vector2(7.0, 24.0)
const HARD_TOL := Vector3(0.6, 0.0, 1.2)   # sideways, -, along the bay (m)
const HARD_ANGLE := 5.0         # degrees
const EASY_ANGLE := 30.0

var id := ""
var display_name := ""
var e := 0.0
var n := 0.0
var h := 0.0
var u := Vector2.RIGHT
var v := Vector2.UP
var w := 72.0
var d := 56.0
var _highlight: MeshInstance3D


static func from_manifest(y: Dictionary) -> Yard:
	var yd := Yard.new()
	yd.id = y.id
	yd.e = float(y.e)
	yd.n = float(y.n)
	yd.h = float(y.h)
	yd.u = Vector2(y.u[0], y.u[1])
	yd.v = Vector2(y.v[0], y.v[1])
	yd.w = float(y.get("w", 72.0))
	yd.d = float(y.get("d", 56.0))
	yd.name = "Yard_" + yd.id
	return yd


## Place the node for the current floating origin.
func place(streamer: MapStreamer) -> void:
	var xw := Vector3(u.x, 0.0, -u.y)
	var zw := -Vector3(v.x, 0.0, -v.y)
	global_transform = Transform3D(Basis(xw, Vector3.UP, zw), streamer.grid_to_local(e, n, h))


## Yard-local point (u along the road, v into the yard, height above the yard).
static func p(uu: float, vv: float, y := 0.0) -> Vector3:
	return Vector3(uu, y, -vv)


## Grid E/N of a yard-local point.
func grid_of(uu: float, vv: float) -> Vector2:
	return Vector2(e, n) + u * uu + v * vv


func bay_u(k: int) -> float:
	return (k - (BAYS - 1) / 2.0) * BAY_SPACING


## Trailer pose (kingpin on the ground) for dock bay k, facing the road, rear at the wall.
func bay_transform(k: int) -> Transform3D:
	var kv := d - 0.5 - (Trailer.LENGTH - Trailer.FRONT)
	return global_transform * Transform3D(Basis(), p(bay_u(k), kv, 0.05))


func easy_transform() -> Transform3D:
	return global_transform * Transform3D(Basis(), p(EASY_U, EASY_V + (Trailer.LENGTH / 2.0 - Trailer.FRONT), 0.05))


## Truck pose for a hitched start: in the yard, facing the road, room for the trailer behind.
func start_transform() -> Transform3D:
	return global_transform * Transform3D(Basis(), p(-12.0, 22.0, 0.6))


func entrance_grid() -> Vector2:
	return grid_of(0.0, 0.0)


## Is a point (global) inside the yard (plus a margin)?
func contains(gp: Vector3, margin := 4.0) -> bool:
	var l := to_local(gp)
	return absf(l.x) < w / 2.0 + margin and -l.z > -margin - 6.0 and -l.z < d + margin


## How well a trailer is parked. mode "hard": dock bay `bay`; "easy": the easy box.
## Returns {ok, text}.
func check_parking(t: Trailer, mode: String, bay: int) -> Dictionary:
	var lt := global_transform.affine_inverse() * t.global_transform
	var ang := rad_to_deg(absf(atan2(lt.basis.z.x, lt.basis.z.z)))
	if mode == "hard":
		var target := global_transform.affine_inverse() * bay_transform(bay)
		var dx := lt.origin.x - target.origin.x
		var dz := lt.origin.z - target.origin.z
		if absf(dx) > HARD_TOL.x or absf(dz) > HARD_TOL.z or ang > HARD_ANGLE:
			return {"ok": false, "text": "Not in dock %d yet: %.1f m sideways, %.1f m from the wall, %.0f° off" % [bay + 1, absf(dx), maxf(0.0, dz), ang]}
		return {"ok": true, "text": "Parked at dock %d" % (bay + 1)}
	# easy: the trailer's middle inside the box, roughly straight
	var mid := lt * Vector3(0.0, 0.0, Trailer.FRONT - Trailer.LENGTH / 2.0)
	var box_c := p(EASY_U, EASY_V)
	var inside := absf(mid.x - box_c.x) < EASY_SIZE.x / 2.0 + 1.0 and absf(mid.z - box_c.z) < EASY_SIZE.y / 2.0 + 2.0
	if not inside or ang > EASY_ANGLE:
		return {"ok": false, "text": "Park the trailer in the yellow box"}
	return {"ok": true, "text": "Parked in the yard"}


## Show a translucent marker where the trailer should go (dock k, -1 = easy box, -2 = none).
func highlight(k: int, colour := Color(0.2, 0.9, 0.3, 0.35)) -> void:
	if _highlight == null:
		_highlight = MeshInstance3D.new()
		var bm := BoxMesh.new()
		var mat := StandardMaterial3D.new()
		mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
		mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
		mat.cull_mode = BaseMaterial3D.CULL_DISABLED
		bm.material = mat
		_highlight.mesh = bm
		_highlight.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		add_child(_highlight)
	if k == -2:
		_highlight.visible = false
		return
	var bm2: BoxMesh = _highlight.mesh
	(bm2.material as StandardMaterial3D).albedo_color = colour
	_highlight.visible = true
	if k == -1:
		bm2.size = Vector3(EASY_SIZE.x, 0.3, EASY_SIZE.y)
		_highlight.position = p(EASY_U, EASY_V, 0.15)
	else:
		bm2.size = Vector3(3.2, 0.3, Trailer.LENGTH)
		_highlight.position = p(bay_u(k), d - 0.5 - Trailer.LENGTH / 2.0, 0.15)


func _ready() -> void:
	var m := LowPoly.new()
	var white := Color(0.92, 0.92, 0.9)
	var yellow := Color(0.95, 0.78, 0.15)
	var door := Color(0.28, 0.30, 0.33)
	var dark := Color(0.08, 0.08, 0.08)
	var y := 0.03
	# dock bays: lines between them, perpendicular to the warehouse wall
	for k in BAYS + 1:
		var uu := bay_u(k) - BAY_SPACING / 2.0
		_line(m, Vector2(uu, d - BAY_LEN), Vector2(uu, d), 0.15, white, y)
	# dock doors, bumpers and numbers on the wall (wall at v = d)
	for k in BAYS:
		var uu := bay_u(k)
		m.box(p(uu, d - 0.05, 2.6), Vector3(3.0, 3.4, 0.1), door)
		m.box(p(uu, d - 0.15, 1.05), Vector3(3.4, 0.25, 0.3), dark)        # dock leveller edge
		for sx in [-1.0, 1.0]:
			m.box(p(uu + sx * 1.45, d - 0.25, 1.1), Vector3(0.25, 0.5, 0.5), dark)   # bumpers
		var lbl := Label3D.new()
		lbl.text = str(k + 1)
		lbl.font_size = 96
		lbl.pixel_size = 0.01
		lbl.modulate = white
		lbl.position = p(uu, d - 0.12, 4.8)
		lbl.rotation.y = 0.0
		add_child(lbl)
	# easy-parking box (yellow outline)
	var c := Vector2(EASY_U, EASY_V)
	var hx := EASY_SIZE.x / 2.0
	var hz := EASY_SIZE.y / 2.0
	_line(m, c + Vector2(-hx, -hz), c + Vector2(hx, -hz), 0.2, yellow, y)
	_line(m, c + Vector2(-hx, hz), c + Vector2(hx, hz), 0.2, yellow, y)
	_line(m, c + Vector2(-hx, -hz), c + Vector2(-hx, hz), 0.2, yellow, y)
	_line(m, c + Vector2(hx, -hz), c + Vector2(hx, hz), 0.2, yellow, y)
	# entrance: company sign on two posts
	m.box(p(-9.5, 1.5, 2.0), Vector3(0.2, 4.0, 0.2), Color(0.4, 0.4, 0.42))
	m.box(p(-4.5, 1.5, 2.0), Vector3(0.2, 4.0, 0.2), Color(0.4, 0.4, 0.42))
	m.box(p(-7.0, 1.5, 3.4), Vector3(5.6, 1.2, 0.15), Color(0.12, 0.25, 0.45))
	add_child(m.instance("YardMarks"))
	if display_name != "":
		for side in [1.0, -1.0]:
			var s := Label3D.new()
			s.text = display_name
			s.font_size = 48
			s.pixel_size = 0.008
			s.width = 650.0
			s.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
			s.position = p(-7.0, 1.5 - side * 0.09, 3.4)
			s.rotation.y = 0.0 if side > 0 else PI
			add_child(s)


static func _line(m: LowPoly, a: Vector2, b: Vector2, width: float, col: Color, y: float) -> void:
	var mid := (a + b) / 2.0
	var dd := b - a
	var size := Vector3(width, 0.02, dd.length()) if absf(dd.x) < absf(dd.y) else Vector3(dd.length(), 0.02, width)
	m.box(p(mid.x, mid.y, y), size, col)
