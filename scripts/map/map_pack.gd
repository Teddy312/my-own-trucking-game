class_name MapPack
extends RefCounted
## Reads tiles from a .nlmap pack built by tools/map/build_map.py.
## Thread-safe: tile reads are serialised with a mutex.

var manifest: Dictionary
var tile_size := 1000.0
var _file: FileAccess
var _index := {}          # Vector2i -> [offset, compressed_len, raw_len]
var _mutex := Mutex.new()


static func open(manifest_path: String) -> MapPack:
	var text := FileAccess.get_file_as_string(manifest_path)
	if text.is_empty():
		return null
	var m = JSON.parse_string(text)
	if not (m is Dictionary):
		push_error("Bad map manifest: " + manifest_path)
		return null
	var p := MapPack.new()
	p.manifest = m
	p.tile_size = float(m.get("tile_size", 1000.0))
	var pack_path := manifest_path.get_base_dir().path_join(m.pack)
	p._file = FileAccess.open(pack_path, FileAccess.READ)
	if p._file == null:
		push_error("Cannot open map pack: " + pack_path)
		return null
	if p._file.get_buffer(4).get_string_from_ascii() != "NLMP":
		push_error("Not a map pack: " + pack_path)
		return null
	var _version := p._file.get_32()
	var count := p._file.get_32()
	var idx := p._file.get_buffer(count * 24)
	for i in count:
		var o := i * 24
		var tx := idx.decode_s32(o)
		var ty := idx.decode_s32(o + 4)
		p._index[Vector2i(tx, ty)] = [idx.decode_u64(o + 8), idx.decode_u32(o + 16), idx.decode_u32(o + 20)]
	return p


func tiles() -> Array:
	return _index.keys()


## Let go of the pack file (the map editor's spot rebuild replaces it; Windows locks open files).
func close() -> void:
	_mutex.lock()
	_file = null
	_index.clear()
	_mutex.unlock()


func has_tile(t: Vector2i) -> bool:
	return _index.has(t)


func tile_count() -> int:
	return _index.size()


## Raw (decompressed) tile blob, or empty if the tile isn't in the pack.
func read_tile(t: Vector2i) -> PackedByteArray:
	_mutex.lock()
	var e = _index.get(t)
	if e == null or _file == null:
		_mutex.unlock()
		return PackedByteArray()
	_file.seek(e[0])
	var comp := _file.get_buffer(e[1])
	_mutex.unlock()
	return comp.decompress(e[2], FileAccess.COMPRESSION_DEFLATE)
