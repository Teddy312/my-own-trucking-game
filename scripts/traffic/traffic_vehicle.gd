class_name TrafficVehicle
extends AnimatableBody3D
## One AI vehicle. Pure state (ref, s, lane, speed) lives in TrafficManager's update; this node
## is its body (kinematic: the player can hit it) and its low-poly look.
## Same conventions as the truck: +Z forward, origin on the road between the axles.

enum Kind { CAR, VAN, RIGID, SEMI }

var kind := Kind.CAR
var length := 4.5
var id := 0                    # stable id (for multiplayer sync later)
# simulation state
var ref := 0                   # edge * 2 + dir
var s := 0.0                   # m along the edge in travel direction
var lane := 0                  # 0 = rightmost lane of its direction
var offset := 0.0              # current lateral offset (m, + = right of the centreline)
var speed := 0.0
var cs: CollisionShape3D
var guard := 0                 # physics ticks with collision off after a jump (spawn, origin shift)
var acc := 0.0                 # m/s², from the last traffic decision               # m/s
var desired_factor := 1.0      # personality: how fast relative to the limit
var next_ref := -1             # = path[0]
var path: Array[int] = []      # refs planned ahead (~200 m), so merges further on are seen in time
var prev_ref := -1              # the edge it came from (merge debugging)
var yielding := false          # waiting to give way at the end of this edge
var waiting := 0.0             # seconds standing still
var gap_time := 1.4            # s, desired time gap (IDM T)


static func dims(k: Kind) -> Vector3:
	match k:
		Kind.VAN:
			return Vector3(2.0, 2.4, 5.6)
		Kind.RIGID:
			return Vector3(2.5, 3.5, 9.5)
		Kind.SEMI:
			return Vector3(2.55, 4.0, 16.5)
	return Vector3(1.8, 1.45, 4.5)


func setup(k: Kind, colour: Color, vid: int) -> void:
	kind = k
	id = vid
	length = dims(k).z
	name = "Traffic_%d" % vid
	sync_to_physics = false
	var d := dims(k)
	cs = CollisionShape3D.new()
	var bs := BoxShape3D.new()
	bs.size = Vector3(d.x, d.y - 0.35, d.z)
	cs.shape = bs
	cs.position = Vector3(0, 0.35 + (d.y - 0.35) / 2.0, 0)
	add_child(cs)
	add_child(_model(k, colour))


static func _model(k: Kind, c: Color) -> MeshInstance3D:
	var m := LowPoly.new()
	var dark := Color(0.08, 0.08, 0.09)
	var glass := Color(0.12, 0.17, 0.22)
	var d := dims(k)
	var hl := d.z / 2.0
	match k:
		Kind.CAR:
			m.box(Vector3(0, 0.62, 0), Vector3(1.8, 0.62, 4.5), c)
			m.box(Vector3(0, 1.15, -0.25), Vector3(1.6, 0.5, 2.3), glass)
			m.box(Vector3(0, 1.42, -0.3), Vector3(1.55, 0.06, 2.0), c)
		Kind.VAN:
			m.box(Vector3(0, 1.3, -0.4), Vector3(2.0, 2.0, 4.6), c)
			m.box(Vector3(0, 0.85, 2.0), Vector3(1.95, 1.0, 1.3), c)
			m.box(Vector3(0, 1.75, 2.05), Vector3(1.85, 0.6, 1.0), glass)
		Kind.RIGID:
			m.box(Vector3(0, 1.85, 3.6), Vector3(2.45, 2.4, 2.1), c)
			m.box(Vector3(0, 2.4, 4.66), Vector3(2.2, 0.8, 0.02), glass)
			m.box(Vector3(0, 2.1, -1.1), Vector3(2.5, 2.8, 7.0), Color(0.88, 0.88, 0.86))
			m.box(Vector3(0, 0.8, 0), Vector3(1.0, 0.3, 9.0), dark)
		Kind.SEMI:
			m.box(Vector3(0, 2.0, 6.9), Vector3(2.5, 2.7, 2.3), c)
			m.box(Vector3(0, 2.6, 8.06), Vector3(2.2, 0.9, 0.02), glass)
			m.box(Vector3(0, 0.9, 5.5), Vector3(1.1, 0.35, 5.0), dark)
			m.box(Vector3(0, 2.7, -1.4), Vector3(2.55, 2.7, 13.6), Color(0.9, 0.9, 0.88).lerp(c, 0.25))
			m.box(Vector3(0, 1.2, -1.4), Vector3(1.1, 0.3, 13.0), dark)
	# wheels as dark blocks + red tail lights
	var wz := [hl - 0.9, -hl + 0.9] if k != Kind.SEMI else [hl - 1.2, hl - 4.0, -hl + 2.6, -hl + 1.3]
	for z in wz:
		for sx in [1.0, -1.0]:
			m.box(Vector3(sx * (d.x / 2.0 - 0.15), 0.38, z), Vector3(0.3, 0.76, 0.76), dark)
	for sx in [1.0, -1.0]:
		m.box(Vector3(sx * (d.x / 2.0 - 0.25), 0.9, -hl - 0.01), Vector3(0.3, 0.15, 0.04), Color(0.8, 0.05, 0.05))
	var mi := m.instance("Body")
	mi.material_override = LowPoly.material()
	return mi
