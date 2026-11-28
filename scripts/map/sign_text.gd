class_name SignText
extends RefCounted
## Real text on signs, panels and matrix boards (tile section 12, MatrixBoards).
## Each character is turned into flat triangles once (Godot TextMesh with the Barlow Semi Condensed font,
## SIL OFL, assets/fonts/) and cached in "cap height" units: baseline at y 0, the top of a capital at
## y 1, pen position at x 0. A string is then laid out from the cached glyphs + advances (+ kerning).
## Text faces look towards local -Z (like the kit sign faces) and read towards local -X.
## Glyphs are made on the main thread (TextMesh); laying out cached glyphs is plain array work.

const FONTS := ["res://assets/fonts/BarlowSemiCondensed-SemiBold.ttf",
	"res://assets/fonts/BarlowSemiCondensed-Bold.ttf"]
const SIZE := 64
const PIX := 0.01

const ALIGN_CENTRE := 0
const ALIGN_LEFT := 1       # anchor = start of the text (the reader's left)
const ALIGN_RIGHT := 2      # anchor = end of the text
const BOLD := 1

static var _fonts: Array = []
static var _glyphs := {}    # "<bold><char>" -> [PackedVector2Array triangles, advance]
static var _cap := [0.0, 0.0]
static var _base := [0.0, 0.0]
static var _mat: StandardMaterial3D
static var _lit: StandardMaterial3D


static func _font(bold: int) -> Font:
	if _fonts.is_empty():
		for p in FONTS:
			var f: Font = load(p) if ResourceLoader.exists(p) else null
			if f == null:
				f = ThemeDB.fallback_font
			_fonts.append(f)
		for b in 2:
			var h := _raw(_fonts[b], "H")
			var lo := INF
			var hi := -INF
			for v in h:
				lo = minf(lo, v.y)
				hi = maxf(hi, v.y)
			if hi <= lo:
				lo = 0.0
				hi = 0.7
			_base[b] = lo
			_cap[b] = hi - lo
	return _fonts[bold]


## Triangles (x, y in TextMesh metres) of one string.
static func _raw(font: Font, s: String) -> PackedVector2Array:
	var tm := TextMesh.new()
	tm.font = font
	tm.font_size = SIZE
	tm.pixel_size = PIX
	tm.depth = 0.0
	tm.curve_step = 1.0
	tm.horizontal_alignment = HORIZONTAL_ALIGNMENT_LEFT
	tm.vertical_alignment = VERTICAL_ALIGNMENT_TOP
	tm.text = s
	var out := PackedVector2Array()
	var arr := tm.get_mesh_arrays()
	if arr.is_empty() or arr[Mesh.ARRAY_VERTEX] == null:
		return out
	var v: PackedVector3Array = arr[Mesh.ARRAY_VERTEX]
	var n: PackedVector3Array = arr[Mesh.ARRAY_NORMAL] if arr[Mesh.ARRAY_NORMAL] != null else PackedVector3Array()
	var idx: PackedInt32Array = arr[Mesh.ARRAY_INDEX] if arr[Mesh.ARRAY_INDEX] != null else PackedInt32Array()
	if idx.is_empty():
		idx.resize(v.size())
		for i in v.size():
			idx[i] = i
	for i in range(0, idx.size() - 2, 3):
		# front faces only (depth 0 may still emit a back side on some versions)
		if n.size() == v.size() and n[idx[i]].z < 0.0:
			continue
		for k in 3:
			var p := v[idx[i + k]]
			out.append(Vector2(p.x, p.y))
	return out


## [triangles in cap units, advance in cap units] of one character.
static func glyph(ch: String, bold := 0) -> Array:
	var key := str(bold) + ch
	if _glyphs.has(key):
		return _glyphs[key]
	var f := _font(bold)
	var c: float = _cap[bold]
	var b0: float = _base[bold]
	var adv: float = f.get_char_size(ch.unicode_at(0), SIZE).x * PIX / c
	var tris := PackedVector2Array()
	if ch != " ":
		var raw := _raw(f, ch)
		# TextMesh puts the pen at x 0 for left alignment; the baseline is where the "H" bottom is.
		tris.resize(raw.size())
		for i in raw.size():
			tris[i] = Vector2(raw[i].x / c, (raw[i].y - b0) / c)
	var g := [tris, adv]
	_glyphs[key] = g
	return g


## Width of a string in cap units.
static func width(s: String, bold := 0) -> float:
	var w := 0.0
	for i in s.length():
		var g: Array = glyph(s[i], bold)
		w += float(g[1])
	return w


## Appends `s` to v / nrm / col. xf: text frame (origin = anchor on the baseline, faces -Z, reads -X).
static func add(v: PackedVector3Array, nrm: PackedVector3Array, col: PackedColorArray, s: String,
		xf: Transform3D, cap: float, colour: Color, align := ALIGN_CENTRE, max_w := 0.0, bold := 0) -> void:
	if s.is_empty():
		return
	var w := width(s, bold)
	var sx := cap
	if max_w > 0.0 and w * cap > max_w:
		sx = max_w / w        # condense horizontally to fit the panel
	var u := -w * 0.5
	if align == ALIGN_LEFT:
		u = 0.0
	elif align == ALIGN_RIGHT:
		u = -w
	var n := (xf.basis * Vector3(0, 0, -1)).normalized()
	for i in s.length():
		var g: Array = glyph(s[i], bold)
		var tris: PackedVector2Array = g[0]
		for k in range(0, tris.size() - 2, 3):
			var a := xf * Vector3(-(u + tris[k].x) * sx, tris[k].y * cap, 0.0)
			var b := xf * Vector3(-(u + tris[k + 1].x) * sx, tris[k + 1].y * cap, 0.0)
			var c := xf * Vector3(-(u + tris[k + 2].x) * sx, tris[k + 2].y * cap, 0.0)
			tri(v, nrm, col, a, b, c, n, colour)
		u += float(g[1])


## One triangle facing n (Godot's front faces wind clockwise as seen from the viewer).
static func tri(v: PackedVector3Array, nrm: PackedVector3Array, col: PackedColorArray, a: Vector3, b: Vector3,
		c: Vector3, n: Vector3, colour: Color) -> void:
	if (b - a).cross(c - a).dot(n) > 0.0:
		v.append_array([a, c, b])
	else:
		v.append_array([a, b, c])
	nrm.append_array([n, n, n])
	col.append_array([colour, colour, colour])


## Meshes for tile section 12 rows, one per `cell` m square of the tile (small bounds, so a visibility
## range works per neighbourhood instead of per tile).
static func tile_meshes(t: Dictionary, cell: float) -> Array:
	var d: PackedFloat32Array = t.data
	var st: int = t.stride
	var by := {}
	for i in range(0, d.size() - st + 1, st):
		var key := Vector2i(int(floor(d[i + 1] / cell)), int(floor(d[i + 2] / cell)))
		if not by.has(key):
			by[key] = PackedFloat32Array()
		var part: PackedFloat32Array = by[key]
		part.append_array(d.slice(i, i + st))
		by[key] = part
	var out := []
	for key in by:
		var m := tile_mesh({"strings": t.strings, "stride": st, "data": by[key]})
		if m:
			out.append(m)
	return out


## Mesh for tile section 12 rows (see TileBuilder._texts).
static func tile_mesh(t: Dictionary) -> ArrayMesh:
	var strs: PackedStringArray = t.strings
	var d: PackedFloat32Array = t.data
	var st: int = t.stride
	var v := PackedVector3Array()
	var nrm := PackedVector3Array()
	var col := PackedColorArray()
	for i in range(0, d.size() - st + 1, st):
		var si := int(d[i])
		if si < 0 or si >= strs.size():
			continue
		var c := int(d[i + 7])
		var xf := Transform3D(Basis(Vector3.UP, d[i + 4]), Vector3(d[i + 1], d[i + 3], d[i + 2]))
		add(v, nrm, col, strs[si], xf, d[i + 5], Color8((c >> 16) & 255, (c >> 8) & 255, c & 255),
			int(d[i + 8]), d[i + 6], int(d[i + 9]) & BOLD)
	if v.is_empty():
		return null
	var arr := []
	arr.resize(Mesh.ARRAY_MAX)
	arr[Mesh.ARRAY_VERTEX] = v
	arr[Mesh.ARRAY_NORMAL] = nrm
	arr[Mesh.ARRAY_COLOR] = col
	var m := ArrayMesh.new()
	m.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arr)
	return m


## Sign text material: vertex colour, a little self-lit so white letters read like retroreflective film.
static func material() -> StandardMaterial3D:
	if _mat == null:
		_mat = StandardMaterial3D.new()
		_mat.vertex_color_use_as_albedo = true
		_mat.vertex_color_is_srgb = true
		_mat.roughness = 0.8
		_mat.emission_enabled = true
		_mat.emission = Color(0.12, 0.12, 0.12)
		_mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	return _mat


## Matrix board LEDs: unshaded vertex colour.
static func lit_material() -> StandardMaterial3D:
	if _lit == null:
		_lit = StandardMaterial3D.new()
		_lit.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
		_lit.vertex_color_use_as_albedo = true
		_lit.vertex_color_is_srgb = true
		_lit.cull_mode = BaseMaterial3D.CULL_DISABLED
	return _lit
