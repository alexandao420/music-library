"""What the parts of the desktop app share: limits, sizes, the smart playlist presets and small helpers."""
import threading
import time


SESSION_EVERY = 30.0  # seconds between saves of the queue, the window and the player's switches (see _save_session)
FILE_CHECK_EVERY = 30.0  # seconds: the songs' files are looked at again at most this often (see _check_files_soon)
SEARCH_PAUSE_MS = 200  # the song list is searched this long after the last key, not on every key
WARM_BATCH, WARM_EVERY_MS = 3000, 30  # search texts made at a time while idle, and how often (_warm_search)
SMART = "★ "          # prefix that marks a smart playlist in the playlist dropdown
YOURS = "(yours)"     # the owner of the playlists you made, in the Owner box, the Owner column and the search
FAILED_LOG = "failed_downloads.json"
COVER = 56
PREVIEW = 176      # side-panel cover preview, pixels

PRESETS = [
    ("Added in the last 2 weeks", "added:<14d"),
    ("On disk, never played", "local plays:0"),
    ("Forgotten favourites", "plays:>=3 unplayed:90d"),
    ("In no playlist", "orphan"),
    ("In 3+ playlists, no file yet", "playlists:>=3 missing"),
    ("Short and sweet (under 3 min, on disk)", "local duration:<180"),
]


class _Job:
    """What a background task gets to report back: call it with a message, `.count(done, total)` for
    progress, and watch `.cancel` (an Event the Cancel button sets). Safe to use from the worker thread."""

    def __init__(self, q):
        self._q = q
        self.cancel = threading.Event()
        self.pause = threading.Event()
        self._last = 0.0

    def wait_if_paused(self):
        while self.pause.is_set():
            if self.cancel.is_set():
                return True
            time.sleep(0.05)
        return self.cancel.is_set()

    def __call__(self, message):
        self._q.put(("log", message))

    def count(self, done, total):
        now = time.monotonic()
        if done >= total or now - self._last >= 0.1:  # a scan of 20,000 files must not flood the UI
            self._last = now
            self._q.put(("count", done, total))


def _import_summary(r, kind):
    """Readable text for the result of an import, with a hint when songs are missing."""
    got, want = r.get("tracks") or 0, r.get("expected") or 0
    text = f"Imported '{r.get('playlist')}': {got} of {want} songs." if want else f"Imported '{r.get('playlist')}': {got} songs."
    if kind == "spotify" and want and got < want:
        err = r.get("browser_error")
        if err:
            text += (f"\n\nSpotify only hands over the first ~30 songs on a plain page read, and reading the rest in "
                     f"a hidden browser failed:\n{err}\n\nIf Playwright is already installed, try running:\n"
                     f"python -m playwright install chromium")
        else:
            text += ("\n\nSpotify only hands over the first ~30 songs of a playlist on a plain page read; the rest is read "
                     "with a hidden Edge window through the 'playwright' package.\nInstall it (pip install playwright) and "
                     "make sure Microsoft Edge is installed, then import this playlist again.")
    return text


def _fmt(r):
    return f"{r['artist']} - {r['title']}" if r["artist"] else r["title"]


def _eta(sec):
    sec = int(sec)
    return f"{sec // 3600}h {sec % 3600 // 60}m" if sec >= 3600 else f"{sec // 60}m {sec % 60:02d}s" if sec >= 60 else f"{sec}s"


def _mmss(sec):
    sec = int(max(0, sec or 0))
    return f"{sec // 60}:{sec % 60:02d}"
