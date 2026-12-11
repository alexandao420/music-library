import re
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


def find_duplicates(lib, threshold=95):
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

    for block in blocks.values():
        if len(block) < 2:
            continue
        names = [(norm(r["artist"]) + " " + norm(r["title"])).strip() for r in block]
        for i in range(len(block)):
            for j in range(i + 1, len(block)):
                if _digits(names[i]) != _digits(names[j]):
                    continue
                verdict = _duration_verdict(block[i]["duration"], block[j]["duration"])
                if verdict == "different":
                    continue  # lengths disagree: another version/recording, not the same file
                limit = max(threshold - DURATION_BONUS, 80) if verdict == "same" else threshold
                if fuzz.token_sort_ratio(names[i], names[j]) >= limit:
                    parent[find(block[i]["id"])] = find(block[j]["id"])
    groups = defaultdict(list)
    by_id = {r["id"]: r for r in rows}
    for tid in list(parent):
        groups[find(tid)].append(by_id[tid])
    return [sorted(g, key=lambda r: r["id"]) for g in groups.values() if len(g) > 1]


def _score(r):
    return (r["local_path"] is not None, r["spotify_url"] is not None, r["youtube_url"] is not None, -r["id"])


def merge_duplicates(lib, groups):
    """Keep the richest track in each group (local file > urls); returns number removed."""
    removed = 0
    with lib.tx():
        for g in groups:
            keep = max(g, key=_score)
            for r in g:
                if r["id"] != keep["id"]:
                    lib.merge_tracks(keep["id"], r["id"])
                    removed += 1
    return removed
