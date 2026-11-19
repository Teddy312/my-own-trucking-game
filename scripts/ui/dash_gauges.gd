class_name DashGauges
extends Control
## Speedometer, rev counter, gear, fuel, warning lamps and indicator arrows, drawn in 2D.
## "hud" style for the outside cameras (bottom right), "cab" style rendered into the
## instrument cluster in the cab (via a SubViewport).

var truck: Truck
var cab_style := false
var speed_limit := 0             # km/h for trucks on the current road (0 = unknown)
var active := true               # false = not on screen (cab cluster outside the cab)

const SPEED_MAX := 125.0
const RPM_MAX := 2500.0
const AMBER := Color(1.0, 0.68, 0.15)
const RED := Color(0.95, 0.25, 0.2)
const GREEN := Color(0.35, 0.9, 0.45)


func _process(_delta: float) -> void:
	if active and is_visible_in_tree():
		queue_redraw()


func _draw() -> void:
	if truck == null:
		return
	var font := ThemeDB.fallback_font
	var w := size.x
	var h := size.y
	if cab_style:
		draw_rect(Rect2(Vector2.ZERO, size), Color(0.03, 0.03, 0.035))
	else:
		_rounded(Rect2(Vector2.ZERO, size), Color(0.05, 0.06, 0.08, 0.72), 14.0)
	var dt := truck.drivetrain
	var r := minf(h * 0.40, w * 0.19)
	var c1 := Vector2(w * 0.22, h * 0.50)
	var c2 := Vector2(w * 0.78, h * 0.50)
	var white := Color(0.93, 0.94, 0.95)
	# speedometer
	_dial(c1, r, absf(truck.speed_kmh), SPEED_MAX, 20.0, 10.0, "km/h", font, white,
		float(speed_limit) if speed_limit > 0 else -1.0)
	# rev counter (green band = economy)
	_dial(c2, r, dt.rpm, RPM_MAX, 500.0, 250.0, "x1000 rpm", font, white, -1.0, 1000.0, 1500.0)
	# gear + mode in the middle
	var g := dt.gear_label()
	if dt.mode == Drivetrain.Mode.AUTOMATED and dt.gear > 0:
		g = "A" + g
	var cx := w * 0.5
	_text_c(font, Vector2(cx, h * 0.38), g, int(h * 0.20), white)
	_text_c(font, Vector2(cx, h * 0.53), "%d km/h" % roundi(absf(truck.speed_kmh)), int(h * 0.09), Color(white, 0.85))
	# fuel bar
	var fw := w * 0.20
	var fr := Rect2(cx - fw / 2.0, h * 0.62, fw, h * 0.05)
	var frac := truck.fuel / Truck.FUEL_CAPACITY
	draw_rect(fr, Color(1, 1, 1, 0.15))
	draw_rect(Rect2(fr.position, Vector2(fr.size.x * frac, fr.size.y)), AMBER if frac < 0.15 else white)
	_text_c(font, Vector2(cx, h * 0.76), "fuel %d L" % roundi(truck.fuel), int(h * 0.065), Color(white, 0.7))
	# indicator arrows
	var ay := h * 0.12
	var on := truck.blink_on
	_arrow(Vector2(cx - w * 0.06, ay), -1.0, h * 0.06, GREEN if on and (truck.indicator == 1 or truck.indicator == 2) else Color(1, 1, 1, 0.12))
	_arrow(Vector2(cx + w * 0.06, ay), 1.0, h * 0.06, GREEN if on and (truck.indicator == -1 or truck.indicator == 2) else Color(1, 1, 1, 0.12))
	# warning lamps
	var lamps := []
	if not dt.running:
		lamps.append(["ENGINE", RED])
	if truck.handbrake_on:
		lamps.append(["(P)", RED])
	if frac < 0.15:
		lamps.append(["FUEL", AMBER])
	if truck.damage.total() > 0.3:
		lamps.append(["DAMAGE", AMBER])
	if truck.limiter_on:
		lamps.append(["LIM %d" % roundi(truck.speed_limit_kmh), GREEN])
	if not dt.uses_auto_clutch() and truck.clutch_input > 0.1:
		lamps.append(["CLUTCH", Color(0.6, 0.8, 1.0)])
	lamps = lamps.slice(0, 4)
	var lw := w * 0.115
	var lx := cx - (lamps.size() * lw) / 2.0
	for l in lamps:
		var lr := Rect2(lx + 2, h * 0.84, lw - 4, h * 0.11)
		_rounded(lr, Color(l[1], 0.22), 4.0)
		_text_c(font, lr.get_center() + Vector2(0, h * 0.028), l[0], int(h * 0.058), l[1])
		lx += lw


func _dial(c: Vector2, r: float, v: float, vmax: float, major: float, minor: float, unit: String,
		font: Font, col: Color, limit := -1.0, band0 := -1.0, band1 := -1.0) -> void:
	var a0 := deg_to_rad(135.0)
	var span := deg_to_rad(270.0)
	var ang := func(x: float) -> float: return a0 + span * clampf(x / vmax, 0.0, 1.0)
	draw_arc(c, r, a0, a0 + span, 48, Color(col, 0.25), 2.0, true)
	if band0 >= 0.0:
		draw_arc(c, r - 4.0, ang.call(band0), ang.call(band1), 16, Color(GREEN, 0.7), 5.0, true)
	if limit > 0.0:
		draw_arc(c, r - 4.0, ang.call(limit), ang.call(limit + 2.5), 4, RED, 7.0, true)
	var x := 0.0
	while x <= vmax + 0.01:
		var a: float = ang.call(x)
		var d := Vector2(cos(a), sin(a))
		var is_major := is_zero_approx(fmod(x, major))
		draw_line(c + d * (r - (10.0 if is_major else 5.0)), c + d * r, col, 2.0 if is_major else 1.0, true)
		if is_major:
			var lbl := str(roundi(x)) if vmax < 1000.0 else str(roundi(x / 100.0) / 10.0).trim_suffix(".0")
			_text_c(font, c + d * (r - 22.0) + Vector2(0, 5), lbl, int(r * 0.15), Color(col, 0.8))
		x += minor
	var a: float = ang.call(v)
	draw_line(c, c + Vector2(cos(a), sin(a)) * (r - 6.0), Color(1.0, 0.35, 0.2), 3.0, true)
	draw_circle(c, 5.0, Color(0.2, 0.2, 0.22))
	_text_c(font, c + Vector2(0, r * 0.62), unit, int(r * 0.13), Color(col, 0.6))


func _arrow(p: Vector2, dir: float, s: float, col: Color) -> void:
	var pts := PackedVector2Array([p + Vector2(dir * s, 0), p + Vector2(0, -s * 0.7), p + Vector2(0, -s * 0.3),
		p + Vector2(-dir * s * 0.8, -s * 0.3), p + Vector2(-dir * s * 0.8, s * 0.3), p + Vector2(0, s * 0.3),
		p + Vector2(0, s * 0.7)])
	draw_colored_polygon(pts, col)


func _text_c(font: Font, p: Vector2, t: String, fs: int, col: Color) -> void:
	var tw := font.get_string_size(t, HORIZONTAL_ALIGNMENT_LEFT, -1, fs).x
	draw_string(font, p - Vector2(tw / 2.0, 0), t, HORIZONTAL_ALIGNMENT_LEFT, -1, fs, col)


func _rounded(r: Rect2, col: Color, rad: float) -> void:
	var sb := StyleBoxFlat.new()
	sb.bg_color = col
	sb.set_corner_radius_all(int(rad))
	draw_style_box(sb, r)
