import os
import random
import time
import webbrowser

DAY = 86400.0


def _weight(row, now):
    """Selection weight: unplayed and long-unplayed tracks are favoured, heavy rotation is damped."""
    plays = row["play_count"] or 0
    last = row["last_played"]
    w = 1.0 / (1.0 + plays)
    if last:
        days = max(0.0, (now - last) / DAY)
        w *= 1.0 + min(days, 365.0) / 30.0  # up to ~13x for a year of silence
    else:
        w *= 3.0  # never played
    return w


def random_track(lib, playlist=None, local=None, n=1, smart=True, cooldown_days=7, rows=None, now=None):
    """Pick n distinct tracks.

    smart=True  weighted shuffle (see _weight) that skips tracks played in the last `cooldown_days`
                days; if that leaves too few tracks the cooldown is relaxed rather than returning nothing.
    smart=False plain uniform random.
    rows        pick from this list instead of querying the library (e.g. a smart playlist).
    """
    if rows is None:
        rows = lib.tracks(playlist=playlist, local=local)
    rows = list(rows)
    if not rows:
        return []
    n = min(n, len(rows))
    if not smart:
        return random.sample(rows, n)
    now = now or time.time()
    fresh = [r for r in rows if not (cooldown_days and r["last_played"]
                                     and now - r["last_played"] < cooldown_days * DAY)]
    pool = fresh if len(fresh) >= n else rows
    # Efraimidis-Spirakis weighted sampling without replacement: key = u ** (1/w), take the largest.
    keyed = sorted(pool, key=lambda r: random.random() ** (1.0 / _weight(r, now)), reverse=True)
    chosen = keyed[:n]
    if len(chosen) < n:  # cooldown pool too small: top up from the rest
        rest = [r for r in rows if r not in chosen]
        chosen += sorted(rest, key=lambda r: random.random() ** (1.0 / _weight(r, now)), reverse=True)[:n - len(chosen)]
    return chosen


def forgotten_playlist(lib, now=None, local_only=False):
    """A playlist you have neglected: (name, days_since_last_play or None if never, track_count).

    The playlist with the oldest last play wins; among playlists never played at all one is chosen
    at random, so repeated calls surface different ones. Empty playlists are ignored; with
    local_only=True so are playlists that have no file on disk."""
    now = now or time.time()
    cands = []
    for r in lib.conn.execute(
        "SELECT p.name, COUNT(t.id) n, MAX(t.last_played) last, "
        "SUM(CASE WHEN t.local_path IS NOT NULL THEN 1 ELSE 0 END) loc "
        "FROM playlists p JOIN playlist_tracks pt ON pt.playlist_id=p.id JOIN tracks t ON t.id=pt.track_id "
        "GROUP BY p.id HAVING n>0"
    ):
        if local_only and not r["loc"]:
            continue
        cands.append((float("inf") if r["last"] is None else (now - r["last"]) / DAY, r))
    if not cands:
        return None
    oldest = max(a for a, _ in cands)
    age, r = random.choice([c for c in cands if c[0] == oldest])
    return r["name"], (None if age == float("inf") else age), r["n"]


def best_target(row):
    """Local file if present, else a streaming URL."""
    return row["local_path"] or row["spotify_url"] or row["youtube_url"]


def open_track(row):
    target = best_target(row)
    if not target:
        raise ValueError("track has no file or url")
    if os.path.exists(target):
        os.startfile(target) if os.name == "nt" else webbrowser.open(f"file://{target}")
    else:
        webbrowser.open(target)
    return target


def song_link(row):
    """Streaming link for sharing (Discord etc.): Spotify first, then YouTube."""
    return row["spotify_url"] or row["youtube_url"]
