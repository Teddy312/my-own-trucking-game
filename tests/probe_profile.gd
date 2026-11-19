extends Node
## Road surface profile by raycasts: -- <e,n,heading_deg> <back_m> [ahead_m]
## Prints the surface height every metre along the line and flags steps.
var main: Node3D
var f := 0
func _ready() -> void:
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
func _physics_process(_d: float) -> void:
	f += 1
	var a := OS.get_cmdline_user_args()
	var v := a[0].split(",")
	var e := float(v[0]); var n := float(v[1]); var hd := deg_to_rad(float(v[2]))
	var back := float(a[1]); var ahead := float(a[2]) if a.size() > 2 else 50.0
	var map: MapStreamer = main.map
	if f == 3:
		map.recentre(e, n)
		main.truck.global_position = map.grid_to_local(e, n, 200.0)
		main.truck.freeze = true
		map.load_around_now()
	if f != 10:
		return
	var space := main.get_world_3d().direct_space_state
	var prev := NAN
	var prev2 := NAN
	var s := -back
	var out := []
	while s <= ahead:
		var pe := e + sin(hd) * s
		var pn := n + cos(hd) * s
		var p := map.grid_to_local(pe, pn, 150.0)
		var q := PhysicsRayQueryParameters3D.create(p, p + Vector3.DOWN * 250.0)
		q.exclude = [main.truck.get_rid()]
		var r := space.intersect_ray(q)
		var h: float = r.position.y if r else NAN
		var hits := ""
		var ex := [main.truck.get_rid()]
		var rr := r
		for k in 3:
			if not rr:
				break
			hits += " %.2f(%s/%s#%d)" % [rr.position.y, (rr.collider as Node).get_parent().name if rr.collider else "?", (rr.collider as Node).name if rr.collider else "?", rr.shape]
			ex.append(rr.rid)
			q.exclude = ex
			rr = space.intersect_ray(q)
		var flag := ""
		if not is_nan(prev) and not is_nan(prev2):
			var curv := h - 2.0 * prev + prev2
			if absf(curv) > 0.05:
				flag = "  <-- 2nd diff %.2f" % curv
		if flag != "" or int(s) % 10 == 0:
			out.append("%7.1f  E %.1f N %.1f  h %.3f%s   hits%s" % [s, pe, pn, h, flag, hits])
		prev2 = prev
		prev = h
		s += 1.0
	print("\n".join(out))
	get_tree().quit()
