class_name EditData
extends RefCounted
## The map editor's view of the map: map_data/<map>.edit (tools/map/editdata.py writes it in the export
## stage). Every road piece with its OSM way id, class, the generator's centre line with heights and
## ground profile, and the buildings with their OSM ids. Coordinates: metres east / north of (base_e,
## base_n), heights m NAP (the same base as the road graph).

const CELL := 250.0
const CLASSES := ["motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary",
	"secondary_link", "tertiary", "tertiary_link", "unclassified", "residential", "living_street",
	"service", "road", "busway", "track", "cycleway", "footway", "path", "pedestrian", "steps",
	"bridleway", "construction", "other"]
const F_ONEWAY := 1
const F_BRIDGE := 2
const F_TUNNEL := 4
const F_ROUNDABOUT := 8
const F_PATCHED := 16

var ok := false
var path := ""
var base_e := 0.0
var base_n := 0.0
var names: Array = []
var n_roads := 0
var way_id := PackedInt64Array()
var cls := PackedByteArray()
var flags := PackedByteArray()
var layer := PackedByteArray()      # signed (i8): use layer_of()
var lanes := PackedByteArray()
var width := PackedFloat32Array()
var s0 := PackedFloat32Array()
var first := PackedInt32Array()
var count := PackedInt32Array()
var name_ix := PackedInt32Array()
var x := PackedInt32Array()          # cm: use xf() / yf() / hf() / gf() for metres
var y := PackedInt32Array()
var h := PackedInt32Array()
var g := PackedInt32Array()
var bx0 := PackedFloat32Array()
var by0 := PackedFloat32Array()
var bx1 := PackedFloat32Array()
var by1 := PackedFloat32Array()
var s := PackedFloat32Array()
var built := PackedByteArray()
var b_id := PackedInt64Array()
var b_x := PackedFloat32Array()
var b_y := PackedFloat32Array()
var b_r := PackedFloat32Array()
var b_h := PackedFloat32Array()

var _cells := {}                    # Vector2i -> Array[int] road pieces
var _bcells := {}                   # Vector2i -> Array[int] buildings
var _by_way := {}                   # OSM id -> Array[int] pieces (ordered by s0)


static func load_for(map_dir: String, map_name: String) -> EditData:
	var d := EditData.new()
	d.path = map_dir.path_join(map_name + ".edit")
	d._load()
	return d


func _load() -> void:
	if not FileAccess.file_exists(path):
		return
	var raw := FileAccess.get_file_as_bytes(path)
	if raw.size() < 8:
		return
	var buf := raw.decompress_dynamic(-1, FileAccess.COMPRESSION_GZIP)
	if buf.size() < 40 or buf.slice(0, 4).get_string_from_ascii() != "NLED":
		push_warning("EditData: %s is not an editor data file" % path)
		return
	var o := 4
	var _ver := buf.decode_u32(o); o += 4
	base_e = buf.decode_double(o); o += 8
	base_n = buf.decode_double(o); o += 8
	n_roads = buf.decode_u32(o); o += 4
	var npt := buf.decode_u32(o); o += 4
	var nbl := buf.decode_u32(o); o += 4
	var nlen := buf.decode_u32(o); o += 4
	var nj: Variant = JSON.parse_string(buf.slice(o, o + nlen).get_string_from_utf8())
	names = nj if nj is Array else []
	o += nlen
	var r := n_roads
	way_id = buf.slice(o, o + r * 8).to_int64_array(); o += r * 8
	cls = buf.slice(o, o + r); o += r
	flags = buf.slice(o, o + r); o += r
	layer = buf.slice(o, o + r); o += r
	lanes = buf.slice(o, o + r); o += r
	width = buf.slice(o, o + r * 4).to_float32_array(); o += r * 4
	s0 = buf.slice(o, o + r * 4).to_float32_array(); o += r * 4
	first = buf.slice(o, o + r * 4).to_int32_array(); o += r * 4
	count = buf.slice(o, o + r * 4).to_int32_array(); o += r * 4
	name_ix = buf.slice(o, o + r * 4).to_int32_array(); o += r * 4
	bx0 = buf.slice(o, o + r * 4).to_float32_array(); o += r * 4
	by0 = buf.slice(o, o + r * 4).to_float32_array(); o += r * 4
	bx1 = buf.slice(o, o + r * 4).to_float32_array(); o += r * 4
	by1 = buf.slice(o, o + r * 4).to_float32_array(); o += r * 4
	x = buf.slice(o, o + npt * 4).to_int32_array(); o += npt * 4
	y = buf.slice(o, o + npt * 4).to_int32_array(); o += npt * 4
	h = buf.slice(o, o + npt * 4).to_int32_array(); o += npt * 4
	g = buf.slice(o, o + npt * 4).to_int32_array(); o += npt * 4
	s = buf.slice(o, o + npt * 4).to_float32_array(); o += npt * 4
	built = buf.slice(o, o + npt); o += npt
	b_id = buf.slice(o, o + nbl * 8).to_int64_array(); o += nbl * 8
	b_x = buf.slice(o, o + nbl * 4).to_float32_array(); o += nbl * 4
	b_y = buf.slice(o, o + nbl * 4).to_float32_array(); o += nbl * 4
	b_r = buf.slice(o, o + nbl * 4).to_float32_array(); o += nbl * 4
	b_h = buf.slice(o, o + nbl * 4).to_float32_array(); o += nbl * 4
	_index()
	ok = true


func xf(j: int) -> float:
	return x[j] * 0.01


func yf(j: int) -> float:
	return y[j] * 0.01


func hf(j: int) -> float:
	return h[j] * 0.01


func gf(j: int) -> float:
	return g[j] * 0.01


func _index() -> void:
	for i in n_roads:
		var c0 := Vector2i(floori(bx0[i] / CELL), floori(by0[i] / CELL))
		var c1 := Vector2i(floori(bx1[i] / CELL), floori(by1[i] / CELL))
		for cy in range(c0.y, c1.y + 1):
			for cx in range(c0.x, c1.x + 1):
				var k := Vector2i(cx, cy)
				if not _cells.has(k):
					_cells[k] = []
				(_cells[k] as Array).append(i)
		var w := way_id[i]
		if not _by_way.has(w):
			_by_way[w] = []
		(_by_way[w] as Array).append(i)
	for w in _by_way:
		(_by_way[w] as Array).sort_custom(func(a: int, b: int) -> bool: return s0[a] < s0[b])
	for k in b_id.size():
		var c := Vector2i(floori(b_x[k] / CELL), floori(b_y[k] / CELL))
		if not _bcells.has(c):
			_bcells[c] = []
		(_bcells[c] as Array).append(k)


func layer_of(i: int) -> int:
	var v := layer[i]
	return v - 256 if v > 127 else v


func class_name_of(i: int) -> String:
	return CLASSES[mini(cls[i], CLASSES.size() - 1)]


func name_of(i: int) -> String:
	var k := name_ix[i]
	return str(names[k]) if k >= 0 and k < names.size() else ""


func pieces_of(w: int) -> Array:
	return _by_way.get(w, [])


## Road pieces whose cells lie within r of (px, py).
func roads_near(px: float, py: float, r: float) -> Array:
	var out := {}
	var c0 := Vector2i(floori((px - r) / CELL), floori((py - r) / CELL))
	var c1 := Vector2i(floori((px + r) / CELL), floori((py + r) / CELL))
	for cy in range(c0.y, c1.y + 1):
		for cx in range(c0.x, c1.x + 1):
			for i: int in _cells.get(Vector2i(cx, cy), []):
				out[i] = true
	return out.keys()


func buildings_near(px: float, py: float, r: float) -> Array:
	var out: Array = []
	var c0 := Vector2i(floori((px - r) / CELL), floori((py - r) / CELL))
	var c1 := Vector2i(floori((px + r) / CELL), floori((py + r) / CELL))
	for cy in range(c0.y, c1.y + 1):
		for cx in range(c0.x, c1.x + 1):
			out.append_array(_bcells.get(Vector2i(cx, cy), []))
	return out


## Nearest point on road piece i to (px, py): [distance, s along the piece, x, y, h, segment index].
func nearest_on(i: int, px: float, py: float) -> Array:
	var p0 := first[i]
	var best := [INF, 0.0, 0.0, 0.0, 0.0, 0]
	var q := Vector2(px, py)
	for j in count[i] - 1:
		var a := Vector2(xf(p0 + j), yf(p0 + j))
		var b := Vector2(xf(p0 + j + 1), yf(p0 + j + 1))
		var ab := b - a
		var t := clampf((q - a).dot(ab) / maxf(ab.length_squared(), 1e-9), 0.0, 1.0)
		var c := a + ab * t
		var d := c.distance_to(q)
		if d < best[0]:
			best = [d, lerpf(s[p0 + j], s[p0 + j + 1], t), c.x, c.y, lerpf(hf(p0 + j), hf(p0 + j + 1), t), j]
	return best


## The road piece nearest to (px, py) within r (prefers higher roads when two lie on top of each other
## and want_h is given): [piece, distance, s, x, y, h] or [] when none.
func pick(px: float, py: float, r: float, want_h := NAN, skip_slow := false) -> Array:
	var best: Array = []
	var bd := INF
	for i: int in roads_near(px, py, r):
		if skip_slow and cls[i] >= 16:
			continue
		var n := nearest_on(i, px, py)
		var d: float = n[0]
		if d > r:
			continue
		if not is_nan(want_h):
			d += absf(float(n[4]) - want_h) * 0.5
		if d < bd:
			bd = d
			best = [i, n[0], n[1], n[2], n[3], n[4]]
	return best


## Point at s along piece i: [x, y, h, unit tangent x, y].
func at_s(i: int, sv: float) -> Array:
	var p0 := first[i]
	var n := count[i]
	if n < 2:
		return [xf(p0), yf(p0), hf(p0), 1.0, 0.0]
	var j := 0
	while j < n - 2 and s[p0 + j + 1] < sv:
		j += 1
	var a := p0 + j
	var L := maxf(s[a + 1] - s[a], 1e-6)
	var t := clampf((sv - s[a]) / L, 0.0, 1.0)
	var tx := xf(a + 1) - xf(a)
	var ty := yf(a + 1) - yf(a)
	var tl := maxf(sqrt(tx * tx + ty * ty), 1e-9)
	return [lerpf(xf(a), xf(a + 1), t), lerpf(yf(a), yf(a + 1), t), lerpf(hf(a), hf(a + 1), t), tx / tl, ty / tl]


func piece_length(i: int) -> float:
	return s[first[i] + count[i] - 1] if count[i] > 0 else 0.0


## The building at (px, py): the nearest centroid whose half size covers the point, or -1.
func building_at(px: float, py: float) -> int:
	var best := -1
	var bd := INF
	for k: int in buildings_near(px, py, 80.0):
		var d := Vector2(b_x[k] - px, b_y[k] - py).length()
		if d <= b_r[k] + 1.0 and d < bd:
			bd = d
			best = k
	return best
