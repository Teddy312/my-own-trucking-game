class_name TrafficVehicle
extends AnimatableBody3D
## One AI vehicle. Pure state (ref, s, lane, speed) lives in TrafficManager's update; this node
## is its body (kinematic: the player can hit it) and its low-poly look.
## Same conventions as the truck: +Z forward, origin on the road between the axles.

enum Kind { CAR, VAN, RIGID, SEMI }

var kind := Kind.CAR
var length := 4.5
var id := 0                    # stable id (for multiplayer sync later)
# simulation state
var ref := 0                   # edge * 2 + dir
var s := 0.0                   # m along the edge in travel direction
var lane := 0                  # 0 = rightmost lane of its direction
var offset := 0.0              # current lateral offset (m, + = right of the centreline)
var off_slope := 0.0           # smoothed change of offset per metre driven (turns the body into a shift)
var speed := 0.0
var cs: CollisionShape3D
var guard := 0                 # physics ticks with collision off after a jump (spawn, origin shift)
var acc := 0.0                 # m/s², from the last traffic decision               # m/s
var desired_factor := 1.0      # personality: how fast relative to the limit
var next_ref := -1             # = path[0]
var path: Array[int] = []      # refs planned ahead (~200 m), so merges further on are seen in time
var prev_ref := -1              # the edge it came from (merge debugging)
# articulated semis: this body is the tractor, `trailer` a second kinematic body that follows the
# kingpin like a real trailer (its axle drags behind at KINGPIN_AXLE, the low-speed tractrix)
var trailer: AnimatableBody3D
var trailer_cs: CollisionShape3D
var trl_axle := Vector2.INF    # trailer middle axle, graph coords

const SEMI_FRONT := 8.25       # rig: front of the cab ahead of the rig centre (s), 16.5 m combination
const TRACTOR_LEN := 6.4
const TRACTOR_WHEELBASE := 3.8
const TRACTOR_AHEAD := 5.05    # tractor centre ahead of the rig centre
const KINGPIN_BEHIND := 1.3    # kingpin behind the tractor centre
const KINGPIN_AXLE := 7.6      # same geometry as the player's trailer (Trailer.AXLES_Z[1])
const TRAILER_FRONT := 1.6
const TRAILER_LEN := 13.6
var yielding := false          # waiting to give way at the end of this edge
var at_light := false          # a stop line is on this edge ahead (signals decide, not give-way rules)
var waiting := 0.0             # seconds standing still
var age := 0.0                 # seconds since it spawned
# lane changes (TrafficManager._lane_change): lane is already the target lane while the body slides over
var lane_from := 0             # the lane it is leaving (followers there still see it until changing = 0)
var changing := 0.0            # seconds left of a lane change
var lc_side := 0               # 1 = to the left, -1 = to the right (indicator during the change)
var lc_cooldown := 0.0         # no new change before this runs out
var lc_timer := 0.0            # next lane-change look
var v0 := 0.0                  # desired speed from the last decision (m/s)
var lane_changes := 0
var box_side := 0              # the turn it is making through a junction box (RoadGraph.SIDE_*), 0 = none / straight
var box_exit := -1             # the ref on which it leaves that box
# lane path through a junction box (TrafficManager._plan_turn): a smooth curve from its lane on the approach
# to its lane on the exit, instead of the mapped connectors' centre lines + a sliding offset
var turn := {}                 # {a, da, b, db, c1, c2, ha, hb, len, lead, base, exit, lane} or empty
var turn_ref := -1             # the ref the last turn check was made on
var place_every := 1           # physics ticks between body placements (far from the player: fewer)
var gap_time := 1.4            # s, desired time gap (IDM T)
# lamps: overlays of the model's own lamp faces (amber = indicators, tail red = brake), see add_lamps
var indicator := 0             # -1 right, 0 off, 1 left, 2 hazard (same as Truck.indicator)
var braking := false
var _lamps: Array = [[], [], []]   # MeshInstance3Ds: left indicators, right indicators, brake lamps
var _lamp_state := -1


## Axle distance used to pose the body on its lane (rear and front axle both on the line).
static func wheelbase(k: Kind) -> float:
	match k:
		Kind.VAN:
			return 3.4
		Kind.RIGID:
			return 5.2
		Kind.SEMI:
			return TRACTOR_WHEELBASE
	return 2.6


static func dims(k: Kind) -> Vector3:
	match k:
		Kind.VAN:
			return Vector3(2.0, 2.4, 5.6)
		Kind.RIGID:
			return Vector3(2.5, 3.5, 9.5)
		Kind.SEMI:
			return Vector3(2.55, 4.0, 16.5)
	return Vector3(1.8, 1.45, 4.5)


func setup(k: Kind, colour: Color, vid: int) -> void:
	kind = k
	id = vid
	length = dims(k).z
	name = "Traffic_%d" % vid
	sync_to_physics = false
	var d := dims(k)
	if k == Kind.SEMI:
		d.z = TRACTOR_LEN
	cs = CollisionShape3D.new()
	var bs := BoxShape3D.new()
	bs.size = Vector3(d.x, d.y - 0.35, d.z)
	cs.shape = bs
	cs.position = Vector3(0, 0.35 + (d.y - 0.35) / 2.0, 0)
	add_child(cs)
	add_child(_model(k, colour, vid))
	if k == Kind.SEMI:
		var key := tractor_key(vid)
		_join_lamps(add_lamps(self, "tractor:" + key, _tractors[key][1],
			Vector3(0, 0, JobManager.FIFTH_WHEEL.z + KINGPIN_BEHIND)))
	else:
		var m := model_for(k, vid)
		_join_lamps(add_lamps(self, m, model_meshes(m)[1], Vector3.ZERO))
	if k == Kind.SEMI:
		trailer = AnimatableBody3D.new()
		trailer.name = name + "_Trailer"
		trailer.sync_to_physics = false
		trailer_cs = CollisionShape3D.new()
		var tb := BoxShape3D.new()
		tb.size = Vector3(2.55, 3.65, TRAILER_LEN)
		trailer_cs.shape = tb
		trailer_cs.position = Vector3(0, 0.35 + 3.65 / 2.0, 0)
		trailer.add_child(trailer_cs)
		trailer.add_child(_trailer_model(vid))
		var tk: String = TRAILERS[pick(vid, TRAILERS.size(), 2)]
		_join_lamps(add_lamps(trailer, "trailer:" + tk, _trailers[tk][1],
			Vector3(0, 0, TRAILER_LEN * 0.5 - TRAILER_FRONT)))


func _join_lamps(groups: Array) -> void:
	for i in 3:
		_lamps[i].append_array(groups[i])


## Show the lamps for indicator (-1/0/1/2), blink phase and brake. Cheap when nothing changed.
func set_lamps(ind: int, blink_on: bool, brake: bool) -> void:
	var l := blink_on and (ind == 1 or ind == 2)
	var r := blink_on and (ind == -1 or ind == 2)
	var st := int(l) | int(r) << 1 | int(brake) << 2
	if st == _lamp_state:
		return
	_lamp_state = st
	for mi: Node3D in _lamps[0]:
		mi.visible = l
	for mi: Node3D in _lamps[1]:
		mi.visible = r
	for mi: Node3D in _lamps[2]:
		mi.visible = brake


# --- lamps -----------------------------------------------------------------------------------
# The generated models paint lamps with fixed palette colours (tools/models/kit.py PALETTE):
# amber (1.00, 0.58, 0.08), tail (0.78, 0.04, 0.04) and light (1.00, 0.97, 0.86). Their triangles are copied (pushed out
# 6 mm along the face normal) into lit overlay meshes, split left (+X) / right (-X).
const AMBER := Color(1.0, 0.58, 0.08)
const TAIL := Color(0.78, 0.04, 0.04)
const LIGHT := Color(1.0, 0.97, 0.86)
static var _lamp_meshes := {}   # key -> [left, right, brake] (Mesh or null)
static var _lamp_mats: Array = []


static func _is_col(c: Color, ref: Color) -> bool:
	for r in [ref, ref.srgb_to_linear()]:
		if absf(c.r - r.r) < 0.05 and absf(c.g - r.g) < 0.05 and absf(c.b - r.b) < 0.05:
			return true
	return false


static func lamp_meshes(key: String, fixed: Mesh) -> Array:
	if _lamp_meshes.has(key):
		return _lamp_meshes[key]
	var tris := [[], [], []]           # amber, tail, light: [PackedVector3Array of 3 corners (pushed out)]
	var zmin := INF
	var zmax := -INF
	if fixed != null:
		var ab := fixed.get_aabb()
		zmin = ab.position.z
		zmax = ab.end.z
		for si in fixed.get_surface_count():
			var arr := fixed.surface_get_arrays(si)
			var vs: PackedVector3Array = arr[Mesh.ARRAY_VERTEX]
			var cs: PackedColorArray = arr[Mesh.ARRAY_COLOR] if arr[Mesh.ARRAY_COLOR] != null else PackedColorArray()
			if cs.is_empty():
				continue
			var ns: PackedVector3Array = arr[Mesh.ARRAY_NORMAL] if arr[Mesh.ARRAY_NORMAL] != null else PackedVector3Array()
			var idx: PackedInt32Array = arr[Mesh.ARRAY_INDEX] if arr[Mesh.ARRAY_INDEX] != null else PackedInt32Array()
			var n := idx.size() if not idx.is_empty() else vs.size()
			for t in range(0, n - 2, 3):
				var ii := [idx[t], idx[t + 1], idx[t + 2]] if not idx.is_empty() else [t, t + 1, t + 2]
				var c := cs[ii[0]]
				var g := -1
				for k in 3:
					if _is_col(c, [AMBER, TAIL, LIGHT][k]) and _is_col(cs[ii[1]], [AMBER, TAIL, LIGHT][k]):
						g = k
						break
				if g < 0 or (g == 0 and vs[ii[0]].y + vs[ii[1]].y + vs[ii[2]].y > 6.6):
					continue                  # (amber roof marker lamps above 2.2 m don't blink)
				var nrm := ns[ii[0]] if not ns.is_empty() else -(vs[ii[1]] - vs[ii[0]]).cross(vs[ii[2]] - vs[ii[0]]).normalized()
				tris[g].append(PackedVector3Array([vs[ii[0]] + nrm * 0.006, vs[ii[1]] + nrm * 0.006, vs[ii[2]] + nrm * 0.006, nrm]))
	# Cars and vans paint their indicators into the tail cluster / headlamp: where an end has no
	# amber lamp, the outer part of its tail (rear) or white lamp (front) blinks amber.
	var amber: Array = tris[0].duplicate()
	for end in [[1, true], [2, false]]:
		var area := 0.0                  # amber facing backwards / forwards (a real lamp, not a box edge)
		for tr: PackedVector3Array in tris[0]:
			var cz := (tr[0].z + tr[1].z + tr[2].z) / 3.0
			if (tr[3].z < -0.5 and cz < zmin + 0.5) if end[1] else (tr[3].z > 0.5 and cz > zmax - 0.5):
				area += (tr[1] - tr[0]).cross(tr[2] - tr[0]).length() * 0.5
		if area > 0.004:
			continue
		var src: Array = []
		var xmax := 0.0
		for tr: PackedVector3Array in tris[end[0]]:
			var cz := (tr[0].z + tr[1].z + tr[2].z) / 3.0
			if (cz < zmin + 0.5) if end[1] else (cz > zmax - 0.5):
				src.append(tr)
				for p in tr.slice(0, 3):
					xmax = maxf(xmax, absf(p.x))
		for tr: PackedVector3Array in src:
			var out := PackedVector3Array()
			for p in tr.slice(0, 3):            # outer 45 % of the lamp, a little in front of it
				var q := Vector3(signf(p.x) * (xmax - (xmax - absf(p.x)) * 0.45), p.y, p.z)
				out.append(q + tr[3] * 0.003)
			amber.append(out)
	var groups := [[], [], tris[1]]
	for tr: PackedVector3Array in amber:
		groups[0 if tr[0].x + tr[1].x + tr[2].x > 0.0 else 1].append(tr)
	var out_meshes := []
	for i in 3:
		if (groups[i] as Array).is_empty():
			out_meshes.append(null)
			continue
		var st := SurfaceTool.new()
		st.begin(Mesh.PRIMITIVE_TRIANGLES)
		for tr: PackedVector3Array in groups[i]:
			for k in 3:
				st.add_vertex(tr[k])
		out_meshes.append(st.commit())
	_lamp_meshes[key] = out_meshes
	return out_meshes


static func lamp_materials() -> Array:
	if _lamp_mats.is_empty():
		for c in [Color(1.0, 0.62, 0.05), Color(1.0, 0.62, 0.05), Color(1.0, 0.08, 0.04)]:
			var m := StandardMaterial3D.new()
			m.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
			m.albedo_color = c
			m.cull_mode = BaseMaterial3D.CULL_DISABLED
			_lamp_mats.append(m)
	return _lamp_mats


## Lamp overlays under parent (hidden): returns [left nodes, right nodes, brake nodes].
static func add_lamps(parent: Node3D, key: String, fixed: Mesh, offset: Vector3) -> Array:
	var ms := lamp_meshes(key, fixed)
	var mats := lamp_materials()
	var out := [[], [], []]
	for i in 3:
		if ms[i] == null:
			continue
		var mi := MeshInstance3D.new()
		mi.name = ["LampsL", "LampsR", "Brake"][i]
		mi.mesh = ms[i]
		mi.material_override = mats[i]
		mi.position = offset
		mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		mi.visible = false
		parent.add_child(mi)
		out[i].append(mi)
	return out


## Looks: generated by tools/models/build_traffic.py. Each glb has a "Paint" mesh (white, tinted per
## vehicle) and a "Fixed" mesh (glass, tyres, lights, trim) drawn with the shared LowPoly material.
const MODELS := {
	"car_hatch": preload("res://assets/models/traffic/car_hatch.glb"),
	"car_estate": preload("res://assets/models/traffic/car_estate.glb"),
	"car_suv": preload("res://assets/models/traffic/car_suv.glb"),
	"car_city": preload("res://assets/models/traffic/car_city.glb"),
	"van": preload("res://assets/models/traffic/van.glb"),
	"rigid_box": preload("res://assets/models/traffic/rigid_box.glb"),
}
const VARIANTS := {
	Kind.CAR: ["car_hatch", "car_estate", "car_suv", "car_city"],
	Kind.VAN: ["van"],
	Kind.RIGID: ["rigid_box"],
	Kind.SEMI: ["tractor"],      # the player truck's cabs + chassis, see tractor_model
}
## AI semi-trailers = the player's job trailers (build_trailers.py), kingpin frame.
const TRAILERS := ["box", "curtain", "reefer", "box", "curtain", "container", "tank"]
const TRAILER_COLOURS := [Color(0.93, 0.93, 0.91), Color(0.93, 0.93, 0.91), Color(0.93, 0.93, 0.91),
	Color(0.62, 0.64, 0.66), Color(0.12, 0.25, 0.55), Color(0.70, 0.10, 0.10), Color(0.15, 0.40, 0.25),
	Color(0.95, 0.70, 0.10), Color(0.14, 0.14, 0.15)]

static var _meshes := {}        # model name -> [paint mesh, fixed mesh]
static var _paint := {}         # colour html -> material


## Deterministic pick from the vehicle id (salt separates independent choices).
static func pick(vid: int, n: int, salt := 0) -> int:
	return absi(hash(vid * 31 + salt * 7919)) % n


## [paint, fixed, glass] meshes of a model name (MODELS) or a res:// glb path, loaded once.
static func model_meshes(model: String) -> Array:
	if not _meshes.has(model):
		var scene: PackedScene = MODELS[model] if MODELS.has(model) else load(model)
		var inst: Node = scene.instantiate()
		var out := []
		for nm in ["Paint", "Fixed", "Glass"]:
			var mi: MeshInstance3D = inst.find_child(nm, true, false)
			out.append(mi.mesh if mi else null)
		if out[1] == null:      # plain model (wheel.glb): first mesh
			var mi: MeshInstance3D = inst.find_children("*", "MeshInstance3D", true, false)[0]
			out[1] = mi.mesh
		_meshes[model] = out
		inst.free()
	return _meshes[model]


static var _glass: StandardMaterial3D
static var _tractors := {}      # "brand|axles" -> [paint, fixed, glass] merged meshes


## One mesh per material for a tractor configuration: cab + chassis + all wheels (few nodes per AI semi).
static func _merge_tractor(brand: String, axles: String) -> Array:
	var tools := [SurfaceTool.new(), SurfaceTool.new(), SurfaceTool.new()]
	var used := [false, false, false]
	for st in tools:
		st.begin(Mesh.PRIMITIVE_TRIANGLES)
	for path in ["res://assets/models/cab_%s.glb" % brand, "res://assets/models/chassis_%s.glb" % axles]:
		var ms := model_meshes(path)
		for i in 3:
			if ms[i] != null:
				for si in (ms[i] as Mesh).get_surface_count():
					tools[i].append_from(ms[i], si, Transform3D())
				used[i] = true
	var wheel: Mesh = model_meshes(Truck.WHEEL_MODEL)[1]
	var spots := [[Truck.FRONT_AXLE_Z, [1.03]]]
	for ax in Truck.trucks()["axles"][axles]["rear"]:
		spots.append([float(ax["z"]), [1.09, 0.75] if ax["dual"] else [1.0]])
	for sp in spots:
		for x in sp[1]:
			for side in [1.0, -1.0]:
				var xf := Transform3D(Basis(), Vector3(float(x) * side, Truck.WHEEL_RADIUS, float(sp[0])))
				for si in wheel.get_surface_count():
					tools[1].append_from(wheel, si, xf)
	var out := []
	for i in 3:
		out.append(tools[i].commit() if used[i] else null)
	return out

## AI semi tractor = one of the player truck configurations (cab_<brand> + chassis_<axles> + wheels),
## placed so its kingpin (truck z -1.25) is KINGPIN_BEHIND behind this body's centre. Opaque dark glass:
## no interior for the AI.
const AI_AXLES := ["4x2", "4x2", "4x2", "4x2", "4x2", "4x2", "6x2", "6x2", "6x2", "6x4"]
static func tractor_key(vid: int) -> String:
	var brands: Array = Truck.trucks()["brands"].keys()
	var axles: String = AI_AXLES[pick(vid, AI_AXLES.size(), 5)]
	var brand: String = brands[pick(vid, brands.size(), 4)]
	var key := brand + "|" + axles
	if not _tractors.has(key):
		_tractors[key] = _merge_tractor(brand, axles)
	return key


static func tractor_model(c: Color, vid: int) -> Node3D:
	var root := Node3D.new()
	root.name = "Body"
	var key := tractor_key(vid)
	if _glass == null:
		_glass = StandardMaterial3D.new()
		_glass.albedo_color = Color(0.08, 0.12, 0.16)
		_glass.metallic = 0.5
		_glass.roughness = 0.1
	var ms: Array = _tractors[key]
	var mats := [paint_material(c), LowPoly.material(), _glass]
	for i in 3:
		if ms[i] != null:
			var mi := MeshInstance3D.new()
			mi.mesh = ms[i]
			mi.material_override = mats[i]
			mi.position.z = JobManager.FIFTH_WHEEL.z + KINGPIN_BEHIND
			root.add_child(mi)
	return root


static func paint_material(c: Color) -> StandardMaterial3D:
	var key := c.to_html(false)
	if not _paint.has(key):
		var m := StandardMaterial3D.new()
		m.albedo_color = c
		m.vertex_color_use_as_albedo = true
		m.vertex_color_is_srgb = true
		m.roughness = 0.55
		m.metallic_specular = 0.5
		_paint[key] = m
	return _paint[key]


## The look of one model: "Paint" tinted with colour, "Fixed" with the shared material.
static func build_model(model: String, colour: Color, node_name := "Body") -> Node3D:
	var root := Node3D.new()
	root.name = node_name
	var ms := model_meshes(model)
	if ms[0] != null:
		var p := MeshInstance3D.new()
		p.name = "Paint"
		p.mesh = ms[0]
		p.material_override = paint_material(colour)
		root.add_child(p)
	var f := MeshInstance3D.new()
	f.name = "Fixed"
	f.mesh = ms[1]
	f.material_override = LowPoly.material()
	root.add_child(f)
	return root


static func model_for(k: Kind, vid: int) -> String:
	var v: Array = VARIANTS[k]
	return v[pick(vid, v.size(), 1)]


## Semi-trailer for the articulated AI semi: origin at its middle (between kingpin + 1.6 and - 12.0).
## Built from the player's trailer models, merged into a tinted body + one fixed mesh per kind.
static func _trailer_model(vid: int) -> Node3D:
	return trailer_model(TRAILERS[pick(vid, TRAILERS.size(), 2)], TRAILER_COLOURS[pick(vid, TRAILER_COLOURS.size(), 3)])


static var _trailers := {}      # kind -> [body, fixed]

static func trailer_model(kind: String, colour: Color) -> Node3D:
	if not _trailers.has(kind):
		_trailers[kind] = _merge_trailer(kind)
	var root := Node3D.new()
	root.name = "Trailer"
	var ms: Array = _trailers[kind]
	var mats := [paint_material(colour), LowPoly.material()]
	for i in 2:
		if ms[i] != null:
			var mi := MeshInstance3D.new()
			mi.mesh = ms[i]
			mi.material_override = mats[i]
			mi.position.z = TRAILER_LEN * 0.5 - TRAILER_FRONT   # kingpin frame -> middle of the body
			root.add_child(mi)
	return root


static func _glb_mesh(path: String, node: String) -> Mesh:
	var key := path + "#" + node
	if not _meshes.has(key):
		var inst: Node = (load(path) as PackedScene).instantiate()
		var mi: MeshInstance3D = inst.find_child(node, true, false) if node != "" else null
		if mi == null and node == "":
			mi = inst.find_children("*", "MeshInstance3D", true, false)[0]
		_meshes[key] = mi.mesh if mi else null
		inst.free()
	return _meshes[key]


static func _merge_trailer(kind: String) -> Array:
	var path := "res://assets/models/trailer_%s.glb" % kind
	var body := SurfaceTool.new()
	var fixed := SurfaceTool.new()
	body.begin(Mesh.PRIMITIVE_TRIANGLES)
	fixed.begin(Mesh.PRIMITIVE_TRIANGLES)
	var parts := [[body, _glb_mesh(path, "Body"), Transform3D()],
		[fixed, _glb_mesh(path, "Frame"), Transform3D()],
		[fixed, _glb_mesh(Trailer.LEGS_MODEL, ""), Transform3D(Basis(), Vector3(0, 0.35, 0))]]   # legs up
	var wheel := _glb_mesh(Trailer.WHEEL_MODEL, "")
	for z in Trailer.AXLES_Z:
		for side in [1.0, -1.0]:
			for ox in [0.17, -0.17]:
				parts.append([fixed, wheel, Transform3D(Basis(), Vector3(0.92 * side + ox, Trailer.WHEEL_RADIUS, float(z)))])
	for pt in parts:
		var m: Mesh = pt[1]
		if m != null:
			for si in m.get_surface_count():
				(pt[0] as SurfaceTool).append_from(m, si, pt[2])
	return [body.commit(), fixed.commit()]


static func _model(k: Kind, c: Color, vid: int) -> Node3D:
	if k == Kind.SEMI:
		return tractor_model(c, vid)
	return build_model(model_for(k, vid), c)
