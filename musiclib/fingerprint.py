"""Audio fingerprints (Chromaprint's `fpcalc`) to find the same recording under different names.

Needs the `fpcalc` binary from https://acoustid.org/chromaprint on PATH (or MUSICLIB_FPCALC=path).
Everything else here is pure Python and works on stored fingerprints.
"""
import base64
import os
import shutil
import struct
import subprocess
from collections import defaultdict
from pathlib import Path

SECONDS = 120  # fingerprint the first two minutes: plenty to identify a recording, and fast
# fpcalc is a console program: started from the app (pythonw, no console of its own) Windows would open a
# console window for every file. 0 on other systems, where the flag does not exist.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def fpcalc_path():
    return os.environ.get("MUSICLIB_FPCALC") or shutil.which("fpcalc")


def encode(ints):
    return base64.b64encode(struct.pack(f"<{len(ints)}I", *ints)).decode("ascii")


def decode(text):
    raw = base64.b64decode(text)
    return list(struct.unpack(f"<{len(raw) // 4}I", raw))


def compute(path, exe=None):
    """(duration_seconds, list of 32-bit ints) for a file. Raises RuntimeError when fpcalc is missing/fails."""
    exe = exe or fpcalc_path()
    if not exe:
        raise RuntimeError("fpcalc not found. Install Chromaprint (https://acoustid.org/chromaprint) "
                           "and put fpcalc on PATH, or set MUSICLIB_FPCALC.")
    out = subprocess.run([exe, "-raw", "-length", str(SECONDS), str(path)], capture_output=True, text=True,
                         timeout=120, creationflags=NO_WINDOW)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip()[:200] or "fpcalc failed")
    duration, fp = None, []
    for line in out.stdout.splitlines():
        if line.startswith("DURATION="):
            duration = float(line.split("=", 1)[1])
        elif line.startswith("FINGERPRINT="):
            fp = [int(x) & 0xFFFFFFFF for x in line.split("=", 1)[1].split(",") if x.strip()]
    if not fp:
        raise RuntimeError("fpcalc produced no fingerprint")
    return duration, fp


def similarity(a, b, max_offset=8, min_overlap=60):
    """Fraction of equal bits (0..1) at the best small time shift. ~0.5 = unrelated audio,
    >0.8 = the same recording (even re-encoded)."""
    best = 0.0
    for off in range(-max_offset, max_offset + 1):
        x = a[off:] if off >= 0 else a
        y = b if off >= 0 else b[-off:]
        n = min(len(x), len(y))
        if n < min_overlap:
            continue
        diff = sum((x[i] ^ y[i]).bit_count() for i in range(n))
        best = max(best, 1.0 - diff / (32.0 * n))
    return best


def fingerprint_library(lib, progress=None, limit=None, on_count=None, cancel=None):
    """Compute and store fingerprints for local files that lack one. Returns (done, failed)."""
    exe = fpcalc_path()
    if not exe:
        raise RuntimeError("fpcalc not found. Install Chromaprint (https://acoustid.org/chromaprint) "
                           "and put fpcalc on PATH, or set MUSICLIB_FPCALC.")
    rows = lib.conn.execute(
        "SELECT id,artist,title,local_path FROM tracks WHERE local_path IS NOT NULL AND fingerprint IS NULL"
    ).fetchall()
    if limit:
        rows = rows[:limit]
    done = failed = 0
    for n, r in enumerate(rows):
        if cancel is not None and cancel.is_set():
            break
        if on_count:
            on_count(n, len(rows))
        if not Path(r["local_path"]).exists():
            continue
        try:
            dur, fp = compute(r["local_path"], exe)
        except Exception as exc:
            failed += 1
            if progress:
                progress(f"[fingerprint fail] {r['artist']} - {r['title']}: {exc}")
            continue
        with lib.tx():
            lib.conn.execute("UPDATE tracks SET fingerprint=?, duration=COALESCE(duration,?) WHERE id=?",
                             (encode(fp), dur, r["id"]))
        done += 1
        if progress and done % 10 == 0:
            progress(f"fingerprinted {done}/{len(rows)}")
    return done, failed


def find_audio_duplicates(lib, min_similarity=0.80, window=3.0):
    """Groups of different library tracks whose files are the same recording.
    Only tracks with stored fingerprints are considered; lengths must be within `window` seconds."""
    rows = lib.conn.execute(
        "SELECT * FROM tracks WHERE fingerprint IS NOT NULL AND duration IS NOT NULL ORDER BY duration"
    ).fetchall()
    fps = {r["id"]: decode(r["fingerprint"]) for r in rows}
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, r in enumerate(rows):
        for j in range(i + 1, len(rows)):
            if rows[j]["duration"] - r["duration"] > window:
                break
            if find(r["id"]) == find(rows[j]["id"]):
                continue
            if similarity(fps[r["id"]], fps[rows[j]["id"]]) >= min_similarity:
                parent[find(r["id"])] = find(rows[j]["id"])
    groups = defaultdict(list)
    by_id = {r["id"]: r for r in rows}
    for tid in list(parent):
        groups[find(tid)].append(by_id[tid])
    return [sorted(g, key=lambda r: r["id"]) for g in groups.values() if len(g) > 1]
