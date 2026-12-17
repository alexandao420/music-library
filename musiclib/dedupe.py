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


def _score(r):
    return (r["local_path"] is not None, r["spotify_url"] is not None, r["youtube_url"] is not None, -r["id"])


def merge_duplicates(lib, groups, preferred_keep_ids=None):
    """Keep the richest track in each group (or an explicit preferred ID if given); returns number removed."""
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
