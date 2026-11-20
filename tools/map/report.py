"""
Placement report ("did it place everything?"): placers call tiny hooks while the map is prepared,
checks.py turns them (plus counts it derives from the data itself) into a table in the build log,
"placement" in <name>.problems.json and kind "missing" problems for skips beside main roads.

Hooks (all cheap, safe to call when no report is active):
  report.found(src, n=1)                        something the data asks for (n may be metres)
  report.placed(src, n=1)                       ... that was placed
  report.skip(src, reason, p=None, n=1, road=None)   ... that was not, why, and where (e, n)
  report.seg(src, road, side, k, length)        a placed run segment (guardrails: road vertex k)
  report.structures(cands, blocked)             (old) phase 2 candidates
  report.pier(road, placed, p)                  one pier request of Builder._place_pier

The active Report lives on the Builder (B.placement = report.reset()), so it is pickled with --cache.
Sources whose name ends in " m" are metres.
"""
from collections import Counter, defaultdict

MAX_SPOTS = 20000          # skip positions kept per (src, reason)


class Report:
    def __init__(self):
        self.found = Counter()
        self.placed = Counter()
        self.skipped = Counter()               # (src, reason) -> n
        self.spots = defaultdict(list)          # (src, reason) -> [(e, n, road, amount)]
        self.segs = defaultdict(list)           # src -> [(road, side, k, length)]
        self.piers = None                       # road -> [candidates, blocked, with kit pier]


CUR = None


def reset():
    global CUR
    CUR = Report()
    return CUR


def found(src, n=1.0):
    if CUR is not None:
        CUR.found[src] += n


def placed(src, n=1.0):
    if CUR is not None:
        CUR.placed[src] += n


def skip(src, reason, p=None, n=1.0, road=None):
    if CUR is None:
        return
    CUR.skipped[(src, reason)] += n
    if p is not None:
        lst = CUR.spots[(src, reason)]
        if len(lst) < MAX_SPOTS:
            lst.append((float(p[0]), float(p[1]), -1 if road is None else int(road), float(n)))


def seg(src, road, side, k, length):
    if CUR is not None:
        CUR.segs[src].append((int(road), int(side), int(k), float(length)))


def structures(cands, blocked):
    """Pier candidates of Builder._build_elevated (a pier = 8 collision triangles of its box, or a
    kit pier instance) per road: [candidates, left out (stand in another road), kit pier]."""
    if CUR is None:
        return
    per = defaultdict(lambda: [0, 0, 0, None])
    for k, c in enumerate(cands):
        inst = c[7] if len(c) > 7 else ()
        is_pier = any(str(x[0]).startswith("pier_") for x in inst) or len(c[6]) == 8
        if not is_pier:
            continue
        v = per[int(c[0])]
        v[0] += 1
        if k in blocked:
            v[1] += 1
            if v[3] is None:
                v[3] = (float(c[1][0]), float(c[1][1]))
        if any(str(x[0]).startswith("pier_") for x in inst):
            v[2] += 1
    CUR.piers = {k: tuple(v) for k, v in per.items()}


def pier(road, placed, p=None):
    """One pier request of Builder._place_pier: placed (maybe slid along the span) or left out."""
    if CUR is None:
        return
    if CUR.piers is None:
        CUR.piers = {}
    v = list(CUR.piers.get(int(road), (0, 0, 0, None)))
    v[0] += 1
    if placed:
        v[2] += 1
    else:
        v[1] += 1
        if v[3] is None and p is not None:
            v[3] = (float(p[0]), float(p[1]))
    CUR.piers[int(road)] = tuple(v)
