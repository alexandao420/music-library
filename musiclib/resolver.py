"""Choose the right YouTube video for a track instead of trusting the first search hit.

`rank_candidates` is pure (testable offline); `find_best_url` does the yt-dlp search.
"""
from rapidfuzz import fuzz

from .normalize import norm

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
    artist, title = norm(row["artist"]), norm(row["title"])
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


def search_youtube(row, n=8, ydl_opts=None):
    """Top n search results (flat, no download)."""
    import yt_dlp

    opts = {"extract_flat": True, "quiet": True, "skip_download": True, "no_warnings": True,
            "ignoreerrors": True}
    opts.update(ydl_opts or {})
    query = f"{row['artist']} {row['title']}".strip()
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{n}:{query}", download=False) or {}
    return [e for e in (info.get("entries") or []) if e]


def find_best_url(row, n=8, ydl_opts=None):
    """URL of the best-matching video, or None when nothing is convincing."""
    best = best_candidate(row, search_youtube(row, n, ydl_opts))
    return entry_url(best) if best else None
