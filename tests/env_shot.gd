extends Node3D
## Environment preview: a street of generated buildings (BuildingGen, every kind and roof shape),
## each tree species, street lamps, a hectometre post and a wind turbine.
## godot --path . res://tests/env_shot.tscn -- out.png [view]   view: street (default) | trees | far | top

var out := "user://env.png"
var f := 0


func _ready() -> void:
	var args := OS.get_cmdline_user_args()
	out = args[0] if args.size() > 0 else out
	var view := args[1] if args.size() > 1 else "street"
	var env := WorldEnvironment.new()
	var e := Environment.new()
	e.background_mode = Environment.BG_COLOR
	e.background_color = Color(0.70, 0.80, 0.90)
	e.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	e.ambient_light_color = Color(0.75, 0.78, 0.82)
	e.ambient_light_energy = 0.55
	e.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	env.environment = e
	add_child(env)
	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-40, 35, 0)
	sun.light_energy = 1.25
	sun.shadow_enabled = true
	sun.directional_shadow_max_distance = 300.0
	add_child(sun)
	# ground + street
	var g := LowPoly.new()
	g.flat(-400, -400, 400, 400, 0.0, Color(0.50, 0.60, 0.36))
	g.flat(-120, -4, 120, 4, 0.02, Color(0.28, 0.28, 0.30))
	g.flat(-120, -6.5, 120, -4, 0.03, Color(0.58, 0.55, 0.50))
	g.flat(-120, 4, 120, 6.5, 0.03, Color(0.58, 0.55, 0.50))
	g.flat(-120, -40, 120, -36, 0.02, Color(0.28, 0.28, 0.30))
	var gm := g.instance("Ground")
	gm.material_override = LowPoly.material()
	add_child(gm)

	var blds: Array = []
	# terrace of 7 houses north of the street (ridge along the street, gables on the shared walls)
	for k in 7:
		var x0 := -60.0 + k * 5.6
		blds.append(_rect_bld(Vector2(x0 + 2.8, -13.5), 2.8, 4.6, 0.0, 6.0, 1, 1, 2, 3.6, _brick(k)))
	# detached house (hipped), bungalow (pyramidal)
	blds.append(_rect_bld(Vector2(-12, -14), 5.5, 4.5, 0.0, 5.8, 1, 2, 2, 3.4, _brick(2)))
	blds.append(_rect_bld(Vector2(2, -13), 5.0, 5.0, 0.0, 3.2, 1, 3, 1, 3.0, _brick(4)))
	# apartments (flat, parapet) and an office tower
	blds.append(_rect_bld(Vector2(22, -16), 14.0, 6.5, 0.0, 15.5, 2, 0, 5, 0.0, Color(0.62, 0.42, 0.32)))
	blds.append(_rect_bld(Vector2(48, -18), 9.0, 9.0, 0.0, 34.0, 4, 0, 10, 0.0, Color(0.70, 0.73, 0.76)))
	# church (gabled, steep), farm barn (thatch), greenhouse, tank, warehouse - south of the street
	blds.append(_rect_bld(Vector2(-48, 16), 11.0, 6.0, 0.0, 9.0, 6, 1, 1, 7.5, Color(0.55, 0.36, 0.28)))
	blds.append(_rect_bld(Vector2(-22, 16), 10.0, 7.0, 0.0, 4.5, 9, 1, 1, 4.2, Color(0.40, 0.30, 0.24), 1))
	blds.append(_rect_bld(Vector2(0, 20), 12.0, 9.0, 0.0, 5.0, 5, 0, 1, 0.0, Color(0.70, 0.78, 0.80)))
	blds.append(_circle_bld(Vector2(22, 16), 6.0, 14.0, Color(0.88, 0.89, 0.90)))
	blds.append(_rect_bld(Vector2(58, 26), 24.0, 16.0, 0.0, 11.0, 3, 0, 1, 0.0, Color(0.62, 0.68, 0.72)))
	var data := BuildingGen.build(_encode(blds), _encode_style(blds))
	var mesh := ArrayMesh.new()
	mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, data.mesh)
	var mi := MeshInstance3D.new()
	mi.mesh = mesh
	mi.material_override = LowPoly.material()
	add_child(mi)
	var wm := ArrayMesh.new()
	wm.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, data.windows)
	var wi := MeshInstance3D.new()
	wi.mesh = wm
	wi.material_override = LowPoly.material()
	add_child(wi)
	print("building tris %d, window tris %d" % [(data.mesh[Mesh.ARRAY_VERTEX] as PackedVector3Array).size() / 3,
		(data.windows[Mesh.ARRAY_VERTEX] as PackedVector3Array).size() / 3])

	# trees: one of each species, then a scattered wood
	for k in Props.TREES.size():
		var t := MeshInstance3D.new()
		t.mesh = MapStreamer._tree_mesh(Props.TREES[k])
		t.material_override = LowPoly.material()
		t.position = Vector3(-100 + k * 9.0, 0, 34)
		add_child(t)
	for k in 40:
		var t := MeshInstance3D.new()
		t.mesh = MapStreamer._tree_mesh(Props.TREES[k % Props.TREES.size()])
		t.material_override = LowPoly.material()
		t.position = Vector3(-120 + fmod(k * 37.3, 70.0), 0, 50 + fmod(k * 13.7, 40.0))
		t.rotation.y = k * 1.3
		t.scale = Vector3.ONE * (0.8 + fmod(k * 0.37, 0.5))
		add_child(t)
	# lamps along the street (facing it), a hectometre post
	for k in 8:
		for side in [-1.0, 1.0]:
			var l := MeshInstance3D.new()
			l.mesh = MapStreamer.prop_mesh(0)
			l.material_override = LowPoly.material()
			l.position = Vector3(-70 + k * 32.0 + (16.0 if side > 0 else 0.0), 0, 7.2 * side)
			l.rotation.y = (PI if side > 0 else 0.0) + PI / 2.0
			add_child(l)
	var hm := MeshInstance3D.new()
	hm.mesh = MapStreamer.prop_mesh(1)
	hm.material_override = LowPoly.material()
	hm.position = Vector3(-30, 0, -34)
	add_child(hm)
	var tb: Array = MapStreamer.kit_turbine(95.0)
	(tb[0] as Node3D).position = Vector3(60, 0, -260)
	add_child(tb[0])
	LowPoly.apply_material(tb[0])
	(tb[1] as Node3D).rotation.z = 0.4

	var cam := Camera3D.new()
	cam.fov = 60.0
	cam.far = 3000.0
	add_child(cam)
	match view:
		"trees":
			cam.look_at_from_position(Vector3(-80, 5, 12), Vector3(-80, 5, 40), Vector3.UP)
		"far":
			cam.look_at_from_position(Vector3(-140, 40, 90), Vector3(20, 10, -40), Vector3.UP)
		"top":
			cam.look_at_from_position(Vector3(-10, 70, 60), Vector3(-10, 0, 0), Vector3.UP)
		"south":
			cam.look_at_from_position(Vector3(-70, 4, -6), Vector3(10, 4, 18), Vector3.UP)
		_:
			cam.look_at_from_position(Vector3(-78, 6, 2), Vector3(-30, 6, -14), Vector3.UP)


func _process(_d: float) -> void:
	f += 1
	if f == 20:
		get_viewport().get_texture().get_image().save_png(out)
		print("saved ", out)
		get_tree().quit()


func _brick(k: int) -> Color:
	return [Color(0.60, 0.35, 0.27), Color(0.55, 0.31, 0.24), Color(0.64, 0.41, 0.31), Color(0.50, 0.29, 0.23),
		Color(0.69, 0.48, 0.36)][k % 5]


## Rectangle building centred at c (x/z), half length hl along x (rotated by ang), half width hw.
func _rect_bld(c: Vector2, hl: float, hw: float, ang: float, h: float, kind: int, roof: int, levels: int,
		rh: float, col: Color, seed := 0) -> Dictionary:
	var a := Vector2(cos(ang), sin(ang))
	var p := Vector2(-a.y, a.x)
	# outside must be to the right of each edge in x/z (CCW in E/N = CW here)
	var poly := PackedVector2Array([c - a * hl + p * hw, c + a * hl + p * hw, c + a * hl - p * hw, c - a * hl - p * hw])
	return {"poly": poly, "top": h, "base": 0.0, "col": col, "kind": kind, "roof": roof, "levels": levels,
		"rh": rh, "c": c, "hl": hl, "hw": hw, "ang": ang, "seed": seed if seed else int(c.x * 7 + c.y * 3) & 255}


func _circle_bld(c: Vector2, r: float, h: float, col: Color) -> Dictionary:
	var poly := PackedVector2Array()
	for k in 14:
		var t := -TAU * k / 14.0
		poly.append(c + Vector2(cos(t), sin(t)) * r)
	return {"poly": poly, "top": h, "base": 0.0, "col": col, "kind": 7, "roof": 0, "levels": 1, "rh": 0.0,
		"c": c, "hl": r, "hw": r, "ang": 0.0, "seed": 5}


func _encode(blds: Array) -> PackedByteArray:
	var n := blds.size()
	var tops := PackedFloat32Array()
	var bases := PackedFloat32Array()
	var cols := PackedColorArray()
	var offs := PackedInt32Array([0])
	var pts := PackedVector2Array()
	for b in blds:
		tops.append(b.top)
		bases.append(b.base)
		cols.append(b.col)
		pts.append_array(b.poly)
		offs.append(pts.size())
	var out := PackedByteArray()
	out.resize(4)
	out.encode_u32(0, n)
	out.append_array(tops.to_byte_array())
	out.append_array(bases.to_byte_array())
	out.append_array(cols.to_byte_array())
	out.append_array(offs.to_byte_array())
	out.append_array(pts.to_byte_array())
	return out


func _encode_style(blds: Array) -> PackedByteArray:
	var out := PackedByteArray()
	out.resize(4 + blds.size() * 28)
	out.encode_u32(0, blds.size())
	for i in blds.size():
		var b: Dictionary = blds[i]
		var o := 4 + i * 28
		out[o] = b.kind
		out[o + 1] = b.roof
		out[o + 2] = b.levels
		out[o + 3] = b.seed
		out.encode_float(o + 4, b.rh)
		out.encode_float(o + 8, b.c.x)
		out.encode_float(o + 12, b.c.y)
		out.encode_float(o + 16, b.hl)
		out.encode_float(o + 20, b.hw)
		out.encode_float(o + 24, b.ang)
	return out
