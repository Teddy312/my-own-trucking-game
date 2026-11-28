extends SceneTree
## Quick checks of SignText + MatrixBoards (font loads, glyph metrics, meshes build).

func _init() -> void:
	for ch in ["H", "g", "é", "1"]:
		var g: Array = SignText.glyph(ch)
		print("glyph %s tris %d adv %.3f" % [ch, (g[0] as PackedVector2Array).size() / 3, g[1]])
	print("width Rotterdam ", SignText.width("Rotterdam"))
	var m := MatrixBoards._face_mesh(50)
	print("matrix face verts ", m.surface_get_array_len(0))
	var t := {"strings": PackedStringArray(["Spijkenisse", "19a"]), "stride": 10,
		"data": PackedFloat32Array([0, 1, 2, 3, 0.5, 0.15, 1.2, 0, 0, 1, 1, 5, 2, 3, 0.5, 0.22, 0.7, 0, 1, 0])}
	var tm := SignText.tile_mesh(t)
	print("tile text verts ", tm.surface_get_array_len(0), " aabb ", tm.get_aabb())
	quit()
