"""Choose the right YouTube video for a track instead of trusting the first search hit.

`rank_candidates` is pure (testable offline); `find_best_url` does the yt-dlp search.
"""
import json
import re
import subprocess
import sys

from rapidfuzz import fuzz

from .normalize import norm, strip_collision_suffix

# Versions nobody wants unless the song title itself asks for them.
_BAD_PHRASES = ("live", "cover", "slowed", "reverb", "sped up", "speed up", "nightcore", "karaoke", "8d",
                "instrumental", "remix", "reaction", "tutorial", "lesson", "mashup", "bass boosted",
                "full album", "compilation", "playlist", "mix", "1 hour", "10 hours", "loop", "acoustic",
                "ao vivo", "tribute")
MIN_SCORE = 45.0


def _has_phrase(text, phrase):
    return f" {phrase} " in f" {text} "


def score_candidate(row, entry):
    """Higher is better. `row` has artist/title/duration, `entry` has title/duration/channel."""
    artist, title = norm(row["artist"]), norm(strip_collision_suffix(row["title"]))
    e_title = norm(entry.get("title") or "")
    channel = norm(entry.get("channel") or entry.get("uploader") or "")
    want = f"{artist} {title}".strip()

    score = float(max(fuzz.token_sort_ratio(want, e_title), fuzz.token_set_ratio(want, e_title) * 0.9))
    if artist and (artist in e_title or artist in channel):
        score += 15
    if (entry.get("channel") or entry.get("uploader") or "").endswith("- Topic"):
        score += 10  # auto-generated artist channels carry the studio recording
    if _has_phrase(e_title, "official audio"):
        score += 5

    wanted_words = f"{artist} {title}"
    for phrase in _BAD_PHRASES:
        if _has_phrase(e_title, phrase) and not _has_phrase(wanted_words, phrase):
            score -= 40

    dur, want_dur = entry.get("duration"), row["duration"]
    if dur:
        if want_dur:
            diff = abs(dur - want_dur)
            if diff <= 3:
                score += 25
            elif diff <= 10:
                score += 10
            else:
                score -= min(60.0, diff)
        else:  # unknown target length: avoid clips and hour-long mixes
            if dur > 600:
                score -= 30
            elif dur < 60:
                score -= 20
    return score


def rank_candidates(row, entries):
    """[(score, entry)] best first."""
    scored = [(score_candidate(row, e), e) for e in entries if e and (e.get("title") or e.get("id"))]
    return sorted(scored, key=lambda x: x[0], reverse=True)


def best_candidate(row, entries, min_score=MIN_SCORE):
    ranked = rank_candidates(row, entries)
    if ranked and ranked[0][0] >= min_score:
        return ranked[0][1]
    return None


def entry_url(entry):
    url = entry.get("url") or entry.get("webpage_url") or ""
    if url and not url.startswith("http") and entry.get("id"):
        url = f"https://www.youtube.com/watch?v={entry['id']}"
    if not url and entry.get("id"):
        url = f"https://www.youtube.com/watch?v={entry['id']}"
    return url


_NOISE_BRACKETS = re.compile(r"\s*[\(\[][^\)\]]*(?:remaster|official|video|audio|lyric|hd|4k|version|edit|feat\.?|ft\.?|ao vivo|live|bonus|explicit)[^\)\]]*[\)\]]", re.IGNORECASE)
_FEAT_TAIL = re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s+.*$", re.IGNORECASE)


def clean_query(artist: str, title: str) -> str:
    """Strip common release/video noise from artist + title for a broader fallback search."""
    t = strip_collision_suffix(_NOISE_BRACKETS.sub("", str(title or "")))
    t = _FEAT_TAIL.sub("", t).strip(" -–—")
    a = _FEAT_TAIL.sub("", str(artist or "")).strip(" -–—")
    return " ".join(f"{a} {t}".split())


def _search_via_cli(query, n):
    """Fallback flat search via yt-dlp CLI so global user config (e.g. cookies/JS runtime) applies."""
    cmd = [sys.executable, "-m", "yt_dlp", "--flat-playlist", "-J", "--no-warnings", f"ytsearch{n}:{query}"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
    except Exception:
        return []
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    try:
        info = json.loads(proc.stdout) or {}
    except Exception:
        return []
    return [e for e in (info.get("entries") or []) if e]


def search_youtube(row, n=8, ydl_opts=None, *, query_override=None):
    """Top n search results (flat, no download). Falls back to yt-dlp CLI if the Python API returns empty."""
    import yt_dlp

    query = (query_override if query_override is not None else f"{row['artist']} {strip_collision_suffix(row['title'])}").strip()
    if not query:
        return []
    count = max(int(n or 8), 5)
    opts = {"extract_flat": "in_playlist", "quiet": True, "skip_download": True, "no_warnings": True,
            "ignoreerrors": True}
    opts.update(ydl_opts or {})
    entries = []
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch{count}:{query}", download=False) or {}
        entries = [e for e in (info.get("entries") or []) if e]
    except Exception:
        entries = []
    if not entries:
        entries = _search_via_cli(query, count)
    return entries[:n] if n and len(entries) > n else entries


def find_best_url(row, n=8, ydl_opts=None):
    """URL of the best-matching video, or None when nothing is convincing.

    Tries the exact artist/title query first; if nothing clears MIN_SCORE, retries once
    with a noise-cleaned query and slightly more candidates.
    """
    raw_query = " ".join(f"{row['artist'] or ''} {row['title'] or ''}".split())
    best = best_candidate(row, search_youtube(row, n, ydl_opts))
    if best:
        return entry_url(best)
    cleaned = clean_query(row["artist"], row["title"])
    if cleaned and cleaned.lower() != raw_query.lower():
        best = best_candidate(row, search_youtube(row, max(n, 12), ydl_opts, query_override=cleaned))
        if best:
            return entry_url(best)
    return None
