"""Audio fingerprints (Chromaprint's `fpcalc`) to find the same recording under different names.

Needs the `fpcalc` binary from https://acoustid.org/chromaprint on PATH (or MUSICLIB_FPCALC=path).
Everything else here is pure Python and works on stored fingerprints.
"""
import base64
from collections import defaultdict
from functools import lru_cache
import os
from pathlib import Path
import shutil
import struct
import subprocess
import time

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


def _decode_bigint(text):
    raw = base64.b64decode(text)
    return int.from_bytes(raw, "little"), len(raw) // 4


@lru_cache(maxsize=256)
def _bitmask(words):
    return (1 << (32 * words)) - 1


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
    ia = int.from_bytes(struct.pack(f"<{len(a)}I", *a), "little") if a else 0
    ib = int.from_bytes(struct.pack(f"<{len(b)}I", *b), "little") if b else 0
    return _similarity_bigint(ia, len(a), ib, len(b), max_offset=max_offset, min_overlap=min_overlap)


def _similarity_bigint(ia, la, ib, lb, max_offset=8, min_overlap=60, stop_at=None):
    best = 0.0
    for off in range(-max_offset, max_offset + 1):
        if off >= 0:
            ov = min(la - off, lb)
            if ov < min_overlap:
                continue
            mask = _bitmask(ov)
            xa = (ia >> (32 * off)) & mask
            yb = ib & mask
        else:
            s = -off
            ov = min(la, lb - s)
            if ov < min_overlap:
                continue
            mask = _bitmask(ov)
            xa = ia & mask
            yb = (ib >> (32 * s)) & mask
        diff = (xa ^ yb).bit_count()
        val = 1.0 - diff / (32.0 * ov)
        if val > best:
            best = val
            if stop_at is not None and best >= stop_at:
                return best
    return best


def fingerprint_library(lib, progress=None, limit=None, on_count=None, cancel=None, pause=None, skip_ids=None, on_fail=None):
    """Compute and store fingerprints for local files that lack one. Returns (done, failed)."""
    exe = fpcalc_path()
    if not exe:
        raise RuntimeError("fpcalc not found. Install Chromaprint (https://acoustid.org/chromaprint) "
                           "and put fpcalc on PATH, or set MUSICLIB_FPCALC.")
    rows = lib.conn.execute(
        "SELECT id,artist,title,local_path FROM tracks WHERE local_path IS NOT NULL AND fingerprint IS NULL"
    ).fetchall()
    if skip_ids:
        rows = [r for r in rows if int(r["id"]) not in skip_ids]
    if limit:
        rows = rows[:limit]
    done = failed = 0
    for n, r in enumerate(rows):
        while pause is not None and pause.is_set():
            if cancel is not None and cancel.is_set():
                break
            time.sleep(0.05)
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
            if on_fail:
                on_fail(r["id"])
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


def find_audio_duplicates(
    lib,
    min_similarity=0.90,
    window=3.0,
    on_count=None,
    on_group=None,
    cancel=None,
    pause=None,
):
    """Groups of different library tracks whose files are the same recording.
    Only tracks with stored fingerprints are considered; lengths must be within `window` seconds."""
    rows = lib.conn.execute(
        "SELECT * FROM tracks WHERE fingerprint IS NOT NULL AND duration IS NOT NULL ORDER BY duration"
    ).fetchall()
    total = len(rows)
    if on_count:
        on_count(0, total)

    fps = {r["id"]: _decode_bigint(r["fingerprint"]) for r in rows}
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    by_id = {r["id"]: r for r in rows}
    members = {r["id"]: [r["id"]] for r in rows}
    last_yield = time.monotonic()
    last_report = last_yield

    for i, r in enumerate(rows):
        while pause is not None and pause.is_set():
            if cancel is not None and cancel.is_set():
                break
            time.sleep(0.05)
        if cancel is not None and cancel.is_set():
            break
        rid = r["id"]
        rdur = r["duration"]
        ia, la = fps[rid]

        for j in range(i + 1, total):
            if cancel is not None and cancel.is_set():
                break
            rj = rows[j]
            if rj["duration"] - rdur > window:
                break
            rjid = rj["id"]
            ra = find(rid)
            rb = find(rjid)
            if ra == rb:
                continue
            ib, lb = fps[rjid]
            if _similarity_bigint(ia, la, ib, lb, stop_at=min_similarity) >= min_similarity:
                parent[ra] = rb
                members[rb].extend(members.pop(ra))
                if on_group:
                    grp = sorted((by_id[tid] for tid in members[rb]), key=lambda x: x["id"])
                    on_group(rb, grp, ra)

        now = time.monotonic()
        if on_count and (now - last_report >= 0.08 or i + 1 == total):
            on_count(i + 1, total)
            last_report = now
        if now - last_yield >= 0.02:
            # Yield the GIL briefly so the Tkinter UI stays responsive during large scans
            time.sleep(0.002)
            last_yield = time.monotonic()

    groups = defaultdict(list)
    for tid in list(parent):
        groups[find(tid)].append(by_id[tid])
    return [sorted(g, key=lambda r: r["id"]) for g in groups.values() if len(g) > 1]
