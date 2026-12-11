"""Find a public cover-art URL for a track, for the Discord "now playing" card.

Discord can only show an image it can fetch from the internet, so the cover embedded in your mp3
cannot be used. Instead the cover is looked up by name:

* tracks with a Spotify link: Spotify's public oEmbed endpoint (the exact release, no account needed);
* everything else: Apple's public iTunes Search API, accepted only when artist and title match closely.

Only the artist and title (or the Spotify link) are sent, nothing else. Results (including "not
found", but not network errors) are remembered for the session. A failure just means "no picture".
"""
import json
import re
import threading
import urllib.parse
import urllib.request

from rapidfuzz import fuzz

from .dedupe import _digits
from .normalize import norm

USER_AGENT = "musiclib (cover lookup)"
MAX_URL = 256          # Discord rejects longer image URLs
MATCH = 85             # how close an iTunes hit must be to artist + title
_SPOTIFY_TRACK = re.compile(r"open\.spotify\.com/(?:intl-[a-z]+/)?track/[A-Za-z0-9]+")

_cache = {}
_lock = threading.Lock()


def _get_json(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def spotify_cover(spotify_url, timeout=4.0):
    """Cover URL for a Spotify track link, or None."""
    if not spotify_url or not _SPOTIFY_TRACK.search(spotify_url):
        return None
    data = _get_json("https://open.spotify.com/oembed?url=" + urllib.parse.quote(spotify_url, safe=""), timeout)
    return data.get("thumbnail_url") or None


def itunes_cover(artist, title, timeout=4.0):
    """(cover URL, album name) of the best iTunes match, or (None, None)."""
    want = f"{norm(artist)} {norm(title)}".strip()
    if not norm(title):
        return None, None
    term = urllib.parse.quote(f"{artist} {title}".strip())
    data = _get_json(f"https://itunes.apple.com/search?term={term}&media=music&entity=song&limit=8", timeout)
    best, best_score = None, 0
    for hit in data.get("results", []):
        got = f"{norm(hit.get('artistName', ''))} {norm(hit.get('trackName', ''))}".strip()
        if _digits(got) != _digits(want):  # Live / remix / Part 2: a different recording
            continue
        score = fuzz.token_sort_ratio(want, got)
        if score >= MATCH and score > best_score and hit.get("artworkUrl100"):
            best, best_score = hit, score
    if best is None:
        return None, None
    return best["artworkUrl100"].replace("100x100bb", "512x512bb"), best.get("collectionName")


def lookup(artist, title, spotify_url=None, timeout=4.0):
    """(cover URL, album) for a track, or (None, None). Never raises; safe to call from a worker thread."""
    key = (norm(artist), norm(title))
    with _lock:
        if key in _cache:
            return _cache[key]
    found, errored = (None, None), False
    try:
        url = spotify_cover(spotify_url, timeout)
        if url:
            found = (url, None)
    except Exception:
        errored = True
    if found[0] is None:
        try:
            found = itunes_cover(artist, title, timeout)
        except Exception:
            found, errored = (None, None), True
    if found[0] and len(found[0]) > MAX_URL:
        found = (None, None)
    if not errored or found[0]:  # a network hiccup is not remembered, "no such cover" is
        with _lock:
            _cache[key] = found
    return found


def clear_cache():
    with _lock:
        _cache.clear()
