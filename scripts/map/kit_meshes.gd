class_name KitMeshes
extends RefCounted
## Meshes of kit part nodes ("part/Node", e.g. "pier_hammerhead/Shaft") for the map's tile section 11,
## looked up in data/infra_kit.json (and later kits) -> glb file -> child node. Loaded once, cached.
## Thread-safe enough for the main thread only (the streamer builds MultiMeshes there).

const KIT_FILES := ["res://data/infra_kit.json"]

static var _files := {}      # part -> res:// glb path
static var _meshes := {}     # "part/Node" -> Mesh (null when missing)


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
