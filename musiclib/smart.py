"""Smart playlists: saved text queries that stay up to date.

Terms are separated by spaces (quote values containing spaces); all terms must match.

  local | missing | orphan        has a file / has no file / is in no playlist
  artist:daft  title:"one more"   substring match (accents and case ignored); bare words match artist+title
  playlist:psy  owner:john        in a playlist whose name / owner contains the text
  playlists:>=3                   number of playlists the track is in
  plays:0  plays:>5               play count
  played:<7d                      last played less than 7 days ago     (d, w, mo, y, h; bare number = days)
  played:>90d  unplayed:90d       last played more than 90 days ago, or never
  added:<30d                      added to the library in the last 30 days
  duration:>300  duration:2:30..4:00   length in seconds or m:ss
  has:spotify  has:youtube  has:file   (also -has:file etc.)
  -term                           negate any term, e.g. -playlist:2019

Examples:  local artist:legiao unplayed:60d      |      playlists:>=3 -has:file      |      added:<14d orphan
"""
import re
import shlex
import time

from .normalize import norm

DAY = 86400.0
_UNITS = {"h": DAY / 24, "d": DAY, "w": 7 * DAY, "mo": 30 * DAY, "y": 365 * DAY}
_NUM_OP = re.compile(r"^(>=|<=|>|<|=)?(.+)$")


def _to_float(text, kind):
    text = text.strip()
    if kind == "age":
        m = re.fullmatch(r"(\d+(?:\.\d+)?)(h|d|w|mo|y)?", text, re.I)
        if not m:
            raise ValueError(f"bad age '{text}' (use e.g. 7d, 2w, 3mo, 1y)")
        return float(m.group(1)) * _UNITS[(m.group(2) or "d").lower()]
    if kind == "duration":
        m = re.fullmatch(r"(\d+):(\d{1,2})", text)
        if m:
            return int(m.group(1)) * 60 + int(m.group(2))
    try:
        return float(text)
    except ValueError:
        raise ValueError(f"bad number '{text}'")


def _comparator(expr, kind="number", default_op="="):
    """'>=3', '<7d', '5', '2..10' -> function(value) -> bool (None value never matches)."""
    expr = expr.strip()
    if ".." in expr:
        lo, hi = (x for x in expr.split("..", 1))
        lo, hi = _to_float(lo, kind), _to_float(hi, kind)
        return lambda v: v is not None and lo <= v <= hi
    m = _NUM_OP.match(expr)
    op, num = (m.group(1) or default_op), _to_float(m.group(2), kind)
    return {
        ">": lambda v: v is not None and v > num,
        ">=": lambda v: v is not None and v >= num,
        "<": lambda v: v is not None and v < num,
        "<=": lambda v: v is not None and v <= num,
        "=": lambda v: v is not None and abs(v - num) < 1e-9,
    }[op]


class Context:
    """Per-run data shared by all terms (loaded lazily)."""

    def __init__(self, lib, now=None):
        self.lib = lib
        self.now = now or time.time()
        self._membership = None

    @property
    def membership(self):
        if self._membership is None:
            self._membership = {}
            for r in self.lib.conn.execute(
                "SELECT pt.track_id tid, p.name, COALESCE(p.owner,'') owner "
                "FROM playlist_tracks pt JOIN playlists p ON p.id=pt.playlist_id"
            ):
                self._membership.setdefault(r["tid"], []).append((norm(r["name"]), norm(r["owner"])))
        return self._membership


def _age_of(ts, ctx, never=float("inf")):
    return never if not ts else max(0.0, ctx.now - ts)


def _compile_term(term):
    neg = term.startswith("-") and len(term) > 1
    if neg:
        term = term[1:]
    key, sep, value = term.partition(":")
    key = key.lower()
    if not sep:  # bare word or flag
        if key == "local":
            fn = lambda r, c: r["local_path"] is not None
        elif key == "missing":
            fn = lambda r, c: r["local_path"] is None
        elif key == "orphan":
            fn = lambda r, c: not c.membership.get(r["id"])
        else:
            w = norm(term)
            fn = lambda r, c, w=w: w in norm(f"{r['artist']} {r['title']}")
        return (lambda r, c: not fn(r, c)) if neg else fn
    if not value:
        raise ValueError(f"'{key}:' needs a value")
    nv = norm(value)
    if key == "artist":
        fn = lambda r, c: nv in norm(r["artist"])
    elif key == "title":
        fn = lambda r, c: nv in norm(r["title"])
    elif key == "playlist":
        fn = lambda r, c: any(nv in n for n, _ in c.membership.get(r["id"], []))
    elif key == "owner":
        fn = lambda r, c: any(nv in o for _, o in c.membership.get(r["id"], []))
    elif key == "playlists":
        cmp_ = _comparator(value)
        fn = lambda r, c: cmp_(len(c.membership.get(r["id"], [])))
    elif key == "plays":
        cmp_ = _comparator(value)
        fn = lambda r, c: cmp_(r["play_count"] or 0)
    elif key in ("played", "added"):
        if value.lower() == "never" and key == "played":
            fn = lambda r, c: not r["play_count"]
        else:
            cmp_ = _comparator(value, "age", default_op="<")
            col = "last_played" if key == "played" else "added_at"
            # unknown dates: a track never played is infinitely old; a track of unknown age matches nothing
            if key == "played":
                fn = lambda r, c: cmp_(_age_of(r[col], c))
            else:
                fn = lambda r, c: bool(r[col]) and cmp_(_age_of(r[col], c))
    elif key == "unplayed":
        cmp_ = _comparator(">" + value.lstrip("<>="), "age")
        fn = lambda r, c: cmp_(_age_of(r["last_played"], c))
    elif key == "duration":
        cmp_ = _comparator(value, "duration")
        fn = lambda r, c: cmp_(r["duration"])
    elif key == "has":
        what = value.lower()
        col = {"spotify": "spotify_url", "youtube": "youtube_url", "file": "local_path", "local": "local_path"}.get(what)
        if not col:
            raise ValueError(f"has:{value} - use spotify, youtube or file")
        fn = lambda r, c: r[col] is not None
    else:
        raise ValueError(f"unknown term '{key}:' (see `musiclib smart-help`)")
    return (lambda r, c: not fn(r, c)) if neg else fn


def compile_query(query):
    try:
        tokens = shlex.split(query)
    except ValueError as exc:
        raise ValueError(f"cannot read query: {exc}")
    if not tokens:
        raise ValueError("empty query")
    return [_compile_term(t) for t in tokens]


def run(lib, query, now=None, tracks=None, ctx=None):
    """Tracks matching the query, ordered by artist/title. To run several queries, read `tracks` (lib.tracks())
    and a Context once and pass them to each."""
    terms = compile_query(query)
    ctx = ctx or Context(lib, now)
    return [r for r in (lib.tracks() if tracks is None else tracks) if all(t(r, ctx) for t in terms)]


def run_named(lib, name_or_query, now=None):
    """A saved smart playlist by name, otherwise treat the text as an ad-hoc query."""
    saved = lib.smart_query(name_or_query)
    return run(lib, saved if saved else name_or_query, now)


def help_text():
    return __doc__.strip()
