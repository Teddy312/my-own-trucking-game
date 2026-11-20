"""Run the fixed test spots (tests/data/spots.json) against the built map and, optionally, render a
screenshot of each so a generator change can be compared before/after.

  python3 tools/spots/run_spots.py --godot <godot binary> [--only id1,id2] [--tag after]
                                   [--shots out_dir] [--render] [--driver opengl3|vulkan] [--compare before]

  - runs res://tests/spot_test.tscn headless and writes <out_dir>/<tag>.json (one result per spot)
  - --render: renders every spot with res://tests/view_shot.tscn into <out_dir>/<tag>/<id>.png
    (needs a display: on Linux run under xvfb-run; vulkan has the right colours but is slow)
  - --compare <tag>: writes <out_dir>/compare_<tag>_<this tag>.html with both runs side by side
    (results and screenshots), so a change can be judged at a glance

On Windows: python tools\\spots\\run_spots.py --godot "F:\\My own trucking game\\Engine (Godot)\\Godot_v4.7.2-stable_win64.exe" --tag before --render
"""
import argparse
import html
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def run_test(godot, only):
    cmd = [godot, "--headless", "--path", ROOT, "--fixed-fps", "60", "res://tests/spot_test.tscn", "--"] + only
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=3600).stdout
    res = {}
    for line in out.splitlines():
        if line.startswith("SPOT "):
            r = json.loads(line[5:])
            res[r["id"]] = r
        elif line.startswith("RESULT"):
            print(line)
    return res


def shoot(godot, spots, res, folder, driver):
    os.makedirs(folder, exist_ok=True)
    for s in spots:
        h = res.get(s["id"], {}).get("surface", s.get("h", 0.0))
        out = os.path.join(folder, s["id"] + ".png")
        cmd = [godot, "--path", ROOT, "--fixed-fps", "60", "--rendering-driver", driver, "res://tests/view_shot.tscn",
               "--", out, "grid", f"{s['e']},{s['n']},{h},{s['heading']}", "0.0", "0.35", "28"]
        if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
            cmd = ["xvfb-run", "-a", "-s", "-screen 0 1600x900x24"] + cmd
        subprocess.run(cmd, capture_output=True, timeout=900)
        print(("shot " if os.path.exists(out) else "no shot ") + s["id"], flush=True)


def compare(out_dir, a, b, spots):
    ra = json.load(open(os.path.join(out_dir, a + ".json")))
    rb = json.load(open(os.path.join(out_dir, b + ".json")))
    rows = []
    for s in spots:
        x, y = ra.get(s["id"], {}), rb.get(s["id"], {})
        cell = lambda tag, r: (f'<img src="{tag}/{s["id"]}.png" width="560"><br>' if os.path.exists(
            os.path.join(out_dir, tag, s["id"] + ".png")) else "") + (
            ("ok" if r.get("ok") else "<b style='color:#c33'>" + html.escape("; ".join(r.get("problems", []))) + "</b>")
            if r else "not run")
        rows.append(f"<tr><td><b>{html.escape(s['id'])}</b><br>{html.escape(s.get('name', ''))}<br>"
                    f"<small>{s['e']}, {s['n']}</small></td><td>{cell(a, x)}</td><td>{cell(b, y)}</td></tr>")
    path = os.path.join(out_dir, f"compare_{a}_{b}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write("<html><body style='font-family:sans-serif'><table border=1 cellpadding=6>"
                f"<tr><th>spot</th><th>{a}</th><th>{b}</th></tr>" + "".join(rows) + "</table></body></html>")
    print("wrote", path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--godot", required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--tag", default="run")
    ap.add_argument("--shots", default="spot_runs", help="output folder (results, screenshots)")
    ap.add_argument("--render", action="store_true", help="also render a screenshot per spot")
    ap.add_argument("--driver", default="vulkan")
    ap.add_argument("--compare", help="earlier tag to compare with")
    a = ap.parse_args()
    spots = json.load(open(os.path.join(ROOT, "tests", "data", "spots.json"), encoding="utf-8"))["spots"]
    only = [x for x in a.only.split(",") if x]
    if only:
        spots = [s for s in spots if any(o in s["id"] for o in only)]
    os.makedirs(a.shots, exist_ok=True)
    res = run_test(a.godot, only)
    with open(os.path.join(a.shots, a.tag + ".json"), "w") as f:
        json.dump(res, f, indent=1)
    bad = [k for k, v in res.items() if not v.get("ok")]
    print(f"{len(res) - len(bad)} of {len(res)} spots ok" + (": failing " + ", ".join(bad) if bad else ""))
    if a.render:
        shoot(a.godot, spots, res, os.path.join(a.shots, a.tag), a.driver)
    if a.compare:
        compare(a.shots, a.compare, a.tag, spots)


if __name__ == "__main__":
    main()
