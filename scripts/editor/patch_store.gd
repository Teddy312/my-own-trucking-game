class_name PatchStore
extends RefCounted
## data/map_patches.json for the map editor: load, change, undo / redo, save on every change.
## Format: tools/map/patches.py (way patches keyed by OSM way id as a string, "terrain", "remove", "ignore").

signal changed

static var path := "res://data/map_patches.json"     # tests point it elsewhere
const UNDO_MAX := 200

var data := {}
var _undo: Array[String] = []
var _redo: Array[String] = []


func _init() -> void:
	load_file()


func load_file() -> void:
	data = {}
	if FileAccess.file_exists(path):
		var j: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
		if j is Dictionary:
			data = j
	for k in ["ways", "terrain", "remove", "ignore"]:
		if not data.has(k):
			data[k] = {} if k == "ways" else []
	if not data.has("about"):
		data["about"] = "Hand fixes applied on every map build (tools/map/patches.py explains the fields)."


func can_write() -> bool:
	var f := FileAccess.open(path, FileAccess.READ_WRITE)
	if f == null:
		return false
	f.close()
	return true


## Call before a change: the state it can go back to.
func begin() -> void:
	_undo.append(JSON.stringify(data))
	if _undo.size() > UNDO_MAX:
		_undo.pop_front()
	_redo.clear()


## Call after a change.
func commit() -> void:
	_clean()
	save()
	changed.emit()


func undo() -> bool:
	if _undo.is_empty():
		return false
	_redo.append(JSON.stringify(data))
	data = JSON.parse_string(_undo.pop_back())
	save()
	changed.emit()
	return true


func redo() -> bool:
	if _redo.is_empty():
		return false
	_undo.append(JSON.stringify(data))
	data = JSON.parse_string(_redo.pop_back())
	save()
	changed.emit()
	return true


func save() -> void:
	var f := FileAccess.open(path, FileAccess.WRITE)
	if f == null:
		push_warning("PatchStore: can't write %s (only from the Godot editor)" % path)
		return
	f.store_string(JSON.stringify(data, "  ", true) + "\n")
	f.close()


func way(w: int, create := false) -> Dictionary:
	var ways: Dictionary = data["ways"]
	var k := str(w)
	if not ways.has(k):
		if not create:
			return {}
		ways[k] = {}
	return ways[k]


func has_way(w: int) -> bool:
	return (data["ways"] as Dictionary).has(str(w))


## Empty way entries and empty lists go (a file with only real changes stays readable).
func _clean() -> void:
	var ways: Dictionary = data["ways"]
	for k in ways.keys():
		var p: Dictionary = ways[k]
		for f in p.keys():
			var v: Variant = p[f]
			if v == null or (v is Array and (v as Array).is_empty()) or (v is Dictionary and (v as Dictionary).is_empty()):
				p.erase(f)
		if p.is_empty() or (p.size() == 1 and p.has("note")):
			ways.erase(k)


static func r2(v: float) -> float:
	return snappedf(v, 0.01)


# --- per patch type -------------------------------------------------------------

## Height points [[s, h], ...] of a way, sorted by s.
func heights(w: int) -> Array:
	var a: Array = way(w).get("heights", [])
	a.sort_custom(func(p, q) -> bool: return float(p[0]) < float(q[0]))
	return a


func set_heights(w: int, pts: Array) -> void:
	var p := way(w, true)
	pts.sort_custom(func(a, b) -> bool: return float(a[0]) < float(b[0]))
	p["heights"] = pts.map(func(q) -> Array: return [r2(q[0]), r2(q[1])])


func kinds(w: int) -> Array:
	return way(w).get("kind", [])


## A stretch [s0, s1] gets a kind ("bridge" / "ground" / "tunnel"; "" clears): stretches it overlaps are cut.
func set_kind(w: int, a: float, b: float, kind: String) -> void:
	var p := way(w, true)
	var out: Array = []
	for k: Array in p.get("kind", []):
		var k0 := float(k[0])
		var k1 := float(k[1])
		if k1 <= a or k0 >= b:
			out.append(k)
			continue
		if k0 < a:
			out.append([r2(k0), r2(a), k[2]])
		if k1 > b:
			out.append([r2(b), r2(k1), k[2]])
	if kind != "":
		out.append([r2(a), r2(b), kind])
	out.sort_custom(func(p_, q) -> bool: return float(p_[0]) < float(q[0]))
	p["kind"] = out


func moves(w: int) -> Array:
	var a: Array = way(w).get("move", [])
	a.sort_custom(func(p, q) -> bool: return float(p[0]) < float(q[0]))
	return a


func set_moves(w: int, pts: Array) -> void:
	var p := way(w, true)
	pts.sort_custom(func(a, b) -> bool: return float(a[0]) < float(b[0]))
	p["move"] = pts.map(func(q) -> Array: return [r2(q[0]), r2(q[1])])


## Offset (m to the left) of the move patch at way-s.
func move_at(w: int, sv: float, length: float) -> float:
	var pts := moves(w)
	if pts.is_empty():
		return 0.0
	var f0 := float(pts[0][0])
	var f1 := float(pts[-1][0])
	if sv < f0 - 1e-6 and f0 > 0.5 or sv > f1 + 1e-6 and f1 < length - 0.5:
		return 0.0
	if sv <= f0:
		return float(pts[0][1])
	if sv >= f1:
		return float(pts[-1][1])
	for j in range(1, pts.size()):
		if float(pts[j][0]) >= sv:
			var a: Array = pts[j - 1]
			var b: Array = pts[j]
			return lerpf(float(a[1]), float(b[1]), (sv - float(a[0])) / maxf(float(b[0]) - float(a[0]), 1e-9))
	return 0.0


func set_value(w: int, key: String, v: Variant) -> void:
	var p := way(w, true)
	if v == null:
		p.erase(key)
	else:
		p[key] = v


func set_tag(w: int, tag: String, v: Variant) -> void:
	var p := way(w, true)
	var t: Dictionary = p.get("tags", {})
	t[tag] = v
	p["tags"] = t


func clear_way(w: int) -> void:
	(data["ways"] as Dictionary).erase(str(w))


func add_terrain(e: float, n: float, r: float, blend: float, mode: String, v: float) -> void:
	var t := {"e": snappedf(e, 0.1), "n": snappedf(n, 0.1), "r": r2(r), "blend": r2(blend)}
	if mode == "flatten":
		t["h"] = r2(v)
	else:
		t["dh"] = r2(v if mode == "raise" else -absf(v))
	(data["terrain"] as Array).append(t)


func add_remove(kind: String, e: float, n: float, r: float, id := -1) -> void:
	var t := {"kind": kind}
	if id >= 0:
		t["id"] = id
		t["e"] = snappedf(e, 0.1)          # kept for display (the generator uses the id)
		t["n"] = snappedf(n, 0.1)
		t["r"] = 0.01
	else:
		t["e"] = snappedf(e, 0.1)
		t["n"] = snappedf(n, 0.1)
		t["r"] = r2(r)
	(data["remove"] as Array).append(t)


## Terrain / removal entries within r of (e, n): [[list name, index], ...].
func spots_near(e: float, n: float, r: float) -> Array:
	var out: Array = []
	for key in ["terrain", "remove"]:
		var a: Array = data[key]
		for k in a.size():
			var t: Dictionary = a[k]
			if t.has("e") and Vector2(float(t["e"]) - e, float(t["n"]) - n).length() <= r + float(t.get("r", 0.0)):
				out.append([key, k])
	return out


func remove_spot(key: String, k: int) -> void:
	(data[key] as Array).remove_at(k)
