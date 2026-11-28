class_name KitMeshes
extends RefCounted
## Meshes of kit part nodes ("part/Node", e.g. "pier_hammerhead/Shaft") for the map's tile section 11,
## looked up in data/infra_kit.json (and later kits) -> glb file -> child node. Loaded once, cached.
## Thread-safe enough for the main thread only (the streamer builds MultiMeshes there).

const KIT_FILES := ["res://data/infra_kit.json", "res://data/port_kit.json", "res://data/road_kit.json",
	"res://data/scenery_kit.json"]

static var _files := {}      # part -> res:// glb path
static var _meshes := {}     # "part/Node" -> Mesh (null when missing)
static var _merged := {}     # key -> ArrayMesh
static var _warm_refs: Array = []   # keeps the warmed scenes loaded


static func _load_index() -> void:
	if not _files.is_empty():
		return
	for path in KIT_FILES:
		var f := FileAccess.open(path, FileAccess.READ)
		if f == null:
			continue
		var j: Variant = JSON.parse_string(f.get_as_text())
		if j is Dictionary and j.has("parts"):
			for part in j.parts:
				_files[part] = j.parts[part].file


static func mesh(name: String) -> Mesh:
	if _meshes.has(name):
		return _meshes[name]
	_load_index()
	var m: Mesh = null
	var bits := name.split("/")
	if bits.size() == 2 and _files.has(bits[0]):
		var scene: PackedScene = load(_files[bits[0]])
		if scene:
			var root := scene.instantiate()
			var node := root.find_child(bits[1], true, false)
			if node is MeshInstance3D:
				m = (node as MeshInstance3D).mesh
			elif node:
				for c in node.find_children("*", "MeshInstance3D", true, false):
					m = (c as MeshInstance3D).mesh
					break
			root.free()
	if m == null:
		push_warning("kit mesh not found: " + name)
	_meshes[name] = m
	return m


## All (or the listed) nodes of one kit part merged into a single mesh, each node placed by
## `xforms[node]` (default identity). For props drawn as one MultiMesh (lamps, trees, posts).
## Cached by `key` (default the part name).
static func merged(part: String, xforms := {}, only: Array = [], key := "") -> Mesh:
	if key == "":
		key = part
	if _merged.has(key):
		return _merged[key]
	_load_index()
	var out: ArrayMesh = null
	if _files.has(part):
		var scene: PackedScene = load(_files[part])
		if scene:
			var root := scene.instantiate()
			var st := SurfaceTool.new()
			var any := false
			for mi in root.find_children("*", "MeshInstance3D", true, false):
				var nm := String(mi.name)
				if not only.is_empty() and not only.has(nm):
					continue
				var m: Mesh = (mi as MeshInstance3D).mesh
				var x: Transform3D = xforms.get(nm, Transform3D.IDENTITY)
				for si in m.get_surface_count():
					st.append_from(m, si, x)
					any = true
			if any:
				out = st.commit()
			root.free()
	if out == null:
		push_warning("kit part not found: " + part)
	_merged[key] = out
	return out


## Loads every kit model once (call at start-up), so the first tile that uses a part doesn't stall
## the main thread. Returns the time taken in ms.
static func warm() -> float:
	var t0 := Time.get_ticks_usec()
	_load_index()
	var seen := {}
	for part in _files:
		var f: String = _files[part]
		if not seen.has(f):
			seen[f] = load(f)
	_warm_refs = seen.values()
	return (Time.get_ticks_usec() - t0) / 1000.0
