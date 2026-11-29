"""
Build stages + checkpoints (2026-11-28, "make testing fast").

The map build runs in stages:

  region   load the OSM extract, official road data (NWB/WKD), BGT, patches       (~1-2 min)
  roads    road lines, heights, surfaces, junctions, swept paths, conform          (~6-10 min)
  place    drive space, buildings, markings, structures, furniture, company yards  (~3-5 min)
  tiles    the .nlmap pack                                                          (~10-30 min)
  export   road graph, manifest, checks + scoreboard, signals, matrix boards        (~3-5 min)

After region, roads and place the state is pickled into the stage folder (default <game root>/data/
build_cache/<name>/<stage>.pkl). `--from roads` loads the region checkpoint and starts at the roads stage,
`--from place` loads the roads checkpoint, `--from tiles` the place checkpoint (= the old --cache).
So a change that only touches furniture or the tile writer re-runs in minutes instead of a full build.

Rule of thumb for --from: start at the first stage whose code you changed. The checkpoint stores which
source files it was made with; a resumed build prints the files that changed since (if one of them belongs
to an earlier stage, the result may differ from a full build: start earlier).

Module-level accumulators (rules.log_counts, the placement report, signage boards, drive space / building
stats) are saved with each checkpoint and put back on load, so the build log, checks and scoreboard come
out the same as in an uninterrupted build.

Every stage's wall time + peak memory goes to <out>/<name>.timings.json and the end of the build log.
"""
import hashlib
import json
import os
import pickle
import sys
import time

ORDER = ["region", "roads", "place", "tiles", "export"]
SAVED = ("region", "roads", "place")          # stages that leave a checkpoint behind
HERE = os.path.dirname(os.path.abspath(__file__))


def _rss_gb():
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) / 1e6
    except OSError:
        pass
    try:                       # Windows: peak working set via psapi
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE      # 64-bit pseudo-handle (int default truncates it)
        gpmi = getattr(k32, "K32GetProcessMemoryInfo", None) or ctypes.windll.psapi.GetProcessMemoryInfo
        gpmi.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        gpmi.restype = wintypes.BOOL
        if gpmi(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return pmc.PeakWorkingSetSize / 1e9
    except Exception:
        pass
    return None


class Timer:
    """Wall time per stage (and the steps inside one)."""

    def __init__(self):
        self.t_start = time.time()
        self.rows = []              # (stage, seconds, peak GB, note)
        self.cur = None

    def start(self, stage, note=""):
        self.stop()
        self.cur = (stage, time.time(), note)
        print(f"== stage {stage}{(' (' + note + ')') if note else ''}", flush=True)

    def stop(self):
        if self.cur is None:
            return
        stage, t0, note = self.cur
        dt = time.time() - t0
        mem = _rss_gb()
        self.rows.append((stage, round(dt, 1), round(mem, 2) if mem else None, note))
        print(f"== stage {stage} done: {dt:.0f} s" + (f", peak memory {mem:.1f} GB" if mem else ""), flush=True)
        self.cur = None

    def summary(self, path=None, extra=None):
        self.stop()
        total = time.time() - self.t_start
        print("Build timings:", flush=True)
        for stage, dt, mem, note in self.rows:
            print(f"  {stage:<16} {dt:7.0f} s" + (f"   peak {mem:.1f} GB" if mem else "") + (f"   {note}" if note else ""))
        print(f"  {'total':<16} {total:7.0f} s", flush=True)
        if path:
            d = {"total_s": round(total, 1), "stages": [{"stage": s, "seconds": t, "peak_gb": m, "note": n}
                                                        for s, t, m, n in self.rows]}
            if extra:
                d.update(extra)
            with open(path, "w") as f:
                json.dump(d, f, indent=1)


def mem_available_gb():
    """Memory the OS can still hand out (GB), or None."""
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / 1e6
    except OSError:
        pass
    try:
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = MS()
        m.dwLength = ctypes.sizeof(MS)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return m.ullAvailPhys / 1e9
    except Exception:
        pass
    return None


class _Tee:
    def __init__(self, stream, f):
        self.stream, self.f = stream, f

    def write(self, s):
        self.stream.write(s)
        try:
            self.f.write(s)
        except ValueError:
            pass
        return len(s)

    def flush(self):
        self.stream.flush()
        try:
            self.f.flush()
        except ValueError:
            pass

    def __getattr__(self, k):
        return getattr(self.stream, k)


def tee(path, cmdline=""):
    """Everything the build prints (and any error with its traceback) also goes to `path`, so the log
    of a build on Jessie's PC can be read afterwards (map_data/<name>.build.log)."""
    f = open(path, "w", encoding="utf-8", buffering=1)
    f.write(f"build_map {cmdline}\nstarted {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
    try:
        import subprocess
        rev = subprocess.run(["git", "-C", HERE, "log", "-1", "--format=%h %cd %s", "--date=format:%Y-%m-%d %H:%M"],
                             capture_output=True, text=True, timeout=10).stdout.strip()
        dirty = subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--", "."],
                               capture_output=True, text=True, timeout=10).stdout.strip()
        f.write(f"code {rev}{' (+ local changes in tools/map)' if dirty else ''}\n")
    except Exception:
        try:            # no git on the PATH (GitHub Desktop brings its own): read the commit id directly
            g = os.path.join(os.path.dirname(os.path.dirname(HERE)), ".git")
            head = open(os.path.join(g, "HEAD")).read().strip()
            if head.startswith("ref: "):
                ref = head[5:]
                p = os.path.join(g, ref)
                if os.path.exists(p):
                    head = open(p).read().strip()
                else:
                    for line in open(os.path.join(g, "packed-refs")):
                        if line.strip().endswith(ref):
                            head = line.split()[0]
            f.write(f"code {head[:7]}\n")
        except Exception:
            pass
    f.write(f"python {sys.version.split()[0]}\n\n")
    sys.stdout = _Tee(sys.stdout, f)
    sys.stderr = _Tee(sys.stderr, f)
    return f


# ------------------------------------------------------------------ checkpoint state
def _modules():
    sys.path.insert(0, HERE)
    import rules, report, signage, drivespace, buildings
    return rules, report, signage, drivespace, buildings


def module_state():
    rules, report, signage, drivespace, buildings = _modules()
    return {"rules": (rules.log_counts, rules.clamps, rules.notes),
            "signage": signage.BOARDS,
            "drivespace": (drivespace.stats, drivespace.where),
            "buildings": (buildings.stats, buildings.where)}


def restore_state(st, B=None):
    rules, report, signage, drivespace, buildings = _modules()
    lc, cl, no = st["rules"]
    rules.log_counts.clear(); rules.log_counts.update(lc)
    rules.clamps[:] = cl
    rules.notes[:] = no
    signage.BOARDS[:] = st["signage"]
    drivespace.stats.clear(); drivespace.stats.update(st["drivespace"][0])
    drivespace.where[:] = st["drivespace"][1]
    buildings.stats.clear(); buildings.stats.update(st["buildings"][0])
    buildings.where[:] = st["buildings"][1]
    if B is not None and getattr(B, "placement", None) is not None:
        report.CUR = B.placement          # placers write into the active report


def code_hashes():
    """sha1 of every generator source file (tools/map/*.py + the rulebook)."""
    out = {}
    files = [os.path.join(HERE, f) for f in sorted(os.listdir(HERE)) if f.endswith(".py")]
    root = os.path.dirname(os.path.dirname(HERE))
    files.append(os.path.join(root, "data", "road_rules.json"))
    for p in files:
        try:
            with open(p, "rb") as f:
                out[os.path.relpath(p, root).replace("\\", "/")] = hashlib.sha1(f.read()).hexdigest()[:12]
        except OSError:
            pass
    return out


def path_of(folder, stage):
    return os.path.join(folder, stage + ".pkl")


def save(folder, stage, payload, args_key):
    """payload: {"R": ..} or {"B": ..}. Writes <folder>/<stage>.pkl (via .tmp, so a killed build never
    leaves half a checkpoint)."""
    os.makedirs(folder, exist_ok=True)
    p = path_of(folder, stage)
    t0 = time.time()
    data = {"stage": stage, "made": time.strftime("%Y-%m-%d %H:%M"), "code": code_hashes(),
            "args": args_key, "state": module_state(), **payload}
    try:
        with open(p + ".tmp", "wb") as f:
            pickle.dump(data, f, protocol=5)
        os.replace(p + ".tmp", p)
    except MemoryError:
        print(f"  checkpoint {stage}: not saved (out of memory)", flush=True)
        try:
            os.remove(p + ".tmp")
        except OSError:
            pass
        return
    print(f"  checkpoint {stage} -> {p} ({os.path.getsize(p) / 1e9:.2f} GB, {time.time() - t0:.0f} s)", flush=True)


def load(folder, stage, args_key):
    p = path_of(folder, stage)
    if not os.path.exists(p):
        raise SystemExit(f"No checkpoint for stage '{stage}' in {folder}: run a build without --from first "
                         f"(or --from an earlier stage).")
    t0 = time.time()
    with open(p, "rb") as f:
        data = pickle.load(f)
    print(f"Loaded checkpoint {stage} from {p} (made {data['made']}, {time.time() - t0:.0f} s)", flush=True)
    now = code_hashes()
    changed = sorted(k for k in set(now) | set(data["code"]) if now.get(k) != data["code"].get(k))
    if changed:
        print(f"  code changed since that checkpoint: {', '.join(changed)}", flush=True)
        print("  (if a change belongs to an earlier stage than the one you start at, start earlier)", flush=True)
    if data.get("args") != args_key:
        print(f"  NOTE: the checkpoint was made with other inputs: {data.get('args')} (now {args_key})", flush=True)
    return data


def stage_before(start):
    """Checkpoint a build starting at `start` loads (None = start from scratch)."""
    k = ORDER.index(start)
    return ORDER[k - 1] if k > 0 else None
