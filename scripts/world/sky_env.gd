class_name SkyEnv
extends RefCounted
## Shared Dutch sky, sun and fog.


static func create(parent: Node, fog_begin := 700.0, fog_end := 2300.0) -> DirectionalLight3D:
	var sky_mat := ProceduralSkyMaterial.new()
	sky_mat.sky_top_color = Color(0.30, 0.50, 0.82)
	sky_mat.sky_horizon_color = Color(0.74, 0.82, 0.90)
	sky_mat.ground_horizon_color = Color(0.74, 0.82, 0.90)
	sky_mat.ground_bottom_color = Color(0.35, 0.42, 0.35)
	var sky := Sky.new()
	sky.sky_material = sky_mat

	var env := Environment.new()
	env.background_mode = Environment.BG_SKY
	env.sky = sky
	env.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
	env.ambient_light_energy = 0.9
	env.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	env.fog_enabled = true
	env.fog_mode = Environment.FOG_MODE_DEPTH
	env.fog_light_color = Color(0.74, 0.82, 0.90)
	env.fog_density = 1.0
	env.fog_depth_begin = fog_begin
	env.fog_depth_end = fog_end
	env.fog_depth_curve = 1.6
	env.fog_aerial_perspective = 0.5
	env.fog_sky_affect = 0.0
	env.ssao_enabled = true

	var we := WorldEnvironment.new()
	we.environment = env
	parent.add_child(we)

	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-42.0, 35.0, 0.0)
	sun.light_energy = 1.25
	sun.light_color = Color(1.0, 0.97, 0.90)
	sun.shadow_enabled = true
	sun.directional_shadow_max_distance = 300.0
	parent.add_child(sun)
	return sun
