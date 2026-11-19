extends Node
## Player settings (autoload "Settings"). Defaults live in res://data/default_settings.json;
## the player's choices are saved to user://settings.json. Other code reads Settings.data
## and listens to `changed`.

signal changed

const DEFAULTS := "res://data/default_settings.json"
const PATH := "user://settings.json"

var data: Dictionary = {}


func _enter_tree() -> void:
	data = _read(DEFAULTS)
	var user := _read(PATH)
	_merge(data, user)


func get_value(key: String, fallback: Variant = null) -> Variant:
	return data.get(key, fallback)


func set_value(key: String, value: Variant, save_now := true) -> void:
	data[key] = value
	if save_now:
		save()
	changed.emit()


## Wheel/pedal/shifter bindings live under "wheel".
func wheel() -> Dictionary:
	if not data.has("wheel") or not (data.wheel is Dictionary):
		data.wheel = {}
	return data.wheel


func save() -> void:
	var f := FileAccess.open(PATH, FileAccess.WRITE)
	if f:
		f.store_string(JSON.stringify(data, "  "))


static func _read(path: String) -> Dictionary:
	if not FileAccess.file_exists(path):
		return {}
	var d = JSON.parse_string(FileAccess.get_file_as_string(path))
	return d if d is Dictionary else {}


static func _merge(into: Dictionary, src: Dictionary) -> void:
	for k in src:
		if into.has(k) and into[k] is Dictionary and src[k] is Dictionary:
			_merge(into[k], src[k])
		else:
			into[k] = src[k]
