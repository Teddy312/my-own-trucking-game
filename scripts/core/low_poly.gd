class_name LowPoly
extends RefCounted
## Builds flat-shaded, vertex-coloured meshes from simple shapes.
## All geometry shares one material, so the whole world batches well.
##
## Winding: helpers take points counter-clockwise as seen from the front
## (outside) and emit them in Godot's clockwise order.

static var _material: StandardMaterial3D

var _st := SurfaceTool.new()
var _empty := true


static func material() -> StandardMaterial3D:
	if _material == null:
		_material = StandardMaterial3D.new()
		_material.vertex_color_use_as_albedo = true
		_material.vertex_color_is_srgb = true
		_material.roughness = 0.95
		_material.metallic_specular = 0.25
	return _material


static var _ground: ShaderMaterial

## Map ground: vertex colours with one normal per triangle, worked out in the shader
## from screen-space derivatives (the tile data carries no normals).
static func ground_material() -> ShaderMaterial:
	if _ground == null:
		var sh := Shader.new()
		sh.code = """
shader_type spatial;
render_mode cull_back;

vec3 srgb_to_linear(vec3 c) {
	return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c));
}

void fragment() {
	ALBEDO = srgb_to_linear(COLOR.rgb);
	vec3 n = normalize(cross(dFdx(VERTEX), dFdy(VERTEX)));
	if (dot(n, VERTEX) > 0.0) {
		n = -n;
	}
	NORMAL = n;
	ROUGHNESS = 0.95;
	SPECULAR = 0.25;
}
"""
		_ground = ShaderMaterial.new()
		_ground.shader = sh
	return _ground


## Replace imported glTF materials with the shared vertex-colour material.
static func apply_material(node: Node) -> void:
	if node is MeshInstance3D:
		(node as MeshInstance3D).material_override = material()
	for c in node.get_children():
		apply_material(c)


func _init() -> void:
	_st.begin(Mesh.PRIMITIVE_TRIANGLES)
	_st.set_smooth_group(-1)


func tri(a: Vector3, b: Vector3, c: Vector3, col: Color) -> void:
	_empty = false
	_st.set_color(col)
	_st.add_vertex(a)
	_st.add_vertex(c)
	_st.add_vertex(b)


func quad(a: Vector3, b: Vector3, c: Vector3, d: Vector3, col: Color) -> void:
	tri(a, b, c, col)
	tri(a, c, d, col)


## Axis-aligned (optionally rotated about Y) box.
func box(center: Vector3, size: Vector3, col: Color, yaw := 0.0) -> void:
	var h := size * 0.5
	var b := Basis(Vector3.UP, yaw)
	var p: Array[Vector3] = []
	for v in [Vector3(-h.x, -h.y, -h.z), Vector3(h.x, -h.y, -h.z), Vector3(h.x, h.y, -h.z), Vector3(-h.x, h.y, -h.z),
			Vector3(-h.x, -h.y, h.z), Vector3(h.x, -h.y, h.z), Vector3(h.x, h.y, h.z), Vector3(-h.x, h.y, h.z)]:
		p.append(center + b * v)
	quad(p[4], p[5], p[6], p[7], col)  # +Z
	quad(p[1], p[0], p[3], p[2], col)  # -Z
	quad(p[5], p[1], p[2], p[6], col)  # +X
	quad(p[0], p[4], p[7], p[3], col)  # -X
	quad(p[7], p[6], p[2], p[3], col)  # +Y
	quad(p[0], p[1], p[5], p[4], col)  # -Y


## Vertical n-sided prism / frustum / cone. top_radius 0 makes a cone.
func prism(base: Vector3, radius: float, top_radius: float, height: float, sides: int, col: Color, caps := true) -> void:
	var top := base + Vector3.UP * height
	for i in sides:
		var a0 := TAU * i / sides
		var a1 := TAU * (i + 1) / sides
		var d0 := Vector3(cos(a0), 0.0, sin(a0))
		var d1 := Vector3(cos(a1), 0.0, sin(a1))
		var b0 := base + d0 * radius
		var b1 := base + d1 * radius
		if top_radius <= 0.0:
			tri(b1, b0, top, col)
		else:
			quad(b1, b0, top + d0 * top_radius, top + d1 * top_radius, col)
			if caps:
				tri(top, top + d1 * top_radius, top + d0 * top_radius, col)
		if caps:
			tri(base, b0, b1, col)


## Flat horizontal rectangle facing up.
func flat(x0: float, z0: float, x1: float, z1: float, y: float, col: Color) -> void:
	quad(Vector3(x0, y, z1), Vector3(x1, y, z1), Vector3(x1, y, z0), Vector3(x0, y, z0), col)


## House with a gable roof. Ridge runs along local X.
func house(center: Vector3, w: float, d: float, wall_h: float, roof_h: float, yaw: float, wall: Color, roof: Color) -> void:
	box(center + Vector3.UP * wall_h * 0.5, Vector3(w, wall_h, d), wall, yaw)
	var b := Basis(Vector3.UP, yaw)
	var o := 0.4
	var hw := w * 0.5 + o
	var hd := d * 0.5 + o
	var e_lp := center + b * Vector3(-hw, wall_h, hd)
	var e_rp := center + b * Vector3(hw, wall_h, hd)
	var e_lm := center + b * Vector3(-hw, wall_h, -hd)
	var e_rm := center + b * Vector3(hw, wall_h, -hd)
	var r_l := center + b * Vector3(-hw, wall_h + roof_h, 0.0)
	var r_r := center + b * Vector3(hw, wall_h + roof_h, 0.0)
	quad(e_lp, e_rp, r_r, r_l, roof)
	quad(e_rm, e_lm, r_l, r_r, roof)
	# undersides so the overhang isn't see-through
	quad(r_l, r_r, e_rp, e_lp, roof.darkened(0.4))
	quad(r_r, r_l, e_lm, e_rm, roof.darkened(0.4))
	var gw := w * 0.5
	var gd := d * 0.5
	tri(center + b * Vector3(gw, wall_h, gd), center + b * Vector3(gw, wall_h, -gd), center + b * Vector3(gw, wall_h + roof_h, 0.0), wall)
	tri(center + b * Vector3(-gw, wall_h, -gd), center + b * Vector3(-gw, wall_h, gd), center + b * Vector3(-gw, wall_h + roof_h, 0.0), wall)


## Strip along a polyline, between two lateral offsets (positive = left).
## dash/gap > 0 produces dashed markings.
func strip(points: PackedVector3Array, closed: bool, off_a: float, off_b: float, y: float, col: Color, dash := 0.0, gap := 0.0) -> void:
	var n := points.size()
	var seg_count := n if closed else n - 1
	var dist := 0.0
	for i in seg_count:
		var p0 := points[i]
		var p1 := points[(i + 1) % n]
		var l0 := _left_at(points, i, closed)
		var l1 := _left_at(points, (i + 1) % n, closed)
		var seg_len := p0.distance_to(p1)
		var draw := true
		if dash > 0.0:
			draw = fmod(dist, dash + gap) < dash
		dist += seg_len
		if not draw:
			continue
		var a0 := p0 + l0 * off_a
		var a1 := p1 + l1 * off_a
		var b0 := p0 + l0 * off_b
		var b1 := p1 + l1 * off_b
		a0.y = y; a1.y = y; b0.y = y; b1.y = y
		quad(a0, a1, b1, b0, col)


func _left_at(points: PackedVector3Array, i: int, closed: bool) -> Vector3:
	var n := points.size()
	var prev := points[(i - 1 + n) % n] if (closed or i > 0) else points[i]
	var next := points[(i + 1) % n] if (closed or i < n - 1) else points[i]
	var d := next - prev
	d.y = 0.0
	return Vector3.UP.cross(d.normalized())


func is_empty() -> bool:
	return _empty


func commit() -> ArrayMesh:
	_st.generate_normals()
	var m := _st.commit()
	m.surface_set_material(0, material())
	return m


func instance(name := "Mesh") -> MeshInstance3D:
	var mi := MeshInstance3D.new()
	mi.name = name
	mi.mesh = commit()
	return mi
