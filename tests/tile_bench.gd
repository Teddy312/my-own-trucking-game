extends SceneTree
## Times TileBuilder.build for a few tiles: godot --headless --path . -s res://tests/tile_bench.gd -- tx,ty ...

func _init() -> void:
	var pack := MapPack.open("res://map_data/rotterdam_a15.json")
	for a in OS.get_cmdline_user_args():
		var v := a.split(",")
		var blob: PackedByteArray = pack.read_tile(Vector2i(int(v[0]), int(v[1])))
		var t0 := Time.get_ticks_usec()
		var d := TileBuilder.build(blob)
		var ms := (Time.get_ticks_usec() - t0) / 1000.0
		var bt := 0
		var wt := 0
		if d.has("buildings"):
			bt = (d.buildings.mesh[Mesh.ARRAY_VERTEX] as PackedVector3Array).size() / 3
			wt = (d.buildings.windows[Mesh.ARRAY_VERTEX] as PackedVector3Array).size() / 3
		print("tile %s: %.0f ms, building tris %d, window tris %d" % [a, ms, bt, wt])
	quit()
