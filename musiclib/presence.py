"""Show the track you are playing as your Discord activity ("Listening to ..."), like the foobar2000
Discord plugins do. This is Rich Presence over Discord's local IPC: it talks to the Discord desktop
app on this computer and posts nothing to any channel.

Design:
* Off unless the user turns it on. It needs a (free, public) Discord Application ID, see README.
* Runs on its own thread: a missing or slow Discord can never freeze the player.
* Updates are coalesced and rate limited (Discord allows about one update per 15 s): the latest state wins.
* Only the title and artist are sent, never file paths or URLs. The activity is cleared when playback
  stops, when the feature is switched off and when the app closes.
* Needs the optional `pypresence` package; everything degrades to a status message without it.
* Album art (optional, `art_lookup`): Discord can only show an image it can download, so a public cover URL
  is looked up by artist/title (see art.py) on the worker thread, never on the UI thread.
"""
import inspect
import os
import threading
import time
from . import log as _log
_logger = _log.get_logger(__name__)

_UNSET = object()
MAX_FIELD = 128

# Status values the UI shows
OFF = "off"
CONNECTING = "connecting to Discord..."
CONNECTED = "connected"
NOT_RUNNING = "Discord is not running (will keep trying)"
BAD_ID = "invalid Application ID"
NO_LIBRARY = "the pypresence package is not installed (pip install pypresence)"
LOST = "connection lost (retrying)"


def fit(text, fallback=""):
    """Discord wants 2-128 characters per line."""
    text = " ".join((text or fallback or "").split())
    if len(text) > MAX_FIELD:
        text = text[:MAX_FIELD - 1] + "…"
    if len(text) == 1:
        text += "​"  # a zero-width space satisfies the 2-character minimum
    return text


def build_activity(row, state, position=0.0, duration=None, now=None, large_image=None):
    """kwargs for Presence.update(), or None when nothing should be shown.

    `state` is the player's "playing"/"paused"/"stopped". Timestamps are absolute so a delayed send
    (rate limiting) still shows the right elapsed time; a paused track shows no timer."""
    if row is None or state == "stopped":
        return None
    title = fit(row["title"], "Unknown title")
    artist = fit(row["artist"], "Unknown artist")
    activity = {"details": title}
    if state == "paused":
        activity["state"] = fit(f"{artist} (paused)")
    else:
        activity["state"] = artist
        start = int((now if now is not None else time.time()) - max(position or 0.0, 0.0))
        activity["start"] = start
        if duration and duration > 0:
            activity["end"] = int(start + duration)
    if large_image:
        activity["large_image"] = large_image
        activity["large_text"] = "musiclib"
    return activity


def default_client_id(lib=None):
    return os.environ.get("MUSICLIB_DISCORD_CLIENT_ID") or (lib.get_setting("presence_client_id") if lib else None)


def default_image(lib=None):
    """Optional name of an image uploaded under Rich Presence > Art Assets in the Discord developer portal."""
    return os.environ.get("MUSICLIB_DISCORD_IMAGE") or (lib.get_setting("presence_image") if lib else None) or None


class _PyPresence:
    """Thin wrapper that passes only the arguments the installed pypresence understands."""

    def __init__(self, client_id):
        from pypresence import Presence

        self._p = Presence(str(client_id))
        self._accepted = set(inspect.signature(Presence.update).parameters)
        try:
            from pypresence import ActivityType

            self._listening = ActivityType.LISTENING
        except Exception:
            self._listening = None

    def connect(self):
        self._p.connect()

    def update(self, **kw):
        if self._listening is not None and "activity_type" in self._accepted:
            kw["activity_type"] = self._listening
        self._p.update(**{k: v for k, v in kw.items() if k in self._accepted})

    def clear(self):
        self._p.clear()

    def close(self):
        self._p.close()


def default_factory(client_id):
    try:
        import pypresence  # noqa: F401
    except ImportError as exc:
        raise ImportError(NO_LIBRARY) from exc
    return _PyPresence(client_id)


class Presence:
    def __init__(self, client_id=None, large_image=None, min_interval=15.0, retry_interval=30.0,
                 factory=None, clock=time.monotonic, art_lookup=None):
        self.client_id = client_id
        self.art_lookup = art_lookup  # (artist, title, spotify_url) -> (image URL, album) or (None, None)
        self.large_image = large_image
        self.min_interval = min_interval
        self.retry_interval = retry_interval
        self._factory = factory or default_factory
        self._clock = clock
        self.status = OFF
        self._cv = threading.Condition()
        self._thread = None
        self._stop = False
        self._pending = _UNSET      # _UNSET = nothing to do, None = clear, dict = activity
        self._client = None
        self._last_sent = float("-inf")
        self._next_connect = 0.0
        self._fatal = False         # bad Application ID / missing library: do not keep retrying

    # -- public API (called from the UI thread; never blocks) -------------------------------------
    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        with self._cv:
            if self.running:
                return
            self._stop = False
            self._fatal = False
            self._next_connect = 0.0
            self.status = CONNECTING
            self._thread = threading.Thread(target=self._run, name="discord-presence", daemon=True)
            self._thread.start()

    def stop(self, timeout=3.0):
        """Switch off: clears the activity (if connected) and ends the thread."""
        with self._cv:
            self._stop = True
            self._cv.notify_all()
        t = self._thread
        if t is not None:
            t.join(timeout)
        self._thread = None
        self.status = OFF

    def set_client_id(self, client_id):
        with self._cv:
            self.client_id = client_id
            self._fatal = False
            self._next_connect = 0.0
            self._cv.notify_all()

    def update(self, row, state, position=0.0, duration=None):
        """Describe what is playing now. Safe to call on every player event."""
        activity = build_activity(row, state, position, duration, time.time(), self.large_image)
        if activity is not None and self.art_lookup is not None:
            try:
                spotify = row["spotify_url"]
            except (KeyError, IndexError):
                spotify = None
            activity["_art"] = (row["artist"], row["title"], spotify)  # resolved later, off the UI thread
        self._queue(activity)

    def clear(self):
        self._queue(None)

    def _queue(self, payload):
        if not self.running:
            return
        with self._cv:
            self._pending = payload
            self._cv.notify_all()

    # -- worker thread -----------------------------------------------------------------------------
    def _wait_needed(self):
        now = self._clock()
        if self._pending is None:  # a clear is never delayed
            return 0.0
        wait = self._last_sent + self.min_interval - now  # activities are rate limited
        if self._client is None:
            wait = max(wait, self._next_connect - now)
        return max(wait, 0.0)

    def _run(self):
        while True:
            with self._cv:
                while not self._stop:
                    if self._pending is _UNSET or self._fatal:
                        self._cv.wait()
                        continue
                    wait = self._wait_needed()
                    if wait <= 0:
                        break
                    self._cv.wait(wait)
                if self._stop:
                    break
                payload, self._pending = self._pending, _UNSET
            self._send(payload)
        self._shutdown()

    def _connect(self):
        if not self.client_id:
            raise ValueError(BAD_ID)
        client = self._factory(self.client_id)
        client.connect()
        self._client = client

    def _send(self, payload):
        try:
            if payload is None and self._client is None:
                return  # nothing shown, nothing to clear
            if self._client is None:
                self.status = CONNECTING
                self._connect()
            if payload is None:
                self._client.clear()
            else:
                self._client.update(**self._with_art(payload))
                self._last_sent = self._clock()
            self.status = CONNECTED
        except Exception as exc:
            self._on_error(exc, payload)

    def _with_art(self, payload):
        """The kwargs to send: the activity plus a cover URL when one can be found."""
        send = {k: v for k, v in payload.items() if k != "_art"}
        art, lookup = payload.get("_art"), self.art_lookup
        if art and lookup is not None:
            try:
                url, album = lookup(*art)
            except Exception:
                url, album = None, None
            if url:
                send["large_image"] = url
                send["large_text"] = fit(album or art[1] or "musiclib")
        return send

    def _on_error(self, exc, payload):
        name = type(exc).__name__
        self._drop_client()
        if isinstance(exc, ImportError):
            self.status, self._fatal = NO_LIBRARY, True
        elif name == "InvalidID" or isinstance(exc, ValueError):
            self.status, self._fatal = BAD_ID, True
        else:
            self.status = NOT_RUNNING if name in ("DiscordNotFound", "InvalidPipe") else LOST
            self._next_connect = self._clock() + self.retry_interval
            if payload is not None:
                with self._cv:  # try again later unless something newer arrived meanwhile
                    if self._pending is _UNSET:
                        self._pending = payload

    def _drop_client(self):
        client, self._client = self._client, None
        if client is not None:
            try:
                client.close()
            except Exception:
                _logger.debug("Suppressed error in presence", exc_info=True)

    def _shutdown(self):
        client = self._client
        if client is not None:
            try:
                client.clear()
            except Exception:
                _logger.debug("Suppressed error in presence", exc_info=True)
        self._drop_client()
