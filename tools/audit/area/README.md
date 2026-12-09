# Area test loop (cloud workspace)

Small helpers for trying a generator fix on one 2 x 2 km spot and comparing it with Jessie's whole-map lane
sweeps (stage her `map_data/rotterdam_a15.sweep.json` and `rotterdam_a15_bgt.sweep.json` first; cmp.py reads
them from /mnt/user-data/uploads/...). Paths are the cloud box's (/home/claude/mapwork, /tmp/heavy.sh lock).

- `ab.sh <tag> <e,n> [build args]`  fresh area build named <tag> (keeps its checkpoints in mapwork/<tag>/cache) + lane sweep
- `re.sh <tag> <e,n> <stage> [args]`  rebuild that area from a stage (NOSWEEP=1 skips the sweep)
- `chain.sh "<tag> <e,n> [args]" ...`  several areas one after another, summaries in /tmp/<tag>.cmp
  (start it with `setsid nohup`; kill the chain itself before restarting, or two chains interleave)
- `cmp.py <tag>,<e>,<n> [-v]`  this area's sweep vs the same box of Jessie's normal / trial sweeps, new errors listed
- `tr.py <cache> <e,n,heading> <back> <ahead>`  transect of the surface rule from the place checkpoint: owner road,
  height, which ground polygons / decks contain each point, bank and cut strips. For "terrain through the road":
  look for a sliver owned by a road that is far away or on another level.
- `pp.py <cache> <e,n> ... [R]`  roads at a point (class, heights, BGT fit, why not fitted)
- `mk.py <cache> <way id>,<e>,<n>`  lane block vs real edges vs surface polygon across one road (marking problems)
- `el.py <cache> <e,n> [R]`  collision triangles of walls / rails near a point (from the place checkpoint)
- `chain2.sh "<tag> <e,n> [args]" ...`  like chain.sh, but rebuilds from the roads stage when the tag already has a
  region checkpoint (saves a minute per area); summaries in /tmp/<tag>.cmp, /tmp/chain2.done when finished
- `dkplot.py <cache> <tag> <out> e,n,rad ...`  picture of a spot: BGT pavement per level (grey = ground, blue = decks,
  pink = tunnels), centre lines (red = fitted), road edges (dashed; thick blue / purple where built as a deck /
  tunnel), sweep problems of map_data/<tag>.sweep.json as crosses. THE tool for deck / tunnel joints.
- `rd.py <cache> <road index> ...`  one road's arrays (h, g, gd, built, BGT edges, levels, shared / open sides)
