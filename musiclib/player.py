"""In-app audio player with dual backend: pygame.mixer + optional python-vlc.

UI-agnostic: the GUI polls `tick()` a few times a second and reads `position()`/`duration`.
pygame's mixer plays mp3, ogg, flac, opus and wav; when `python-vlc` (and VLC) is installed,
m4a, aac, wma and alac play natively in-app with seek, volume, pause/resume and queue support.
"""
import os
import re
import random
import time
from pathlib import Path
from . import log as _log
_logger = _log.get_logger(__name__)

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

PYGAME_SUPPORTED = {".mp3", ".ogg", ".flac", ".wav", ".opus"}
VLC_ONLY_FORMATS = {".m4a", ".aac", ".wma", ".alac"}
SUPPORTED = PYGAME_SUPPORTED | VLC_ONLY_FORMATS
COUNT_AFTER = 30.0  # seconds (or half the track, if shorter) before a listen counts as a play

_VLC_CHECKED = None


def _pygame_available():
    try:
        import pygame  # noqa: F401
        return True
    except Exception:
        return False


def _vlc_available():
    global _VLC_CHECKED
    if _VLC_CHECKED is not None:
        return _VLC_CHECKED
    try:
        import vlc

        inst = vlc.Instance("--no-video", "--quiet")
        if inst is None:
            _VLC_CHECKED = False
        else:
            inst.release()
            _VLC_CHECKED = True
    except Exception:
        _VLC_CHECKED = False
    return _VLC_CHECKED


def available():
    return _pygame_available() or _vlc_available()


def supported_formats():
    exts = set()
    if _pygame_available():
        exts |= PYGAME_SUPPORTED
    if _vlc_available():
        exts |= SUPPORTED
    return exts or set(PYGAME_SUPPORTED)


def is_playable(path) -> bool:
    if not path or not os.path.exists(path):
        return False
    return Path(path).suffix.lower() in supported_formats()


_RG_DB_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)")


def _replaygain_db(path) -> float | None:
    """Read ReplayGain track gain in dB from audio tags, clamped to [-18, +12], or None."""
    try:
        import mutagen

        f = mutagen.File(str(path), easy=True)
        raw = None
        if f is not None and f.tags is not None:
            for key in ("replaygain_track_gain", "REPLAYGAIN_TRACK_GAIN"):
                vals = f.get(key)
                if vals:
                    raw = str(vals[0] or "").strip()
                    break
        if not raw:
            f_raw = mutagen.File(str(path))
            if f_raw is not None and f_raw.tags is not None:
                tags = f_raw.tags
                for key in (
                    "TXXX:replaygain_track_gain",
                    "TXXX:REPLAYGAIN_TRACK_GAIN",
                    "----:com.apple.iTunes:replaygain_track_gain",
                    "----:com.apple.iTunes:REPLAYGAIN_TRACK_GAIN",
                ):
                    if key in tags and tags[key]:
                        val = tags[key]
                        if isinstance(val, list):
                            val = val[0]
                        if isinstance(val, (bytes, bytearray)):
                            raw = val.decode("utf-8", "replace")
                        else:
                            raw = str(getattr(val, "text", [val])[0] if hasattr(val, "text") else val)
                        break
        if not raw:
            return None
        m = _RG_DB_RE.search(raw)
        if not m:
            return None
        return max(-18.0, min(12.0, float(m.group(1))))
    except Exception:
        return None


def _row_field(row, key: str) -> str:
    try:
        v = row[key]
        return "" if v is None else str(v).strip()
    except (KeyError, IndexError, TypeError):
        return ""


def _length(path):
    try:
        import mutagen

        f = mutagen.File(str(path))
        return float(f.info.length) if f is not None and f.info.length else None
    except Exception:
        return None


class Player:
    def __init__(self, on_change=None, on_play_counted=None, on_unplayable=None, on_queue=None):
        """on_change(row|None, state)  - track or play/pause state changed
        on_play_counted(row)           - a listen reached the play-count threshold
        on_unplayable(row, reason)     - a queued track was skipped
        on_queue()                     - the "up next" list changed

        Two lists feed playback: `queue` is the context (a playlist, the shown list...) and `up_next`
        is what the user lined up by hand, possibly from several playlists. Up next always goes first;
        when it runs dry the context carries on after the last context track that played."""
        self.on_change = on_change or (lambda *a: None)
        self.on_play_counted = on_play_counted or (lambda r: None)
        self.on_unplayable = on_unplayable or (lambda r, why: None)
        self.on_queue = on_queue or (lambda: None)
        self.up_next = []
        self._extra = None       # the up-next track playing now (it is not part of `queue`)
        self.queue = []          # list of sqlite rows / dicts with local_path
        self.index = -1
        self.shuffle = False
        self.smart_shuffle = False
        self.normalize = False
        self.repeat = "off"      # off | all | one
        self.paused = False
        self.volume = 0.8
        self._track_gain_db = None
        self.duration = None
        self._offset = 0.0       # where the current playback segment started (seconds)
        self._counted = False
        self._ready = False      # pygame mixer initialized
        self._backend = None     # "pygame" | "vlc" | None
        self._vlc_inst = None
        self._vlc_mp = None
        self._order = []         # play order of queue indices when shuffled
        self._started_at = None
        self.device = None       # name of the chosen output device, None = system default
        self._cued = None        # seconds: the current track was put back by restore() and plays from there on resume

    # -- mixer / backends ----------------------------------------------------------
    def _init_mixer(self, device):
        """Open the mixer on `device` (None = default). On Windows SDL's WASAPI driver refuses some
        endpoints by name ("can't initialize audio client"), so those are retried through DirectSound."""
        import pygame

        if not device:
            return pygame.mixer.init()
        try:
            return pygame.mixer.init(devicename=device)
        except pygame.error:
            if os.name != "nt":
                raise
        saved = os.environ.get("SDL_AUDIODRIVER")
        os.environ["SDL_AUDIODRIVER"] = "directsound"
        try:
            pygame.mixer.init(devicename=device)
        finally:
            if saved is None:
                os.environ.pop("SDL_AUDIODRIVER", None)
            else:
                os.environ["SDL_AUDIODRIVER"] = saved

    def _mixer(self, strict=False):
        import pygame

        if not self._ready:
            try:
                self._init_mixer(self.device)
            except pygame.error:
                if strict or not self.device:
                    raise
                self.device = None  # the saved device is gone (unplugged...): use the default
                self._init_mixer(None)
            self._ready = True
        return pygame.mixer

    def _vlc(self):
        import vlc

        if self._vlc_inst is None:
            self._vlc_inst = vlc.Instance("--no-video", "--quiet")
            self._vlc_mp = self._vlc_inst.media_player_new()
        return self._vlc_inst, self._vlc_mp

    def _pick_backend(self, path: str):
        ext = Path(path).suffix.lower()
        prefer_vlc = os.environ.get("MUSICLIB_PLAYER", "").strip().lower() == "vlc"
        if prefer_vlc and _vlc_available():
            return "vlc"
        if ext in VLC_ONLY_FORMATS:
            return "vlc" if _vlc_available() else None
        if ext in PYGAME_SUPPORTED:
            if _pygame_available():
                return "pygame"
            if _vlc_available():
                return "vlc"
        return None

    def _stop_backends(self, release_media=False):
        if self._ready:
            try:
                import pygame
                pygame.mixer.music.stop()
                if release_media and hasattr(pygame.mixer.music, "unload"):
                    pygame.mixer.music.unload()
            except Exception:
                _logger.debug("Suppressed error in player", exc_info=True)
        if self._vlc_mp is not None:
            try:
                self._vlc_mp.stop()
                if release_media:
                    self._vlc_mp.set_media(None)
            except Exception:
                _logger.debug("Suppressed error in player", exc_info=True)

    def devices(self):
        """Names of the audio output devices (opens the mixer if needed; [] if they cannot be listed)."""
        try:
            from pygame._sdl2 import audio as sdl_audio

            self._mixer()
            return list(sdl_audio.get_audio_device_names(False))
        except Exception:
            return []

    def set_device(self, name):
        """Switch output to `name` (None = system default). Playback carries on from the same spot.
        Raises if the device cannot be opened; the previous device is restored in that case."""
        name = name or None
        if name == self.device:
            return
        previous, row = self.device, self.current
        if self._cued is not None:
            row = None  # a cued track is loaded only when it is played
        pos, was_paused, counted = self.position(), self.paused, self._counted
        if self._ready:
            import pygame

            pygame.mixer.music.stop()
            pygame.mixer.quit()
            self._ready = False
        self.device = name
        try:
            self._mixer(strict=True)
        except Exception:
            self.device = previous
            if row is not None:
                self._resume_at(pos, was_paused, counted)
            raise
        if row is not None:
            self._resume_at(pos, was_paused, counted)

    def _resume_at(self, pos, was_paused, counted):
        row = self._extra
        if (self._play_extra(row, pos) if row is not None else self._play_index(self.index, start=pos)):
            self._counted = counted
            if was_paused:
                self.pause()

    def close(self):
        self._stop_backends(release_media=True)
        if self._ready:
            try:
                import pygame
                pygame.mixer.quit()
            except Exception:
                _logger.debug("Suppressed error in player", exc_info=True)
            self._ready = False
        if self._vlc_mp is not None:
            try:
                self._vlc_mp.release()
            except Exception:
                _logger.debug("Suppressed error in player", exc_info=True)
            self._vlc_mp = None
        if self._vlc_inst is not None:
            try:
                self._vlc_inst.release()
            except Exception:
                _logger.debug("Suppressed error in player", exc_info=True)
            self._vlc_inst = None
        self._backend = None

    # -- queue ---------------------------------------------------------------------
    @property
    def current(self):
        if self._extra is not None:
            return self._extra
        return self.queue[self.index] if 0 <= self.index < len(self.queue) else None

    # -- up next ---------------------------------------------------------------------
    def add_next(self, rows):
        """Play these right after the current track (in the given order). Returns how many were added;
        tracks without a local file cannot be queued."""
        rows = [r for r in rows if r["local_path"]]
        self.up_next[0:0] = rows
        self.on_queue()
        return len(rows)

    def add_last(self, rows):
        """Append to the end of up next. Returns how many were added."""
        rows = [r for r in rows if r["local_path"]]
        self.up_next.extend(rows)
        self.on_queue()
        return len(rows)

    def insert_up_next(self, index, rows):
        """Put these in up next at `index` (clamped). Returns how many were added."""
        rows = [r for r in rows if r["local_path"]]
        index = max(0, min(index, len(self.up_next)))
        self.up_next[index:index] = rows
        self.on_queue()
        return len(rows)

    def move_up_next_to(self, src, dst):
        """Drag-and-drop move: take entry `src` and put it in front of what is now at `dst`
        (dst == len(up_next) means the end). Returns its new index."""
        n = len(self.up_next)
        if not (0 <= src < n):
            return src
        dst = max(0, min(dst, n))
        row = self.up_next.pop(src)
        if dst > src:
            dst -= 1
        self.up_next.insert(dst, row)
        if dst != src:
            self.on_queue()
        return dst

    def remove_up_next(self, indexes):
        for i in sorted(set(indexes), reverse=True):
            if 0 <= i < len(self.up_next):
                del self.up_next[i]
        self.on_queue()

    def move_up_next(self, i, delta):
        """Move one entry up (-1) or down (+1). Returns its new index."""
        j = i + delta
        if not (0 <= i < len(self.up_next) and 0 <= j < len(self.up_next)):
            return i
        self.up_next[i], self.up_next[j] = self.up_next[j], self.up_next[i]
        self.on_queue()
        return j

    def peek_context(self):
        """The track that will play after up next runs out, if any."""
        if self.index < 0 or not self.queue:
            return None
        nxt = self._next_index(self.index, auto=True)
        return self.queue[nxt] if nxt is not None else None

    def clear_up_next(self):
        self.up_next.clear()
        self.on_queue()

    def play_up_next(self, i):
        """Jump to an entry of up next (it leaves the list)."""
        if not 0 <= i < len(self.up_next):
            return False
        row = self.up_next.pop(i)
        self.on_queue()
        return self._play_extra(row)

    def _play_extra(self, row, start=0.0):
        if self._start(row, start):
            self._extra = row
            self.on_change(row, "playing")
            return True
        return False

    def _advance_extra(self):
        """Start the first playable up-next track. False when the list is empty (or none could play)."""
        started = False
        changed = bool(self.up_next)
        while self.up_next and not started:
            started = self._play_extra(self.up_next.pop(0))
        if changed:
            self.on_queue()
        return started

    # -- carrying on next time -----------------------------------------------------------
    def snapshot(self):
        """What restore() needs to put this queue back in the next session: track ids, not rows."""
        return {"queue": [r["id"] for r in self.queue], "order": list(self._order), "index": self.index,
                "extra": self._extra["id"] if self._extra is not None else None,
                "up_next": [r["id"] for r in self.up_next],
                "pos": round(self.position(), 1), "counted": self._counted}

    def restore(self, saved, rows_by_id):
        """Put back a snapshot(): the queue, its shuffled order, up next and the track that was playing, cued at the
        spot it had reached but silent until resume() (or toggle()). Tracks missing from `rows_by_id` (deleted, or
        without a file now) are left out. Returns the cued track, or None."""
        ids = list(saved.get("queue") or [])
        keep = [k for k, tid in enumerate(ids) if tid in rows_by_id]
        new_index = {k: n for n, k in enumerate(keep)}
        self.queue = [rows_by_id[ids[k]] for k in keep]
        order = [new_index[k] for k in saved.get("order") or [] if k in new_index]
        self._order = order if sorted(order) == list(range(len(self.queue))) else list(range(len(self.queue)))
        self.up_next = [rows_by_id[t] for t in saved.get("up_next") or [] if t in rows_by_id]
        self.index = new_index.get(saved.get("index"), -1)
        self._extra = rows_by_id.get(saved.get("extra"))
        row = self.current
        if row is not None:
            self.paused = True
            self._cued = max(0.0, float(saved.get("pos") or 0.0))
            self._counted = bool(saved.get("counted"))  # a listen already counted is not counted again
            self.duration = row["duration"] or _length(row["local_path"])
        self.on_queue()
        return row

    def set_queue(self, rows, start=0):
        """Replace the queue (only tracks that have a local file) and start at `start`
        (an index into the *given* rows)."""
        rows = list(rows)
        first = rows[start] if 0 <= start < len(rows) else None
        self.queue = [r for r in rows if r["local_path"]]
        if not self.queue:
            self._order = []
            self.stop()
            return False
        if first is not None and first["local_path"]:
            idx = next((i for i, r in enumerate(self.queue) if r["id"] == first["id"]), 0)
            self._order = self._build_shuffle_order(idx)
            return self._play_index(idx)
        self._order = self._build_shuffle_order(None)
        return self._play_index(self._order[0])

    def enqueue(self, rows):
        for r in rows:
            if r["local_path"]:
                self.queue.append(r)
                self._order.append(len(self.queue) - 1)

    def _build_shuffle_order(self, cur_idx=None):
        indices = list(range(len(self.queue)))
        if not self.shuffle:
            return indices
        if not self.smart_shuffle or cur_idx is None or not (0 <= cur_idx < len(self.queue)):
            random.shuffle(indices)
            if cur_idx in indices:
                indices.remove(cur_idx)
                indices.insert(0, cur_idx)
            return indices

        seed = self.queue[cur_idx]
        seed_genre = _row_field(seed, "genre").casefold()
        seed_year = _row_field(seed, "year")
        seed_decade = seed_year[:3] if len(seed_year) >= 4 and seed_year[:4].isdigit() else ""

        tier0, tier1, tier2 = [], [], []
        for idx in indices:
            if idx == cur_idx:
                continue
            r = self.queue[idx]
            g = _row_field(r, "genre").casefold()
            y = _row_field(r, "year")
            dec = y[:3] if len(y) >= 4 and y[:4].isdigit() else ""
            same_g = bool(seed_genre and g == seed_genre)
            same_d = bool(seed_decade and dec == seed_decade)
            if same_g and same_d:
                tier0.append(idx)
            elif same_g or same_d:
                tier1.append(idx)
            else:
                tier2.append(idx)
        random.shuffle(tier0)
        random.shuffle(tier1)
        random.shuffle(tier2)
        return [cur_idx] + tier0 + tier1 + tier2

    def set_shuffle(self, on):
        self.shuffle = bool(on)
        self._order = self._build_shuffle_order(self.index if 0 <= self.index < len(self.queue) else None)

    def set_smart_shuffle(self, on):
        self.smart_shuffle = bool(on)
        if self.shuffle:
            self._order = self._build_shuffle_order(self.index if 0 <= self.index < len(self.queue) else None)

    def set_normalize(self, on):
        self.normalize = bool(on)
        self._apply_volume()

    def _effective_volume(self) -> float:
        vol = self.volume
        if self.normalize and self._track_gain_db is not None:
            vol *= 10.0 ** (self._track_gain_db / 20.0)
        return min(1.0, max(0.0, vol))

    def _apply_volume(self):
        eff = self._effective_volume()
        if self._backend == "vlc" and self._vlc_mp is not None:
            self._vlc_mp.audio_set_volume(int(round(eff * 100)))
        elif self._ready:
            self._mixer().music.set_volume(eff)

    def _pos_in_order(self):
        try:
            return self._order.index(self.index)
        except ValueError:
            return -1

    # -- transport -------------------------------------------------------------------
    def _start(self, row, start=0.0):
        """Load and play one file. False (after telling on_unplayable) if it cannot be played."""
        path = row["local_path"]
        if not path or not os.path.exists(path):
            self.on_unplayable(row, "file not found")
            return False
        backend = self._pick_backend(path)
        if backend is None:
            ext = Path(path).suffix.lower() or "this"
            if ext in VLC_ONLY_FORMATS:
                reason = f"{ext} playback requires VLC and 'pip install python-vlc'"
            else:
                reason = f"{ext} format is not supported by the built-in player"
            self.on_unplayable(row, reason)
            return False

        self._stop_backends()
        self._track_gain_db = _replaygain_db(path) if self.normalize else None
        eff_vol = self._effective_volume()
        try:
            if backend == "vlc":
                inst, mp = self._vlc()
                media = inst.media_new_path(os.fspath(path)) if hasattr(inst, "media_new_path") else inst.media_new(str(path))
                if start > 0:
                    media.add_option(f"start-time={start:.3f}")
                mp.set_media(media)
                mp.audio_set_volume(int(round(eff_vol * 100)))
                if mp.play() == -1:
                    raise RuntimeError("VLC failed to start playback")
            else:
                m = self._mixer()
                m.music.load(path)
                m.music.set_volume(eff_vol)
                m.music.play(start=start)
        except Exception as exc:  # corrupt file / no audio device
            self.on_unplayable(row, str(exc))
            return False

        self._backend = backend
        self.paused = False
        self._cued = None
        self._offset = start
        self._counted = False
        self.duration = row["duration"] if row["duration"] else _length(path)
        self._started_at = time.time()
        return True

    def _play_index(self, idx, start=0.0):
        """Play queue[idx]; skips forward over unplayable files. Returns True if something plays."""
        tried = 0
        while 0 <= idx < len(self.queue) and tried <= len(self.queue):
            row = self.queue[idx]
            if self._start(row, start):
                self.index = idx
                self._extra = None
                self.on_change(row, "playing")
                return True
            tried += 1
            nxt = self._next_index(idx, auto=True)
            if nxt is None or nxt == idx:
                break
            idx = nxt
        self.stop()
        return False

    def _next_index(self, idx, auto):
        if not self.queue:
            return None
        if auto and self.repeat == "one":
            return idx
        pos = self._order.index(idx) if idx in self._order else -1
        if pos + 1 < len(self._order):
            return self._order[pos + 1]
        if self.repeat == "all" or not auto:
            return self._order[0]
        return None

    def next(self):
        if self._advance_extra():
            return True
        nxt = self._next_index(self.index, auto=False)
        if nxt is not None:
            return self._play_index(nxt)
        return False

    def previous(self):
        """Restart the track if it is past 3 s, otherwise go to the one before."""
        if self.position() > 3.0 or self._extra is not None:
            return self.seek(0)
        pos = self._pos_in_order()
        if pos > 0:
            return self._play_index(self._order[pos - 1])
        if self.repeat == "all" and self._order:
            return self._play_index(self._order[-1])
        return self.seek(0)

    def pause(self):
        if self.current is None or self.paused:
            return
        if self._backend == "vlc" and self._vlc_mp is not None:
            self._vlc_mp.set_pause(1)
            self.paused = True
            self.on_change(self.current, "paused")
        elif self._ready:
            self._mixer().music.pause()
            self.paused = True
            self.on_change(self.current, "paused")

    def resume(self):
        if self._cued is not None and self.current is not None:
            pos, self._cued = self._cued, None
            self._resume_at(pos, False, self._counted)
            return
        if self.current is None or not self.paused:
            return
        if self._backend == "vlc" and self._vlc_mp is not None:
            self._vlc_mp.set_pause(0)
            self.paused = False
            self.on_change(self.current, "playing")
        elif self._ready:
            self._mixer().music.unpause()
            self.paused = False
            self.on_change(self.current, "playing")

    def toggle(self):
        if self.current is None:
            return False
        self.resume() if self.paused else self.pause()
        return True

    def stop(self):
        self._stop_backends()
        had = self.current is not None
        self.paused = False
        self._backend = None
        self._cued = None
        self._extra = None
        self.index = -1
        self.duration = None
        self._offset = 0.0
        if had:
            self.on_change(None, "stopped")

    def let_go(self, paths):
        """Stop, and close its file, if the current track is one of `paths`: Windows cannot move a file that is
        open to the Recycle Bin. True if it stopped."""
        row = self.current
        if row is None or row["local_path"] not in paths:
            return False
        self.stop()
        self._stop_backends(release_media=True)
        return True

    def seek(self, seconds):
        row = self.current
        if row is None:
            return False
        seconds = max(0.0, float(seconds))
        if self.duration:
            seconds = min(seconds, max(self.duration - 0.5, 0.0))
        if self._cued is not None:  # not loaded yet: it will start from there
            self._cued = seconds
            return True
        if self._backend == "vlc" and self._vlc_mp is not None:
            self._vlc_mp.set_time(int(seconds * 1000))
            self._offset = seconds
            return True
        was_paused = self.paused
        counted = self._counted
        ok = self._play_extra(row, seconds) if self._extra is not None else self._play_index(self.index, start=seconds)
        self._counted = counted  # seeking must not let one listen count twice
        if ok and was_paused:
            self.pause()
        return ok

    def set_volume(self, v):
        self.volume = min(1.0, max(0.0, float(v)))
        self._apply_volume()

    def position(self):
        """Seconds into the current track."""
        if self._cued is not None and self.current is not None:
            return self._cued
        if self.current is None:
            return 0.0
        if self._backend == "vlc" and self._vlc_mp is not None:
            ms = self._vlc_mp.get_time()
            return max(ms / 1000.0, 0.0) if ms >= 0 else self._offset
        if not self._ready:
            return 0.0
        played = self._mixer().music.get_pos()  # ms of actual playback since play(), pause-aware
        return self._offset + (max(played, 0) / 1000.0)

    def _backend_finished(self):
        if self._backend == "vlc" and self._vlc_mp is not None:
            import vlc

            st = self._vlc_mp.get_state()
            return st in (vlc.State.Ended, vlc.State.Error, vlc.State.Stopped)
        if self._ready:
            return not self._mixer().music.get_busy()
        return True

    # -- polling -----------------------------------------------------------------------
    def tick(self):
        """Call ~4x/second: counts plays and advances at the end of a track."""
        row = self.current
        if row is None or self._backend is None or self.paused:
            return
        pos = self.position()
        threshold = min(COUNT_AFTER, (self.duration or COUNT_AFTER * 2) / 2.0)
        if not self._counted and pos >= threshold:
            self._counted = True
            self.on_play_counted(row)
        if self._backend_finished():
            if self._advance_extra():
                return
            nxt = self._next_index(self.index, auto=True)
            if nxt is None:
                self.stop()
            else:
                self._play_index(nxt)
