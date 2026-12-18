import re
import unicodedata

_NOISE = re.compile(
    r"\s*[\(\[][^\)\]]*(official|video|audio|lyrics?|visuali[sz]er|remaster(ed)?|hd|hq|4k)[^\)\]]*[\)\]]",
    re.IGNORECASE,
)


def norm(text: str) -> str:
    """Lowercase, strip accents, noise tags like (Official Video), punctuation and extra spaces."""
    text = _NOISE.sub("", text or "")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def fold(text: str) -> str:
    """For searching: lower case and no accents ("Legião Urbana" -> "legiao urbana"). Unlike norm() it keeps the
    punctuation and noise words, so what is typed matches what is shown."""
    text = text or ""
    if text.isascii():
        return text.lower()
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).casefold()


def search_words(text: str) -> list:
    """The words typed in a search or filter box, folded. A text matches when it holds every one of them, in any
    order: has_words(fold(text), words)."""
    return fold(text).split()


def has_words(folded: str, words) -> bool:
    """Return True when `folded` contains every positive token and none of the `-term` exclusions."""
    for w in words:
        if w.startswith("-") and len(w) > 1:
            if w[1:] in folded:
                return False
        elif w not in folded:
            return False
    return True


_COLLISION_SUFFIX = re.compile(r"\s*\[(?:alt\s+)?\d+\]\s*$", re.IGNORECASE)


def strip_collision_suffix(text: str) -> str:
    """Remove trailing collision markers like '[Alt 1]' or '[1]' for online searches/scoring.

    Do NOT call this from norm() or track_key(), which must keep collision suffixes so distinct
    audios sharing artist/title stay separate in the database.
    """
    raw = (text or "").strip()
    cleaned = _COLLISION_SUFFIX.sub("", raw).strip()
    return cleaned or raw


def preserve_collision_suffix(original: str, suggested: str) -> str:
    """Keep a trailing '[Alt N]' / '[N]' marker from `original` on `suggested` if absent."""
    m = _COLLISION_SUFFIX.search((original or "").strip())
    sug = (suggested or "").strip()
    if not m or not sug:
        return sug
    if _COLLISION_SUFFIX.search(sug):
        return sug
    return f"{sug} {m.group(0).strip()}"


def track_key(artist: str, title: str) -> str:
    return f"{norm(artist)}|{norm(title)}"


_VIDEO_ID = re.compile(r"\s*\[([A-Za-z0-9_-]{11})\]\s*$")


def strip_video_id(text: str) -> str:
    """Drop the trailing ' [dQw4w9WgXcQ]' that yt-dlp adds to file names. An 11-letter word such as
    '[Remastered]' is kept: a real id has a digit, '-', '_' or a capital after the first letter."""
    m = _VIDEO_ID.search(text or "")
    if m:
        vid = m.group(1)
        if any(c.isdigit() or c in "-_" for c in vid) or any(c.isupper() for c in vid[1:]):
            return text[:m.start()].rstrip()
    return (text or "").strip()


def clean_title(artist: str, title: str) -> str:
    """Remove a leading 'Artist - ' that some sources repeat inside the title."""
    title = (title or "").strip()
    a = (artist or "").strip()
    if a and title.lower().startswith(a.lower() + " - "):
        rest = title[len(a) + 3:].strip()
        if rest:
            return rest
    return title


_TRACK_PREFIX = re.compile(r"^\d{1,2}\s*(?:\.\s*|-\s+)")


def split_filename(stem: str):
    """'Artist - Title [video id]' -> (artist, title), ignoring leading track numbers like '01 - ' or '01. '."""
    stem = strip_video_id(stem)
    if " - " in stem:
        parts = [p.strip() for p in stem.split(" - ")]
        if len(parts) >= 3 and parts[0].isdigit() and len(parts[0]) <= 2:
            return parts[1], " - ".join(parts[2:])
        if len(parts) == 2 and parts[0].isdigit() and len(parts[0]) <= 2:
            return "", parts[1]
        artist = _TRACK_PREFIX.sub("", parts[0], count=1).strip()
        return artist, " - ".join(parts[1:])
    return "", _TRACK_PREFIX.sub("", stem, count=1).strip() or stem.strip()


def safe_filename(text: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "", text).strip().rstrip(".")
