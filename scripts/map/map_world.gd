class_name MapWorld
extends Node3D
## The real map: sky + tile streamer + spawn point from the map manifest.

const MAP_DIR := "res://map_data"
const DEFAULT_MAP := "rotterdam_a15"
## The map to load: DEFAULT_MAP, or "map=<name>" on the command line (tools/map/test_map.bat sweeps
## map_data/rotterdam_a15_bgt this way without replacing the normal map).
static var current := ""


static func map_name() -> String:
	if current == "":
		current = DEFAULT_MAP
		# map_data/use_map.txt with a map name in it (e.g. rotterdam_a15_bgt): play that map instead
		var pick := MAP_DIR.path_join("use_map.txt")
		if FileAccess.file_exists(pick):
			var nm := FileAccess.get_file_as_string(pick).strip_edges()
			if nm != "" and FileAccess.file_exists(MAP_DIR.path_join(nm + ".json")):
				current = nm
				print("Map: %s (map_data/use_map.txt)" % nm)
		for a in OS.get_cmdline_user_args():
			if a.begins_with("map="):
				current = a.substr(4)
	return current

var pack: MapPack
var streamer: MapStreamer
var roads: RoadGraph


static func manifest_path(name := "") -> String:
	return MAP_DIR.path_join((name if name != "" else map_name()) + ".json")


static func available(name := "") -> bool:
	return FileAccess.file_exists(manifest_path(name))


func _init(map_pack: MapPack) -> void:
	pack = map_pack
	name = "MapWorld"


func _ready() -> void:
	SkyEnv.create(self)
	streamer = MapStreamer.new(pack)
	var sp: Dictionary = pack.manifest.spawn
	streamer.set_origin(float(sp.e), float(sp.n))
	add_child(streamer)
	if pack.manifest.has("roads"):
		var t0 := Time.get_ticks_msec()
		roads = RoadGraph.load_file(MAP_DIR.path_join(pack.manifest.roads))
		if roads:
			print("Road graph: %d junctions, %d roads (%d ms)" % [roads.node_count, roads.edge_count, Time.get_ticks_msec() - t0])


## Spawn on the road from the manifest; heading is a compass bearing (0 = north, 90 = east).
func spawn_transform() -> Transform3D:
	var sp: Dictionary = pack.manifest.spawn
	var b := deg_to_rad(float(sp.heading_deg))
	var dir := Vector3(sin(b), 0.0, -cos(b))
	return Transform3D(Basis.looking_at(-dir, Vector3.UP), streamer.grid_to_local(float(sp.e), float(sp.n), float(sp.get("h", 0.0)) + 0.6))
