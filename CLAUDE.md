# Low Poly Trucking NL — notes for Claude

ETS2-style trucking game, low-poly, 1:1 Netherlands. Godot 4.7.2 (Forward+, Jolt), GDScript.
Architecture and roadmap: see README.md.

## The user's machine (Windows)
- Project checkout: `F:\My own trucking game\Game\my-own-trucking-game` (GitHub Desktop clone of this repo)
- Godot: `F:\My own trucking game\Engine (Godot)\Godot_v4.7.2-stable_win64.exe`
- Blender 5.3 (bundled Python 3.13): `F:\My own trucking game\Blender`
- Raw map data goes in `F:\My own trucking game\data\`
- The user pulls with GitHub Desktop. Always push finished work to `main` and say "Pull in GitHub Desktop".

## Scope changes (check every session)
Jessie keeps brainstorming in a separate chat in this claude.ai Project and on the whiteboard artifact
c15a0f87-dd10-48f9-a36a-5613b0cf2aa1 (db collections `board/meta` + `elements/eNN`; green = done, white = to do).
At the start of a session and before starting the next work-order item: db_list `elements`, look for docs with
updatedAt newer than the last check below, and search the project's chats (recent_chats / conversation_search
"brainstorm") for new decisions. Fold changes into the work order in the project doc
`claude/architecture-and-setup.md`, tell Jessie what changed, then update the date here.
Last check: 2026-12-12 15:50 UTC (new doc `claude/brainstorm-decisions.md` = the brainstorm's log for the build chat, read it
first: junction lanes are bad at EVERY junction type (order of attention: motorway exits + roundabouts, signalised
city junctions, big interchanges); markings wanted: lane arrows, guide lines, WEAR by how busy the road is (a level
per road in the rulebook); map editor phase 1 also needs "remove a wall / pillar / building" as a patch type, mouse +
a few shortcuts, never the answer to a recurring error; skeleton = motorways + N-roads + plain building blocks;
second region = rest of the Randstad (The Hague - Delft - Westland, then corridors to Utrecht); real Dutch money
amounts in a dated data file; brand names a mix; REMIND Jessie when map editor phase 1 is done: consider a
coordinated project (coordinator chat + threads, max two, one on the generator). Earlier, brainstorm 12 Dec: `claude/junction-lanes-plan.md` = AGREED, next after the
height calculation and BEFORE the map editor: one lane model (lane objects with boundaries + links, fitted to the
BGT pavement) that markings, AI traffic and the GPS all read; step 1 = continuity checks to measure, steps 2-3 Fable.
Also `claude/national-skeleton-plan.md` (after region builds) and `claude/map-screen.md`. Not decided: real data for
buildings (3D BAG / BAG). Height calculation is on by default; waiting for Jessie's test_map.bat trial).

## Coordinated project (2026-12-12)
Jessie is moving this work to a coordinated project (coordinator chat + threads). Setup, rules and the project
instructions: project doc `claude/coordinated-project.md`. Rules: at most two threads, only ONE touches the generator
(tools/map, data/road_rules.json, data/map_patches.json); generator threads run on Jessie's PC (the map data lives
there), game threads in the cloud; threads merge their own work into main after tests and say "Pull in GitHub Desktop".

## Bug reports
The user presses B in-game (not F8: the Godot editor uses F7-F9 to pause/stop the game). Reports land in
`F:\My own trucking game\Game\my-own-trucking-game\bug_reports\<YYYY-MM-DD_HH-MM-SS>\` (git-ignored):
- `report.md`: description, category, git version, truck state, camera, perf, system, errors with backtraces
- `screenshot.png`, `state.json` (exact truck state; Shift+B in-game replays the newest one),
  `telemetry.csv` (last 60 s at 10 Hz: pos, speed, gear, rpm, inputs, steer, up_y, fps), `log.txt`

When the user reports a bug:
1. Use device_list_dir on the bug_reports folder and stage the newest report folder's files.
2. Read report.md + screenshot first, then telemetry/log as needed.
3. Check the report's git version against HEAD (the bug may already be fixed).
4. Reproduce headless where possible (tests/ has drive_test, bug_report_test). For physics bugs
   use state.json to spawn the truck at the same position/velocity.
5. Fix, run the tests, commit, push, and tell the user to pull. They can retest the same spot with Shift+B.

## Testing in the cloud workspace
- Godot Linux binary: /home/claude/tools/Godot_v4.7.2-stable_linux.x86_64 (re-download from GitHub releases if missing)
- Headless: `godot --headless --path . --fixed-fps 60 res://tests/drive_test.tscn -- --test-world`
  and `res://tests/map_drive_test.tscn` (needs map_data/ copied into the repo checkout here)
- Route autopilot: `res://tests/route_drive_test.tscn -- <route> [kmh] [seconds]`, routes in tests/data/routes.json
  (botlektunnel, flyover, a15_hartel = 2026-11-18 crash spot at 120 km/h); `gps:<n>` plans a GPS route
  from the spawn to destination n and drives it (gps:2 completes; longer ones still trip the simple
  centreline autopilot at lane splits/gores - it needs lane-level paths, planned with AI traffic).
  view_shot takes an optional 7th argument `nav:<n>` to render the GPS route + panel. `res://tests/view_shot.tscn -- out.png <route> <idx> <yaw> <pitch> <dist>` renders a view.
- Screenshots: xvfb-run + `--rendering-driver vulkan` with lavapipe (`VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.json`,
  apt package mesa-vulkan-drivers). This is slow (around 3 min). `--rendering-driver opengl3` is fast but its colours are off.
- Nodes that must keep running while the game is paused need `process_mode = PROCESS_MODE_ALWAYS`.

## Map pipeline
- The user builds the map on their PC: `tools/map/build_map.bat` (Blender's Python; installs shapely, pyproj,
  scipy, tifffile, imagecodecs into data\pylib once) writes map_data\rotterdam_a15.* straight into the checkout. Extra
  arguments are passed through (e.g. `--jobs 6`). Workers: main process prepares the region (~5 GB, ~4 min)
  and hands each spawned worker one tile's data (Builder.make_job -> TileJob); --jobs 0 = auto (cores - 2,
  limited by free RAM). To test a fix here first, build `--only` tiles in the cloud; the user then runs
  the full build. Stage map_data\rotterdam_a15.nlmap (< 400 MB) when cloud tests need the full map.
- Raw: `F:\My own trucking game\data\netherlands-latest.osm.pbf` (1.4 GB, too big to stage; 400 MB limit).
  The user runs `tools/map/extract_rotterdam.bat` (Blender's Python + pyosmium in data\pylib) which writes
  `data\rotterdam_a15.ndjson.gz` (~60 MB). Stage that plus `data\ahn\*.tif` (450 files, stage in batches of 50)
  and build here (needs scipy, tifffile, shapely 2.2, pyproj):
  `python3 tools/map/build_map.py rotterdam_a15.ndjson.gz <out> --ahn <ahn dir> [--routes tests/data/routes.json]`
  `--only tx0,ty0,tx1,ty1`. Cloud data already here: /home/claude/mapwork/{rotterdam_a15.ndjson.gz, ahn,
  official_rotterdam.ndjson.gz, bgt} (pass --official / --bgt / --stages explicitly: the defaults look in the game root).
- Build stages (2026-11-28, tools/map/stages.py, "make testing fast"): region (load + official + BGT + patches, ~1.5 min)
  -> roads (Builder.stage_roads: lines, heights, junctions, swept paths, conform; ~12.5 min in the cloud) -> place
  (Builder.stage_place + company yards; ~8.5 min) -> tiles -> export (road graph, manifest, checks, scoreboard, signals,
  matrix; ~5.5 min). Checkpoints after region (0.17 GB), roads (0.8 GB) and place (only saved when >= 2.5 GB memory is
  free: never in the 7 GB cloud box on the full map) in --stages (default <game root>/data/build_cache/<name>/).
  `--from <stage>` starts there (start at the FIRST stage whose code you changed; the load prints the files changed
  since the checkpoint). `--from export` keeps the existing pack. Module accumulators (rules counts, placement report,
  signage boards, drive space / building stats) travel with the checkpoint. The old --cache is gone.
  Small-area build: `--area e0,n0,e1,n1 | e,n (2 x 2 km) | tiles:tx0,ty0,tx1,ty1` clips the region to the box + 1.5 km
  (whole objects kept) and builds / checks only the tiles inside; output name defaults to rotterdam_a15_area (never
  replaces the full map), spawn = middle of the longest main road in the area. 2 x 2 km: 2 min 20 s from scratch,
  1 min `--from place`; tiles came out byte-identical to the full build's (v19). Use it to try a fix on a spot, then
  run the report tiles / full build for the score. Problems outside the area are dropped from problems.json (rule
  tests still count the whole prepared area). Every build writes <out>/<name>.build.log (all output + code version)
  and <name>.timings.json (seconds + peak memory per stage); on Jessie's PC they sit in map_data\ next to .score.json,
  so after her full build stage map_data\rotterdam_a15.build.log / .score.json / .timings.json instead of asking.
  Packs are written to .tmp and renamed (the game never reads half a pack). build_map runs as the module
  "build_map" (its __main__ block imports itself), so checkpoints unpickle in any script (stages.load).
  --jobs 1 builds through the same make_job -> TileJob path as the workers (building straight from the whole
  Builder gave different triangulations: tiles depended on the worker count; now identical).
  Cloud memory: a full-map `--from place` does NOT fit the 7 GB box (a resumed process sits ~0.5 GB above a fresh
  one: 5.6 vs 5.1 GB after earthworks; killed twice at ~6.3 GB). In the cloud use --area builds (2.2 GB peak) or a
  fresh full build; on Jessie's PC resuming is fine. Verified 2026-11-28: a fresh area build and the chain
  region -> --from place -> --from tiles give byte-identical tiles, .roads, problems, signals and matrix json.
- Testing on Jessie's PC (2026-11-29; Ryzen 7 7700X 16 threads, 32 GB): tools/map/test_map.bat [trial|sweep] [--from X]
  builds the normal map (rotterdam_a15) AND the BGT trial (--name rotterdam_a15_bgt --bgt-roads) via build_map.bat
  (NLMAP_NOPAUSE=1 skips its pauses), lane-sweeps both WHOLE maps with Godot (start /wait, --log-file, `map=<name>
  out=res://map_data/<name>.sweep.json`) and runs tools/map/test_compare.py -> map_data/compare/compare.txt + .json +
  visit_new.json (Ctrl+N tour of problems only the trial has). `trial` = rebuild only the trial, reuse the normal
  sweep; `sweep` = no builds. Log: map_data/test_map.log. After she runs it, stage map_data/compare/compare.json,
  the two .sweep.json and the .build.log files instead of sweeping in the cloud (her PC: whole map, much faster).
  test_compare.py <sweep A> <roads A> <sweep B> <roads B> <out> [labels] also works here; it sorts every problem by
  place from that build's road graph: tunnel, bridge, bridge/tunnel joint (60 m of a structure/ground node),
  junction (40 m of a junction-box node), roundabout, narrow street (two-way < 5.5 m), slip road, plain.
  Game: MapWorld.map_name() = "map=<name>" on the command line, else map_data/use_map.txt (one line, a map name:
  play the trial without replacing the normal map), else rotterdam_a15; the problem browser follows it.
  Lane sweep (2026-11-29): two-way streets narrower than 2 x NARROW_LANE 2.75 m get ONE box on the centre line
  (a truck drives on the middle; one box per half only measured kerbs / house walls) - stats.narrow_centre.
  Counts from before this date are not comparable (report tiles, normal map: 729 -> 525 problems).
  Report tiles with the new rule (v19 normal vs v20 BGT trial, 57 tiles): 525 -> 545 problems, errors 129 -> 141
  (the gap was 729 -> 814 with the old rule: most of it was the sweep's lane model on narrow streets). Errors by
  place normal / trial: bridge-tunnel joint 60 / 63, junction 20 / 16, narrow street 0 / 10, plain 47 / 50.
  New in the trial: 173 (48 errors: joints 23 - steps 11, obstacles 7, no surface 3, headroom 2; plain 13; narrow
  street 8; junction 4); gone: 156 (38 errors). So next for the trial: the joints where a fitted road meets a deck /
  tunnel piece, then narrow streets (surface steps / no surface: pavement narrower than the road graph says).
- First whole-map test_map run (Jessie's PC, 2026-11-29, code fb24a73; 64 min: builds 22 + 23 min, sweeps 9 + 9
  min): normal 1,963 problems / 337 errors (2,728 m) vs BGT trial 2,353 / 418 (3,476 m). Trial worse mainly in
  no_surface errors 35 -> 69 (252 -> 1,052 m), surface_step errors 110 -> 164, narrow warnings 170 -> 329; better in
  headroom / kit / obstacle error length. By place errors normal / trial: bridge-tunnel joints 156 / 183, plain 110 /
  164, narrow streets 11 / 21, junctions 57 / 47. Build checks: marking errors 69 -> 422 (edge lines off the BGT
  pavement: A* 99, S* 79, N* 21 ...; give-way teeth 11 -> 38), swept errors 0 -> 86. Biggest new trial errors:
  RING ~435040,5746660 (secondary, 300 m no surface), A15 421440,5750144 (joint), A16 link 434490,5752280 (graph
  10 m above any surface), 's-Gravelandseweg 423920,5757020 (graph -5 m), A20 438290,5760610.
  Jessie's BGT reports (28 Nov 22:22-22:44 on the cloud v20 trial, 29 Nov 18:28-18:53 on her trial build) are
  sorted in tests/data/bgt_reports.json (sweep errors within 40 m in each map): 22 trial-only (A15 421380-421533
  x 5750150: 7 reports "terrain through road" / bridge not connecting; A16 433433,5758108 wall through road x3;
  A13/A20 422676-422839 x 5755680 x3; Maastunnel 428773 hole; A15 414794-414860 bumpy / terrain; 433838;
  428060 bridge start), 13 in both maps (overpass 424626,5755670; rail in the middle 436985,5754232; Maastunnel /
  Rochussenstraat complex; bike bridge 412368,5752321 too low), 12 "looks fine", 3 the sweep can't see (markings /
  double signals 426502,5750349 and 433285,5757017; terrain drawn above the road but no collision there
  433306,5756938: the sweep only raycasts collision). "Terrain through road" is what she sees most.
- BGT trial round 2 (2026-11-30, Fable 5.2; from the first whole-map run + Jessie's 51 reports). Four spots held
  half of the trial's new error length and ALL had one cause: bgtroads.surfaces gave every unclaimed pavement
  piece (BGT minus all road surfaces) whole to one fitted road it touched anywhere. A 300 m paved median beside the
  A15 took the height of a carriageway 180 m further on, 4 m higher (the unfitted carriageway beside it was then
  drawn climbing onto that strip = "terrain through road" x7); the real pavement of an unfitted road (Boezemweg
  RING, 's-Gravelandseweg, A16 / A4 links) went to a dike road / an embankment link beside it. Now: every piece is
  cut into CELL 5 m cells; candidates = ground roads (fitted or not) whose surface the piece touches; cells are
  handed out cell after cell outwards from each road's own surface (flood, <= REACH 8 m beyond the road's own edge;
  cells reachable from several roads: distance + LEVEL_W 3 x |road height - AHN there|); a cell that would lie
  edge to edge (0.5 m) with ANOTHER road's surface more than LEVEL_GAP 1 m higher / lower is left out (earthworks
  make the bank / wall there); never past a road's own end (> 3 m beyond it: the approach's pavement ran on into
  a tunnel portal, Molenweg); cells no road reaches = B.bgt_spare (asphalt landuse). minimap bgt_loose_strip.
  (1b) Builder._cliffs (build_tile, rulebook earthworks.cliff 0.8 m; NORMAL MAP TOO): roads of one colour are
  drawn as ONE polygon, so where two ground-road surfaces on different levels lie edge to edge (or overlap by a
  thin margin) the triangles ran from deep inside the lower road up to the higher one: a slope across the lower
  road's lanes. Per pair of touching ground polygons, in 4 m cells along the contact, where the two road heights
  differ > cliff: a CLIFF_W 0.25 m strip is cut out of the HIGHER road's cand_polys and drawn as its own layer
  (C_PARAPET); its vertices on the lower road's edge take that road's height, the others the higher road's
  (free points inside the strip: surface.resolve(tol=CLIFF_W + 0.05)), so the step is a near-vertical face at the
  edge. A thin overlap (the 0.6 m margins of two fitted pavements) goes to the lower road, except inside the
  higher road's own lanes (centre line + max half + 0.05): there the LOWER road's surface gives way and the strip
  lies just outside the lanes. Not where the surfaces overlap widely (> 0.8 of the contact band: the surface rule
  decides there). minimap cliff_between_levels (B.keep_cover -> B._last_cover).
  Known gap behind it: bgtroads.Surface dissolves touching BGT polygons, also two pavements on different levels
  with only a wall between them, and fit() then splits that "shared" surface by the nominal half widths (the lower
  road's corridor reaches into the higher road's pavement). Heights are not known yet in fit (it runs in
  _link_roads); the AHN under the two centre lines could tell (next round).
  Other fixes of the session: (2) fade zones (fitted road coming back to the mapped line where it joins an
  unfitted one, r["bgt_keep"]): surface there = BGT pavement + the generator polygon (edge lines sat off the
  pavement: polygon was BGT only while edges were the generator's). (3) lanes stay on the pavement: r["fade"] x
  f2 where the lane block overhangs the real edge by > 0.3 m (min(L, R) < half - 0.3), down to SQUEEZE 0.72, all
  fitted roads (non-main roads get a fade array too); non-main width floor 0.75 x old -> max(2.8, 0.6 x old).
  (4) surface.conform: END_GRADE 0.05 - conformed vertices leave the road's own profile at 5 % at most from a
  held (not conformed) end: a 14 m piece between the Aveling bridge end and a junction had 0.7 m in 3.4 m
  (report 22-34-06 "bridge not connecting"). Applies to the normal map too. (5) r["bgt_shared"] (per vertex the
  parallel road sharing ONE BGT pavement, from the split in fit) -> conform: the smaller road follows the bigger
  one there up to SHARED_DELTA 1.6 m (link beside the A20 1 m lower on one pavement, report 22-38-14 "bumpy").
  Ground roads only (mixed deck roads are not in the ground conform). (6) _earthworks: a probe on a road's
  ground surface no longer counts a building / rail under it as an obstacle (a rail under the new A16 put
  retaining walls between the two branches of a fork: reports "wall through road" x3; normal map too).
  r["bgt_why"] = why a road was not fitted (near a tunnel / tunnel-bridge-layer / valid share / beside the
  pavement). NLMAP_EARTH_DEBUG="e,n,r" prints every earthworks side segment there with its probes.
  RESULT (2 x 2 km area builds + Godot lane sweep, problems / errors; normal = Jessie's whole-map sweep of
  29 Nov cut to the box, trial before = hers too, trial now = final code): A15 Botlek 421440,5750144: 3/0 - 20/11 -
  8/0; A4-A20 Kethelplein 422250,5755750: 19/11 - 41/24 - 11/4; RING Boezemweg 435100,5746650: 18/0 - 54/26 - 27/0;
  A16 south 434500,5752330: 29/11 - 56/27 - 31/8; A16 north 433433,5758108: 8/2 - 16/9 - 8/3; 's-Gravelandseweg
  423950,5757050: 9/1 - 30/14 - 12/1. Sum: normal 86 / 25, trial before 217 / 111, trial now 97 / 16. The NORMAL
  map with the generic fixes (cliffs, END_GRADE, earthworks probe): Kethelplein 19/11 -> 7/4. So the whole-map
  numbers of 29 Nov are outdated for both maps: Jessie runs the full test_map.bat next (not `trial`).
  Marking errors in the A16 south area 5 -> 0. Left in these areas: service / residential warnings (lane box
  grazing buildings at the real kerb, +9 in the RING area), A16 north 433388,5757929 (0.6 m step between
  parallel new-A16 carriageway pieces, mixed deck roads: not in the ground conform), level-separated pavements
  the BGT fit treats as shared (see the gap above), tunnel approaches (unfitted: lanes metres off the real
  trough, A4 link 421761,5755748). Not looked at: Jessie's 3 sweep-invisible reports (double signals / markings
  426502,5750349; overlapping markings 433285,5757017 + terrain drawn above the road 433306,5756938 at the new
  A16, where OSM and BGT disagree by > 5 m: "beside the pavement" roads stay unfitted next to fitted ones).
  Test loop for this: tools/audit/area/ (README there): ab.sh <tag> <e,n> [args] = fresh 2 x 2 km area build
  + lane sweep, cmp.py = that sweep vs Jessie's whole-map sweeps cut to the same box, tr.py = transect of the
  surface rule from the place checkpoint (THE tool for "terrain through road": a sliver owned by a far road),
  pp.py / mk.py / el.py = roads, lane block vs pavement, wall collision at a point.
  The area builds reproduce her whole-map sweep numbers exactly, so 2 x 2 km + cmp.py is a valid test loop.
- Second whole-map test_map run (Jessie's PC, 2026-12-02, code 933e293; builds 23.5 + 26 min, peak 11.5 GB in
  tiles): lane sweep normal 1,847 problems / 300 errors (2,440 m) vs BGT trial 1,946 / 264 (2,016 m) - the trial now
  has FEWER errors (29 Nov: 1,963 / 337 vs 2,353 / 418; the normal map gained from the generic fixes too). Trial
  still worse in warnings 1,547 -> 1,682 (obstacle warns 744 -> 888: residential 133, service 85, living_street 42
  new ones - the lane box grazing buildings / kerbs on narrow real streets; narrow 178 -> 247). Errors by place
  normal / trial: joints 132 / 121, junction 51 / 47, plain 104 / 84, narrow street 12 / 11. Build checks normal ->
  trial: marking errors 79 -> 195, marking warns 69 -> 709 (rule "marking on the pavement" 2,384 -> 3,381: edge /
  centre lines follow the generator's lane block, not the real kerb), swept errors 0 -> 82 / warns 2,186 -> 3,644
  (real BGT corners are tighter than the design semi; swept paving is skipped on bgt_surf roads), joints 2 -> 5,
  give-way teeth facing 31 -> 66, markings at the surface height 439 -> 226 (better). Not switched on by default
  yet: markings that follow the real pavement and truck-drivable corners first.
- BGT trial round 3 (2026-12-02, Opus 5.5; markings + corners from the second run). (1) Edge lines on the real
  pavement: _build_markings, for bgt_surf ground roads, Builder._edge_room(i, nl, nr) measures per vertex the
  distance from the centre line to the edge of road_polys[i] along the normal (only where the nominal edge + 0.2 m
  is off the surface; median of 3 so a one-vertex notch doesn't count) and _edge_in pulls the edge line to
  EDGE_LINE_MARGIN 0.25 m inside it (never outward, never below half the nominal; min filter + gaussian so it bends
  in over a few metres) - main one-way edges (+-h; not the aux-lane edges) and two-way major / rural edges.
  Lane / centre lines unchanged. minimap bgt_narrowing (secondary through a 7 -> 5 m pinch). (2) Junction marks
  (give-way teeth, stop lines) on bgt_surf legs end 0.3 m inside the real kerbs (junctions._room along the mark),
  skipped (report.skip "no room on the real pavement") under 1 m. (3) swept.py: corners between two bgt_surf roads
  are paved out for the design semi when it runs > BGT_PAVE 0.5 m off (was never: real corners kept as-is).
  (4) checks.markings give-way test: quads were cast to float32 (0.5 m steps at northing 5.75 M), so a 0.7 m
  tooth's apex vector came out 0 / 1 m - false "teeth point away" errors on BOTH maps; junction quads are now
  kept in float64 for it; one-way legs are judged only against the traffic direction (a road end moved onto the
  real pavement lies beside the OSM node). Four area builds (k1 425000,5757000, p6, n1, n4; same code before ->
  after): edge lines off the pavement errors 7 -> 1, warnings 57 -> 6; junction marks off the pavement 3 -> 0;
  teeth the wrong way 3 -> 0; swept errors 3 -> 0 (warnings ~ -5 %); lane sweep unchanged.
- BGT ROAD SURFACES ON BY DEFAULT (2026-12-02, after the third whole-map run, code 1fc3644): lane sweep OSM-only
  1,847 problems / 300 errors (2,440 m) vs BGT 1,952 / 265 (2,020 m); build checks OSM -> BGT: marking errors 79 ->
  44, swept errors 0 -> 0, joints 2 -> 5, surface 40 -> 42, slope 12 -> 13; warnings higher (narrow 178 -> 248,
  obstacle 744 -> 890: real narrow town streets, swept 2,186 -> 3,247). build_map: --bgt-roads is the default,
  --no-bgt-roads builds the old OSM-only surfaces. test_map.bat now builds rotterdam_a15 (the game map, BGT) and
  rotterdam_a15_osm (--no-bgt-roads, the baseline) and compares osm vs bgt; `trial` rebuilds only the game map.
  Jessie's PC until her next build: rotterdam_a15 = old OSM map, rotterdam_a15_bgt + use_map.txt = the BGT map.
- BGT round 4: decks and tunnels (2026-12-09, Fable 5.2; plan step 2 "bridge decks + tunnel approaches from the BGT").
  Start: of the 265 sweep errors of the BGT map (2 Dec) 91 (648 m of 2,020 m) lie within 150 m of a tunnel, 89 within
  60 m of a bridge piece. What changed:
  (1) bgtroads.fit per BGT level (relatieve hoogteligging): one Surface per level (-2 .. 3; B.bgt_surf[lvl], "g" = 0),
  so a deck and the road under it never dissolve into one pavement. Bridge / tunnel ways are fitted like ground roads
  (they were skipped). Per vertex the level = where the line lies with a plausible chord (0.45 .. 2.2 x nominal: the
  pavement of a road crossing under / over is cut lengthways), then the road's "home" level, then the tags
  (_level = wanted level). Chords of neighbouring levels that lie edge to edge are joined (skew bridge joints: the
  deck piece ends diagonally). r["bgt_lev"] per vertex; decks / tunnels need STRUCT_VALID 0.85 of their vertices
  measured (their ribbons are drawn from the edges alone). r["bgt_open"] = (left, right) per vertex: the pavement
  carries on to a parallel road there -> no parapet / tunnel wall on that side (_build_elevated); fitted decks get a
  0.15 m kerb strip instead of deck_margin 0.5. Shift continuity is per NODE now (roads carrying straight on, also
  the branches of a fork, leave the node with one shift, by road size; ramps of min(30 m, length)): a deck ribbon shows
  every jog as a notch. surfaces(): a ground road ending at a structure keeps END_ZONE 12 m of its own outline (the
  BGT cuts the pavement at the real, skew joint, metres from the OSM node); pieces of other levels are taken where a
  ground road's line lies on them. Tunnel approaches: APPROACH 250 -> 0 (fitted like any road; city tunnels and
  the Maastunnel gained most), but motorways keep APPROACH_MAIN 800 m (big = motorway + motorway_link only):
  fitting them gave -2 / -3 / -1 errors at A16-N209 / Botlek / Kethelplein but +12 at the Beneluxplein (ceilings and
  wall contacts under the flyovers south of the tunnel, lanes at the trough kerbs) and +2 at the A24. Env
  NLMAP_BGT_APPROACH="a,b" sets both for a trial ("0,0" = fit everything). Lane squeeze: the lanes clear the kerb AS
  MEASURED (r["_braw2"], min filter): smoothing hid a notch after a bay, and in a trough the wall stands at the kerb.
  Deck parapets stand deck_margin 0.5 beyond the LANES (>= 0.15 m beyond the real edge), not 0.5 beyond the edge.
  (2) Deck = BGT deck pavement: Builder._bgt_deck (in _set_rel and finish): a bridge-tagged way is built (ribbon)
  wherever its vertices are on level > 0 pavement; an untagged one with BGT_DECK_AIR 2 m of air. The bare-earth
  model has a hole under a bridge, filled from the embankments, so "air below >= 2 m" failed over the EDGES of the
  road below and the bridge was drawn as a solid embankment across it (A20 over the Churchillweg: obstacle + no
  surface on the road below). _under_decks keeps the terrain under the slab.
  (3) Rail under a bridge: Builder._rail_height = the measured ground ALONG the rail on both sides of the hole
  (self._rail_h, also used by checks.clearance); a deck the surface model saw is never raised > 1.5 m for a rail.
  (A tram line "at +3.6" in an underpass pushed four measured A20 decks 4 m up.)
  (4) Tunnels. (a) A short tunnel-tagged way joined to a tunnel (way split just inside the portal) is part of it
  (was H 0 = an open pit). (b) Builder._tunnel_floors: tunnel floors run between their PORTALS instead of lying
  flat at "lowest ground - 8 m". Portal height = the open road there: 20th percentile of the surface model 4-24 m
  outside the mouth (or its g if lower), or the deck it runs on to. Inside: distance-weighted between the portals
  along the tunnel's graph, <= land above - TUNNEL_COVER 6 m (not at the mouths), <= the old depth on vertices
  under water, grade-limited (lower envelope). tun[i] = dense profile like deck[i]; finish() uses it; a tunnel
  without a portal in the map keeps the flat guess. The clearance rule lowers such a tunnel locally (lower_tunnel:
  a cone along the whole tunnel graph), also under another tunnel (stacked tubes were skipped). Ketheltunnel (A4,
  a land tunnel): was at -3.5 with a 9 m step to the viaduct at its south end; now +2.6 .. +5.5 like the
  measured approaches. (c) Two roads in one tube (bgt_shared) take one floor: surface.conform also for tunnels,
  and shared pavement counts for structures too (equal=True). (d) build_tile: the ground over a tube is
  triangulated on its own (_tunnel_lids: footprint + 0.6 m, 0.3 m clear of open roads; drape_split) and
  _over_tunnels raises everything in the footprint: one 20 m terrain triangle ran from the land over a shallow
  tube down to the open carriageway beside it, through the tube. TUNNEL_MIN_HEAD 4.8 -> 5.0.
  Tools: tools/audit/area/dkplot.py (picture of BGT levels + edges + built parts + sweep crosses: use it first),
  rd.py, tilepeek.py (what the finished tile has at a point), chain2.sh, snap.sh + MAPCODE (freeze the code for a
  chain of area builds while editing; cmp.py lists what is new against the BGT map's whole-map sweep). minimaps (27):
  + bgt_deck, viaduct_over_cutting, tunnel_short_piece, land_tunnel.
  RESULT (16 areas of 2 x 2 km around the worst tunnel / bridge spots, fresh area builds + Godot lane sweep with the
  final code; problems / errors (error m); before = the BGT map's whole-map sweep of 2 Dec cut to the box):
  sum 680 / 178 (1,504 m) -> 516 / 84 (564 m); the OSM-only map there: 665 / 191 (1,660 m). Per area before -> now:
  Kethelplein 12/4 -> 9/2, A15 Botlek east 8/0 -> 7/0, Maastunnel north 83/14 (72 m) -> 68/9 (84 m), A16 north
  9/3 -> 9/4, A16 south 31/8 (176 m) -> 20/1, A20 's-Gravelandseweg 52/12 -> 41/8, A16-N209 25/14 -> 25/14 (116 ->
  92 m), Hartelkruis 25/21 -> 18/12, city centre (Weena, Statentunnel) 156/28 -> 113/5, Botlek A15/A24 13/8 -> 12/9
  (88 -> 44 m), Terbregseplein 16/8 -> 14/5, Maastunnel south 28/11 -> 28/4, Blaak 183/24 -> 127/4, A24/A20 6/6 ->
  5/3, N15 19/9 (180 m) -> 14/2, Beneluxtunnel 14/8 -> 6/2. Whole-map numbers: Jessie's next test_map.bat run.
  REWORK SPOTS (new errors, all 4-8 m): low obstacles at a lane edge on decks / at joints (Botlekweg 417838,5749520;
  A20 433033,5758228; A16 link 433375,5758081 and 430332,5761008; N209 430142,5760783; Horvathweg 425024,5755130;
  Van Haarenlaan 424544,5755327; S112 429572,5755684; S100 430199,5755495; A24 414666,5752319; S103 429403,5751895),
  steps (A20 421918,5756314; A24 414922,5752708; Botlekweg 415024,5752728; Doklaan 429408,5751901), no surface
  (S121 430479,5751000; A24 416760,5754001 + wall 416740,5754005; Neckarweg 412719,5752000). Known limits: low real
  headroom where a street crosses a tunnel mouth (Statentunnel 428649,5755220: 4.1 m measured both ways); motorway
  tunnel approaches still unfitted (Beneluxplein first); deck pavement no road claims (gores, junctions on decks)
  is not drawn; the land beside a shallow tube shows the tube's side without an outer wall.
- Fourth whole-map test_map run (Jessie's PC, 2026-12-11, code a2c3727 = round 4 + GEOS fixes; game map build 26 min,
  peak 11.6 GB): lane sweep OSM-only baseline 1,650 problems / 211 errors (2,016 m) vs BGT game map 1,656 / 157 errors
  (1,012 m). Vs 2 Dec (code 1fc3644): baseline 1,847 / 300 (2,440 m) -> 1,650 / 211, game map 1,952 / 265 (2,020 m)
  -> 1,656 / 157 (1,012 m): error length halved. Game map errors by kind: obstacle 71 (516 m), surface_step 60 (320 m),
  kit 12, no_surface 11, headroom 3. By place: joints 80, plain 49, junction 19, narrow 7. Warnings higher (narrow 160
  -> 203, obstacle 716 -> 804: real narrow town streets). Build checks 2 Dec -> now: marking errors 44 -> 31, surface
  42 -> 31, joints 5 -> 4, BUT clearance 13 -> 38 (baseline 36 too: generic). Nearly all are bridges over RAIL whose
  rail height now comes from Builder._rail_height (measured ground along the rail) and come out ~0-1.5 m below the
  deck (Teugeweg 428383,5759345, Gust Romijnbrug 428220,5751073, Zaagmolenbrug 430426,5756422, Mathenesserbrug
  427307,5754573, Joppepad 423757,5757415 ...) plus S100 / S103 Droogleever Fortuynplein 428840,5753570: NEXT to
  look at (rail on its own embankment / viaduct beside the hole? or the decks that are no longer raised for a rail).
  The sweep can't see rail headroom, so the game map is not worse to drive there. test_map.bat fix: echo lines
  inside if blocks need ^) (the run stopped silently after the build).
- ONE HEIGHT CALCULATION, part 1 (2026-12-12, Fable 5.2; plan step 3; tools/map/heights.py, OFF BY DEFAULT:
  build_map --heights new | old, env NLMAP_HEIGHTS). In _compute_heights right after join_decks("mean") the new
  path calls heights.solve and returns: finish(), the clearance loop, _tunnel_floors, _grade_network and
  _profile_pass are skipped (later passes still run: _blend_merges, surface.conform, _decks_over_roads). One
  least-squares problem over the height of every centre-line vertex: data (ground profile g weight 1 / m; measured
  deck W_DECK 300; hand-set deck 1e5; unmeasured decks and tunnels free), curvature (W_SMOOTH 650, also across the
  joint of two pieces carrying straight on), grade per segment (class design grade, or the smoothed measured
  slope if steeper), clearance at every level crossing (need_min under a measured deck, else need_norm; rail =
  track + need; a tunnel under a path that is solved later = under the path's ground), bounds (tunnel <= land -
  TUNNEL_COVER 6.5 and deep under water, not within MOUTH 25 m of a mouth; unmeasured deck >= its middle; the
  lower road not dug in within 40 m of a crossing: dig_road 0 / dig_slow 2), one height per shared OSM node.
  Two stages: motor roads, then paths with the motor heights fixed at shared vertices. Solver = ADMM (OSQP
  scheme) on a sparse splu factorisation, rho 300 re-balanced every 25 iterations, stop at step < 2e-3 and (rules
  within 4e-3 or >= 150 iterations), MAX_ITER 600. Tried and dropped: penalty active set + IRLS (chatters),
  semismooth Newton (ramps grow one segment per solve). Pre-step: a measured deck too low over what it crosses
  gets a 4 % cone raise in its data. An open road running into a tunnel mouth: within MOUTH_DATA 25 m its target
  only goes down towards the mouth (the land over the tube leaks into g). Debug: NLMAP_HEIGHTS_LOG=<file>,
  NLMAP_HEIGHTS_DBG=1 (/tmp/jx/hdbg.log), /tmp/jx/mmd.py <minimaps> prints every road's h / g / max grade.
  minimaps: 28 of 28 pass with both settings. Six 2 x 2 km areas, Godot lane sweep, old heights (final round-4
  code) -> new, problems / errors (error m): city centre 113/5 (32) -> 97/8 (36), Kethelplein 9/2 (16) -> 9/2 (20),
  Hartelkruis 18/12 (76) -> 12/8 (44), Terbregseplein 14/5 (24) -> 9/0, Beneluxtunnel 6/2 (76) -> 5/0, Maastunnel
  north 68/9 (84) -> 57/8 (60); sum 228 / 35 (308 m) -> 189 / 26 (160 m). Build checks in the city centre area old
  -> new: bump errors 3 -> 0, slope warns 5 -> 0, max-grade rule 12 -> 5, surface = own height 60 -> 41, steps
  between roads 32 -> 11, markings off the pavement 34 -> 21. The area solve takes 16 s (160k + 147k unknowns).
  WORSE with new heights (rework / decide): the Weenatunnel (S100 429242,5755307, signed 3.5 m) and Statentunnel
  north (S113 428616,5755438, signed 3.7 m) now have their REAL low headroom (4.2 m ceiling: the sweep wants
  4.85 m; the old flat guess sat 0.7 m deeper by accident) - the sweep should skip headroom on roads with a signed
  maxheight under 4.5 m, and the GPS must avoid them for trucks. Part 2: Jessie runs tools/map/test_heights.bat
  (builds rotterdam_a15_new with --heights new, sweeps it, test_compare vs the game map -> map_data/
  compare_heights/; `both` rebuilds the game map too, `sweep` = no builds); stage map_data/compare_heights/
  compare.json, rotterdam_a15_new.sweep.json / .build.log / .score.json. Part 3: make it the default, delete the old
  passes, fold conform / _blend_merges into the solve as ties.
- One height calculation, part 2 round 1 (2026-12-12; Jessie's first test_heights run, code 5f6ea95, new map
  build 25 min, solve 137 s on her PC). Whole map, lane sweep old heights -> new: 1,656 -> 1,519 problems, warnings
  1,499 -> 1,344 (11,508 -> 10,428 m), BUT errors 157 -> 175 (1,012 -> 1,208 m; headroom 3 -> 12, steps 60 -> 68,
  obstacles 71 -> 76; joints 80 -> 107, junctions 19 -> 9). Build checks old -> new: clearance errors 38 -> 15, slope
  12 -> 5, surface 31 -> 21, bump 5 -> 3, overlap 9 -> 6, max-grade rule 118 -> 76, steps between roads 171 -> 137;
  joint warns 4 -> 12, bump warns 41 -> 54. Five clusters held most of the new error length; causes + fixes:
  (1) new A16 tunnel 431600-432000 x 5760150-5760400 (116 m): a long tube rides the bound "land - cover" and
  followed every 1 m wave of the land, the two tubes 1 m apart -> for road tunnels > 150 m the land = max of the
  terrain 25 m to both sides, gaussian 40 m along the tube (minimap twin_tubes_rolling_land, new heights only).
  (2) A15 / A16 Ridderkerk 438000,5747800 (72 m, ceilings 3.7-4.0 m): a road under a deck whose ground profile g
  is the deck seen by the surface model; the "not dug in" bound used raw g -> it uses the solve's target (g capped
  at bare earth + 2.5 m, as the old profile pass did). (3) Van Haarenlaan / Horvathweg 424780,5755230 (40 m) and
  A24 Blankenburg 414900,5752700 (88 m): unmeasured decks were held >= ground + H ("6 m per layer": a layer-2
  viaduct at 18 m, its ramps could not come down, 0.4 m steps at the joints = rules not met) -> an unmeasured deck
  that crosses something (B._h_crossed) is only held 1 m above its ground; the clearance rules set its height.
  (4) PAIR rows: the two carriageways (B._opp, within PAIR_DIST 30 m) of one unmeasured structure / tunnel stay
  within PAIR_TOL 0.12 m. Area builds with the final code, problems / errors (m), old heights -> first new ->
  now: A16 tunnel 2/0 -> 12/10 (132) -> 2/0; Blankenburg 12/9 (44) -> 15/11 (116) -> 7/3 (20); Van Haarenlaan
  47/8 (40) -> 36/12 (64) -> 27/4 (16); the six areas of part 1: 228/35 (308) -> 189/26 (160) -> 188/21 (124).
  Whole-map solve in the cloud = the area solve within 0.1 m at Ridderkerk (so areas are a valid loop), but the
  Ridderkerk sweep errors of her run did not show in the area build q3 with the same code: not explained yet.
  Env: NLMAP_HEIGHTS_ITER / NLMAP_HEIGHTS_TOL (stop rule), NLMAP_HEIGHTS_WAYS=<osm ids> prints h / g after the
  solve; /tmp/jx/hp.py <area cache> e,n[,R] = h / g / gd / built of the roads at a point from the roads checkpoint;
  /tmp/jx/rgcmp.py = heights of two .roads files at a point. Still worse with new heights (her run; not looked at):
  A20 433160,5758816 (step 0.58), RING 434989,5748770-834 (steps), Capelseweg 436259,5757452, A16 428662,5760481,
  A38 436035,5749801, Europaweg 398464,5758791, S104 434826,5749072 (ceiling 4.2), Blaak 430596,5754955, the
  signed-low Weena / Statentunnel. NEXT: Jessie reruns test_heights.bat (reuses the game map's sweep).
- NEW HEIGHTS ON BY DEFAULT (2026-12-12, after Jessie's second test_heights run, code 5345121): whole map, lane
  sweep old -> new: 1,656 -> 1,467 problems, errors 157 -> 141 (1,012 -> 812 m), warnings 1,499 -> 1,326; errors by
  kind: obstacle 71 -> 61 (516 -> 328 m), steps 60 -> 51, no surface 11 -> 6, headroom 3 -> 11 (16 -> 88 m); by place:
  joints 80 -> 86, junction 19 -> 11, plain 49 -> 35. Build checks old -> new: clearance 38 -> 15, slope 12 -> 3,
  surface 31 -> 20, overlap 9 -> 6, bump 5 -> 3, max-grade rule 118 -> 62, steps between roads 171 -> 137; marking
  at the surface height 253 -> 271 (worse). build_map --heights defaults to new (--heights old / NLMAP_HEIGHTS=old
  = the chain of passes, kept until part 3 deletes it); minimaps pass with both. REWORK SPOTS (new heights,
  headroom): A15 / A16 Ridderkerk 438199,5747788 (motorway under a deck: 3.7 m ceiling, 32 m; the area build q3
  with the same code shows NO error there - the whole-map solve differs there or the deck is built differently:
  compare the whole-map roads checkpoint with q3's first) + 437814,5747945; S103 Droogleever Fortuynplein
  428805,5753666 (4.2 m, 16 m); S125 431678,5751537; S104 434826,5749072; S100 430588,5754625; A24 416740,5754005
  (4.0 m); signed-low city tunnels Weena / Statentunnel (see part 1). Steps: RING 434989,5748770-834, Capelseweg
  436259,5757452, Blaak 430596,5754955, A13 425043,5759354, N210 436085,5755185 + no surface 436466,5754571.
  Part 3 (delete the old passes, fold conform / _blend_merges into the solve) comes after these.
- Rail clearance fix (2026-12-12, both height paths): R.rail_layers (eff_layer of every track); _level_crossings
  skips a track whose layer >= the road's (a tram on the bridge it shares with the road, crossing the road's
  centre line ON the deck: the 25 "bridge over rail 0-1.5 m" clearance errors of the 11 Dec run - Zaagmolenbrug,
  Mathenesserbrug, Gust Romijnbrug ...; since round 4 the track height is measured along the rail = the deck).
  Area 430426,5756422: clearance errors gone with old and new heights. minimap tram_on_bridge (28 maps).
- Third whole-map test_map run on the NEW heights (2026-12-12, code 7c4118e, game map build 29 min, peak 9.2 GB): lane
  sweep OSM-only baseline 1,650 / 211 errors (2,016 m) vs game map 1,467 / 141 (812 m) = the test_heights numbers.
  Build checks vs the old-heights game map: clearance 38 -> 15, slope 12 -> 3, surface 31 -> 20, junction marks in boxes
  166 -> 158; bump warns 41 -> 53. map_data/rotterdam_a15.overview is on her PC now. This is the baseline for junction lanes.
- JUNCTION LANES step 1, measuring (2026-12-12, Opus; claude/junction-lanes-plan.md): checks.lanes (kind "lane", warn
  only while measuring; rule tests "lanes: ..."; build log table "lane joins (place, lanes, surface)"). Joins = two
  drivable road ends at one node carrying straight on (< 25 deg; both one-way end -> start, or both two-way; also the
  approach -> connector through a junction box). Per join the lane centres the markings imply (_marked_centres = the
  _build_markings formulas: one-way RANK roads from the left edge h - (k + 0.5) x lane_w, others share the width) and
  the AI's (_ai_centres = TrafficManager.lane_offset: LANE_W 3.4 spread evenly round the centre line) in the world;
  jump = largest distance from a lane of the side with fewer lanes to the nearest on the other (_set_jump). Also the AI
  lane vs the marked lane mid-road, and lanes x rulebook min width vs the BGT width (bgt_lr). Two area builds (city
  centre 429400,5755300 / Kethelplein 422250,5755750): marking jumps 654 of 2,083 / 391 of 1,292 joins, AI jumps 457 /
  263; AI off the marked lane on 360 of 827 / 145 of 561 multi-lane one-way roads; mapped lanes wider than the real
  pavement on 27 % / 25 % of fitted roads. RESULT: the centre lines meet (gap > 5 cm at only ~1 % of jumping joins);
  (a) marking jumps = each piece has its OWN width (half, lane_w, BGT 25th percentile per piece), not blended at the
  join (half-width difference median 0.6-0.8 m; mostly BGT-fitted pieces, same lane count: residential, secondary,
  primary, tertiary); (b) AI jumps = lane count changes (the AI re-spreads all lanes round the centre line; the markings
  keep the left edge); (c) the AI never drives the marked lane where lane_w / half differ from 3.4 x n. So step 2 =
  per-lane boundaries that carry across joins (width blended over the join, added / dropped lanes on their own side)
  and the AI reading them (step 3). /tmp/jx/lanean.py <place.pkl> breaks the jumps down (cloud only).
- JUNCTION LANES steps 2 + 3 (2026-12-12, Fable 5.2): ONE LANE MODEL, tools/map/lanes.py (docstring = the rules),
  lanes.build(B) at the end of _link_roads (after bgtroads.fit). Every drivable road: r["lb"] (vertices x lanes + 1) =
  lane boundaries in m LEFT of r["c"] along r["n"], left to right in the drawing direction; r["lane_nb"] = lanes left
  of the centre divider (two-way; lanes:backward / :forward tags, else half). Base = the old formulas (one-way RANK
  roads: full lanes from the left edge, a taper / gore fade clips the far lanes, a BGT squeeze r["sq"] (new, the f2
  of bgtroads) narrows all; other roads share width x fade evenly). B.lane_joins: "on" = two ends at one OSM node
  carrying straight on (cos >= 0.88; one-way in -> out by TRAVEL direction (oneway=-1 roads keep their drawing
  direction!), two-way either way; pairs by straightness, + pred / succ, class, name), "fork" / "merge" = the left- and
  rightmost branch of 1 in / >= 2 out one-way roads (within FORK_COS 0.85). Per join the side with fewer lanes (else
  the narrower block; fork / merge: the single road) is the anchor; the other side's boundaries are moved onto it
  at the join and the change fades out along the road (>= 20 m, 1 : 40 on motorway / trunk, 1 : 15 else, <= half the
  road when both ends move). Lane match: one-way from the left edge, from the right when the tags say the LEFT lane
  opens / ends / turns off (turn:lanes leftmost left-only, merge_to_right); two-way on the centre divider; a
  single-lane two-way piece edge on edge; fork branches take the parent's lanes on their side. A lane without a
  partner has no width at the join and opens / closes along the road - EXCEPT at a junction (r["jn"] = (start, end):
  a third non-service road meets or passes the node; Builder._link_roads): there the extra lanes are turn lanes, they
  keep their width (moved along with the nearest lane that carries on) and _drive_half_profile no longer tapers the
  wider piece towards its pred / succ. Moves > MAX_PIN 2.6 m are skipped (centre lines metres apart: J["skipped"]).
  Consumers: _build_markings draws edge lines, lane dividers (valid where both lanes are wider than MIN_LANE_SHOWN
  0.8) and the two-way centre line (on the centre divider; + lane lines on multi-lane two-way major roads, new) from
  lb; checks.lanes measures the model (kind "lane" warn; a 1-lane two-way piece is exempt); road graph v6.
  GRAPH v6 (road_graph.py): + per edge u8 lanes left of the centre divider in the stored direction, u32 first value,
  then f32 per shape point x (lanes + 1) boundaries (left of the shape line, stored direction; _simplify keeps them
  within 0.1 m). Game: RoadGraph.has_lanes / lane_edges(ref, lane, k) / lane_centre / lane_width (lane 0 = rightmost
  in the travel direction, k = shape point in travel order, metres RIGHT of the line), lanes_dir uses the divider.
  TrafficManager: lane_offset(ref, lane, s) = the middle of the marked lane (per-ref caches: _nl lanes, _flat /
  _flat_c for edges whose lanes keep their offset, else _geom(ref).lc; older maps: LANE_W as before);
  carry_lane(prev, lane, r) = the lane of r nearest to this lane's end where the refs carry straight on (cached;
  an opening lane with no width yet only wins when nothing else is near), used in _advance, the look-ahead loops,
  _lane_leader, _plan_turn; _route_lanes at a lane drop keeps the lanes that still have width (LANE_THERE 2.0) at
  the end of the piece. Junction curves: no lane change while on a curve, v.lane = the curve's exit lane on the
  exit, and the curve's ends are taken as _pose places a body (rear + front axle on the centre line with the
  vehicle's own wheelbase: welded road ends kink in the last metres, the curve started up to 0.65 m beside the
  vehicle). lane_sweep_test / drive_bot use the lanes too (sweep: lanes_dir per direction, a lane narrower than
  LANE_THERE 2.2 m is not swept: opening / closing). lights_test `jumps` prints every body jump > 0.35 m.
  RESULT, city centre area 429400,5755300 (lc1) / Kethelplein 422250,5755750 (lc2), joins whose lanes jump > 0.3 m
  (prepared area): markings 654 of 2,083 -> 80 of 2,025 / 391 of 1,292 -> 68 of 1,242 (the rest: centre lines that
  don't meet = "too far apart" 128 / 54, check pairs the model sees as a fork); AI 457 / 263 -> the same lanes as the
  markings by construction. Godot lane sweep vs Jessie's whole-map sweep cut to the box: lc1 108 problems / 9 errors
  (840 m warn) -> 96 / 8 (696 m); lc2 8 / 1 -> 5 / 1, nothing new. lights_test on lc1: curve jumps worst 1.00 m (old
  AI, same map) -> 0.02 m; traffic_test ok (cost the same within noise). minimaps 30 (+ lane_joins: two-way width
  change, left-turn lane opening on the left, turn lane kept at a junction). tests/data/signal_junction.roads is v6.
  NOT YET (step 4+): lane arrows, solid lines before stop lines, guide lines in big junctions, wear by road class;
  through lanes still drift half a lane where an unfitted road gains / loses a lane (the block stays centred on the
  OSM line); pavement of unfitted roads is not widened to the moved lanes; per-vertex fit of the lanes to the BGT
  width (only the squeeze); joins "too far apart"; lane-level turn links inside boxes (the AI's curve + carry_lane
  do it geometrically); the follower lookup on prev_ref uses the lane index; GPS lane hints still from turn:lanes.
  /tmp/jx/lj.py + lj2.py <place.pkl> [problems.json] list joins / remaining jumps, /tmp/jx/edge.py <roads> <refs>
  prints an edge's lanes (cloud only). Jessie: Pull, then test_map.bat trial (game map + graph v6).
- JUNCTION LANES step 4a (2026-12-12, Opus): tools/map/lanemarks.py (docstring) + rulebook junctions.approach_marks.
  Builder.__init__ now builds junctions.marks (stop lines / give-way teeth -> B.sign_spots) BEFORE _build_markings;
  lanemarks.approaches(B) = road -> [(s of the mark on r["c"], forward = traffic in the drawing direction)] from the
  spots (B._approaches). (1) Solid lines: _build_markings lane_line(k, w) draws a divider dashed, and solid
  (doorgetrokken) where lanemarks.solid_mask is set = the dividers between that direction's lanes over solid_slow 30 m
  (solid_fast 50 m above 50 km/h) before the mark. (2) Arrows: lanemarks.arrows(B, appr, GROUND_MARK) on approaches
  with turn:lanes (one-way: turn:lanes; two-way: turn:lanes:forward / :backward) whose token count = that direction's
  lanes (else report.skip "lane arrows"); only when some lane is not pure through; tokens -> {left, through, right}
  (slight / sharp folded in; merge_to_* / reverse / none = no arrow); shape(dirs, length) = shaft + turn arms at
  TURN_ANGLE 50 deg + heads (shapely, cached), triangulated (quads with the last corner doubled, ccw). First arrow tip
  first_gap 5 m before the mark, then every repeat_slow 25 / repeat_fast 45 m, count 2, length 5 / 7.5 m, only where
  the lane is >= MIN_ARROW_LANE 2.3 m at tip and tail. marks_meta ("arrow", road per quad); checks.markings SRC 4
  "lane arrow". City centre area: 614 arrows on 360 lanes (22 approaches skipped: token count != lanes); markings
  "on the pavement" rule 18 -> 29 fails (arrow triangles within 0.3-0.6 m of an edge; none reported). minimap
  signal_junction: + arrows on every lane of both approaches, solid 2-25 m before the stop line, dashed > 40 m.
  Not yet (4b): wear by how busy the road is (needs a per-mark colour in tile section marks + the game material),
  guide lines through big junctions, arrows on the lane before a lane-drop (merge arrows), arrows on two-way
  approaches without :forward / :backward tags.
- JUNCTION LANES step 4b, WEAR (2026-12-12, Opus; brainstorm: worn paint + patched asphalt on busy roads, clean in
  villages): rulebook marking_wear (class value + built_up 0.15 inside nl:kom + per_lane 0.05 per lane above 2, max
  0.9; paint_fade 0.55; patches_per_100m 3). lanemarks.wear_of(r) (cached r["wear"]). B.marks_wear = per tile a list
  parallel to marks_by_tile: per quad its road's wear (lines: the road; junction marks: the sign spot's road via q0;
  arrows: their road; gores 0.45) or a NEGATIVE patch shade code. lanemarks.patches(B, GROUND_MARK): repair patches
  = rectangles inside one lane (1.5-9 m long, 1-3.2 m wide, Poisson L / 100 x rate x wear per ground road, seeded by
  OSM id, not on built vertices), PATCH_Y -0.015 under the paint, shades PATCH_SHADES (codes -1 .. -3); meta
  ("patch",), skipped by checks.markings. build_tile: paint per quad in PAINT_LEVELS 5 colours = C_MARK mixed towards
  C_ASPHALT by paint_fade x level / 4, level = wear x (0.25 + 1.1 x hash of the 3 m block) - no tile format change
  (vertex colours of the flat mesh; older checkpoints without marks_wear draw plain paint). make_job copies
  marks_wear. City centre area: 4,788 patches on 2,692 roads, pack 12.9 -> 13.4 MB. minimap signal_junction: + one
  wear value per quad, >= 3 paint levels and patches. Not yet: guide lines through big junctions; worn asphalt
  colour itself (ruts / lighter wheel tracks).
- JUNCTION LANES step 4c (2026-12-12, Opus): guide lines + arrow fix. lanemarks.guides(B, GROUND_MARK) (meta ("guide",
  road per quad), checks SRC 5 "guide line", wear of the approach road): signalised boxes only; per inbound mouth
  (junctions._leg_point / _inbound) the lanes whose turn:lanes token is ONLY left (or only right), contiguous; drawn
  when >= 2 such lanes, or 1 left lane in a box >= GUIDE_BIG 50 m across. Exit = an outbound mouth leaving to that
  side within GUIDE_ANGLE 40-140 deg, nearest 90; lanes paired from the left (left turns) / right (right turns);
  every boundary of the turning lanes (left edge, dividers, right edge) runs as a cubic Bezier (tangents = approach /
  exit directions, 0.4 x chord) from the approach mouth to the exit mouth, dashed GUIDE_DASH 1 / GUIDE_GAP 1 m,
  GUIDE_W 0.10, height linear between the two road heights. minimap double_left_turn (two dual carriageways at
  lights, left|left|through|through): 3 guide lines inside the box + left arrows bend left. ARROW FIX: turn arms bent
  to the WRONG side (u = (-sin a, cos a) in a frame where +x = left) and reached 2.7 m sideways (into the next lane /
  median): now u = (sin a, cos a), a one-sided arrow's stem sits STEM_SHIFT 0.55 m to the other side and the arm tip
  REACH_ONE 1.3 m from the stem (REACH_TWO 0.75 with both sides), so every arrow stays within +-0.95 m of the lane
  middle. /tmp/jx/mmplot.py <minimap> <png> [R] plots a minimap's surfaces + marks by kind (cloud only).
- Whole-map test_map trial after junction lanes 1-4c (2026-12-12, Jessie's PC, code d1c0d52, game map build 29 min, peak
  11.4 GB): lane sweep game map 1,467 -> 1,268 problems, errors 141 -> 136 (812 -> 836 m), warnings 1,326 -> 1,132
  (OSM-only baseline 1,650 / 211). Errors by place: junction 11 -> 13, joints 86 -> 78, plain 35 -> 37. Whole map: 4,257
  arrows on 2,501 lanes (95 approaches skipped), 1,329 guide lines (581 turns), 69,507 patches. Build checks: lane joins
  that jump 995 (warn; mostly "plain, same count": pieces too far apart), lanes wider than the real pavement on 6,884 of
  36,404 fitted roads; marking errors 32 -> 196 and "marking at the surface height" 271 -> 7,266 were ALL guide lines
  (height linear between the road ends over a box that is not flat; 176 off the pavement) -> fixed in 69d00fb:
  lanemarks._box_surface gives guide lines the box's surface height (surface rule over the box's ground roads) and a
  line needs GUIDE_ON 90 % of its points on that pavement (area lc1: 36 of 184 left out, guide height errors 0).
- JUNCTION LANES: joins that don't meet (2026-12-12 evening, Fable 5.2). The 995 "lanes jump at a join" of the whole-map
  run were mostly NOT sideways jumps: (a) checks.lanes measured the distance between lane ends, and where a road bends
  at the node each piece ends on its own perpendicular, so the ends lie apart ALONG the road (2 x offset x sin(angle / 2));
  (b) it found joins by the centre-line ends (0.1 m), so pieces whose centre lines were moved apart (carriageway
  shifts, fork push, BGT fit per piece: 12 % of joins > 0.3 m apart, up to 5 m) were never tested. Now: joins by the OSM
  node (line ends, as lanes.find_joins), directions over 15 m (lanes._dir; two-way pieces drawn towards each other
  count too), jump = across the mean travel direction, in the world. lanes.py: STRAIGHT 0.88 -> 0.7, BEND 0.0 (the only
  two road ends at a node that is no junction join at any bend up to 90 deg); boundaries are pinned across the
  bisector of the two pieces (a boundary keeps its distance from the centre line round a bend; it shrank by cos);
  MAX_PIN 2.6 only counts lanes that carry on (J["_partner"]; a lane closing at the join moves by its own width too);
  moves up to MAX_FAR 6 m are made when the moved lane block lies on that road's own measured pavement (bgt_lr +-
  FAR_TOL 0.5) and half the road is >= FAR_RATE 8 x the move long (an 18 m piece moved 3.6 m made AI junction-curve
  jumps of 0.9 m in lights_test), same-count "on" joins also the other way round (the anchor moves instead).
  Area lc1 (prepared area, honest check): ~100 -> 86 of 2,982 joins jump (lc2 before the room rule: 27 of 1,826);
  Godot lane sweep lc1 96 / 8 -> 95 / 8, lc2 5 / 1 same; lights_test ok (curve jumps 0.02 m). What is left = "too far
  apart" (113 in lc1's prepared area): fork / merge branches whose centre line arrives metres beside the parent's
  lane, and junction nodes inside boxes (no lines drawn there; the AI's curve bridges it) - needs the CENTRE LINES to
  meet (one node-consistent sideways shift after _separate_carriageways / _fork_apart / bgtroads.fit), not the lanes.
  minimap lane_joins: + a road bending 50 deg at the node where its width changes. Counts of earlier runs
  ("lanes line up at a join") are not comparable. /tmp/jx/relane.py <place.pkl> [n] [out.pkl] reruns lanes.build +
  the check on a checkpoint (20 s), gap.py = centre-line gaps per join by cause, jplot.py <pkl> <png> e,n,R ... =
  picture of surfaces + lane edges at a spot (cloud only). After a pull with new class_name scripts by another
  session: godot --headless --import once (lights_test failed to load main.gd without it).
- JUNCTION LANES: centre lines that meet (2026-12-12 night, Fable 5.2). lanes._meet (in lanes.build, before the lane
  pin): at a join the LINE of one piece moves by the sideways distance its lanes are off (J["_g"] = mean move of the
  lanes that carry on), fading out along the piece (>= 20 m, 1 : 15, motorway links 1 : 20, <= 0.9 / 0.5 of its length):
  fork / merge = the branch (OSM starts a branch on the parent's centre line; it now starts on the parent's lane on
  its side), straight on = the piece WITHOUT a measured pavement (its surface is drawn round its line, so lanes and
  pavement move together; both unfitted: the one the lane rule moves; both BGT-fitted: left to the lane pin).
  MEET_MIN 0.15 .. MAX_FAR 6 m; not roundabouts / tunnels; not when the piece would slant more than MEET_SLANT 0.2;
  bgt_lr of a moved fitted branch is corrected (real edges stay); r["meet"] = the shift per vertex.
  Game: (1) RoadGraph._weld_joints moved shape points onto the node WITHOUT correcting the lane offsets (graph v6
  lanes are relative to the line), so wherever two pieces' ends were apart the AI's lanes were displaced by the gap -
  now the sideways part of the weld is taken off lane_off (lanes stay where the generator put them). (2)
  TrafficManager: v.offset follows the lane's own shape along the edge at any rate (lateral speed limit only for lane
  changes): a lane moving against the welded line gave 0.7 m hops at junction-curve starts.
  RESULT (area builds, honest check): lc1 joins that jump 86 -> 59 of 2,987 (too far apart 113 -> 66; 391 lines moved,
  39 over 2.6 m), lc2 27 of 1,832 (159 moved); Godot lane sweep lc1 95 / 8 -> 87 / 8 (narrow 9 -> 6, obstacle warns
  70 -> 67), lc2 5 / 1 -> 3 / 1; lights_test ok, box_turn_test ok, traffic_test on lc2: cost 3.0-3.9 ms on the noisy
  cloud box (old code 3.0 on the same map; "move" share 43 -> 45 %). Left: joins of two BGT-fitted pieces metres
  apart inside junction boxes (no lines there), branches too short to come back. minimaps 32: lane_joins + fork
  (both branches start on the parent's lane), slip_road_merge + the slip road ends on the right lane.
- Whole-map test_map after centre lines meet (2026-12-12 night, Jessie's PC, code 61583ba = WITHOUT the corner edge-line
  fix 495ec93; `--from place`, place 332 s, tiles 271 s, export 211 s, peak 12.2 GB): lane sweep game map 1,268 -> 1,095
  problems, errors 136 -> 104 (836 -> 660 m), warnings 1,132 -> 991 (OSM-only baseline 1,650 / 211). Errors by kind:
  obstacle 37, steps 42, kit 13, headroom 11 (96 m), no surface 1; by place: joints 63, plain 25, junction 10, narrow 5.
  Build checks: lane joins that jump (honest check) 433 of 25,116; marks inside junction boxes 162 -> 209 (WORSE: likely
  lanes._meet moving approach lines; area lc2 shows 23-24 with or without it, so look at the whole-map problems.json first).
- Edge lines at rounded junction corners (2026-12-12, Opus; Jessie: "markings go past the start of the rounded part").
  _build_markings draws every edge line through edge() -> Builder._corner_runs(i, off, side, _corner_ctx): within
  CORNER_NEAR 35 m of a junction point (B.junctions) the road is resampled every 1 m and a point is "open" where its
  OWN surface reaches CORNER_WIDEN 0.8 m beyond its usual edge (pad = how far its surface normally runs beyond the
  line, measured away from junctions; fillet unioned into this road) or ANOTHER road's surface crossing at > 37 deg
  starts CORNER_PROBE 0.3 m beyond it (fillet / carriageway of that road); runs joined within CORNER_FILL 3 m, grown
  by CORNER_GROW 3.5 m (a radius-8 kerb is 0.8 m out 3.5 m after the curve starts). A run counts only at the nearest
  junction this road is a LEG of (ctx legs_of) and, unless the road ends there, only on the side a side road leaves
  (leg dir cross > 0.35; pieces it carries on into = lane_joins partners don't count). Road ends at a junction (not
  carrying on: lane_joins ends) and junctions where this road has no priority (signals, or not all its legs major)
  -> the line STOPS; the priority road at a priority junction -> dashed MOUTH_DASH 1 / 1 m across the mouth.
  marks_meta line chunks: m[2] int8 = 0 lane line, 1 edge, 2 mouth dash (bool use unchanged); mouth dashes skip the
  "gap where another road joins" filter and checks.markings (c) "runs across another road". Not decks / tunnels /
  roundabouts. Area lc2: stop on 1,358, mouth on 288 road sides; lc1 1,742 / 593; markings checks unchanged or
  better. minimap corner_edge_lines (33). Not done: rural edge lines following the curve round (step 3).
  /tmp/jx/mkplot.py <place.pkl> <png> e,n,R ... = surfaces + markings (red edge, black lane) at spots (cloud only).
- MAP EDITOR phase 1 (2026-12-12, Opus; plan: project doc "Step 4, the map editor"). Patches (data/map_patches.json,
  tools/map/patches.py docstring = format): way patches + "heights" [[s, h]] (way-s from its start; heights.py holds
  them at W_LOCK like a hand-set deck; two or more points = a straight line between them, one point = that vertex),
  "kind" [[s0, s1, bridge|ground|tunnel]] (apply_ways splits the way with shapely substring; pieces keep the way id
  and get r["s0"]; tags per KIND_TAGS), "move" [[s, dx]] (dx m LEFT of the drawing direction, linear between points,
  0 outside unless the end point sits at the way's end; the way is densified to 4 m; every road with a vertex on a
  moved vertex follows (_apply_moves by rounded coords); r["hand_moved"] -> bgtroads.fit skips it), width, tags
  (lanes ...), drop. "terrain" [{e, n, r, blend, h | dh}] (apply_terrain on DTM + DSM right after Terrain() in
  build_map main). "remove" [{kind wall|pillar|building|tree, e, n, r | id}]: walls + guardrails in _cut_cands /
  _build_guardrails (patches.cut_intervals), pillars in _pillar, buildings in buildings.resolve (by OSM id or
  centroid), trees in build_tile (J.rm_trees). The patches file's sha is in the checkpoint key: after an edit a
  full build starts from region. minimap editor_patches (34 maps).
  Export: tools/map/editdata.py -> <map>.edit (export stage; gzip "NLED" v1: roads with OSM id, class, flags, layer,
  lanes, width, s0, bbox; points = r["c"] Douglas-Peucker 0.15 m plan / 0.05 m height, max 30 m, as i32 cm x / y /
  h / g + f32 s + u8 built; buildings: OSM id (style element [10] since this date, Builder._building_roofs), centroid,
  half size, height). Area lc2 (5 x 5 km prepared): 11k roads, 91k points, 2 MB. Buildings get ids only from a
  `--from place` (or earlier) build.
  Game: scripts/editor/ (Ctrl+E, debug builds only; MapEditor.allowed): EditData (loader, 250 m cell index by road
  bbox, pick / nearest_on / at_s / building_at; xf/yf/hf/gf = metres), PatchStore (PatchStore.path, begin()/commit()
  around a change = undo step, saves on every commit, undo / redo; JSON keys = way ids as strings), MapEditor
  (CanvasLayer 13, pauses the world like the map screen, own Camera3D: focus _fx/_fy/_fz, height _h 25-4000, yaw,
  pitch 25-90; streams tiles at the focus via MapStreamer.view_focus; ImmediateMesh road lines (no depth test;
  patched ways magenta, built segments blue) + marks (selected way strip, height / move points, ghost of the moved
  line, kind stretches, terrain / removal rings); _world_at = physics ray (works while paused), else the plane at
  _fz. Tools 1-7: Select, Height (ProfileView: h orange, g green, built bands, kind bars; click adds a point, drag
  moves, right-click deletes, Shift+drag marks a stretch -> Bridge / Ground / Tunnel / Auto), Move (drag the
  selected road; first drag makes a +-8 m plateau with fades to +-40 m: the generator smooths the line, a 3 m
  triangle came out 2.2 m), Width (paved width + lanes tag), Delete (drop), Terrain (flatten to the clicked height +
  value / lower / raise; blend 0.6 r), Remove (wall / pillar / building by OSM id / tree, radius). Mouse: left = tool
  (a drag that isn't the tool pans), middle pans, right turns / tilts, wheel zooms; WASD / QE, Ctrl+Z / Y, F zooms
  to the road, Esc closes. "Rebuild this spot": OS.create_process cmd /c call build_map.bat --area <focus> --name
  <map>_spot --no-checkpoints --jobs 0 (console window; NLMAP_NOPAUSE), then MapStreamer.set_overlay(MapPack of
  <map>_spot): its tiles replace the loaded ones until the game restarts (MapPack.close() frees the file first:
  Windows locks it). NOT TESTED ON WINDOWS yet (the cloud has no build_map.bat run). The editor keeps showing the
  old road lines after a spot rebuild (the spot's .edit is not loaded). tests/map_editor_test.tscn -- map=<area map
  with .edit> (xvfb + opengl3; copies nothing, writes user://map_editor_test_patches.json): 21 checks.
  Not yet (phase 2/3): drawing new roads, hand-made areas, kit / prop removal, lanes per direction, moving a junction
  node on its own, a profile for the moved line.
- Deliver `<name>.nlmap` + `<name>.json` to the checkout's `map_data\` with device_commit_files (git-ignored;
  files over the commit limit go SendUserFile -> fileUuid).
- Game grid (since 2026-11-19) = ETRS89 Transverse Mercator, lon_0 5.5 E, x_0 500000 (terrain.GRID_CRS; works
  across BE/DE too). Tiles = 1 km squares of it. OSM goes lon/lat -> grid; AHN (RD New) is resampled into the grid
  once (terrain_cache_grid.npz). data/companies.json, routes.json and bug reports (truck.grid) use grid E/N;
  old reports with truck.rd can't be replayed. Godot pos = (E - origin_e, y, -(N - origin_n)). MapStreamer keeps the
  origin within 1.5 km of the truck (floating origin), loads tiles within 2.3 km on WorkerThreadPool.
  Performance (2026-11-19): Jolt builds a ConcavePolygonShape3D when its body enters the world (~35 ms for a
  31k-triangle city tile, and one huge shape also slowed every physics step), so the worker splits tile
  collision into 250 m parts (_split_faces) and _add_collision adds them within 3 ms per frame
  (load_around_now adds all). route_drive_test prints "PERF n of m frames over 16 ms" (gps:2 at 100 km/h:
  5020/8819 before, 5/8819 after).
- Heights are metres NAP from AHN 5 m (`tools/map/terrain.py`; AHN fetched by `download_ahn.bat` ->
  `download_ahn.py`, 2 km blocks RD 54000-104000 x 428000-446000 into `F:\My own trucking game\data\ahn\`).
  DTM holes (water, under bridges) are filled from the nearest cell, smoothed (sigma 5 m), cached as
  terrain_cache.npz. Terrain = 20 m triangle grid; per tile, roads/rails/landuse/land form one non-overlapping
  cover draped on it (tile format NLT2: FLAT + GROUND count = its collision). Vertex height = AHN, or on
  at-grade roads the road's own profile g (smoothed AHN along the centreline; DTM gaps bridged along the
  road from its measured samples; ends pinned to one value per OSM node, from the at-grade roads there).
  A point on several roads takes the highest class (motorway over cycle path), then the nearest centreline.
  Ground mesh uses `LowPoly.ground_material()` (flat normals from screen derivatives).
- Water: areas > 200,000 m2 at +0.3 NAP, smaller at bank p10 - 0.8 (clamped -7..0.3). Banks/quays (section 3)
  from bank height down to level - 1.5. Water bed collision at -30 (group "water_bed"); the truck resets
  after 3 s on the bed or 3 s falling.
- Elevation: bridges use the DSM deck height along the road (median + smoothing) when >= 50% measured, else
  max ground + _structure_height (6 m per layer, 10 m over >250 m water, 3.5 m over 40-250 m). Tunnels:
  ground min - 8, or min(ground, 0) - 14 under water. Ramps spread via multi-source Dijkstra over the road
  vertex graph (4-8% grades) until they meet the real ground; per road h = max(g, ramp cones) (min for
  tunnels), so real embankments are used as-is and dips in g can't add to a ramp.
  What is built as a ribbon (sections 7 LIT + 8 COLL) and what lies on the ground: see "One road-surface
  builder" (2026-11-22) - only decks with air below (>= 3.5 m, bridges >= 2 m: slab + pillars) and tunnels
  are ribbons; ramps and troughs lie in the ground cover with banks or retaining walls.
- tests/data/routes.json points are [E, N, height NAP, height above ground]; `--routes` re-heights them.
- Bug report heading_deg is a compass bearing (0 = north) since 2026-11-18; older reports used atan2(x, z).
- Height fixes 2026-11-19 (Botlek reports): bridge-tagged ways never take the DSM for their ground profile g
  (it sees the deck); bridges with nothing mapped below but DSM > 2 m above the ground are structures (H 5.8);
  deck = lower envelope of the DSM (20th percentile over 60 m, then median/gaussian, grade-limited), so trusses,
  arches and lift towers don't lift it; bridge=movable decks are flat (10th percentile). One-way main roads
  linked straight on (pred/succ) are smoothed as chains (median 62 m, outliers > 0.15 m replaced, gaussian 12 m),
  breaking at bridges/tunnels; node pinning prefers the highest-RANK at-grade road. tests/probe_profile.tscn
  -- e,n,heading back ahead raycasts the surface (lists all hits); route_drive_test "a2b:e0,n0,hd,e1,n1[,h0]".
- Narrow bridge decks (2026-11-19, Aveling cycle bridge over the A15): 5 m DSM cells on a 3 m deck mostly see
  the road below, and the lower-envelope deck followed it into the cutting. _deck_profile now keeps a deck
  >= its lower end - 0.5 m (end = DSM median over the last 8 m, capped at ground + 1.5 m so buildings/trees
  beside an end don't count). Not the chord between the ends: long one-sided ramps are real (A15 near E 414.6k).
  The build prints how many decks were raised (51) and the biggest raises.
- Carriageway spacing + guardrails (2026-11-19): _separate_carriageways (in _link_roads, before heights) moves
  each one-way main carriageway (RANK, not *_link, not roundabouts) right by half the shortfall to the opposite
  carriageway on its left (_opposite_pairs: opposite direction, left side, within 40 m) so the paved edges keep
  MEDIAN_GAP 1.2 m; capped 4 m, smoothed; continuity: pred/succ pieces blend to a shared value at their joint,
  other ends fade to 0 over 60 m. r["shift"] is kept; structures (elev) pave the median back across. Road graph
  shapes = r["c"], so AI lanes move too. _build_guardrails: steel beam (0.5-0.85 m) + posts every 4 m + wall
  collision into elev_by_tile: median side of motorway/trunk (middle of a narrow median, else 0.45 m off the
  edge; also along troughs/ramps below 2 m), and any main-road edge where the ground 4 m out is > 1.5 m lower;
  never on bridges/tunnels/built parts, stops where another road begins (not the opposite carriageway), runs
  < 12 m dropped. OSM barrier=guard_rail ways (379 in the extract) are not used yet.
- Bridge fixes 2026-11-19 (evening reports): decks built after AHN (new A16, A24 Blankenburg, Suurhoffbrug,
  Ridderkerk) are detected in _deck_profile - a crossing with a lower road where the deck lacks clearance (2 m over
  cycle/foot, 3.5 m else, against that road's own g) AND the DSM there sees the road below, or > 20 m of water
  where < 30% of the DSM is above water level + 1 - and get the heuristic height (build prints the list, ~129).
  Heuristic deck = max(interior ground + H, end ground), so embankment ends don't add H. Deck pieces sharing a node
  are blended to one height (was a 0.7 m step on the Beneluxplein viaduct). Ramp blends into a deck stay within
  the road (short pieces no longer step at their other end). _median_pave: structures whose opposite carriageway
  is a structure at the same height (< 1 m) pave the median to its middle when the gap is < 14 m (Botlek trough
  had a 12 m ground ridge between the halves); r["pave"], also used by the median guardrail offset.
  Markings: lane lines of a neighbour road that crosses at > 32 deg (_crosses_at) are dropped inside the junction.
  Cover: a GEOS error on a layer no longer drops it (_robust_intersection); that made roads invisible
  (asphalt gone, markings left) e.g. Industrieweg / Rotterdamseweg near CG Roosweg. Trees are cleared 4 m
  (main roads) / 2.5 m from road edges; one-way single-lane non-main roads +0.8 m wide.
- Generator reliability step 0+1 (2026-11-20). Clearance rule in _compute_heights: _level_crossings lists every
  crossing of roads on different layers (and bridges over rail): need 5 m surface to surface over roads, 3 m over
  SLOW (cycle/foot/path...), 6 m over rail, or maxheight + 0.6 of the lower road. The height block is a function
  finish() run up to 5 passes: decks short of clearance get a cone raise (4 %, 12 m plateau; a heuristic piece first
  gets its own profile in deck), tunnels under ground-level roads go deeper; never more than 8 m per structure, not
  when the road below is itself raised there. join_decks("max") makes neighbouring decks follow (blend ~5 %).
  Ceilings: at-grade roads/ramps under a structure are capped at deck - need via sources on their vertices spread
  over the vertex graph (cprop) + a direct cap, never below g; the end-meet blend accepts steps < 12 m (length
  |d|/0.06). Env NLMAP_NO_CLEARANCE=1 switches the rule off (compare). Checking pass tools/map/checks.py
  (run from build_map main after prep, also with --only): clearance / joint / bump / slope / building ->
  map_data/<name>.problems.json (errors first). Game: scripts/debug/problem_browser.gd, Ctrl+N next problem,
  Ctrl+Shift+N back (teleports the truck onto the spot, cancels any job). tests/problem_test.tscn [-- n].
  Fast iteration: `--area` builds of the spot (see "Build stages"), or offline: stages.load the region checkpoint,
  run Builder.stage_roads on it, then checks.run(B, path). Counts on the Rotterdam map, without -> with the rule: clearance 326 -> ~28
  errors, joints 31 -> 5, bumps ~60, slopes ~70 (mostly short heuristic pieces / data), buildings on roads 87.
  Cover fix: a difference in the ground-cover loop can leave a GeometryCollection with line slivers, and the
  next intersection then failed ("mixed-dimension") and dropped the whole layer: cycle paths, footways and
  roads were missing in ~240 tiles before 2026-11-20 (pack grew 383 -> ~430 MB when they came back).
- Patches file (2026-11-20): data/map_patches.json, tools/map/patches.py (docstring = format). "ways": {osm id:
  drop / tags (null removes) / width / deck (h or [h0, h1], H forced > 0, locked: the clearance rule and
  join_decks leave it alone, neighbours join to it) / no_dsm (ground profile g from the DTM only)}, "ignore":
  [{kind, e, n, r}] drops checking-pass problems. apply_ways runs right after load_region (R.patches -> B.P);
  way patches need the region stage (not --from roads or later), ignore works with any --from. --patches <file> overrides the
  path. Every problem carries "ways" (OSM ids). In-game Ctrl+M on the current problem appends it to "ignore"
  (only when res:// is writable, i.e. editor runs; Ctrl+I would also toggle the engine via polling).
- Road rulebook (2026-11-20, step 0b): data/road_rules.json = Dutch design values per OSM class as {normal, min,
  max}: lanes, lane_width, shoulder_right/left, max_grade (normal = ramp design grade via grade_of, max = test
  limit), speed (road_graph defaults); free_height per lower class (+ "rail"), deck_thickness per deck kind
  (class "deck": viaduct | light), min_curve_radius by speed. tools/map/rules.py: rule(), normal(), resolve()
  (OSM inside range used, outside clamped + logged with place, missing = normal), clearance(upper, lower,
  maxheight) -> (normal, min) = free height + deck thickness. ROAD lane counts/widths are rewritten from the
  rulebook at import. Clearance rule: measured (DSM) decks need the min, estimated decks the normal value;
  crossings tuples are (iu, jl, pt, su, sl, need_min, need_norm). checks.py prints a rule-test table (clearance,
  max grade, road width, min curve radius - radius only checked, warn < 50 % on main roads) and writes
  "rule_tests" + kind "rule" problems (width clamps, tight bends). Part 2 (2026-11-20): per-class "curve"
  (speed | link; speed rule only from curve_rule_from_kmh 70 up, links use link_curve_radius), max_shift,
  lane_drop_taper (replaces TAPER in _drive_half_profile/_shoulder_profile), gore_taper (_merge_tapers),
  accel_lane/exit_lane (values only, for junction templates). _smooth_bends (in _link_roads) widens the line
  smoothing where a bend is under 90 % of the minimum, but only while the road moves <= max_shift from c0:
  in practice it hardly ever applies (Gaussian smoothing cuts corners; nearly all tight bends are real
  junction connectors / signed bends), so bends are kept and only those under 50 % are listed.
  rules.note() logs other overrides (curve smoothed/kept/listed, clearance raised/lowered > 1 m listed with
  place); the build prints per-key counts (lanes, speed, lane_width, curve_radius, clearance).
  Not yet: official data in the order of trust.
- Junction templates (2026-11-20, tools/map/junctions.py, rulebook "junctions" + per-class corner_radius):
  snap_roundabouts (in Builder.__init__ before _link_roads) fits a circle to each group of junction=roundabout
  ways (radius 6-40 m, all nodes within fit_tolerance 4 m) and moves those nodes onto it on every road that
  shares them (276 made circular, 53 kept); aprons() = paved annulus (apron_width) inside the ring's inner edge,
  painted as landuse "apron". find() lists at-grade junctions of non-SLOW roads from shared OSM nodes (legs with
  bearing, major = highest RANK; type roundabout / signals (R.signals = highway=traffic_signals nodes within
  signal_search 30 m) / priority). corners(): for neighbouring legs more than min_leg_angle apart (so the two
  halves of a dual carriageway aren't joined) the closing U.buffer(R).buffer(-R) of the two surfaces inside
  their wedge is unioned into the bigger road's road_polys (R = max corner_radius), minus buildings (+0.5 m);
  runs between road_polys and road_tree (~100 s, ~104k corners). marks(): give-way triangles across the
  inbound half (two-way) or full width (one-way) of minor legs and roundabout entries, a stop line at
  signals, placed where the leg leaves the other legs' surfaces + back; binned into marks_by_tile.
  checks: "roundabout diameter" test (29 of 276 outside 26-60 m).
  splitters() (after aprons): two-way roundabout approaches (not service, width >= 5 m) get a painted, hatched
  splitter island (rulebook junctions.splitter_island: 2.0 m at the ring -> 0.4 m tip over 18 m) with the road
  surface widened by its width (tapering back 15 m past the tip); leg["split"] shifts the give-way teeth over.
  Painted only: AI lanes still run at the normal offsets (they brush the island edge).
- Motorway exits/entries (2026-11-20, junctions.ramps/aux_profile/gores): each 1-lane motorway_link/trunk_link
  joining a one-way main carriageway (>= 2 lanes; trunk only motorroad=yes or >= 80 km/h) on the right.
  _next_main finds the straight-on continuation even where succ/pred is None (viaduct piece -> at grade).
  OSM almost always maps the lane already in Rotterdam (lanes +1 after a merge / -1 after a diverge, or turn:lanes
  merge_to_left / slight_right): ~110 mapped vs 2 added. Mapped without turn:lanes -> r["aux_block"]: that divider
  gets block marks. Not mapped -> r["aux"] = [(s0, s1, kind)] over accel_lane/exit_lane of the rulebook along the
  chain: right shoulder widened to the lane + 0.3 (_shoulder_profile), right edge becomes block marks, a solid edge
  outside the extra lane tapering over lane_drop_taper; link r["ramp_len"] -> checks "acceleration / exit lane
  length". gores(): hatched verdrijvingsvlak between the main road's lane edge and the slip road's near edge from
  where they part until 2.5 m apart (stops where the heights differ > 0.4 m); _hatch(poly, axis, z) = diagonal
  stripes + outline as triangles in the marks. Build prints "ramps: n entries, n exits" + rulebook counts.
- Swept paths (2026-11-20, step 0c): tools/map/swept.py, run in Builder.__init__ after splitters (pave=True, ~165 s
  in the cloud) and reported by checks.run (B.swept). Design semi = rulebook "design_vehicle" (same geometry as the
  game's rig). Every turn (left/right, not straight/U-turn, not roundabouts) between TRUCK classes at each at-grade
  junction: front-axle path = run-in along the in-leg's lane (rightmost for right turns, leftmost own lane for left)
  + Bezier corner + run-out; legs are followed through the network (_leg_line, continuation within 40 deg); turns
  whose legs can't be followed 30/25 m or bend > 50 deg right away are skipped (~2400 of ~14700). 6 driving lines
  (turn at 7/12/18 m, swing 0/2 m towards the centre line on two-way roads); tractrix kinematics vectorised over
  all turns (_simulate); outline points within 35 m of the node tested against the union of road_polys + aprons
  there; best = least off-road + 0.15 x oncoming. Where both roads are PAVE classes (tertiary and up) and the best
  line leaves the pavement by > 0.3 m, its swept area (minus pavement, buildings + 0.5 m, < 400 m2) is unioned
  into the bigger road's road_polys (~1050 corners, ~17,000 m2). Remaining off-road > 0.5 m -> kind "swept"
  problems (warn; error only main-main > 1 m), placed at the junction node. Rule tests "swept path: design semi
  stays on the road" (2078 of 12259 fail, mostly polder/town roads: realistic) and "into the oncoming lane (info)".
- Bend widening (rulebook "bend_widening", Builder._bend_widening, cached r["bendw"]): RANK roads get factor/R m
  extra pavement on the inner side of bends below 200 m radius (max 1.5 m), added to the shoulder profile.
- Road profiles first (2026-11-20, step 0, Builder._profile_pass at the end of _compute_heights, rulebook
  "profile"): per drivable road on a 2 m grid: (0) draped at-grade roads are capped at max(DTM, line between their
  end heights) + 2.5 m (DSM spikes from roofs: a residential street at 90 m pulled the terrain into a spike;
  cycle/foot paths get only this step);
  (1) Gaussian vertical-curve smoothing (kink_sigma 6 m, ends held); (2) grade limit at max_grade.max - 0.3 %
  (forward + backward pass blended along the road; ends keep node heights). Structures only (1), within 0.3 m.
  Every OSM node shared with another drivable road keeps its height (correction spread linearly between pins);
  roads under a structure are never raised within 15 m of the crossing. Terrain follows automatically (draped
  vertices on roads take the road height). Checks on the Rotterdam map: bumps 63 -> ~12 errors (188 -> ~20 warns),
  slopes 74 -> ~28, joints and clearance unchanged.
- Network grade pass (2026-11-21, Builder._grade_network, start of _profile_pass): the per-road pass holds every shared
  OSM node, so a height jump at a node (slip road pinned at another level, footway node pinning a viaduct, short piece
  between a deck and the street) went into one short piece (22-76 %). Now the nodes (road ends + shared nodes + every
  level crossing as a private node of each road) form a graph with edges = road length x class max_grade (+ profile
  network_slack, 0); node height = midpoint of the upper/lower slope-limited envelopes (multi-source Dijkstra from a
  super source). Held: decks over a road (>= own height within 20 m of the crossing), roads under a structure (<= own
  height), tunnels (both); the held nodes then pull their neighbours along at the slope limit (second envelope from
  the held nodes only). Each road gets its change linearly between its nodes; structures never drop at a crossing in
  the +-0.3 m smoothing. Report tiles: slope errors 28 -> 11, bumps 3 -> 0, joints 7 -> 1, clearance unchanged;
  spot_test group:slope/overlap 18 -> 15 failing (A24 Blankenburg heuristic decks still 11-13 % where they had 8-13 m
  jumps). Offline: NLMAP_DUMP_PROFILE=<pkl> dumps the pass input (/tmp/jx/prof_replay.py pattern, ~3 min).
- Road graph v2 (.roads): + u8 width_dm, u8 lane_width_dm per edge (RoadGraph.width_of / lane_width_of; 0 on v1).
  v3 (2026-11-21): + u8 drive half-width per shape point after the names (RoadGraph.half_at, -1 on older maps).
  v4 (2026-11-22): + junction box per node and turn lanes per edge (see "Junction boxes in the road graph").
- Junction boxes in the road graph (2026-11-22, audit rebuild A part 2). Graph v4: + i32 node_box per node (id of its
  B.jareas box, -1), + u32 x2 per edge = names index of its OSM turn lanes in the stored direction / against it
  (turn:lanes[:forward|:backward], left to right, "" = none). road_graph.read(path) reads a .roads file in Python.
  Rotterdam: 6,897 nodes in boxes, 4,142 edges with turn lanes. Game (older maps: box_of = -1, all as before):
  RoadGraph.box_of(node), lanes_dir(ref), turn_lanes(ref), dir_end/dir_start(ref), box_turn(ref, refs after) =
  {box, side SIDE_LEFT 1 / RIGHT -1 / THROUGH 0 / UTURN 2, angle, exit, count} for a ref running into a box (angle
  between the approach and the leg it leaves on: > 35 deg = a turn, > 150 = U-turn; under 60 deg with mapped through
  lanes and no lane for that side = straight on), lanes_for(ref, side) = lane range (0 = rightmost) from the turn
  lanes when they fit the lane count, else left turn = left lane, right = right lane, straight = any.
  Navigator: one instruction per box ("Turn left onto X (left lane)", "Bear ..." under 60 deg, "Go straight on
  (2 right lanes)" only when mapped lanes go elsewhere; m.lanes = [lo, hi, n], m.hint) instead of one per node.
  Fixed on the way: instructions sat one shape segment late where pieces meet exactly (joins index).
  Traffic: _route_lanes takes the box turn's lanes on the approach (no lane changes inside a box), _advance
  remembers v.box_side / v.box_exit (left turns keep their lane counted from the left through the box; cleared 12 m
  past it), _signal indicates the whole turn from the approach until past the box.
  tests/box_turn_test.tscn (tests/data/signal_junction.roads from `minimaps.py signal_junction --keep DIR`; 12 checks);
  `-- map [n] [debug]` lists the GPS instructions between companies on the real map (8 routes: 136 boxes crossed,
  64 lane hints). Not yet: curved lane paths through the box (AI follows the connectors' centre lines), left
  turners waiting for oncoming traffic, lane arrows in the sat nav (text only).
- Road profiles use the DSM where it is smooth along the road (|2nd difference| filtered < 0.25, so trees,
  vehicles and lamp posts don't count) and no ground was measured or it is > 2 m above the DTM
  (structures, sand bodies AHN didn't classify as ground) - not under a higher, unconnected bridge.
  Roads ending at a bridge/tunnel blend into its height over 40 m. Terrain vertices beside at-grade roads
  (and ribbon wall bases, _ground_beside) take the smooth DSM where AHN measured no ground and it is
  within 1.5 m of the road height (embankments), never within 8 m of a bridge. low_by_tile/cut_by_tile
  entries go to every tile their quad touches (tiles_of). Walls are tested for clashes at both ends + middle.
- unclassified roads: 3.0 m lanes, main-road asphalt, dashed edge lines ("rural"); tertiary 3.25 m.
- GPS routing adds SWITCH_PENALTY (15 s) for each main road <-> slip road change; spawn = long straight
  eastbound A15 segment with no other road within 12 m. tools/map/patch_pack.py swaps --only tiles into a full pack (cloud testing).
- Road graph: tools/map/road_graph.py writes <name>.roads (drivable, truck-legal roads split at junctions,
  one-way incl. oneway=-1, roundabout/bridge/tunnel flags, lanes, speed, shape with heights; largest
  connected part only). Game: scripts/nav/road_graph.gd (load, grid index, nearest(), A* route() on
  travel time; refs = edge*2+dir), scripts/nav/navigator.gd (GPS: route, tracking, reroute after 2 s
  > 35 m off, maneuvers; the orange route line on the road is off since 2026-11-19, Navigator.show_line). Destinations: data/companies.json (N cycles).
  GDScript gotcha: Packed*Array values are copied out of Arrays/Dictionaries, so append() on
  `dict[k] as PackedInt32Array` changes a copy; use plain Arrays for buckets.
- Jobs: scripts/jobs/job_manager.gd (offers from data/companies.json x data/cargo.json, distance =
  straight line x 1.3, pay; states IDLE -> TO_PICKUP -> TO_DELIVERY; T at the beacon (40 m, stopped)
  spawns the trailer behind the truck / delivers; save user://career.json), scripts/jobs/trailer.gd
  (VehicleBody3D, 3 axles, BOX/TANK/CONTAINER, brakes with the truck, landing legs when parked).
  Trailer models (2026-11-20): tools/models/build_trailers.py writes assets/models/trailer_<kind>.glb (kingpin
  frame) with two meshes: "Body" (modelled white, trailer.gd gives it a material with albedo = job colour x vertex
  colour) and "Frame" (shared LowPoly material); trailer_legs.glb = inner legs + feet (the _leg_visual that slides up
  when coupled), trailer_wheel.glb (r 0.48, twin tyres). Exported with flat normals (Godot smooths shallow angles
  otherwise). Container = 45 ft pallet-wide (2.50 m) standard height on a skeletal chassis. 6-8k tris per kind.
  tests/trailer_shot.tscn -- out.png yaw pitch dist kind:<KIND> [truck] [colour:<hex>] [focus:x,y,z] renders one.
  Trailer frame vs body (2026-11-19): Godot's VehicleBody3D computes wheel velocities/impulses around the
  BODY ORIGIN, not the centre of mass, so a body whose origin isn't at its COM slides in every turn. The
  trailer body origin is therefore at its COM (com_offset in the kingpin frame); use trailer.frame() /
  set_frame() (origin on the ground below the kingpin) for placing, docks, coupling, never global_transform.
  The front/rear trailer axles self-steer (_follow_steer) so the rigid tri-axle doesn't scrub itself loose.
  (The truck's COM is 0.4 m / 0.95 m off its origin: same issue, much smaller; not fixed yet.)
  tests/trailer_corner_test.tscn -- --test-world [tonnes]: slip angles at set speeds, RESULT ok/FAIL.
  Turning circle (2026-11-20, work order 0c): tests/turning_circle_test.tscn -- --test-world [geometry] = EU ring
  (96/53/EC): tractor outer front corner on 12.5 m (steering corrected per lap from a circle fit of the rear axle
  path), trailer inner side + tractor inner rear corner must stay >= 5.3 m; also tractor alone at full lock and
  sizes (width 2.55, combination <= 16.5 m). Was failing badly (trailer inner edge ~2.3 m): kingpin -> middle axle
  was 9.45 m (real ~7.7) and the self-steering axles faded out below 1 m/s, so the rigid tri-axle scrubbed at
  walking pace and dragged the tractor's rear inward (rig turned 20 % tighter than steered, speed collapsed).
  Now: AXLES_Z [-6.29, -7.6, -8.91], FIFTH_WHEEL z -1.25 (0.65 m ahead of the rear axle; combination 16.50 m),
  cab rear cz0 0.85 (2.1 m from the kingpin, trailer front swing 2.05 m), follow-steer fade 0.05..0.3 m/s.
  Result: outer 12.48 / inner 5.46 m. Fifth-wheel load = mass x (1 - com_z / middle axle z) (was inverted).
  The test also measures every trailer kind's height (<= 4.0 m, frame y = 0 on the road) and width (2.55 m, reefer
  2.60; meshes < 0.02 m3 = lamps ignored, 2.5 cm tolerance for trim strips): tyres moved to x 0.92, roof details
  lowered so all kinds are <= 4.00 m.
  Coupling: Generic6DOFJoint3D at Truck FIFTH_WHEEL (0, 1.22, -1.25), yaw free, pitch/roll limited;
  Truck.set_fifth_wheel_load() stiffens the rear springs (VehicleBody3D scales spring forces with the
  body's own mass only). Company spots = nearest primary-or-smaller road to the company point.
  Test: res://tests/job_test.tscn (whole job with autopilot + delivery). view_shot args `trailer:<cargo>`
  and `board`. Measure trailer yaw with atan2 of headings, not signed_angle_to (pitch leaks in).
- Company yards (quick jobs v2, 2026-11-19): tools/map/yards.py places a 72 x 56 m paved yard + 24 m warehouse
  per company in data/companies.json (auto: cheapest spot beside an at-grade truck road of the main network
  within 500 m; optional "yard": {e, n, heading_deg} override - europoort_tanks uses one since the junction
  corners took its spot; JobManager erases that key before attaching Yard nodes), removes buildings/trees, flattens terrain to the
  road height (BLEND 15 m), paints it first in the cover (C_YARD), and writes manifest "yards" (origin = middle
  of the front edge, u along the road, v into the yard). --only accepts several ranges separated by ";".
  Game: scripts/jobs/yard.gd (Yard node: docks/bays/easy box/sign, bay_transform, easy_transform,
  start_transform, check_parking hard/easy), job_manager.gd v2 (waiting trailer spawns frozen < 700 m from the
  pickup yard, T couples within 1.2 m / 35 deg; delivery by Settings "parking" ask|easy|hard, prompt 1/2/3
  (3 = skip, auto-park); time window + late fee 15 %, cargo damage fee; results signal -> Hud.show_results;
  Shift+1-5 = start hitched (MapStreamer.recentre + load_around_now); 9 = repair at a yard; decor trailers at
  nearby yards). F6 = scripts/ui/route_tester.gd (teleport to a company, GPS to another, optional trailer).
  Maps without yards fall back to v1 beacons. Trailer kinds: BOX, TANK, CONTAINER, REEFER, CURTAIN (cargo.json).
  job_test (seed arg, default 7) covers drive, dock delivery, pickup coupling, ask->skip, hitched start.
- Environment models (2026-11-20): build_map writes tile section 9 BSTYLE (per building: kind B_* = generic/house/
  apartments/industrial/office/greenhouse/church/tank/shed/farm, roof R_* flat/gabled/hipped/pyramidal from roof:shape
  or Dutch defaults, levels, seed, roof height, roof rectangle = minimum rotated rectangle + ridge angle;
  Builder._building_roofs: pitched only when the footprint fills >= 82 % of its rectangle and hw within limits; houses
  touching neighbours (terraces) get the ridge across the shared walls; house wall height defaults to 6 m, roof on top)
  and section 10 PROPS (Builder._build_props: lamp posts every 32-36 m on the right of urban tertiary-and-up /
  residential roads with >= 3 buildings within 45 m, hectometre posts every 100 m on motorway carriageways; not on
  structures, inside roads or buildings). Game: scripts/map/building_gen.gd (BuildingGen.build: walls + plinth,
  parapets, rooftop units, pitched roofs with overhangs + dark undersides, terraces share one roof colour per
  ridge line, Venlo greenhouse roofs, tank cones; windows/doors/loading doors in a separate "Windows" mesh drawn
  to MapStreamer.WINDOW_RANGE 450 m, max 300k tris per tile). Maps without section 9 still get flat roofs.
  scripts/world/props.gd: tree species (oak, lime, poplar, conifer, pollard willow, birch; faceted crowns), lamp,
  hm post, turbine (tapered tower, nacelle, twisted blades). MapStreamer._trees = one MultiMesh per species
  (picked from the position, TREE_WEIGHTS) with per-tree colour variation; _props = MultiMesh per prop kind.
  Preview without a map: tests/env_shot.tscn -- out.png [street|south|trees|top|far].
- Official road data (2026-11-20, work order step 6): Jessie downloads NWB-Wegen (geopackage Nederland_totaal) and
  WKD geopackage zips (Maximum snelheden, Komgrenzen, Hoogte-/Last-/Lengtebeperkingen, Rijstroken, Wegbreedte,
  Geleiderails, Middenbermbreedte, Verlichting, Vrachtwagentolheffingsnetwerk) into the checkout's data/official/
  (git-ignored, ~2.5 GB; zip names don't matter). tools/map/extract_official.bat (stdlib only: zipfile + sqlite3
  + the gpkg rtree) writes <game root>/data/official_rotterdam.ndjson.gz (~90 MB): {"ds", "p", "g": WKB hex} in
  RD New, bbox RD 52-106 km x 426-448 km. tools/map/official.py: load + match + apply, run in build_map main right
  after load_region and BEFORE the patches (order of trust patch > official > OSM > rulebook); --official <file|none>,
  default <game root>/data/official_rotterdam.ndjson.gz. RD -> grid must go via lon/lat (28992 -> 4326 -> GRID_CRS):
  a direct 28992 -> GRID_CRS transformer is a "ballpark" transform without the datum shift (~56 m off!).
  Matching: OSM drivable roads sampled every 10 m -> nearest NWB wegvak (motor BST codes) within 12 m, angle < 35 deg,
  one-way roads must match the NWB driving direction (RIJRICHTNG H/T), name match -3 / mismatch +2, road number
  (ref digits vs WEGNUMMER) match -4 / mismatch +4, motorway on a municipal street +6. 96-100 % of main classes match.
  WKD records are per wegvak with VAN/TOT = metres along it (Snelheden VAN/NAAR + KENM_RICHT direction). Applied per
  road (majority over samples): maxspeed (living_street keeps OSM: WKD woonerf data is unreliable; old value in
  osm:maxspeed), maxspeed:conditional (day/night), nl:kom, maxheight/maxweight/maxlength (C19/C21/C17 signs, min),
  lit (yes/no/limited), toll:hgv; r["official"] = {cover, width, lanes} (checked only: checks.py "official" problems
  + rule tests), r["official_rails"] = [(f0, f1, side)] -> _build_guardrails adds them (RANK roads). R.hectopunten =
  [(e, n, hm, side, road)] -> real hm posts with their number (props value). Props section 10 now has 6 floats
  (x, z, y, yaw, kind, value); TileBuilder sets props_stride (5 for older test packs).
- Infrastructure kit (2026-11-20): tools/models/build_infra.py writes
  assets/models/infra/*.glb + data/infra_kit.json (don't hand-edit either). Parts: piers pier_hammerhead (motorway
  viaducts), pier_bent (two columns), pier_wall (river blade), pier_slender (cycle bridges); abutment (spill-through
  landhoofd: Seat/Bearing/WingL/WingR/Slope/ConeL/ConeR/Toe, 1:1.5 stone front slope + quarter cones into 1:2 grass
  side slopes); embankment_slope (Slope/Toe/Verge); tunnel_portal (Frame/SignBand/Liner: immersed-tube portal, first
  20 m light panels, jet fans); guardrail (4 m Beam/Post + TerminalIn/TerminalOut lowered ends); concrete_barrier
  (4 m step barrier); gantry (LegL/LegR/Truss/Matrix/Panel) + gantry_cantilever (Leg/Arm/...); repeat pieces
  railing_post, cycle_railing_bay, lamp_bracket, drain_spout, guardrail_post. 24-2200 tris each.
  json: "frames" (point parts: +Z along the road/bridge axis, +X across; edge pieces + profiles: X = out away from
  the traffic, Y up, Z = X x Y = Basis(out, UP, out.cross(UP)), so one model serves both road sides), "parts"
  {name: file, kind, tris, nodes {node: tris, bounds, stretch, unit, place}, dims, assembly (per node position/scale
  as numbers or expressions in the part's variables H, W, S, D, L ...), attach, use (road classes, spans, heights)},
  "profiles" {name: reference line, parts [{colour, closed, points [[x, y]] ccw, normals per edge}], repeat [{part,
  at [x, y], spacing}], use}: viaduct_edge, cycle_bridge_edge, step_barrier_median/_edge, w_beam, trough_wall_cap.
  All glb nodes have identity transforms; stretchable nodes are modelled at unit length (Shaft 1 m high, Seat 1 m
  wide, Truss 20 m span, ...). Pier: H = ground to deck underside; Shaft scale y = H - dims.deck_seat_above_cap_origin,
  Cap at that height. Intended generator use: replace _pillar boxes with pier instances (MultiMesh per node kind,
  Shaft per-instance y scale), sweep viaduct_edge instead of the parapet quads on deep spans, abutment + cones where a
  span meets a ramp/embankment, embankment_slope instead of walls on low ramps, w_beam/guardrail in
  _build_guardrails, tunnel_portal instead of the portal quad (+ trough_wall_cap on sunken ramps), gantries before
  exits (junctions.ramps). Preview: tests/infra_shot.tscn -- /tmp/infra [overview under abutment tunnel trough kit kit_small kit_big gantry]
  (one run renders every view; it assembles everything from the json, so it is also the reference code: pier(),
  abutment(), linear(), sweep(), repeat()).
- Kit in the generator (2026-11-20, tools/map/infra.py, tile section 11 KIT = name table + instances (name, x, z, y,
  yaw, sx, sy, sz); game: KitMeshes.mesh("part/Node") from the kit json -> glb node, MapStreamer._kit_instances = one
  MultiMesh per node, small repeat pieces drawn to 450 m). _pillar: kit pier by infra.pier_kind (slender on SLOW_CLS,
  wall pier when the point is in water, hammerhead on motorway/trunk/primary >= 7 m, else bent; footing on the ground
  or water level - 0.4; old box only if no pier fits, collision box always). Deep spans: edge = swept viaduct_edge
  (cycle_bridge_edge on SLOW_CLS) + railing posts / drain spouts (infra.repeats, distance carried per side) instead of
  parapet quads; collision keeps the inner parapet quad. Open span meeting a solid ramp: kit abutment (W = width + 1.6,
  H = road - ground); full (slope + cones + toe) when H >= 3 and its footprint (infra.abutment_footprint) doesn't touch
  another lower road (Builder._blocks_road), else seat + wings in front of the old wall. Tunnel ends: kit portal when
  the ground is > 5 m above the road (x scaled to the width), old portal face only above the kit's top. Guardrails:
  swept w_beam + guardrail posts every 4 m (collision wall unchanged). Not yet: embankment_slope on low ramps,
  trough_wall_cap, gantries, step barriers in medians.
- Port + industry kit (2026-11-20; placed by tools/map/port.py, see below): tools/models/build_port.py (reuses build_infra
  helpers + palette, adds crane blue / hull / refinery colours) writes assets/models/port/*.glb + data/port_kit.json
  (same json conventions as infra_kit; extra "container_colours" {name: rgb, weight}). Quay pieces use the edge frame
  with out = towards the water; ships y 0 = waterline at design draught. Parts: sts_crane (30.48 m gauge, 65 m
  outreach, origin on the waterside rail; Boom rotates about dims.hinge to raise, Trolley/Ropes(unit y)/Spreader
  positioned by t, s), stacking_crane (RMG/RTG: Leg x2, RailBogies or TyreBogies, Girder modelled at 30 m span,
  scale S/30), straddle_carrier, container_20/_40 (38/50 tris, Body white for MultiMesh instance colour + Fixed dark
  details, no bottom) + container_stack (StackA/B/C, 4-high 40 ft far LOD), container_ship / tanker / barge (Stern,
  Mid repeated per unit 13/10/10 m, Bow at n*unit; ship: Deckhouse, Funnel, CargoA/B deck bays; tanker: Manifold;
  barge: Hatch or ContainerBay), pipe_rack (Bent every 6 m, Pipes unit 6 m), distillation_column (Shell unit 1 m y),
  flare_stack (+ Flame: unshaded material), chimney (Shaft unit 1 m, red/white Top), process_unit, horizontal_vessel
  (Shell unit 1 m z + heads), sphere_tank, bollard, fender, quay_ladder; profiles quay_edge (coping + kerb + wall to
  y -9, repeats bollard 20 m / fender 18 m / ladder 50 m) and crane_rail. 38-3300 tris each. "use" lists the OSM
  tags (man_made=crane/storage_tank/chimney/flare/pipeline/quay, industrial=container_terminal/refinery, landuse=port,
  harbour basins). Preview: tests/port_shot.tscn -- /tmp/port [overview terminal crane yard ship quay refinery
  refinery_high tanker kit flare] (terminal + refinery assembled from the json: sts(), stacking(), ship(), column(),
  chimney(), vessel(), rack(), MultiMesh containers with per-instance colours).
- Road furniture kit (2026-11-20; lamps, hm posts, trees, turbines in use, see below): tools/models/build_roadkit.py (reuses build_infra's
  palette + helpers) writes assets/models/roadkit/*.glb + data/road_kit.json (same format as infra_kit.json; "use" =
  which data places each part: WKD speeds/komgrenzen/height+weight limits/lit, NWB hectopunten, OSM traffic_signals,
  give_way/stop, noise_barrier, power=tower/line (design=donau|wintrack), fence/hedge/gate/cattle_grid, windmill,
  church, bus_stop, bicycle_parking, fuel, wind generators, trees). Parts: RVV signs sign_speed (A1) / _speed_end (A2) /
  _height (C19) / _weight (C21) / _stop (B7) / _give_way (B6) / _priority (B1) / _place (H1 front, H2 back) / _exit,
  each Pole (unit 1 m, stretch y) + Sign at Y (default 2.6); numbers via sign_digits (7-segment glyph nodes K*/W*/G*
  0-9, T, C = comma) on attach.number_face. Sign faces look -Z, so the reader's right is -X (faces_xy mirrors
  reader-drawn 2D shapes; text() in the preview lays glyphs out towards -X). direction_panel (unit Panel = infra
  gantry Panel + Arrow/Shield/EShield), traffic_light (+ _arm mast with per-lane heads), signal_cycle/_ped (Lamp*
  nodes modelled dark = off, json "emissive" = lit colour), noise_barrier (5 m bay, Panel/Glass, stretch y),
  crash_cushion, reflector_post, bollard, hm_post (replaces Props.hm_post), lamp_urban/lamp_motorway (edge frame,
  Base/Pole/Arm/Head/Light; replace Props.lamp), wind_turbine (Hub/Blade pivot at the origin; replaces
  Props.turbine), pylon_donau / pylon_wintrack / mv_pole (attach.conductors + earth_wire for catenaries), fence_farm/
  _mesh/_wood, hedge, farm_gate, cattle_grid, windmill (Sails pivot), church_tower, bus_stop, bike_rack, fuel_station
  (fictional brand), tree_oak/lime/poplar/conifer/willow/birch (Trunk + faceted Crown; replace Props.tree). json
  "materials": Glass* nodes transparent, Light/Lamp* emissive. 38-1470 tris (signs/posts/lamps/fences < 150).
  Preview: tests/roadkit_shot.tscn -- /tmp/roadkit [signs small small2 big trees street street_top polder
  polder_wide motorway gore] (assembles everything from the json: put_sign(), sig(), signal_arm(), street_lamp(),
  run()/noise_run()/fence(), pylon() + wires(), turbine(), windmill(), text()).
- Kit placement 2 (2026-11-20): section 11 rows are (name idx, x, z, y, yaw, sx, sy, sz, rgb24 or -1) with a u32
  stride after n (TileBuilder._kit still reads old 8-float packs: a u32 < 64 there = stride). KitMeshes.KIT_FILES =
  infra + port + road kit; KitMeshes.merged(part, xforms, only, key) merges a part's nodes into one mesh.
  tools/map/port.py (build(B) after _build_props): man_made=crane within 45 m of water > 20,000 m2 -> sts_crane on
  the waterside rail (random trolley/spreader), other cranes -> stacking crane over the feature's min-rect (span
  20-40 m) + a container_40 block (+-32 m, random tiers, container_colours); chimneys (height tag or 100 m), flares;
  container ships along groups of >= 2 STS cranes (12-22 bays, >= 90 % in water, random draught). Build prints
  "port kit: sts, stacking, containers, ships, chimneys, flares" (122/254/30.8k/17/68/4).
  Props: kind 0 lamp_urban, 1 hm_post, 2 lamp_motorway (motorway/trunk + links, 1.4 m out); MapStreamer.prop_mesh,
  PROP_YAW turns the old prop frame (+Z to the road) into the kit frames. Trees = road kit tree_<species> (Props.tree
  fallback), turbines = MapStreamer.kit_turbine (Hub + 3 Blades in a rotor node).
- Road furniture in the generator (2026-11-20, tools/map/furniture.py, build(B) after port.build): load_region keeps
  R.furniture ({kind, geom, tags}: noise_barrier / fence / hedge / cattle_grid / line / minor_line / windmill /
  bus_stop / stop, via _furniture_kind) and R.power_nodes (tower/pole tags by rounded E/N). junctions.marks(...,
  spots) fills B.sign_spots (kind, p, t, lo/hi = inbound lanes right of p, z, road, node). Placed: B6 give-way (B7
  where an OSM highway=stop is within 25 m) on minor legs + roundabout entries; traffic_light (pole) or
  traffic_light_arm (>= 2 inbound lanes or >= 70 km/h; one head per lane + a pole head) beyond each stop line;
  A1 speed signs where a road's maxspeed differs from every road it meets (for traffic entering it), H1 place-name
  signs where nl:kom starts, C19/C21 with the value where maxheight/maxweight starts (stacked under the first
  sign); size 1.5 on motorway/trunk/>= 90, 0.67 at <= 30. Signs stand 0.9-3.5 m beside the edge, never on another
  road surface. Noise barriers (5 m bays, glass when material=glass, face towards the nearest road), fences (mesh /
  wood / farm by fence_type), hedges, all skipping segments on roads/water; pylons (Donau, Wintrack by design, MV
  poles below 50 kV) at every power line vertex + sagging wires as 3-sided tubes in the lit mesh; windmills (sails
  to the SW; the building footprint there is dropped from bld_by_tile); bus shelters (shelter=yes, else just the
  pole) 1.5 m behind the kerb on the stop's side; cattle grids; hm numbers (white glyphs, "12,3") on every hm post.
  Glyphs: Placer.text() = road_kit sign_digits rules. Build prints "road furniture: ..." (Rotterdam: give-way 2.3k,
  speed 2.4k, place 710, C19 221, C21 78, lights 680 + arms 1.2k, Donau pylons 970, 800 wire spans, windmills 35,
  bus stops 1.2k, noise barrier 50 km, farm fence 730 km, hedge 130 km, hm numbers 6.9k).
  Game: kit Glass* nodes use a transparent material; KIT_NEAR parts (signs, fences, hedges, lights, bus stops,
  MV poles, small repeat pieces) draw to 450 m, digits to 160 m, pylons/windmills to 4 km. KitMeshes.warm() loads
  every kit glb at MapStreamer._ready (~40 ms) so a tile's first use of a part doesn't stall (was ~50 ms);
  kit MultiMeshes then cost 2-6 ms per tile on the main thread (tests/tile_bench.gd prints it).
  Not yet: church towers, fuel stations, gates, direction panels/gantries, crash cushions, reflector posts,
  windmill/turbine sail spin, place names on the H1 face, lit lamps at night.
  Building palette follows the kits (building_gen.gd): anthracite frames/tiles, GALV loading doors + metal roofs,
  brick plinths (concrete on apartments/offices), CONCRETE_LT coping on parapets, wall shade 0.92-1.0;
  build_map INDUSTRIAL cladding = GALV / GALV_DK / CONCRETE_LT / green-grey / dark green.
- Drive space (2026-11-20, tools/map/drivespace.py, built in Builder.__init__ right after road_tree, deleted at the end
  of __init__; drivespace.get(B) rebuilds it): one rule for every placer - nothing inside a road's drive space = its
  road_polys surface from r["h"] up to the rulebook free_height (normal) of its class. ds.clash(geom, zmin, zmax,
  ignore) / clash_many (vectorised; height sampled at the overlap's vertices; clash = top > road + 0.1 and bottom <
  road + free height); ds.related(i) = i, pred, succ + same-class pieces carrying on within 30 deg at an end node;
  kinds MOTOR / SLOW / FOOT. Piers: _place_pier slides a pier whose footprint (columns + 0.5 m, cap + 0.3 m;
  drivespace.pier_footprint, collision boxes follow the kit columns) meets another road up to 0.45 x PILLAR_SPACING
  along the deep span (2 m steps), else leaves it out. Walls (ramp/trough, tunnel, bridge edge parapets, abutment
  faces + kit, portal faces) are dicts in _cands and _cut_cands cuts each segment where a motor/cycle road passes
  through it (within 0.1 m, cut 0.5 m beyond; footways don't cut: sidewalks are mapped at the kerb); bridge edge
  band starts at the deck surface (the slab is the clearance rule's job). Guardrails: pieces <= 2 m tested with the
  beam 1 m clear of other roads (opposite carriageway = anti-parallel one-way road, and non-motor roads: only not
  touched), no median rail where the median is < beam + 0.6 m, runs < 12 m dropped, ends get kit
  guardrail/TerminalIn/Out inside the run (none next to a structure or in a narrow median). Signs/lights (_free:
  0.2 m, 3 m tall), bus stops (1 m), fence/hedge/noise barrier chords (+0.25 m), pylons, props (lamps/hm posts
  0.3 m), port cranes (legs; terminal service ways ignored), containers, chimneys/flares, buildings (now buildings.py,
  see "Buildings vs roads"): skipped/moved/dropped. Build prints "drive
  space: <placer>: moved/cut/dropped ..."; env NLMAP_DRIVESPACE_WHERE=<file> dumps where (placer, what, e, n),
  NLMAP_DUMP_ROADS=<file> pickles roads + road_polys for offline probing. Trees were already cleared in 2D.
  Lane sweep leftovers on the test tiles are lane-drop tapers (graph lanes run on where the surface tapers) and
  roads overlapping at different heights (clearance), not placements.
- Detect checks + placement report (2026-11-20, checks.py overlaps/markings/placement, tools/map/report.py). "overlap":
  driving lanes (centreline +- lanes' half width, so shoulders/corners/swept paving/paved medians don't count) of two
  drivable roads overlapping > 1 m2 at |dz| < 1 m, not pred/succ/nbrs, outside 30 m of a node both share (also via a
  < 60 m connector), slip roads / same-direction pieces exempt when they or their neighbours share a node within 150 m.
  "marking": B.marks_meta (parallel to marks_by_tile: ("line", road, is_edge) / ("junction", jq idx) / ("gore", gq idx,
  n_gore)); spot["q0"] = first junction-mark quad of each sign spot. Tests: on the pavement (0.3 m; reported > 0.6),
  height vs the visible surface (draped highest-priority at-grade road, or any built road; reported > 1 m, or > 0.25 m
  away from junctions), lines across another road > 30 m from junctions, give-way apex towards the traffic. Problems
  carry "at" = the quad. Placement: B.placement = report.reset() in Builder.__init__; placers call report.skip(src,
  reason, p) (junction_signs, linear, port cranes, marks, gores), report.found/placed (linear metres), report.seg
  (guardrail segments), report.structures (_build_elevated phase 2); checks.placement derives the rest (sign spots vs
  legs, signal nodes vs junctions, official rails per road/side, piers, hectopunten vs props) -> build-log table,
  problems.json "placement", kind "missing" (warn) for skips within 15 m of motorway..secondary. Gore/splitter hatching
  now follows the road height (junctions._z_along; was flat at the mean). In the 7 GB cloud box a full --cache pickle
  OOMs (pickling needs ~1 GB extra over the ~5 GB builder): set elev_by_tile/kit_by_tile/bld_by_tile/lu_trees to None
  first (checks don't use them), then pickle (~0.9 GB).
- Junction areas (2026-11-21, round 1 of the junction fix; Jessie's B reports 2026-11-21_16-12-32/16-14-14/16-15-20/
  16-16-02 = spots report_*): junctions.areas(junctions, roads, road_polys) after swept paths (road_polys final) joins
  the OSM nodes of one intersection: a leg reaching another junction node on its own road within link_signals 55 m
  (both signalised) or link 35 m when that connector is one-way (turn/slip lane) or runs between dual carriageways
  at both ends (dual(): a one-way non-minor leg); clusters never span > max_span 100 m (rulebook junctions.area).
  Signalised single nodes are areas too; roundabouts are left out. Cluster = members, legs (external (node, leg)),
  internal (roads with no external leg), mouths (d where a leg leaves the other cluster surfaces), poly = inner
  connectors + each leg's own surface up to its mouth (zone = its centreline segment buffered half + 15 m, flat) +
  hull of the member nodes + 1 m (a convex hull of the mouths swallowed short legs' stop lines). B.jareas.
  junctions.cluster_junctions -> B.mark_junctions (clustered nodes replaced by one junction per box with its
  external legs, major recomputed, node_p per leg); marks() uses the box's roads as "others", skips marks of
  plain junctions inside a neighbouring box (boxes arg), spots carry "cluster". _build_markings: inside a box
  (buffer -0.3) no lane/centre lines, inner connectors no lines at all (at-grade roads only). signals.py groups
  controllers by spot cluster (loose nodes: 45 m single-linkage). checks.junction_boxes: marks inside a box (error),
  signalised box without stop lines, box > 160 m. checks.placement counts legs per box (inner connectors carry no
  marks). Rotterdam: 2,512 boxes (2,319 multi-node, 2,667 inner connectors), 18.4k line pieces removed, signals
  595 intersections / 1,916 approaches (was 492 / 3,767 incl. inner pieces) / 4,604 heads (7,211), 101 marks still
  inside a box. NLMAP_DUMP_JUNCTIONS=<file> pickles roads + polys + junctions after marks (offline: /tmp/jx/probe.py
  pattern: junctions.areas + cluster_junctions + marks in ~40 s instead of a 20 min build).
  Stop line position (2026-11-21, junctions.stop_distance, used by marks() and as each leg's box mouth): d0 = where
  the leg's centre line leaves the other roads' PLAIN carriageways (_carriageway: centre line +- width/2, no corner
  fillets / swept paving / shoulders; it used to be the full surfaces, so lines sat inside the flared corners);
  signals: further out until the surface across the leg (_chord over the box roads) is back to the leg's own width
  + 0.6 m (kerb straight again); a cycle path / footway crossing the leg between d0 - 2 and d + 8 m moves the line to
  1 m before it; cap d0 + 15 m. Give-way: d0 + 1 + back. Stop line -> crossing carriageway edge: signals median
  1.9 -> 6.7 m (p25 3.6, p75 9.4), give-way 2.6 m. Box legs end at the stop line, so lane lines stop there too.
  Round 2 = "Junction boxes in the road graph" below. Not yet: footway / pedestrian areas
  drawn over junctions (light grey patches), report_2026-11-21_16-14-14 still has a 0.44 m height kink 15 m ahead.
- Buildings vs roads (2026-11-21, tools/map/buildings.py resolve(B), in Builder.__init__ right after the drive space,
  replaces drivespace.filter_buildings; Jessie's "building on road" reports = spots group buildings). Rule: at ground
  level the road wins. Loader keeps the whole outline (all outer rings minus inner rings; was only the first outer ring)
  and a meta dict as 5th style element (buildings.meta_of: oid, building=, layer, min_height, building:min_level).
  Per building vs the drive space of MOTOR roads in its height band: road surface >= 2.5 m above its ground = road on
  its roof (roof parking without level tags, e.g. IKEA Barendrecht) -> top capped 0.25 m under it (meta top_abs, flat
  roof); passage/covered/bridge over it -> kept; elevated (layer >= 1, min_level, min_height, building=bridge) with
  a road centre line >= 3 m through it -> lifted to road + free height (meta base_abs, >= 3 m tall, roof byte flag
  R_LIFTED 0x80 -> building_gen.gd draws an underside, no plinth); layer < 0 under a road -> dropped; else trimmed:
  footprint minus (road surfaces + 0.5 m kerb), pieces < 6 m2 or narrower than 1.5 m (2A/P) go, < 40 % left ->
  dropped. Then water (minus piers/quays; houseboats exempt), then building vs building (> 1 m2: the bigger wins, the
  smaller is trimmed / dropped; a smaller one >= 2 m taller and >= 90 % inside = tower on a podium, both stay), then
  holes are split into hole-free pieces (tile section 9 takes one ring). _fit_buildings_under_bridges honours
  base_abs/top_abs. Loader drops service/footway/steps/corridor/pedestrian/platform ways with indoor=yes or a level
  != 0 without bridge/tunnel (deck/rooftop parking aisles drawn on the ground). Rotterdam: 499,412 -> 497,646;
  trimmed by roads 6,362 (89,000 m2), small sheds / thin outlines at roads dropped 1,960, mostly on the road 34,
  capped 31, lifted 26 (+10 min_height), water trimmed 398 / dropped 266, building vs building trimmed 3,115 /
  dropped 51, courtyards split 333; ~26 s. checks "building": 84 errors / 875 warnings -> 0 / 3 (+ new "through each
  other" rule test). Game: greenhouse Venlo roofs are clipped to the footprint per row (they covered the whole
  rotated rectangle: glass over roads, ditches and neighbours in L-shaped greenhouses). Debug: NLMAP_DUMP_BUILDINGS=
  <pkl> before resolve (buildings.replay(pkl, ahn) reruns it in ~30 s), NLMAP_BUILDINGS_WHERE=<json>.
- Generator audit (2026-11-21, Fable 5.2; project doc `claude/generator-audit.md` = findings + proposed order; read it before
  larger generator work). Fixed 2026-11-21 (audit step 1): (1) Builder._road_polygon buffered the OSM r["line"] for draped
  two-way / minor roads while markings, heights, graph use the smoothed r["c"] (28 % of 52k roads > 0.5 m apart, 108 km) -
  now LineString(r["c"]) (ends are pinned to the OSM nodes by smooth_line); checks.markings still tolerates 0.6 m;
  (2) r["rel"] / r["elev"] were set in finish() only: Builder._set_rel(r) now refreshes them at the end of _profile_pass
  (changed roads) and in _blend_merges; r["n"] / r["s"] refreshed after the lat_refs offset in _link_roads; one SLOW list
  (rules.SLOW; drivespace keeps its own kinds). (3) one surface rule: see "One surface per place" below. Still open: (4) heights = ~10
  passes with 7 slope limits and 4 node-height definitions; (5) _level_crossings only knows centre lines crossing on
  different layers (parallel / stacked roads missed). Where the errors are: 86 % of main-road sweep errors on 29 % of the
  length (two-level crossings 39 %, built ramps/troughs 28 %, built-meets-draped seams 19 %); estimated decks near 16 %.
  tools/audit/*.py re-measure this (causes.py = errors by kind of place, linec.py, stale.py, link.py; env AUDIT_PKL =
  a NLMAP_DUMP_PROFILE pickle, AUDIT_SWEEP, AUDIT_PROBLEMS, AUDIT_BOT; run through /tmp/heavy.sh).
- Safety net (2026-11-21, audit step 2). tools/map/minimaps.py [names] [--keep DIR] [--list]: small hand-made maps (OSM
  ways in metres around E 500000 N 5750000 + SynthTerrain = ground function + optional surface-model deck) run through
  the WHOLE generator (load_region, Builder, checks, one build_tile, road graph) in < 1 s each, with expected answers
  (no errors of any kind unless allowed + named checks). Maps: t_junction, kinked_bend (asphalt on the centre line;
  fails on the pre-fix code), viaduct_measured / viaduct_new (clearance >= 5 m, ramps within grade), slip_road_merge,
  roundabout, footbridge_over_road, tunnel_under_canal, building_beside_road (trim + skybridge lift). Run it after
  every generator change (RESULT ok n of n); add a map for every class of bug fixed. tools/map/scoreboard.py: build_map
  writes <out>/<name>.score.json after the checks (check:<kind>:<sev>, rule:<test> failed) and prints what got
  better / worse against the previous score file in that folder (a different --only set is flagged); fold in a
  sweep / spot / bot / minimaps result with `scoreboard.py <score> --sweep .. --spots .. --bot .. --minimaps ..
  [--compare old]`. Flake: on 2026-11-28 one run said FAIL 18 of 19 and 22 reruns (incl. PYTHONHASHSEED 1-10)
  passed; its output was lost (piped through tail -1) - always keep the whole minimaps output, and if it fails
  again find out which map and why. tools/audit/replay_profile.py [current|other build_map.py] [pkl]: the profile pass offline (~3 min).
- One surface per place (2026-11-22, audit rebuild A part 1, tools/map/surface.py). resolve(roads, lines, prio, idx,
  polys, pts) = THE surface rule (most important draped road, then nearest centre line; prio = GROUP_PRIO x 10 +
  RANK = B.road_prio, also on tile jobs); Builder._heights calls it. conform() runs right after _blend_merges: every
  draped road (not elev, H 0), from the most to the least important, takes the height of the draped road of a
  HIGHER prio (equal roads crossing are left alone: forcing one flat across the other made kinks) whose surface its centre-line vertices lie in (+ one vertex beyond the edge, never
  a free end unless that road really meets it at the node); the straight-on continuation of the same road and
  differences > 2 m are left alone; it leaves the conformed stretch on a cubic vertical curve (value + slope
  matched) back to its own profile within 15-60 m (|delta| / 2 %), free ends pinned. rel is refreshed, elev stays
  (they stay draped). So markings, signs, graph (AI, GPS), drive space - which follow a road's own profile - agree
  with the drawn ground. surface.lane_sweep() (checks.surface_sweep, kind "surface", in batches of 250k points):
  every lane of the draped non-service roads over the resolved surface at 2 m: "off" = surface > 0.25 m from the
  road's own height, "step" = > 0.45 m in 4 m where the lane passes onto another road (steps inside one road's own
  profile are the slope / bump checks'); one problem per road + kind, rule tests "surface: ...".
  Stacked roads (audit finding 5): Builder._stacked(i, line_tree) = roads on another layer that structure i runs
  over / under without the centre lines crossing (i's centre line >= 8 m inside the other's carriageway - 1 m, no
  shared end node); they count in _structure_height (diff_down), _deck_profile (deck lying on the road below =
  unseen -> heuristic) and _level_crossings (3 points per pair). Rotterdam: 5 pairs. Report-tile build vs the
  build before (whole-map checks): markings at the wrong height 851 -> 716, marking errors 75 -> 63, joints 2/5 ->
  2/6, bumps 0/19 -> 1/34 (side roads entering a main road on a slope), 28k roads conformed; lane sweep 175 steps,
  298 of 4.9 M points off; report spots 23 -> 22 failing. The scoreboard caught two regressions on the way (fades
  reaching a road's far end: joints 2 -> 15; equal roads forced flat: bumps). checks.markings: a built
  road's own line is tested against that road (stacked false alarms). minimaps: side_road_on_slope, stacked_roads, signal_junction (12 maps).
- One road-surface builder (2026-11-22, audit rebuild B part 1; rulebook "earthworks"). Before: a road more
  than 0.3 m off its ground profile was "elev" = a ribbon of lanes + shoulders with the ground cut away under it and
  concrete walls to the ground on both sides (no junction corners, seams against the draped roads, ribbons
  overlapping). Now ONE rule, Builder._built_mask -> r["built"] per vertex: a structure only where it is a tunnel
  (H < 0, the whole way) or a deck with air below it (h - bare-earth DTM under the centre line r["gd"] >= DEEP_BRIDGE
  3.5 m, bridges H > 0 >= 2 m; a road following its own ground profile g within LOW_RAMP is never a deck, g may
  be the surface model on a sand body). r["elev"] = the road has structure vertices (NOT "off the ground" any
  more: use Builder._offgrade(r) for that). Everything else is a ground road: its road_polys surface (with junction
  corners, swept paving) is drawn in the ground cover at the road's own height, it takes part in conform(), junction
  detection, the surface sweep. _set_rel refreshes rel / built / elev. Mixed roads (deck + ground parts): the
  ground segments go into the cover per segment (low_by_tile), the deck segments are ribbons as before.
  Builder._decks_over_roads (after conform): a ground road whose surface (centre or edges) lies >= 2 m above
  another ground road's surface is a deck there (a street over a trough whose bridge way is mapped too short,
  a ramp over a sunken road), not for roads it joins (pred / succ / nbrs: gores). Rotterdam: ~880 vertices of
  ~370 roads.
  Builder._earthworks (end of _build_elevated): every side of a ground road >= min_height 0.5 m above / below the
  terrain beside it (153k segments) is a bank, a wall, or nothing. 4 probe points out to the toe (height /
  side_slope 0.5 = 1:2): another road's ground surface whose height differs more than wall_slope 1.0 x distance +
  0.3, a building or rail the bank would move by > 0.3 m, or a tunnel the bank would dig into -> retaining wall
  (inner face / parapet, top cap, outer face; stands in a 0.35 m strip cut out of the ground at the edge:
  cut_by_tile; goes through _cut_cands with test line 1 m inside the edge, so it only gives way to a road that
  really passes through, not one overlapping the edge by a sliver). Probe at 0.35 m on another road's surface at
  about the same height -> nothing (junction, merge). Else a bank: fit_by_tile rows (strip quad + edge heights);
  build_tile adds the strips as a grass verge layer (toe vertices) and Builder._fit_terrain (in _heights, also for
  tree heights) keeps free terrain within side_slope x distance of the road height. Rotterdam: bank 415 km,
  retaining wall 55 km, onto another road 45 km.
  Tunnels: the approach roads now lie on the ground at tunnel level, so (1) cover_clip: a ground road at a
  tunnel's level stops at the tunnel footprint (unpadded edges) in the ground cover; (2) a 0.5 m strip is cut
  across the road just inside each portal (the land over the tube was joined to the approach like a curtain);
  (3) _over_tunnels lifts only free points whose NATURAL height is > tunnel road + 2.5 m (roads keep their own
  height; ground at tunnel level beside the tube is not "over" it).
  Memory (7 GB cloud box, killed around 5.5 GB): build_map now builds the tiles first, drops the tile-only bins,
  then runs the checking pass; trim_memory() (gc + malloc_trim) prints the footprint per stage. A full
  NLMAP_DUMP_ROADS no longer fits: set NLMAP_DUMP_TILES="tx0,ty0,tx1,ty1;..." (same format as --only) to dump
  only those tiles' roads; tools/audit/probe_point.py <dump> e,n [e,n ...] [R] lists what the generator has at a
  point (roads with H / elev / h / rel / reld / built, bank strips, cut strips, tunnel-mouth clips) - use it
  with tests/probe_profile.tscn (raycasts of the finished surface) before guessing.
  minimaps (14): viaduct maps check banks + fitted terrain, tunnel_under_canal the mouth clip,
  trough_beside_street (wall on the street side, slope on the open side), street_over_trough (deck over).
  Rulebook earthworks.wall_below (99 = off): sides deeper than that under the ground are always walls (concrete
  trough instead of a grass cutting); 3.0 was measured: +37 sweep contacts on the report tiles, so off.
  Result on the 52 report tiles, Godot lane sweep of the finished map (lane_sweep_test `tiles=` takes the same
  ";"-separated ranges as --only; same pack, before -> after): problems 869 -> 825; error length 1,348 -> 1,164 m
  (count 151 -> 153), warning length 7,560 -> 6,132 m; surface steps on main roads 424 -> 276 m, obstacles
  660 -> 576 m, no surface 64 -> 108 m (A20 near E 424.58k: a link 2 m above the motorway it joins; A15 E 417.68k:
  an estimated link deck 2 m over the motorway; A24 Blankenburg); report spots 22 -> 20 of 51 failing (15-22-57,
  15-24-35 fixed, none broken). The build's own checks count MORE now, mostly because ramps are measured as
  ground roads for the first time (surface errors 11 -> 65, junction marks in boxes 146 -> 160, marking errors
  63 -> 74, building on road 0 -> 5, slope 12 -> 15, bump 1 -> 3): the next scoreboard comparison starts from
  these numbers. Six builds on the way; the first cut was worse (869 -> 1,015: decks judged by the ground
  profile instead of the bare earth, tunnel mouths closed by the land above, roads lifted by _over_tunnels).
  Part 2a (2026-11-22 evening). (1) Tunnel approaches are concrete troughs (Jessie: "the realistic look"; rulebook
  earthworks.trough): from every main-road tunnel (cls in RANK, >= min_tunnel 25 m) a search along end nodes over
  roads of the same class family (X / X_link) up to reach 250 m; their sides more than depth 1.0 m below the ground
  get retaining walls with a 0.6 m concrete margin at road level between the road edge and the wall (shelf quad +
  collision; the cut strip covers margin + wall) - not where another road's surface lies within the first two
  probes (between the carriageways of one trough, at merges). Rotterdam: 29 km of trough walls (walls in all
  82 km, banks 393 km). Cycle / foot underpasses and building passages keep their banks. (2) surface.resolve
  blends equal roads: where several roads of the top class share a point and are within BLEND_MAX 1.0 m of the
  owner's height, the surface = their heights weighted by how deep the point lies inside each surface (0 at its
  edge), so it is continuous where the owner changes (parallel carriageways, merges, crossings of one class).
  Build's own sweep: steps between roads 293 -> 186, surface errors 65 -> 40. minimaps (15): equal_roads_blend,
  trough_beside_street now expects a walled trough. Godot lane sweep on the report tiles (before rebuild B ->
  part 1 -> part 2a): problems 869 -> 825 -> 835, errors 151 -> 153 -> 160 (length 1,348 -> 1,164 -> 1,196 m),
  warning length 7,560 -> 6,132 -> 6,156 m; report spots failing 22 -> 20 -> 19 of 51. The +10 problems are the
  price of the trough walls (contacts in the Maastunnel / A20 approaches). tools/audit/sweep_places.py <sweep>
  <dump> [error|warn] = sweep problems by what is built there; main-road errors after part 1: on decks 33 %
  (parapet contacts on narrow two-way decks, merging decks at slightly different heights), plain 20 %, two
  levels 13 %, deck/ground joints 10 %, earthworks 9 %, tunnels 9 %, overlapping ground roads 6 %.
  Part 2b (2026-11-22 night): decks. (1) Deck conform, right after the ground conform in Builder.__init__:
  surface.conform(draped = motor roads with structure vertices, equal=True) - a deck whose centre-line vertices lie
  in a bigger deck's surface (higher class, or the same class with more lanes / wider: conform's _order_key) takes
  its height there; ribbons simply overlapped with a step. Guard "do no harm": a road whose worst kink (2 m + 2 m)
  would grow by more than 0.1 m keeps its own profile (23 of 200 on Rotterdam; without the guard and with path
  decks included: 696 roads changed, bump errors 3 -> 10, path clearance 6 -> 10 failing). Path decks are left
  alone. (2) earthworks.deck_margin 0.5 m: deck ribbons (surface, collision, edge profile, underside) are that much
  wider on both sides - a kerb strip between the lane edge and the parapet (lanes at the edge of narrow two-way
  decks touched the parapet). road_polys / drive space of decks are unchanged. Godot lane sweep on the report tiles,
  part 2a -> 2b: problems 835 -> 747, errors 160 -> 139 (obstacles 82 -> 63; length 1,196 -> 1,044 m), warning
  length 6,156 -> 4,940 m, report spots 19 of 51 failing (same). Whole chain from before rebuild B: 869 -> 747
  problems, error length 1,348 -> 1,044 m, warning length 7,560 -> 4,940 m, spots 22 -> 19. Build's own checks vs
  2a: clearance errors 12 -> 11, slope errors 15 -> 14, bump warnings 58 -> 64, max-grade rule 101 -> 109 (decks
  that follow another deck get slightly steeper), marking errors 74 -> 80. No minimap for the deck conform yet
  (a synthetic surface model can't give two overlapping decks different heights).
  Not yet (part 2c): decks have no junction corners / swept paving (road_polys of decks are not drawn); equal decks
  side by side are still two ribbons; deck / ground joints (10 % of main-road errors);
  steps where parallel trough carriageways of equal class overlap at slightly different heights (were two
  overlapping ribbons before, now one surface with a step: 295 in the build's own sweep, was 84 without the
  ramps counted); markings on mixed roads use the ribbon offset on their ground parts; bank strips are not
  clipped where they run under another road's deck (piers stand on the natural ground).
- Clearance for every layer (2026-11-21, Jessie's clearance reports 15-19-10 .. 15-25-02 + skybridge 15-39-49):
  _compute_heights: steps/elevators are never decks (H 0, ramps at the steps' grade: rulebook steps max_grade.normal
  0.5); cycle/foot tunnels sit free height + light deck + clearance.slow_tunnel_cover (0.4) below the ground (~3.5 m,
  was a road tunnel's 8 m); footbridge / cycle-tunnel ramps spread only over path vertices (propagate(blocked=
  nonslow_v)) and a path tunnel doesn't fix the height of a road node it ends on, so they no longer lift / sink the
  roads they meet (elevated ways 13.0k -> 9.6k); a path ending on a road node blends to that road's height. Rule loop:
  a heuristic deck under a measured / locked one is lowered (whole heuristic group, or a cone on its own deck; kept
  >= its ground + 0.3, join_decks treats it as fixed) - the Erasmusbrug north footbridges sat inside its deck; a
  deck over another structure is raised even when the lower one is raised (only ramps below are left to ceilings);
  path tunnels go deeper even under a dipping road; an untagged way on a higher layer lifted > 0.5 m off the ground
  (ramp to a footbridge whose bridge way starts too late) gives the way below a ceiling (ramp_ceil, dropped again
  when the ramp comes down). Ceilings under fixed structures / ramps may dig a path in up to clearance.dig_slow
  (2 m; roads dig_road 0: a dug road stepped at the next junction), carried along the network (csrc_dig), and win
  over the end blend onto a deck (Beukelsbrug: the quay cycle path climbed into the road bridge 20 m before its own
  cycle bridge). Rail crossings: railway=tram uses rulebook free_height "tram" (4.6 / 4.2) via R.rail_kinds.
  checks.clearance (own function): structures and lifted ramps (h > g + 0.5 on either side), rule-test rows per
  layer pair "clearance road|path over road|path|rail". NLMAP_DUMP_HEIGHTS=<file> pickles the inputs of
  _compute_heights (roads after ground profiles, rails, water, patches, buildings); NLMAP_DEBUG_WAYS=<ids> prints
  each vertex's height source; offline loop = Builder.__new__ + those attrs + _compute_heights + checks.clearance
  (~1 min). Rotterdam (offline, same input): clearance fails 46 -> 18 (path/path 23 -> 9, road/path 9 -> 1,
  road/road 8 -> 1); road joints 7 -> 4 errors; path joints (not a check kind) 19 -> 38 errors, mostly path
  structures meeting roads they no longer drag along (Maastunnel cycle tube shafts, Overblaak). Left: ramps whose
  bridge tag is on the wrong piece over roads (no dig for roads), A15/A16 Ridderkerk stack (66 m heuristic piece
  between measured decks), path-under-path data at Nieuwe Passage / Erasmusbrug steps. --only build of the report
  tiles: checks clearance 17 errors (rule tests path/path 9, path/road 5, road/path 1, road/road 1, path/rail 1),
  joints 3 / 3. spot_test report_2026-11-21: 28 -> 26 of 51 fail (15-19-10, 15-20-34, 15-23-06 pass; 15-21-11,
  15-22-57, 15-25-02 lost their headroom failure, kinks left; 15-21-43 now tilts on the steeper steps).
  Paths drawn once: _drawn_by_other leaves out segments of a built cycle/foot path lying on a higher-ranked road's
  surface within 0.8 m in height (shared paths / sidewalks mapped on bridges; ~11k segments) - no z-fighting.
  Skybridges: lifted by buildings.py (base_abs / R_LIFTED, see "Buildings vs roads"); the branch's own
  _raise_buildings / B_SKYBRIDGE path was dropped at the merge (2026-11-21) - building_gen.gd still draws kind 10
  (ribbon windows, closed underside) and checks skip it, but nothing emits kind 10 now. Path report spots carry "headroom": 2.5 (a
  path's free height, not a truck's).
- Sign text (2026-11-28): tile section 12 = u32 string count, strings (u16 length + utf-8), u32 n, u32 stride 10,
  rows (string idx, x, z, y, yaw, cap height, max width (0 = any; longer text is condensed), rgb24, align 0 centre /
  1 starts at the anchor / 2 ends there, flags 1 = bold). Anchor on the baseline; text faces local -Z of
  Basis(UP, yaw) and reads towards -X (same frame as the kit sign faces). Generator: furniture.Placer.label(txt, base,
  az, x, y, z, cap, rgb, align, max_w, bold) -> B.texts_by_tile (make_job copies it). Game: scripts/map/sign_text.gd
  (SignText: one TextMesh per character, cached in cap-height units; Barlow Semi Condensed SemiBold/Bold, SIL OFL, in
  assets/fonts/; tile_mesh() -> one MeshInstance "SignText" per tile, MapStreamer.TEXT_RANGE 700 m; cull disabled;
  tri() keeps Godot's winding). tools/map/pack_texts.py <pack> [substring] lists the text rows (E N y yaw cap text).
  Placer.put takes colour= (rgb 0..1) for per-instance tinted nodes.
  Uses: H1 place-name signs (name = official WKD_KOM_BORDEN KOM_PLAATS -> tag nl:kom:place, "Gem. X" when
  KOM_GMNAAM differs -> nl:kom:municipality; back face = H2 with a red bar), exit numbers at gores, direction panels.
- Motorway signage (2026-11-28, tools/map/signage.py, called from furniture.build): (1) for every B.ramps exit off a
  motorway/trunk: a gantry_cantilever ~300 m before the diverge (on the upstream main piece, leg 1.6 m right of the
  paved edge, free of other roads / drive space) with a blue Panel over the right lane: the slip road's OSM destination
  (";" lines, max 3), the exit number (junction:ref, else the motorway_junction node within 60 m: R.exits) in black
  on a white plate, destination:ref boxes (A red / N yellow / else white); a second panel over the other lanes with
  the main carriageway's destination after the diverge when mapped; (2) sign_exit with the number at the gore;
  (3) MSI matrix gantries: cantilever with one Matrix per lane on ground pieces of one-way motorway carriageways
  (>= 2 lanes), greedy >= 750 m apart per direction. build_map writes map_data/<name>.matrix.json (face centre E/N,
  y, kit yaw, lane, lanes). Game: scripts/traffic/matrix_boards.gd (MatrixBoards, node in main next to
  TrafficLights): heads within 1.5 km get a node; blank, or 50 / 70 in a red ring with flashing amber lamps when >= 3
  AI vehicles 0-600 / 600-1300 m ahead in that direction average < 40 km/h. Not yet: lane crosses / arrows, the panel
  at the gore, route shields on main carriageway panels without destinations, panels on trunk roads.
- Scenery kit (2026-11-28): tools/models/build_scenery.py -> assets/models/scenery/*.glb + data/scenery_kit.json
  (KitMeshes.KIT_FILES): cow_holstein, cow_brown, sheep, bench, waste_bin, underground_container, post_box,
  flagpole, picnic_table, plate (unit white sign plate, tinted per instance); parts car_hatch/estate/suv/city, van
  point at the traffic glbs (Paint tinted per instance, Fixed). All in MapStreamer.KIT_NEAR (450 m).
  tools/map/scenery.py (from furniture.build): OSM points bench / waste_basket / recycling (container) / post_box /
  flagpole / picnic_table (loader _furniture_kind) facing the nearest road, stepped 1 m off a road they are mapped on;
  parked cars in amenity=parking areas (landuse "parking": rows of 2.5 x 5 m stalls back to back + 6.5 m aisles along
  the long side of the minimum rectangle, 55 % occupied by position hash, Dutch colour mix, never on a road surface /
  building / water, max 700 per tile); herds: ~32 % of meadows > 6000 m2 get 6-24 cows (18 % brown), some sheep,
  rare sheep on big grass areas, clustered around a point, 6 m inside the field edge.
- Trees (2026-11-28, tools/map/trees.py tile_trees, called from build_tile): forest stands (one stand type per polygon:
  mixed broadleaf / conifer plantation / birch-poplar, 7.5 m (conifer 6.5 m) jittered grid, patchy clearings), street
  trees (one species per street, ~11-13 m both sides 2.4 m beyond the kerb, ~50 % of residential/tertiary/... streets
  inside landuse=residential), rural avenues (~30 % of unclassified/tertiary/secondary outside: oak / lime / poplar
  (7 m), 9 m), pollard willows along ~18 % of small water bodies outside towns, farmyard windbreaks on the W/SW edges
  + yard trees, park / cemetery clumps, garden trees in residential areas, orchards (small oaks in rows), OSM
  natural=tree nodes (genus/leaf_type -> species) and natural=tree_row lines (R.tree_nodes / R.tree_rows; the extract
  keeps natural=* since 2026-11-28: re-run extract_rotterdam.bat). Caps 5000 forest + 4000 other per tile. Section 5
  scale = 10 x (species + 1) + s (species = Props.TREES index); older packs (scale < 10) still pick by position hash.
- Dual carriageway splits (2026-11-28, _separate_carriageways): where a one-way main carriageway ends at a node with
  exactly one two-way road (+ its opposite half), its shift there = two-way drive half - own drive half (right edges
  in line), fading to its own shift over 60 m (minimap dual_split). Markings at T junctions (_t_side): the road that
  ends on a node another road runs through drops its lines inside that road whatever the classes; the through road
  keeps its own.
- Scenery session results (2026-11-28, report tiles, v16/v17 builds): Rotterdam totals: 101 exit panels (158 panels),
  498 matrix heads, 16 gore exit numbers, 710 place-name signs with names, 45,810 parked cars, 5,325 cows + 3,461
  sheep, 5,339 benches, 3,582 underground containers, 2,113 bins, 434 post boxes, 331 flagpoles; 1,293 carriageway
  halves start beside a two-way road. Lane sweep 747 -> 752 problems (kit warnings +2, obstacle +1 error / +4 warn;
  no tree contacts), report spots unchanged (28 of 81 failing), scoreboard: marking errors 80 -> 84, junction marks in
  boxes 160 -> 163, marking warnings 161 -> 150. tests/text_probe.gd (godot -s) checks glyph metrics + meshes.
  Left for Fable (deck/ground structure): low bridges over water lie on the ground with no railings (reports
  2026-11-22_21-24-12 / 21-25-06: bare-earth under water = filled bank height, so a bridge 1-2 m above the water is
  not a deck), Botlek multi-level junction overlaps (21-19-08). Not looked at yet: road suddenly wider (21-25-53).
  Saved for the generator session (Jessie 2026-11-28, made on b007e2e4): 2026-11-28_13-57-33 "kink in road" (A15,
  grid 417139, 5749336, heading 95) and 2026-11-28_13-59-55 "floating bridge pillars under overpasses" (grid 419816,
  5749716, heading 93); staged copies in /mnt/user-data/uploads/.../bug_reports/.
- Generator session 2026-11-28 (Fable 5.2, 2 h; Jessie's reports 2026-11-22_21-* and 2026-11-28_13-57 .. 14-13):
  (1) Low bridges over water are decks: Builder._bridges_over_water (start of _compute_heights) gives bridge-tagged
  ways r["wl"] (water level under / within 4 m of each vertex) + r["wdrop"]; _water_deck(r) = h - wl >= 0.7 m (0.5 m
  inside a BGT deck outline), OR-ed into r["built"] in finish() and _set_rel; water spans < 8 m (4 m with BGT) stay
  causeways. (The bare-earth model under water is filled from the banks, so reld said "on the ground".)
  (2) BGT: Jessie's download is in the checkout's data/bgt/*.gml (git-ignored, 15 GB; wegdeel 3.2 GB can't be staged).
  tools/map/extract_bgt.bat -> extract_bgt.py (stdlib, regex over cityObjectMember blocks, skips ended objects) writes
  <game root>/data/bgt/bgt_<layer>.ndjson.gz ({cls, fn, phys, type, kind, lvl, mov, t p|l|pt, g} in RD New) for
  overbruggingsdeel, tunneldeel, kunstwerkdeel, wegdeel, ondersteunendwegdeel, waterdeel, ... tools/map/bgt.py load()
  -> R.bgt = {decks, deck_meta, piers, abutments} in the grid (via official._to_grid); build_map --bgt <dir|none>.
  Used: deck outlines for (1); real pier rows: Builder._bgt_pier_rows(i) - a deck road inside a BGT deck outline
  gets its piers where BGT pijler centroids lie in its surface (rows = centroids within 6 m along the road; no
  sliding, dropped on a drive-space clash; no BGT piers = single span, none), else the 35 m rule as before.
  Not used yet: wegdeel (real road outlines; needs Jessie to run extract_bgt.bat), landhoofd, scheiding, kunstwerk.
  (3) Pier footings: Builder._ground_at(p, skip) = terrain fitted to the ground roads within 25 m (bank slope x
  distance; on a road: its height) instead of the raw terrain (piers floated above cuttings / sunken roads).
  (4) Props (lamps, hm posts) stand on the fitted terrain in build_tile when it is 0.4-2.5 m off the road height.
  (5) Forks: _separate_carriageways - where a one-way carriageway splits in two / two merge (no pred / succ), the
  parent keeps its shift to the node and the branches start with it (fork_parent / fork_keep; the shift used to
  fade to 0 at the node and back in over 60 m = an S-bend in every line, report 13-57-33); _fork_apart then pushes
  the two branches apart while their centre lines are closer than half + half (first 200 m).
  (6) surface.conform (ground): + vertices of one-way main / slip roads within their own half width of a bigger main
  road's surface follow it when within EXT_DELTA 0.6 m (exit lane beside the carriageway); + two parallel one-way
  carriageways of ONE class: the smaller (lanes, width) follows the bigger where parallel (dot > 0.9) and within
  PAR_DELTA 1.0 m (A15 tunnel approach, report 14-10-31). Not for decks (equal=True call).
  (7) Game: draw ranges. Godot measures visibility_range to the CENTRE of an instance's bounds and every kit / prop
  MultiMesh and the sign text mesh covered a whole 1 km tile, so nearby signs, digits, hm posts and text were hidden
  while the centre of the tile's group was out of range ("sometimes no text on signs / hm posts"). Near kit parts
  are split into 500 m cells, sign text too (SignText.tile_meshes), and every range = base + group radius
  (digits 220 m, near parts 450, text 500, hm posts 350, lamps 700). Windows (WINDOW_RANGE) still per tile.
  (8) AI junction paths: TrafficManager._plan_turn / _turn_pose - 14 m before the end of an approach with a box turn
  (not U-turns) a cubic Bezier from the lane point 4 m before the approach's end to the lane point 6 m into the
  exit (exit lane = the per-piece lane rule replayed); _pose follows it by route distance (v.turn.base + s),
  v.offset snaps to the exit lane on the exit ref. Gap / signal logic still runs on the graph s.
  minimaps (19): low_bridge_over_water, motorway_fork. New spots: report_2026-11-22_21-* and report_2026-11-28_*.
  (9) truck.gd _on_water_bed only asks a wheel for its contact body while it is in contact (a body freed by a
  teleport / tile unload logged "slot >= slot_max" and crashed the headless spot test with signal 11).
  Results on the report tiles (Godot lane sweep, 52 tiles; v17 -> v18 (1, 4) -> v19 (all)): problems 744 -> 722 ->
  708, errors 139 -> 134 -> 126 (length 1,040 -> 1,008 -> 984 m), warning length 4,924 -> 4,760 -> 4,704 m; 35 problem
  spots gone, 12 new. Rotterdam: 3,537 bridge ways over water (2,831 in a BGT deck outline), 424 forks (301 pushed
  apart), conform + 17.4k vertices beside merges + 4.3k beside parallel carriageways, 944 real pier rows on 1,444
  deck roads. Report spots: old 81 unchanged (28 failing), 12 of the 13 new ones pass (Botlek 21-19-08 fails: 1.6 m
  kink + 1.2 m headroom). The build's own checks were NOT run for v19 (the cloud box ran out of memory when the sweep
  ran next to the checking pass): Jessie's next full build gives the scoreboard (vs her build of 2026-11-28 13:50,
  made with the 22 Nov code).
  WORSE SPOTS to rework (new sweep errors): A24 near 414184, 5752554 (no surface within 1.2 m of the graph height,
  8 m; Blankenburg heuristic decks) and Westzeedijk near 428811, 5753561 (secondary, no surface, 8 m).
  Renders of v19: low bridge 21-24-12 has its deck edge + railing over open water; the fork kink 13-57-33 is
  smaller (~0.7 m jog in the edge line left, from the lat_refs fade in _link_roads) but not gone; pier footings not
  checked by eye. Still open from the reports: Botlek junction (21-19-08), deck end overhanging the embankment (14-10-04, A15 bridge
  way H 5.8 next to the tunnel approach near 420175, 5749875), road suddenly wider (21-25-53). AI junction curves:
  worst body jump 0.16 m per tick in lights_test (new check "junction curves: no jumps").
- BGT road surfaces (2026-11-28 evening, Fable 5.2; reliability plan step 2, part 1; tools/map/bgtroads.py). Jessie ran
  extract_bgt.bat: <game root>/data/bgt/bgt_wegdeel.ndjson.gz (56 MB; cloud copy in /home/claude/mapwork/bgt) =
  435k surfaces with fn (rijbaan autosnelweg / autoweg / regionale weg / lokale weg, woonerf, OV-baan, fietspad,
  voetpad, parkeervlak, inrit ...), phys, lvl (relatieve hoogteligging). bgt.load(folder, roads, bounds) ->
  R.bgt["roads"] = (polygons, fn, lvl) of the motor carriageways (87k; not OV-baan: tram beds beside a road
  counted as its width). A TRIAL, OFF BY DEFAULT: only with build_map --bgt-roads (so Jessie's normal build is
  unchanged). Full report-tile test (v20, 52 tiles, Godot lane sweep, v19 -> with BGT): 708 -> 789 problems, errors
  126 -> 135 (obstacle errors 56 -> 56 but 84 m shorter, no-surface 17 -> 20, steps 40 -> 49, headroom 5 -> 2),
  warnings: narrow lanes 142 -> 175, obstacles 291 -> 329. Turn it on by default only when this beats 708 / 126.
  Next to look at: the 81 extra problems by place (tools/audit/sweep_places.py), joints with decks, narrow town
  streets (two "lanes" on 4 m of real pavement: the lane model, not the surface).
  fit(B) at the end of _link_roads: Surface = dissolved lvl-0 pavement + its boundary in 24-vertex chunks; per
  centre-line vertex a +-35 m chord -> (left, right) distance to the pavement edge of the piece the vertex lies in
  (or within 3 m of). A surface shared with a PARALLEL road (other centre line crossing the chord, |dot| > 0.87,
  further than own half + 0.5 x its half) is split by the nominal half widths. Per road: running-median + 1 m cap
  (junction mouths, bays), valid = width 0.45 .. 2.2 x nominal (+ 3 m), fitted when >= 60 % valid. One-way main
  carriageways: lanes must fit - r["lane_w"] (>= 2.6 m; Builder._drive_half, markings, road graph use it) when
  25th-percentile width - 0.6 < lanes x rulebook width, fewer lanes (r["lanes_osm"] keeps the mapped count) when
  even 2.6 m lanes don't fit; centre line moved (<= 4 m, others 3 m; targets > limit + 1 = "beside this pavement",
  invalid) so the lane block sits with the rulebook's left : right shoulder ratio; r["bgt_lr"] = real (left, right)
  edges per vertex -> _shoulder_profile returns edge / fade - half. Other roads: centre of the pavement, r["width"] =
  25th percentile (0.75 .. 1.4 x the old). pred / succ share the shift at their joint. Skipped: SLOW classes, tunnels,
  layer < 0, bridge-tagged ways and vertices lying on lvl > 0 pavement (decks: one BGT deck carries several roads and
  crossing decks dissolve into one surface), and everything within 250 m of a tunnel mouth along the network
  (800 m along motorway / trunk: near_tunnel; trough levels don't map onto OSM's simply; Maastunnel / Blaak churned).
  A fitted road that carries straight on (dot < -0.8 at the shared OSM node) into an UNFITTED one (tunnel, deck,
  trough, unknown to the BGT) fades its shift and edges back to the generator's over FADE 60 m: without it every
  such joint had a sideways step of up to 4 m (the first full test: report tiles 708 -> 992 problems).
  surfaces(B) right after road_polys: pure ground roads (not r["elev"]) with a fit: road_polys[i] = union(BGT pieces
  inside the corridor of its real edges + 0.6 m) (+ a thin centre strip; + the generator polygon when < 90 % valid);
  unclaimed pavement = BGT minus EVERY motor road's surface (also the unfitted ones: a neighbour that took a trough's
  pavement drew its own height there -> "no surface", steps, walls) -> pieces < 1500 m2 go to a fitted road whose
  surface they touch (nearest centre line), the rest = B.bgt_spare -> landuse "asphalt". _clean(): polygons only,
  opened by 0.05 m (slivers from cuts along shared edges made GEOS buffers invalid -> tile build crashed in trees.py).
  Point-in-surface tests go against the small BGT pieces, never the dissolved surface (one 100k-vertex polygon: the
  full map hung for 10+ min); per-road loops over pair arrays must be grouped by sort, not masked per road. r["bgt_surf"] = True: junctions.corners (both roads), splitters and swept-path paving skip them
  (the real corners / islands are in the outline). B.bgt_surf and R.bgt["roads"] are dropped after surfaces().
  checks "road width" skips measured roads. minimap bgt_pavement (20 maps; exp["region"] = extra inputs hook).
  Measured (area builds, Godot lane sweep, same code without -> with --bgt-roads; before the fade / unclaimed-pavement fixes): A15 fork / Hartelkruis 2 x 2 km:
  70 -> 66 problems, errors 23 -> 15, fork spot kink 0.16 -> 0.01 m; Rotterdam west (Westzeedijk / Maastunnel
  north, 428811,5753561): 210 -> 214, errors 33 -> 38 (all churn inside the Maastunnel entrance complex 428600-
  428900 x 5753520-5753890 and the Rochussenstraat trough 429060-429120 x 5754280-5754340: REWORK SPOTS), markings
  off the pavement 371 -> 322, swept-path "semi stays on the road" 75 -> 174 (real corners are tighter than the
  paved-out ones; reality, but AI / bot lines may need it). Debug: /tmp/jx/bgtplot.py <cache> <out> e,n,r (before /
  after outlines), bgtprobe.py <cache> e0,n0,e1,n1, area_build.sh / area2.sh (area build + sweep).
  Not yet (part 2): decks (lvl > 0) and troughs, BGT fietspad / voetpad surfaces (sidewalks!), parkeervlak / inrit,
  kerb islands as raised geometry, lane markings that follow the real edge on two-way roads, OV-baan for busways,
  scheiding (walls / fences / barriers), using the real outline for junction boxes / stop lines.
- Motorway lamps beside slip roads (2026-12-12, Jessie's report 2026-12-12_16-39-54, A15 Rozenburg "lamps in the middle
  of the highway"): _build_props put a lit carriageway's lamps 1.4 m beyond ITS right edge, i.e. in the strip between it
  and a slip road / parallel carriageway running alongside (and on the merged pavement where it joins). Now
  Builder._lamp_offsets (motorway / trunk + links, one-way): a ray 40 m (LAMP_REACH) out from each lamp's edge point;
  same-direction (dot > 0.85) one-way RANK / link roads within 2 m height whose surface starts within LAMP_GAP 12 m
  of the cross-section so far extend it; anything else stops the search. The lamp goes 1.4 m beyond the outermost,
  or is left out when that road has lamps of its own (lights_itself). Build prints "motorway lamps moved beyond a road
  alongside n". minimap lamps_beside_slip_road (31 maps). Real spot (OSM cut 3 x 3 km, flat ground): old lamps at
  +3.8 / -0.9 / -5.5 m (between the A15 and its slip road), now +16.6 / +10 / +4.1 m (beyond it); opposite side
  -27 -> -36 m. Not done (same report): random rural tree avenue on the Moldauweg beside the A15 (trees.py; no real
  trees there) - style pass.
- Known limits: open North Sea missing (extractor skips natural=coastline), rail bridges are not raised
  (rails follow the AHN ground). AHN only covers the Rotterdam blocks above.

## Truck (rewrite 2026-11-19)
- scripts/vehicle: truck.gd reads a DriverInput (driver_input.gd; keyboard/controller via InputMap actions,
  wheel via Settings "wheel" bindings: steer axis absolute, pedals mapped rest->full) unless read_devices = false.
  drivetrain.gd: modes automated / sequential / h_shifter (Settings "gearbox"), gear -1 = R, 0 = N, 1..12;
  h_layout 6_range | 3_range_split | 12 (gear_for_slot); manual clutch model with bite point, idle governor,
  stall below 330 rpm, grind (no gear) without the clutch; auto clutch never stalls. truck_damage.gd: contact
  impulses (dv > 1.2 m/s, ignores floor scrapes) -> cab/engine/chassis wear + dents (incremental vertex push on
  the exterior meshes; the cab boxes are subdivided to 0.3 m in tools/models/build_truck.py), less power,
  steering pull; to_dict/from_dict; F4 repairs (test key).
- Truck models v2 (2026-11-20): tools/models/build_truck.py (needs manifold3d for the hollow cab boolean) writes
  cab_<brand>.glb (valk / nordtrek / kraus / lionne: own cab shape, grille, lights, roof cap), chassis_<axles>.glb
  (4x2, 6x2 tag axle, 6x4) and data/trucks.json. glb nodes Paint (white, tinted with Settings "truck_colour" or the
  brand colour, dentable), Fixed, Glass (transparent material; the cab shell is hollow so the interior shows from
  outside; cab mode hides the exterior and shows _cab_only, the interior mirrors). Truck.set_config(brand, axles):
  wheels, mass (+900 kg per extra axle), frame collision to chassis end; rear_axle_z/wheelbase = mean of the driven
  axles (use these, not the 4x2 constants); other rear axles steer to the turn centre (no scrub). Settings
  truck_brand / truck_axles / truck_colour (F2 panel) until the career owns them. turning_circle_test and
  model_shot take axles= / brand= (model_shot also colour=); all three configs pass the EU ring.
- Traction control (2026-11-28, Jessie: "can't pull away on slight inclines, power underwhelming"): drive force is
  capped at TRACTION_MU 0.75 x g x drive_axle_load() (driven axles' share of 0.45 x tractor mass + the fifth-wheel
  load), not 2.2 m/s2 x the tractor's own mass (a 40 t rig had 20 kN and stalled on 4 %). tests/power_test.tscn --
  --test-world [tonnes=N] [grade=%] (grade = gravity tilted back along the heading): solo 0-80 km/h 11.7 s; 40 t 0-80
  37.6 s (was 73 s with a 49 t test rig), 4 % 0-50 30 s (was stuck), pulls away on 12 %.
- Settings autoload (scripts/core/settings.gd): data/default_settings.json merged with user://settings.json;
  F2 opens scripts/ui/settings_panel.gd (pauses the game; Bind detects wheel axes/buttons). Wheel mode
  switches the controller's joypad bindings off (InputSetup.set_gamepad_enabled). Godot has no wheel force
  feedback (SDL3 haptics not exposed); controllers rumble on impacts.
- Tests: res://tests/gearbox_test.tscn -- --test-world (sequential, H + clutch, grind, stall, restart, damage,
  repair; prints RESULT ok). tests/damage_shot.tscn -- out.png [panel] --test-world renders dents / the panel.
  In tests use Settings.set_value(k, v, false) so nothing is saved.

## Saves (2026-11-19)
- scripts/core/save_manager.gd (node "Saves" in main): user://saves/<id>.json, FORMAT 1 (+ _migrate for future
  formats; newer formats are refused). Snapshot on the main thread (truck grid pos/heading/gear/engine/limiter/
  damage, career = JobManager.career_to_dict, job = job_to_dict incl. coupled trailer, GPS target), written on a
  worker thread to .tmp then renamed. Autosave every Settings "autosave_minutes" (5/10/0) into 3 rotating
  auto_N slots, only after 3 s of calm driving (upright, no impact, not falling), plus after each delivery/repair
  (JobManager.saved). F5 = quick save; Esc = scripts/ui/pause_menu.gd (resume/save/load/new game/settings/quit,
  pauses the tree). On start the newest save loads (skip with -- --new-game). Saves are only active when
  main.tscn is the running scene (not in tests) unless saves.enabled is set; tests/save_test.tscn uses
  user://saves_test. career.json is only read as a legacy starting point.

## UI (2026-11-19)
- scripts/ui/dash_gauges.gd (DashGauges: speedo + tacho dials, gear, fuel, indicator arrows, warning lamps;
  hud and cab styles), scripts/ui/minimap.gd (Minimap: heading-up roads from RoadGraph._grid, route ahead,
  maneuver band, speed-limit sign; satnav style for the cab), scripts/ui/ui_theme.gd (UiTheme.get_theme(),
  flat dark + orange accent, set on HUD root and all menus). Hud: outside cameras show dash bottom right,
  minimap bottom left, money top right, notification cards top right (show_message), job status top centre;
  in the cab (camera.mode CAB) all of that hides and the cab screens (SubViewports on quads in the truck's
  Interior: cluster in front of the driver, sat nav on the dash; only updated in the cab) take over.
  Help (F1) is hidden by default. Minimap roads are drawn once into cached 400 m chunk Node2Ds (grid metres,
  y = -north) under two layers whose transform is set per frame; only the overlay (route, arrow, bands) is
  redrawn at 20 Hz. Minimap/DashGauges `active` = false while their cab screen isn't shown (no redraws). Speed limit = min(road maxspeed, 80) from RoadGraph.nearest every 0.5 s.
- Map screen (2026-12-12, scripts/ui/map_screen.gd, node "MapScreen" in main; M, controller D-pad up, wheel button
  bound in F2 as "Map screen" = Settings wheel.buttons.map, skipped by DriverInput). Jessie's choices: the world
  pauses in single player (pause_world; co-op later keeps it running), real 3D world close up blending into a clean
  daylight map further out, all features in v1. Own Camera3D (interpolation off, process ALWAYS) rising from the
  current camera over OPEN_TIME 0.7 s; focus (graph coords) + height _h 150 m .. 400 km + yaw _yaw (right mouse
  drag below FLAT_H; eased back to 0 = north up as the view flattens, so the clean map is always north up).
  Pitch TILT 52 deg at street zoom -> 90 deg by FLAT_H 1.3 km; clean map alpha _ca 1.3 -> 3.2 km (height only).
  Tile streaming at the map focus (2026-12-12 evening): below STREAM_H 2.6 km MapScreen sets MapStreamer.view_focus
  [E, N] + view_radius (h x 2.2, 1.2-2.3 km); the streamer loads around the truck AND the focus (nearest first) and
  unloads tiles far from both; the floating origin stays with the truck (tiles 40 km out render fine, nothing
  drives there). The streamer runs PROCESS_MODE_ALWAYS while the map is open (the tree is paused); close() clears
  view_focus and sets INHERIT again (far tiles unload). MapGround = 60 km unshaded plane at GROUND_Y -8 m NAP under
  the focus so tiles not loaded yet show as land, not sky. Once _ca >= 0.999 the map camera's cull_mask = 0 (the
  3D world was still rendered under the clean map: the lag at far zoom). Clean map (_clean Control): background
  C_LAND, MeshInstance2D of <map>.overview, roads as line meshes per 4 km chunk and class (centre-line vertices +
  mitred / square-capped unit offsets in UV, _add_strip) under 7 layer Node2Ds (toll, minor_case, minor, mid_case,
  major_case, mid, major) whose ShaderMaterial (children use_parent_material) widens them on the GPU: half_w =
  max(px x metres-per-px, real width) / 2 set per frame in _update_roads - nothing is redrawn while zooming (the
  old draw_polyline chunks redrew per zoom band: ~30 ms of script per frame at far zoom, now ~1.5 ms; first open
  builds the meshes in ~0.8 s). Minor hidden > 25 km, mid > 140 km. The layer's Transform2D comes from three
  unprojected camera points (handles a turned view). tests/map_perf_test.tscn prints frame / script times while
  zooming (llvmpipe numbers are GPU-bound and meaningless; use --headless for script time).
  Overlay (_over, every frame): road number shields (A/N/E refs of cls <= 2), limit signs (graph v5), route = rest of
  the active leg + later legs (Navigator.later_legs), companies (badge = offers from there, ring = current job's
  pickup / delivery, labels decluttered), stops (numbered), destination flag, truck arrow, scale bar. Overlay points
  use real heights flattened onto the map plane (_yf = truck height) as _ca grows; _ground_at = ray to that plane.
  Mouse: drag pan, wheel zoom to the cursor, click: marker -> company panel / stop menu, else the plan menu ("Drive
  here", "Add as a stop on the way") at the nearest road (250 m); right click = plan menu. Keys WASD/arrows, Q/E,
  Space back to the truck, M/Esc close (Esc first closes the menu / company panel). Controller: sticks pan / zoom,
  A = click at the centre (crosshair), B back. Side panel: route (stops with remove, total km / min, clear), the
  selected company (ships / takes, its offers with "Take this job" -> JobManager.accept, "Drive here"), layers.
  Headless map tests need only map_data/<map>.json + .roads (+ .overview) and a pack with no tiles
  (b"NLMP" + <II 2, 0): tests/map_screen_test.tscn [-- shots=<dir>] (xvfb-run + --rendering-driver opengl3 for
  shots; fakes v5 limits / toll on older graphs; checks streaming hooks, turned view, north-up when zoomed out).
  Not yet: place names (the loader keeps no place nodes), closures and zero-emission
  zones (no data / system yet), the map on the cab sat nav, separate windows for triple monitors.
- Street View link (2026-12-12, Jessie's idea from the brainstorm; scripts/debug/street_view.gd + scripts/map/geo_grid.gd):
  GeoGrid.to_lat_lon(e, n) = inverse of the game grid (Snyder series, = pyproj to < 1 mm), convergence_deg / true_bearing
  (grid north is ~-0.9 deg from true north at Rotterdam). StreetView.urls(e, n, grid heading, pitch, fov) -> Google
  Street View (public maps URL, api=1 map_action=pano), Google aerial photo, Mapillary; open() = OS.shell_open only
  (nothing from Google is loaded into the game). Developer builds only (OS.is_debug_build()). Ctrl+G = Street View,
  Ctrl+Shift+G = aerial (BugReporter._input; actions street_view / aerial_view): at the truck facing the camera (pitch
  only in the cab view), or at the map screen's centre while it is open (MapScreen.focus_grid, group "map_screen");
  map screen plan menu "Street View here" / "Aerial photo here" at the click. Every B report.md has a "Real world" line
  with all three links (state.json "real_world"). tests/street_view_test.tscn (RESULT ok; with `-- map=<name>` it also
  checks the report link and the map screen; a minimap .roads + {pack, roads, spawn} json + an empty NLMP pack works).
- Navigator stops (2026-12-12): stops [{e, n, name}] before the destination (dest_e/n/name = the FINAL one);
  path = route to the first stop; set_destination(.., keep_stops=false) clears them; add_stop / remove_stop / plan()
  (saves: gps.stops); arriving at a stop pops it (signal stop_reached, HUD message) and routes on. later_legs /
  later_m / later_s = the trip after the first stop (for the map); total_remaining_m/_s.
- Road graph v5 (2026-12-12): + per edge u8 maxheight 0.1 m, u8 maxweight t, u8 extra flags (1 toll:hgv, 2 nl:kom)
  from the (official) tags; RoadGraph.max_height_of / max_weight_of / is_toll; route() adds truck_penalty
  LOW_PENALTY 3600 s on edges signed under TRUCK_HEIGHT 4.0 + 0.1 m (avoided, not forbidden). Older maps read as before.
- Overview layer (2026-12-12, tools/map/overview.py, export stage after the road graph): <map>.overview = water
  (B.water_geoms >= 400 m2), built-up (residential/retail/commercial), industry (industrial/port/railway/...), green
  (forest/park/cemetery/...), sand as constrained-Delaunay triangles, unioned + closed + simplified, small pieces
  dropped; same base as the .roads. Rotterdam: 125k triangles, 3 MB, 92 s. A failure only prints (build goes on).
  Needs `build_map.bat --from export` (or a full build) on Jessie's PC to appear.
- Sat nav v2 (2026-12-12, Jessie: "like a real GPS", Garmin photos): Minimap with satnav = true (the cab screen) is a
  day map: roads in 3 tiers (cls <= 3 motorway / trunk orange, 4-7 primary / secondary pale yellow, rest white) with
  one casing layer under three fill layers (4 chunk nodes per 400 m chunk, round caps), magenta route with casing,
  a white outlined arrow along the route through the next manoeuvre, zoom closes in on the turn below 450 m.
  Floating boxes: green banner [distance + turn icon (_icon by kind)][Afrit | road name], bottom left limit sign +
  speed (red when > limit + 3) + distance to go, bottom right time to go + destination, in between the current road
  name (blue pill on motorway / trunk; Hud sets road_name / road_cls from _road_limit's nearest edge). Junction
  view (_junction: lanes in perspective, the leaving lane in magenta, blue sign with the road name) comes up
  JV_DIST 900 m before exit_* / keep_* manoeuvres and turns with "lanes"; the map centre slides left (_jv).
  Navigator: next_maneuver() returns the whole manoeuvre + dist; manoeuvres carry "road" (the name they lead
  onto; exits: the next named road), "lanes_in", roundabouts "exits". The outside minimap keeps the dark look
  (DARK style, _draw_hud_bands). tests/satnav_shot.tscn -- out.png [kind prefix = exit] [metres before = 250]
  [map=<name>] saves the sat nav's own texture before such a manoeuvre (run with xvfb + opengl3: ~1 min; after a
  teleport the test calls nav.reroute(): the tracker only looks near its last progress; set the truck's transform
  a few frames AFTER map.recentre, the origin-shift handlers move it too). Not yet: water / green areas on the map (the map screen's <map>.overview layer has them: draw it
  under the roads), and from data the road graph does not carry (export from build_map, then a rebuild): exit numbers and the
  real sign destinations (OSM destination / junction:ref, as signage.py uses), arrival clock time (no world clock
  yet), per-lane arrows from turn:lanes in the junction view, spoken instructions.
- Outside-camera map = the sat nav (2026-12-12, Jessie): Hud._apply_minimap_style - Settings "minimap" "satnav"
  (default) | "dark" (F2 "Map outside the cab", re-applied on Settings.changed): satnav = the same Minimap drawing as
  the cab screen, 500 x 290 bottom left in a black rounded Panel (_bezel, hidden in the cab); dark = the old 320 x
  320 map. Minimap.set_satnav(on) frees the road chunks (drawn per style).
- Cameras (scripts/camera/truck_camera.gd, 2026-11-19): C cycles CHASE -> CAB -> TOP. Cab: looks straight ahead
  (CAB_PITCH/CAB_YAW 0) from SEAT z 2.05 (eyes ~0.65 m behind the dash), vertical fov Settings "cab_fov"
  (66/72/80, panel "Cab view"), cab laid out like ETS2's modern cabs (truck.gd _build_interior):
  dash top 2.44, cluster in a hood at (0.55, 2.36, 2.765) seen through the upper half of the steering wheel
  (centre (0.55, 2.29, 2.62), leaning 0.5 rad, radius 0.22), sat nav built into the dash right of the wheel
  ((0.06, 2.29, 2.765), facing straight back so the wide-angle view keeps it a level rectangle; bezel is a
  child of the screen node). _screen(turn, tilt) turn a screen towards the eyes. TOP: straight down,
  heading-up, height top_height (wheel zoom 14-120 m); view slides ahead with speed and back by 6 m + 0.6 x
  trailer length when reversing. ui_shot args `top`, `reverse`.
- Truck: fuel (700 L, ~200 g/kWh + idle, empty = engine stops; refuel at yards, job board key 8, € 1.75/L;
  saved), indicators ([ / ], H hazards, D-pad; self-cancel after a turn; amber lamps blink on the cab),
  handbrake_on. tests/ui_shot.tscn -- out.png [cab] [down] renders the HUD / cab screens.

## AI traffic v1 (2026-11-19)
- scripts/traffic/traffic_manager.gd (node "Traffic" in main, after jobs) + traffic_vehicle.gd (AnimatableBody3D,
  CAR/VAN/RIGID/SEMI boxes + LowPoly model). Vehicles live on the road graph: ref, s, lane (0 = rightmost),
  offset; two-way roads use lanes/2 per direction. Each plans ~230 m ahead (path, next_ref = path[0];
  _pick_next prefers straight on / same class, no U-turns unless dead end). Per tick: index _by_ref and
  _upcoming (ref -> who is heading into it, distance, lane, ref before); IDM leader = same lane ahead on this
  edge or on the path; zip merging into the same lane of a ref: order decided once per pair (_zip, Vector3i
  ids + ref), minor approach (_minor_approach: smaller road or roundabout entry) goes second, else by arrival
  time. Give way at the end of a minor approach while priority traffic is within 16 m + 2 s (_must_yield).
  Bend speed from curvature (LAT_ACC 2.2). Stops for the player's truck/trailer (_player_obstacles).
- Bubble: spawn 380-950 m away (first fill after start/teleport: initial_min 120 m, delayed 1.5 s), despawn
  > 1100 m or stuck > 60 s out of sight. Count = 170 x Settings "traffic_density" (0/0.5/1/1.5, panel "Traffic").
  Decisions (spawn, index, _step -> v.acc) every DECIDE_EVERY 4 physics ticks; _advance + _place every tick;
  _grid (50 m spatial hash) for _must_yield/_free. cost_ms = smoothed traffic time per physics tick (~2 ms for
  166 vehicles on the 2-core cloud box). Jolt sweeps a kinematic body along any jump and throws what it passes:
  new vehicles get their transform before add_child, and a jump > 5 m (origin shift) disables the shape for
  2 ticks (v.guard). Before that, a hitched start launched the rig when traffic refilled at the origin
  (tests/hitched_launch_test.tscn [-- company_id] [--no-traffic]). Origin shift > 2500 m = clear_all; a player
  jump > 40 m removes vehicles within 40 m. process_physics_priority 100 (after teleports).
- Only on when main.tscn is the running scene (like saves) or with `-- --traffic`; tests set
  main.traffic.enabled. tests/traffic_test.tscn (70 s at the A15 spawn: count, moving, no same-lane overlap,
  nobody hits the parked truck, traffic cost < 3.0 ms/tick). view_shot extra arg `traffic`.
- Trailer lamps (trailer.gd _build_lamps/_update_lamps): rear indicators + side markers follow tractor.indicator /
  blink_on, brake lamps when tractor.brake_input > 0.05. TOP camera stays below a tunnel roof / deck (ray up).
- Articulated AI semis (2026-11-20): the TrafficVehicle body is the 6.4 m tractor (TRACTOR_AHEAD 5.05 m ahead of the
  rig centre s, sampled along the route with _sample_route), v.trailer a second AnimatableBody3D whose middle axle
  follows the kingpin at 7.6 m (tractrix, v.trl_axle in graph coords; re-lined up after jumps), so it cuts
  inside in turns like the player's trailer. Gap logic still uses the 16.5 m rig length.
- Traffic models (2026-11-20): tools/models/build_traffic.py -> assets/models/traffic/*.glb (cars car_hatch/estate/suv/city,
  van, rigid_box; ~1.5k-3k tris). AI semi-trailers use the player's trailer models (TrafficVehicle.trailer_model:
  box/curtain/reefer/container/tank, Body tinted, frame + raised legs + 6 wheels merged into one cached mesh per kind). AI semi tractors use the player truck configurations
  (TrafficVehicle.tractor_model: brand + axles (mostly 4x2) from the id, cab/chassis/wheels merged into 3 cached
  meshes per config, opaque dark glass), so new brands/axles show up in traffic automatically. Each glb has a "Paint" mesh (white,
  tinted per vehicle with a cached material, TrafficVehicle.paint_material) and a "Fixed" mesh (LowPoly material).
  TrafficVehicle.build_model(name, colour); variant/trailer kind/trailer colour picked from the vehicle id (pick()).
  Preview: tests/traffic_shot.tscn -- out.png [yaw pitch dist] [cars|trucks|one:<model>] [rear].
- AI lamps (2026-11-21): TrafficVehicle.lamp_meshes(key, fixed mesh) copies the model's own lamp triangles by vertex
  colour (kit PALETTE amber / tail / light; 6 mm out along the normal) into lit overlays: left (+X) / right amber,
  brake = tail. Ends without a real amber lamp (area > 0.004 m2 facing that way, within 0.5 m of the end: cars, van
  front) get the outer 45 % of their tail / white lamp as amber. Amber above 2.2 m (roof markers) doesn't blink.
  Works for every model, tractor config and trailer kind; add_lamps(parent, key, mesh, offset), v.set_lamps(ind,
  blink, brake). TrafficManager._signal: first turn on the path within clamp(v x 4 + 25, 30, 90) m (stops at a
  junction it goes straight over), kept 12 m into the turn; _turn_side (cached per ref pair): > ~25 deg at a node
  with a choice; forks: towards the branch leaving the straightest line (exits, splits); slip road -> main road =
  left; roundabouts: nothing entering, right for the exit only within 25 m. Brake lamps: acc < -0.7 or standing.
  traffic_test prints indicating/braking counts; traffic_shot arg `lamps` lights them (even = left, odd = right).
- Traffic lights (2026-11-21): build_map writes map_data/<name>.signals.json (tools/map/signals.py, also with --only:
  copy just that file when testing) from the sign spots of kind "signals" (stop line middle p, direction t, lo/hi) +
  the head frames furniture.junction_signs records (B.signal_heads: E, N, y, kit yaw); signal nodes within 45 m = one
  intersection, approaches parallel/opposite within 35 deg = one phase group (Rotterdam: 492 intersections, 3,767
  approaches, 7,211 heads). Game: scripts/traffic/traffic_lights.gd (TrafficLights.load_for, node "TrafficLights" in
  main, main.lights / traffic.lights): fixed-time per intersection (green 16 s + 3 s per extra lane, amber 3, all-red 2;
  a crossing with one group gets a 10 s all-red phase; offset from the id), approaches matched to graph refs once
  (stops_on(ref) -> [s, junction, group]; 3,711 matched). AI (_step): stop line on this ref or the path within 120 m
  -> leader at it on red, or on amber when d > v^2/6 + 2; no give-way rules on a signalled approach or within 40 m
  past one (v.at_light). Lamps: three MultiMeshes (red/amber/green, unshaded) of the kit LampRed/Amber/Green mesh
  6 mm in front of the dark discs, for heads within 500 m, redrawn when a nearby state changes (+ every 1 s).
  tests/lights_test.tscn [-- junction id] [seconds=150]: busiest junction (truck frozen 40 m up, traffic.ignore_player):
  crossings on green, queue at red, no stop line crossed > 2.5 s into red (2026-11-21: 157 / 15 / 0).
  New class_name scripts need `godot --headless --import` once before headless tests find them.
- Smooth AI steering (2026-11-21): bodies were posed with the polyline segment direction at s (jumps at every shape
  point) and the lane offset along it (sideways jumps). Now TrafficManager._pose(v, s, wheelbase): rear and front axle
  points on the centreline (_centre_at: back onto prev_ref, on along the path, straight on past a U-turn), heading =
  rear -> front, offset along that heading, body turned slightly into offset changes (v.off_slope); semis pose the
  tractor the same way (TRACTOR_WHEELBASE 3.8). Dead-end U-turns swing round to the left over a half circle of radius
  = offset. RoadGraph._weld_joints (at load, ~50 ms): road pieces didn't meet (15 % of joints > 0.3 m apart, ~1,700
  > 2.5 m: carriageway shifts / per-way smoothing) - per node the end of the biggest road (class, lanes) is the
  junction point, other ends bend onto it over 25 m (gaps > 12 m left alone; none on Rotterdam); node positions
  follow. Helps GPS, minimap, bot too. traffic_test checks heading steps (change of the per-tick yaw change > 2 deg):
  5,075 -> 24 in 1.2 M vehicle-ticks, worst 180 -> 5 deg; `--yaw-debug` prints where. v.age = seconds since spawn
  (lights_test ignores vehicles younger than 6 s: spawned already moving near a stop line).
- Lane changes (2026-11-21, TrafficManager._lane_change, after MOBIL): every ~1 s per vehicle on edges with >= 2
  lanes per direction (not roundabouts, not in a queue unless blocked by something standing > 2 s). _route_lanes:
  exits/turns right -> rightmost, splits/turns left -> leftmost (fork within v x 14 + 120 m, 150-500), lane drop
  within 300 m -> the lanes that carry on. Trucks stay in the two right lanes. Overtake when the left lane's IDM
  acceleration beats the current one by LC_GAIN 0.45 and the leader is slower than v0 - 1.5; keep right when the
  right lane lets it keep about the same pace. _lc_safe: gaps (S0 + 0.6 v, route changes 0.35 v), own braking
  > -1.5, new follower's IDM braking > LC_SAFE -2.2 (route -3.5), player rig within 2.8 m of the target lane.
  v.lane = target at once, v.lane_from + v.changing 3.2 s (leaders see a changing vehicle in both lanes:
  o.lane == ln or (o.changing > 0 and o.lane_from == ln)); lateral speed 0.7 + v x 0.035 (max 1.5 m/s); indicator
  while changing; cooldown 5 s (trucks 10, route changes 2). The player check in _step also looks along the target
  lane (a car sliding over saw the parked truck too late). traffic_test: ~85 changes in 70 s on the A15, nobody
  waits behind the parked truck any more (they go around).
  Cost: placing bodies was ~70 % of traffic time; vehicles > 250 m away are placed every 2nd tick, > 600 m every
  4th (v.place_every, set per decision tick) and > 600 m decide at 15 Hz. traffic.prof = usec per part (traffic_test
  prints it). The 2-core cloud box drifts a lot (the same build measured 1.8-3.2 ms/tick on 2026-11-21), so
  traffic_test allows 3.0 ms; the smoothness check only counts vehicles within 250 m.
- Not yet: AI reacting to a moving player beside them, conflicting turns at lights (left
  turners don't wait for oncoming traffic), player red-light fines. Cyclists moved to a
  later step (Jessie 2026-11-21; cycleways aren't in the road graph). Then the main menu with live traffic.

## Test spots, bot, ruler (2026-11-20, steps 3-5 + 0c)
- tests/spot_test.tscn [-- id substrings]: 46 fixed spots in tests/data/spots.json (kind tricky = known hard places,
  report = a fixed B report; optional h, back/ahead, max_kink, headroom, skip_profile): truck settles upright on the
  road, surface profile along the heading kinks < max_kink, headroom >= 4.5 m. "SPOT {json}" lines + RESULT.
  When a B report is fixed, add it as a spot (id report_<folder>, e/n/h/heading from report.md).
  tools/spots/run_spots.py --godot <bin> [--tag after] [--render] [--compare before]: runs it, renders each spot
  (view_shot), writes spot_runs/<tag>.json and a side-by-side compare_<a>_<b>.html (git-ignored).
- Test-driving bot: tests/drive_bot.tscn -- [routes=8|all] [trailer] [minutes=60] [from=<company id>]: GPS routes
  between companies (rightmost lane offset from the v2 graph lane widths, speed = min(limit, 80), bends 2 m/s2,
  braking 1.3 m/s2), pure pursuit on the rear axle, DriverInput steer_direct; frozen 1.5 s after each placement (collision
  pieces), bumps ignored 3 s after. Events: bump (> 0.8 g vertical),
  offroad (> 3 m off its lane > 1 s), stuck (6 s; skips 60 m), fell (rolled / 4 m below; skips), timeout.
  Writes bot_runs/<time>.json + latest.json (git-ignored); Ctrl+N in-game visits them after the map problems.
  tools/bot/heatmap.py [run.json] [roads] [out.png] draws them over the road network (numpy only).
- Lane sweep (2026-11-20): tests/lane_sweep_test.tscn -- [area=e0,n0,e1,n1 | tiles=tx0,ty0,tx1,ty1] [step=4] [main]:
  per 2 km cell loads the map, then slides a 2.4 x 3.8 m box (0.45 m above the surface found by a ray nearest the
  graph height) along every lane centre of every road-graph edge (lanes symmetric about the centre line, lane width
  from the v2 graph). Kinds: sweep_obstacle (contact height hrel: < 1.3 m = guardrail/kerb/wall top, else wall /
  column / building), sweep_headroom (ceiling within 0.6 m of the box top), sweep_surface_step (surface rises
  > 0.45 m within one 4 m box), sweep_no_surface (no surface within 1.2 m of the graph height), sweep_kit /
  sweep_tree (kit models and tree trunks have no collision: temporary probe boxes from their mesh AABB on layer
  1<<19; MapStreamer sets meta "kit" = part/Node on kit MultiMeshInstances). Hits merge along lanes (count, length).
  Error on main roads (motorway..secondary), else warn. Writes sweep_runs/<time>.json + latest.json (Ctrl+N after
  the bot events). Whole test pack: ~6.5 min, 3.1 M boxes, 12,400 lane-km. Baseline 2026-11-20 (old pack): 964
  errors (434 obstacles, 335 steps, 167 no-surface, 28 headroom). Found + fixed so far: road graph heights drifted
  > 1 m on vertical curves (road_graph._simplify now keeps the profile within 0.1 m); tunnel roofs followed dips
  in the ground above (TUNNEL_MIN_HEAD 4.8 m) and the terrain itself ran through tunnels where the land dips
  (Builder._over_tunnels keeps ground >= road + 5.1 m within 15 m of a tunnel, not past its portals).
  After the drive-space rule + these fixes (full build 2026-11-21): 888 errors; motorway/trunk 502 -> 292 (obstacles
  232 -> 177, steps 139 -> 94, no-surface 112 -> 10, headroom 19 -> 8). Big kit models (> 40 m3 AABB: crane portals,
  pylons, pier caps) are probed with their real triangles. Left: 0.5-1 m contacts on primary/secondary (lane drops /
  roads without shoulders where the box meets the road's own edge wall - check the sweep's lane model first), surface
  steps (slip road vs main road profiles before gores, overlapping roads), city underpasses (Rochussenstraat, N218).
  Round 2 (2026-11-21): road graph v3 = + u8 per shape point drive half-width (0.1 m; road_graph.drive_half = r["half"]
  x r["fade"]: lane-drop tapers + gore tips; RoadGraph.half_at / shape_index; _simplify keeps it within 0.1 m too);
  the sweep spreads its lanes over it and first checks there is surface under both box sides (else kind
  sweep_narrow, warn: a lane the built road doesn't carry there); records "side" (contact m right of the lane centre)
  and "from_centre". Builder._blend_merges (right after road_lines): RANK one-way pieces that meet a bigger one-way
  road at a node (nbrs, not pred/succ) take its height on the vertices that lie on its surface, then fade the last
  difference out over 40 m (diffs > 2 m left alone; ~174 roads). drivespace.related: a piece only counts as "the same
  road" at a node where exactly one other road meets it (at splits the branches' walls/rails were not cut).
  hm posts also on bridges / built ramp parts (on the parapet, +0.5 m): 6,201 -> 6,916 placed.
  Result (full build): main-road errors 888 -> 399 (obstacles 470 -> 192, steps 345 -> 162, no-surface 39 -> 13);
  motorway/trunk 292 -> 115. Left: individual spots (interchange ramps at the Hartelkruis, the A16 decks meeting at
  433818,5756253, low ceilings where ramps cross), parallel roads overlapping (N210 busway, A13 service road),
  Terbregseplein stack, city troughs side by side (Rochussenstraat).
  Bot full run (routes=56 trailer minutes=2000, ~2 h in the cloud; minutes = simulated time): 2,724 events (stuck 2,190,
  bump 291, offroad 163, fell 67, 13 timeouts). Falls/bumps are 22-41 % within 30-60 m of sweep errors / lane drops
  (real map spots); stucks only 3-5 % (mostly the bot's centreline pure-pursuit with a trailer pinned against parapets
  - needs lane-level paths, planned with the AI traffic work). The bot now uses the v3 half-widths for its lane
  (8 routes: bumps 29 -> 18, stuck 25 -> 19).
  /tmp/heavy.sh = shared flock for builds + Godot runs (agents). Full cloud build: ~35 min with --jobs 2.
- Ctrl+U = scripts/debug/debug_ruler.gd: road/lane width from the v2 road graph, the truck's distance to the road
  edge and centre line, a 1 m-tick bar across the road 12 m ahead with the truck's 2.55 m marked. view_shot arg `ruler`.

## Conventions
- VehicleBody3D: +Z forward, +X = left/driver side, origin at ground between axles.
- Low-poly look: flat-shaded vertex-coloured meshes via `LowPoly` (scripts/core/low_poly.gd), one shared material.
- Models are generated by Python scripts in tools/models (trimesh). Don't hand-edit the .glb files.
- Keep project.godot in Godot's own format (Godot rewrites it).
