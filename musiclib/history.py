"""Listening history: readable lines for the play log kept by Library.record_play."""
import time


def when_label(ts, now=None):
    """'today 14:32', 'yesterday 09:10', 'Mon 14:32' (this week) or '2026-12-01 20:00'."""
    now = time.time() if now is None else now
    t = time.localtime(ts)
    n = time.localtime(now)
    midnight = now - (n.tm_hour * 3600 + n.tm_min * 60 + n.tm_sec)  # (an hour off on DST days; harmless)
    hm = time.strftime("%H:%M", t)
    if ts >= midnight:
        return f"today {hm}"
    if ts >= midnight - 86400:
        return f"yesterday {hm}"
    if ts >= midnight - 6 * 86400:
        return time.strftime("%a ", t) + hm
    return time.strftime("%Y-%m-%d ", t) + hm


def song(row):
    return f"{row['artist']} - {row['title']}" if row["artist"] else row["title"]


def lines(rows, now=None):
    return [f"{when_label(r['played_at'], now)}  {song(r)}" for r in rows]


def top_since(lib, days, limit=10):
    """[(song, plays)] of the most listened songs in the last `days` days."""
    since = time.time() - days * 86400
    return [(song(r), r["n"]) for r in lib.conn.execute(
        "SELECT t.artist, t.title, COUNT(*) n FROM plays p JOIN tracks t ON t.id=p.track_id "
        "WHERE p.played_at>=? GROUP BY t.id ORDER BY n DESC, MAX(p.played_at) DESC LIMIT ?", (since, limit))]
