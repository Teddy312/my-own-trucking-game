class_name DebugRuler
extends CanvasLayer
## Ctrl+U: debug ruler for checking scale (work order 0c). Shows the road under the truck from the
## road graph (paved width, lane count and width, the truck's distance to the right road edge and to
## the centre line) and lays a white measuring bar with a tick every metre across the road 12 m in
## front of the cab, plus the truck's own width (2.55 m) for comparison. Dutch motorway lane lines
## are 3 m dash / 9 m gap: another quick scale check while driving.

const AHEAD := 12.0

var main: Node
var _card: PanelContainer
var _label: RichTextLabel
var _bar: MeshInstance3D
var _mesh: ImmediateMesh
var _t := 0.0


func _ready() -> void:
	layer = 14
	_card = PanelContainer.new()
	_card.theme = UiTheme.get_theme()
	_card.set_anchors_preset(Control.PRESET_TOP_LEFT)
	_card.offset_left = 16.0
	_card.offset_top = 120.0
	_card.offset_right = 360.0
	_label = RichTextLabel.new()
	_label.bbcode_enabled = true
	_label.fit_content = true
	_label.scroll_active = false
	_label.add_theme_font_size_override("normal_font_size", 16)
	_card.add_child(_label)
	_card.visible = false
	add_child(_card)
	_mesh = ImmediateMesh.new()
	_bar = MeshInstance3D.new()
	_bar.mesh = _mesh
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.vertex_color_use_as_albedo = true
	mat.no_depth_test = true
	_bar.material_override = mat
	_bar.visible = false


func _input(event: InputEvent) -> void:
	if event is InputEventKey and event.pressed and not event.echo:
		var k := event as InputEventKey
		if k.physical_keycode == KEY_U and k.ctrl_pressed:
			get_viewport().set_input_as_handled()
			toggle()


func toggle() -> void:
	_card.visible = not _card.visible
	if _bar.get_parent() == null and main != null:
		main.add_child(_bar)
	_bar.visible = _card.visible
	_t = 0.0


func _process(delta: float) -> void:
	if not _card.visible or main == null:
		return
	_t -= delta
	if _t > 0.0:
		return
	_t = 0.15
	var truck: Truck = main.truck
	var graph: RoadGraph = main.nav.graph if main.nav != null else null
	var streamer: MapStreamer = main.map
	if truck == null:
		return
	var lines: Array[String] = ["[b]Ruler[/b]  [color=#aaaaaa](Ctrl+U)[/color]",
		"truck: 2.55 m wide, %.1f km/h" % truck.speed_kmh]
	var right_edge := NAN
	var road_w := 0.0
	if graph != null and streamer != null:
		var g := streamer.local_to_grid_precise(truck.global_position)
		var x: float = g[0] - graph.base_e
		var y: float = g[1] - graph.base_n
		var fw := truck.global_basis.z
		var hd := Vector2(fw.x, -fw.z).normalized()
		var hit := graph.nearest(x, y, truck.global_position.y - streamer.grid_to_local(g[0], g[1], 0.0).y, hd, 30.0)
		if not hit.is_empty():
			var e: int = hit.edge
			road_w = graph.width_of(e)
			var lanes: int = graph.e_lanes[e]
			var lw := graph.lane_width_of(e)
			var oneway := graph.e_flags[e] & RoadGraph.ONEWAY != 0
			# signed lateral offset of the truck from the centre line (+ = right of travel)
			var sh := graph.shape(hit.ref)
			var best := INF
			var lat := 0.0
			for k in range(1, sh.size()):
				var a := Vector2(sh[k - 1].x, sh[k - 1].y)
				var b := Vector2(sh[k].x, sh[k].y)
				var ab := b - a
				var t := clampf((Vector2(x, y) - a).dot(ab) / maxf(ab.length_squared(), 1e-6), 0.0, 1.0)
				var q := a + ab * t
				var d := q.distance_to(Vector2(x, y))
				if d < best:
					best = d
					var dir := ab.normalized()
					lat = (Vector2(x, y) - q).dot(Vector2(dir.y, -dir.x))
			var name := graph.name_of(e)
			lines.append("road: %s (%s%s)" % [name if name != "" else "-", graph.cls_of(e), ", one-way" if oneway else ""])
			if road_w > 0.0:
				lines.append("paved width %.1f m, %d lane%s of %.2f m" % [road_w, lanes, "" if lanes == 1 else "s", lw])
				right_edge = road_w * 0.5 - lat - 1.275
				lines.append("truck's right side to road edge: [b]%.2f m[/b]" % right_edge)
			else:
				lines.append("%d lane%s (rebuild the map for widths)" % [lanes, "" if lanes == 1 else "s"])
			lines.append("off the centre line: %.2f m %s" % [absf(lat), "right" if lat >= 0.0 else "left"])
	_label.text = "\n".join(lines)
	_draw_bar(truck, maxf(road_w, 8.0))


## A bar across the road in front of the cab: ticks every metre, longer every 5 m, and two red
## marks showing the truck's width (2.55 m) at its own lateral position.
func _draw_bar(truck: Truck, width: float) -> void:
	_mesh.clear_surfaces()
	var b := truck.global_basis
	var fwd := Vector3(b.z.x, 0.0, b.z.z).normalized()
	var left := Vector3(fwd.z, 0.0, -fwd.x)
	var o := truck.global_position + fwd * (Truck.FRONT_AXLE_Z + AHEAD)
	var space := truck.get_world_3d().direct_space_state
	var half := width * 0.5 + 2.0
	_mesh.surface_begin(Mesh.PRIMITIVE_LINES)
	var steps := int(ceil(half))
	for i in range(-steps, steps + 1):
		var p := _ground(space, o + left * float(i))
		var tick := 0.6 if i % 5 == 0 else 0.25
		var c := Color(1, 1, 1) if i != 0 else Color(1, 0.6, 0.1)
		_mesh.surface_set_color(c)
		_mesh.surface_add_vertex(p + Vector3.UP * 0.05)
		_mesh.surface_set_color(c)
		_mesh.surface_add_vertex(p + Vector3.UP * (0.05 + tick))
		if i < steps:
			var q := _ground(space, o + left * float(i + 1))
			_mesh.surface_set_color(Color(1, 1, 1))
			_mesh.surface_add_vertex(p + Vector3.UP * 0.05)
			_mesh.surface_set_color(Color(1, 1, 1))
			_mesh.surface_add_vertex(q + Vector3.UP * 0.05)
	for sx in [-1.275, 1.275]:
		var p := _ground(space, o + left * sx)
		_mesh.surface_set_color(Color(1, 0.15, 0.1))
		_mesh.surface_add_vertex(p + Vector3.UP * 0.05)
		_mesh.surface_set_color(Color(1, 0.15, 0.1))
		_mesh.surface_add_vertex(p + Vector3.UP * 1.0)
	_mesh.surface_end()


func _ground(space: PhysicsDirectSpaceState3D, p: Vector3) -> Vector3:
	var q := PhysicsRayQueryParameters3D.create(p + Vector3.UP * 4.0, p + Vector3.DOWN * 6.0)
	q.collision_mask = 1
	var hit := space.intersect_ray(q)
	return hit.position if not hit.is_empty() else p
