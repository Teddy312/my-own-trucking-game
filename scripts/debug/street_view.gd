class_name StreetView
extends RefCounted
## "Open in Street View" (Jessie's idea, brainstorm 12 Dec 2026): opens the real place in the user's browser
## to compare it with the game. Only public map URLs are opened with OS.shell_open; nothing from Google or
## Mapillary is loaded into or stored by the game (that would not be allowed).
##
##   Ctrl+G        Street View at the truck (or the map screen's centre), facing the way the camera looks
##   Ctrl+Shift+G  aerial photo of the same spot
##   map screen    click the map -> "Street View here" / "Aerial photo here"
##   B reports     report.md lists all three links (Street View, aerial, Mapillary)
##
## Developer builds only (OS.is_debug_build(): the editor and debug exports).
## Street View has no panorama on every spot (inside big interchanges, port areas); Google then shows
## the nearest one, or the map.

const STREET_VIEW := "streetview"
const AERIAL := "aerial"
const MAPILLARY := "mapillary"


static func enabled() -> bool:
	return OS.is_debug_build()


## Links for grid E / N. heading = compass bearing ON THE GRID (as the game measures it: 0 = -Z);
## it is turned to true north here. pitch: degrees above the horizon. fov: horizontal, degrees.
static func urls(e: float, n: float, heading_grid := 0.0, pitch := 0.0, fov := 90.0) -> Dictionary:
	var ll := GeoGrid.to_lat_lon(e, n)
	var lat := "%.7f" % float(ll[0])
	var lon := "%.7f" % float(ll[1])
	var hd := GeoGrid.true_bearing(e, n, heading_grid)
	return {
		STREET_VIEW: "https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=%s,%s&heading=%.0f&pitch=%.0f&fov=%.0f"
			% [lat, lon, hd, clampf(pitch, -90.0, 90.0), clampf(fov, 10.0, 100.0)],
		AERIAL: "https://www.google.com/maps/@%s,%s,120m/data=!3m1!1e3" % [lat, lon],
		MAPILLARY: "https://www.mapillary.com/app/?lat=%s&lng=%s&z=18" % [lat, lon],
		"lat": float(ll[0]), "lon": float(ll[1]), "heading_true": hd,
	}


## Grid bearing (0 = north = -Z), pitch and horizontal fov of a camera, for urls().
## Chase / top cameras look down at the truck; the pitch is limited so the panorama looks along the road.
static func camera_view(cam: Camera3D) -> Dictionary:
	if cam == null:
		return {"heading": 0.0, "pitch": 0.0, "fov": 90.0}
	var f := -cam.global_basis.z
	var flat := Vector2(f.x, f.z)
	var heading := 0.0
	if flat.length() > 1e-4:
		heading = fposmod(rad_to_deg(atan2(f.x, -f.z)), 360.0)
	else:
		var up := cam.global_basis.y          # looking straight down: the top of the screen is "ahead"
		heading = fposmod(rad_to_deg(atan2(up.x, -up.z)), 360.0)
	var pitch := clampf(rad_to_deg(asin(clampf(f.y, -1.0, 1.0))), -15.0, 30.0)
	var fov := 90.0
	var vp := cam.get_viewport()
	if vp:
		var size := vp.get_visible_rect().size
		if size.y > 0.0:
			var aspect := size.x / size.y
			fov = rad_to_deg(2.0 * atan(tan(deg_to_rad(cam.fov) / 2.0) * aspect))
	return {"heading": heading, "pitch": pitch, "fov": fov}


## Opens one of the links in the browser. Returns the URL (empty when not opened).
static func open(kind: String, e: float, n: float, heading_grid := 0.0, pitch := 0.0, fov := 90.0) -> String:
	var url: String = urls(e, n, heading_grid, pitch, fov).get(kind, "")
	if url != "":
		OS.shell_open(url)
		print("Opened ", kind, ": ", url)
	return url
