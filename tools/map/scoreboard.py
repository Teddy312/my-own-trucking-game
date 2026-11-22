"""One scoreboard per build (audit 2026-11-21, step 2): every generator change only stays if this improves.

build_map writes <out>/<name>.score.json right after the checking pass and prints the change against the
score file that was there before (the previous build into the same folder). Other results can be folded in:

    python3 tools/map/scoreboard.py <score.json> [--sweep sweep_runs/x.json] [--spots spot_runs/x.json | spots.txt]
                                    [--bot bot_runs/x.json] [--minimaps out.txt] [--compare old_score.json]

Score keys: "check:<kind>:<sev>", "rule:<test>" (failed count), "sweep:<kind>:<sev>", "spots:failed",
"bot:<kind>", "minimaps:failed". Lower is better for all of them; "tiles" says which tiles the build
covered: check counts always cover the whole map, sweep / spot / bot results only the tiles built.
"""
import json
import os
import sys
import time
from collections import Counter


def from_problems(path):
    d = json.load(open(path))
    sc = Counter()
    for p in d.get("problems", []):
        sc[f"check:{p['kind']}:{p['sev']}"] += 1
    for name, t in (d.get("rule_tests") or {}).items():
        sc[f"rule:{name}"] = int(t.get("failed", 0))
    return dict(sc)


def from_sweep(path):
    sc = Counter()
    for p in json.load(open(path)).get("problems", []):
        sc[f"sweep:{p['kind'].replace('sweep_', '')}:{p['sev']}"] += 1
    return dict(sc)


def from_spots(path):
    if path.endswith(".json"):
        d = json.load(open(path))
        res = d.get("spots", d) if isinstance(d, dict) else d
        failed = sum(1 for s in res if not s.get("ok"))
        return {"spots:failed": failed, "spots:total": len(res)}
    lines = [json.loads(l[5:]) for l in open(path) if l.startswith("SPOT ")]
    return {"spots:failed": sum(1 for s in lines if not s.get("ok")), "spots:total": len(lines)}


def from_bot(path):
    return {f"bot:{k}": int(v) for k, v in (json.load(open(path)).get("counts") or {}).items()}


def from_minimaps(path):
    for line in open(path):
        if line.startswith("RESULT"):
            parts = line.split()
            ok, total = int(parts[2]), int(parts[4])
            return {"minimaps:failed": total - ok, "minimaps:total": total}
    return {}


def write(path, score, tiles=None, extra=None):
    out = {"built": time.strftime("%Y-%m-%d %H:%M"), "tiles": tiles, "score": dict(sorted(score.items()))}
    if extra:
        out.update(extra)
    with open(path, "w") as f:
        json.dump(out, f, indent=1)
    return out


def compare(old, new, show_same=False):
    """Text table of the keys that changed (errors first). old/new: score dicts as written by write()."""
    lines = []
    # the checking pass always covers the whole prepared map; only sweep / spot / bot results depend on tiles
    tile_keys = any(k.startswith(("sweep:", "spots:", "bot:")) for k in list(old.get("score", {})) + list(new.get("score", {})))
    if tile_keys and old.get("tiles") != new.get("tiles"):
        lines.append(f"  (different tile sets: {old.get('tiles') or 'all'} -> {new.get('tiles') or 'all'}; "
                     f"counts are not comparable one to one)")
    a, b = old.get("score", {}), new.get("score", {})
    keys = sorted(set(a) | set(b), key=lambda k: (":error" not in k, not k.startswith("sweep"), k))
    better = worse = 0
    fam = lambda k: k.split(":")[0]
    fams_a, fams_b = {fam(k) for k in a}, {fam(k) for k in b}
    for k in keys:
        # a family (sweep, spots, bot, minimaps) measured on one side only says nothing
        if fam(k) not in fams_a or fam(k) not in fams_b:
            continue
        x, y = a.get(k, 0), b.get(k, 0)
        if x == y and not show_same:
            continue
        if k.endswith(":total"):
            continue
        mark = "  " if x == y else ("- " if y < x else "+ ")
        better += y < x
        worse += y > x
        lines.append(f"  {mark}{k:58s} {x:7d} -> {y:7d}")
    lines.insert(0, f"  scoreboard: {better} better, {worse} worse (vs build of {old.get('built', '?')})")
    return "\n".join(lines)


def after_checks(out_dir, name, problems_path, tiles):
    """Called by build_map after the checking pass: write the score, print the change."""
    path = os.path.join(out_dir, name + ".score.json")
    old = json.load(open(path)) if os.path.exists(path) else None
    new = write(path, from_problems(problems_path), tiles)
    if old:
        print(compare(old, new), flush=True)
    else:
        print(f"  scoreboard: first score in {path}", flush=True)
    return new


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__)
        return 1

    def opt(k):
        return a[a.index(k) + 1] if k in a else None
    path = a[0]
    cur = json.load(open(path)) if os.path.exists(path) else {"score": {}, "tiles": None}
    sc = dict(cur.get("score", {}))
    for k, fn in (("--sweep", from_sweep), ("--spots", from_spots), ("--bot", from_bot), ("--minimaps", from_minimaps)):
        if opt(k):
            prefix = k[2:]
            sc = {kk: v for kk, v in sc.items() if not kk.startswith(prefix.rstrip("s"))}
            sc.update(fn(opt(k)))
    new = write(path, sc, cur.get("tiles"), {kk: v for kk, v in cur.items() if kk not in ("score", "tiles", "built")})
    if opt("--compare"):
        print(compare(json.load(open(opt("--compare"))), new, show_same="--all" in a))
    else:
        for k, v in new["score"].items():
            print(f"  {k:60s} {v:7d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
