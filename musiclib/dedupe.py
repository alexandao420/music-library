import os
import re
import time
from collections import defaultdict

from rapidfuzz import fuzz

from .normalize import norm


_ROMAN = {"ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"}
_VERSION_WORDS = {"live", "remix", "acoustic", "instrumental", "demo", "cover", "edit", "mix",
                  "remastered", "remaster", "reprise", "intro", "outro", "dub", "radio", "extended", "club", "pt", "part", "vol", "feat", "ft"}


def _digits(s):
    """Tokens that make two similar titles genuinely different songs/versions."""
    return sorted(set(re.findall(r"\d+", s)) |
                  {t for t in s.split() if t in _ROMAN or t in _VERSION_WORDS})


SAME_SECONDS = 2.0       # lengths this close count as the same recording
DIFFERENT_SECONDS = 10.0  # lengths this far apart are different recordings
DURATION_BONUS = 5        # points the name threshold drops when lengths match


def _duration_verdict(a, b):
    """'same' / 'different' when both lengths are known and clearly agree/disagree, else None."""
    if not a or not b:
        return None
    diff = abs(a - b)
    if diff <= SAME_SECONDS:
        return "same"
    if diff > DIFFERENT_SECONDS:
        return "different"
    return None


def find_duplicates(lib, threshold=95, *, on_progress=None, cancel=None, pause=None):
    """Near-duplicate groups (same song, different spelling). Exact key duplicates cannot exist
    because the key is unique, so this finds fuzzy ones. Returns list of lists of track rows."""
    rows = lib.conn.execute("SELECT * FROM tracks").fetchall()
    blocks = defaultdict(list)
    for r in rows:
        a = norm(r["artist"])
        blocks[a[:3] if a else norm(r["title"])[:3]].append(r)
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    multi_blocks = [b for b in blocks.values() if len(b) >= 2]
    total_blocks = len(multi_blocks)
    for b_idx, block in enumerate(multi_blocks, 1):
        if cancel is not None and cancel.is_set():
            break
        while pause is not None and pause.is_set():
            if cancel is not None and cancel.is_set():
                break
            time.sleep(0.05)

        n = len(block)
        names = [(norm(r["artist"]) + " " + norm(r["title"])).strip() for r in block]
        digits = [tuple(_digits(name)) for name in names]
        lengths = [len(name) for name in names]
        ids = [r["id"] for r in block]
        durs = [r["duration"] for r in block]

        for i in range(n):
            if cancel is not None and cancel.is_set():
                break
            ni = names[i]
            di = digits[i]
            li = lengths[i]
            idi = ids[i]
            duri = durs[i]
            for j in range(i + 1, n):
                if di != digits[j]:
                    continue
                idj = ids[j]
                if find(idi) == find(idj):
                    continue
                verdict = _duration_verdict(duri, durs[j])
                if verdict == "different":
                    continue  # lengths disagree: another version/recording, not the same file
                limit = max(threshold - DURATION_BONUS, 80) if verdict == "same" else threshold
                lj = lengths[j]
                if li + lj and (200 * (li if li < lj else lj)) < limit * (li + lj):
                    continue  # mathematical upper bound on token_sort_ratio cannot reach `limit`
                if fuzz.token_sort_ratio(ni, names[j], score_cutoff=limit) >= limit:
                    parent[find(idi)] = find(idj)

        if on_progress is not None and (b_idx % 25 == 0 or b_idx == total_blocks):
            on_progress(b_idx, total_blocks)

    groups = defaultdict(list)
    by_id = {r["id"]: r for r in rows}
    for tid in list(parent):
        groups[find(tid)].append(by_id[tid])
    return [sorted(g, key=lambda r: r["id"]) for g in groups.values() if len(g) > 1]


_LOSSLESS_EXTS = {".flac", ".alac", ".ape", ".wv", ".tta", ".wav", ".aiff", ".aif"}
_COMPRESSED_LOSSLESS_EXTS = {".flac", ".alac", ".ape", ".wv", ".tta"}
_CODEC_EFFICIENCY = {
    ".opus": 1.6,
    ".aac": 1.25,
    ".m4a": 1.25,
    ".mp4": 1.25,
    ".ogg": 1.25,
    ".oga": 1.25,
}
_QUALITY_CACHE: dict[tuple[str, int, int], tuple[int, int, int, int, int, str]] = {}


def _file_size(path) -> int:
    if not path:
        return 0
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _embedded_cover_bytes(audio) -> int:
    """Estimate embedded artwork size in bytes so large covers do not inflate audio quality ranking."""
    total = 0
    try:
        pics = getattr(audio, "pictures", None)
        if pics:
            for p in pics:
                data = getattr(p, "data", None)
                if data:
                    total += len(data)
        tags = getattr(audio, "tags", None)
        if tags is None:
            return total
        if hasattr(tags, "getall"):
            for apic in tags.getall("APIC"):
                data = getattr(apic, "data", None)
                if data:
                    total += len(data)
        if hasattr(tags, "get"):
            covr = tags.get("covr")
            if covr:
                for item in covr:
                    total += len(bytes(item))
    except Exception:
        pass
    return total


def _fmt_khz(sr: int) -> str:
    if not sr:
        return ""
    khz = sr / 1000.0
    return f"{khz:.0f}k" if khz.is_integer() else f"{khz:.1f}k"


def _audio_quality_info(path) -> tuple[int, int, int, int, int, str]:
    """Return `(tier, a, b, c, audio_size, label)` for ranking duplicate copies by real audio quality.

    Tier 2: lossless (bit depth, sample rate, compressed-lossless preference, audio payload size).
    Tier 1: lossy (codec-adjusted bitrate bucket, raw bitrate, sample rate, audio payload size).
    Tier 0: missing or unreadable.
    """
    if not path:
        return (0, 0, 0, 0, 0, "")
    p_str = str(path)
    try:
        st = os.stat(p_str)
    except OSError:
        return (0, 0, 0, 0, 0, "")
    fsize = int(st.st_size)
    cache_key = (p_str, fsize, int(getattr(st, "st_mtime_ns", 0)))
    cached = _QUALITY_CACHE.get(cache_key)
    if cached is not None:
        return cached

    ext = os.path.splitext(p_str)[1].lower()
    ext_label = ext.lstrip(".").upper()
    cover_bytes = 0
    is_lossless = ext in _LOSSLESS_EXTS
    raw_bitrate = 0
    sample_rate = 0
    bits_per_sample = 0
    label = ext_label

    try:
        import mutagen

        audio = mutagen.File(p_str)
    except Exception:
        audio = None

    if audio is not None:
        cover_bytes = _embedded_cover_bytes(audio)
        info = getattr(audio, "info", None)
        if info is not None:
            info_cls = type(info).__name__.lower()
            if any(k in info_cls for k in ("flac", "alac", "wave", "aiff", "ape", "wavpack", "tta", "lossless")):
                is_lossless = True
            raw_bitrate = int(getattr(info, "bitrate", 0) or 0)
            sample_rate = int(getattr(info, "sample_rate", 0) or 0)
            bits_per_sample = int(getattr(info, "bits_per_sample", 0) or 0)

            if is_lossless:
                codec_name = "ALAC" if "alac" in info_cls else ext_label
                parts = []
                if bits_per_sample:
                    parts.append(f"{bits_per_sample}b")
                if sample_rate:
                    parts.append(_fmt_khz(sample_rate))
                detail = "/".join(parts)
                label = f"{codec_name} {detail}".strip()
            else:
                codec_name = "AAC" if ext in (".m4a", ".mp4") and "alac" not in info_cls else ext_label
                kbps = f"{round(raw_bitrate / 1000)}k" if raw_bitrate else ""
                label = f"{codec_name} {kbps}".strip()

    audio_size = max(0, fsize - cover_bytes)
    if is_lossless:
        is_compressed = 1 if (ext in _COMPRESSED_LOSSLESS_EXTS or label.startswith("ALAC")) else 0
        res = (2, bits_per_sample, sample_rate, is_compressed, audio_size, label)
    elif raw_bitrate > 0:
        eff_bitrate = raw_bitrate * _CODEC_EFFICIENCY.get(ext, 1.0)
        res = (1, round(eff_bitrate / 8000), raw_bitrate, sample_rate, audio_size, label)
    else:
        res = (1 if fsize > 0 else 0, 0, 0, sample_rate, audio_size, label)

    if len(_QUALITY_CACHE) > 20000:
        _QUALITY_CACHE.clear()
    _QUALITY_CACHE[cache_key] = res
    return res


def describe_audio_quality(path) -> str:
    """Return a compact human-readable codec/quality label for *path* (e.g. 'MP3 320k', 'FLAC 16b/44.1k')."""
    return _audio_quality_info(path)[5] if path else ""


def _score(r):
    lp = r["local_path"]
    q = _audio_quality_info(lp) if lp else (0, 0, 0, 0, 0, "")
    return (
        lp is not None,
        q[:5],
        r["spotify_url"] is not None,
        r["youtube_url"] is not None,
        -r["id"],
    )


def merge_duplicates(lib, groups, preferred_keep_ids=None):
    """Keep the highest-quality local copy in each group (or an explicit preferred ID); returns number removed."""
    preferred = set(preferred_keep_ids) if preferred_keep_ids else set()
    removed = 0
    with lib.tx():
        for g in groups:
            keep = next((r for r in g if r["id"] in preferred), None) or max(g, key=_score)
            for r in g:
                if r["id"] != keep["id"]:
                    lib.merge_tracks(keep["id"], r["id"])
                    removed += 1
    return removed
