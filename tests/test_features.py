import json
import math
import os
import random
import sqlite3
import struct
import sys
import threading
import time
import wave

os.environ.setdefault("SDL_AUDIODRIVER", "dummy")  # no real sound device needed in tests

import pytest

from musiclib import dedupe, download, export, files, fingerprint, pick, resolver, share, smart, stats, tags
from musiclib.db import Library

DAY = 86400.0


def lib():
    return Library(":memory:")


def set_cols(l, title, **cols):
    sets = ", ".join(f"{k}=?" for k in cols)
    with l.tx():
        l.conn.execute(f"UPDATE tracks SET {sets} WHERE title=?", (*cols.values(), title))


# --- database -----------------------------------------------------------------------------
def test_old_database_is_migrated(tmp_path):
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE tracks(id INTEGER PRIMARY KEY, artist TEXT NOT NULL DEFAULT '', title TEXT NOT NULL,
            key TEXT NOT NULL UNIQUE, spotify_url TEXT, youtube_url TEXT, local_path TEXT, duration REAL);
        CREATE TABLE playlists(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, url TEXT, source TEXT, owner TEXT);
        CREATE TABLE playlist_tracks(playlist_id INTEGER NOT NULL, track_id INTEGER NOT NULL,
            PRIMARY KEY(playlist_id, track_id));
        INSERT INTO tracks(artist,title,key) VALUES('A','Old','a|old');
    """)
    c.commit()
    c.close()
    l = Library(path)
    row = l.tracks()[0]
    assert row["title"] == "Old" and row["play_count"] == 0 and row["last_played"] is None
    l.record_play(row["id"])
    assert l.tracks()[0]["play_count"] == 1
    l.close()
    Library(path).close()  # opening twice must not fail on the already-added columns


def test_settings_and_smart_storage():
    l = lib()
    assert l.get_setting("x", "d") == "d"
    l.set_setting("x", "1")
    l.set_setting("x", "2")
    assert l.get_setting("x") == "2"
    l.set_setting("x", None)
    assert l.get_setting("x") is None
    l.save_smart("S", "local")
    l.save_smart("S", "missing")
    assert l.smart_query("S") == "missing" and len(l.smart_playlists()) == 1
    assert l.delete_smart("S") == 1 and l.smart_query("S") is None


def test_merge_combines_play_history():
    l = lib()
    a = l.upsert_track("X", "Song")
    b = l.upsert_track("X", "Songg")
    l.record_play(a, when=100.0)
    l.record_play(b, when=500.0)
    l.record_play(b, when=600.0)
    with l.tx():
        l.merge_tracks(a, b)
    row = l.tracks()[0]
    assert row["play_count"] == 3 and row["last_played"] == 600.0


def test_spotify_style_duration_does_not_overwrite_file_length():
    l = lib()
    l.upsert_track("A", "T", local_path="f.mp3", duration=200.0)
    l.add_playlist("P", [{"artist": "A", "title": "T", "duration": 205.0}])
    assert l.tracks()[0]["duration"] == 200.0
    l.add_playlist("P", [{"artist": "B", "title": "U", "duration": 180.0}])
    assert [r["duration"] for r in l.tracks() if r["title"] == "U"] == [180.0]


# --- smart shuffle ----------------------------------------------------------------------------
def test_smart_pick_respects_cooldown_and_favours_unheard():
    l = lib()
    l.add_playlist("P", [{"artist": "A", "title": f"T{i}"} for i in range(6)])
    now = time.time()
    set_cols(l, "T0", last_played=now - 3600, play_count=5)       # heard an hour ago
    set_cols(l, "T1", last_played=now - 30 * DAY, play_count=1)   # heard a month ago
    for _ in range(40):
        got = {r["title"] for r in pick.random_track(l, n=3, cooldown_days=7)}
        assert "T0" not in got
    # tiny library: cooldown is relaxed instead of returning too few
    l2 = lib()
    l2.add_playlist("P", [{"artist": "A", "title": "Only"}])
    set_cols(l2, "Only", last_played=time.time())
    assert len(pick.random_track(l2, n=1, cooldown_days=7)) == 1


def test_smart_pick_statistically_prefers_unplayed():
    l = lib()
    l.add_playlist("P", [{"artist": "A", "title": "Fresh"}, {"artist": "A", "title": "Worn"}])
    set_cols(l, "Worn", play_count=40, last_played=time.time() - 8 * DAY)
    random.seed(1)
    wins = sum(pick.random_track(l, n=1, cooldown_days=7)[0]["title"] == "Fresh" for _ in range(300))
    assert wins > 240


def test_uniform_and_explicit_rows():
    l = lib()
    l.add_playlist("P", [{"artist": "A", "title": "One"}, {"artist": "A", "title": "Two"}])
    rows = l.tracks()[:1]
    assert [r["title"] for r in pick.random_track(l, rows=rows, n=5)] == ["One"]
    assert len(pick.random_track(l, smart=False, n=5)) == 2


def test_forgotten_playlist():
    l = lib()
    l.add_playlist("Old", [{"artist": "A", "title": "o1"}])
    l.add_playlist("Recent", [{"artist": "A", "title": "r1"}])
    set_cols(l, "o1", last_played=time.time() - 200 * DAY)
    set_cols(l, "r1", last_played=time.time() - DAY)
    name, days, n = pick.forgotten_playlist(l)
    assert name == "Old" and 199 < days < 201 and n == 1
    l.add_playlist("Never", [{"artist": "A", "title": "n1"}])
    assert pick.forgotten_playlist(l)[0] == "Never"
    assert pick.forgotten_playlist(l, local_only=True) is None


# --- resolver ---------------------------------------------------------------------------------
def _entry(title, duration=None, channel="Chan"):
    return {"title": title, "duration": duration, "channel": channel, "id": title.replace(" ", "")}


def test_resolver_prefers_studio_version_with_matching_length():
    row = {"artist": "Legião Urbana", "title": "Tempo Perdido", "duration": 301.0}
    entries = [
        _entry("Legião Urbana - Tempo Perdido (Ao Vivo)", 340),
        _entry("Tempo Perdido - slowed + reverb", 420),
        _entry("Legião Urbana - Tempo Perdido", 302, channel="Legião Urbana - Topic"),
        _entry("Legião Urbana - Tempo Perdido (Cover)", 300),
    ]
    assert resolver.best_candidate(row, entries)["title"] == "Legião Urbana - Tempo Perdido"


def test_resolver_rejects_unrelated_and_avoids_mixes_without_length():
    row = {"artist": "Foo", "title": "Bar", "duration": None}
    assert resolver.best_candidate(row, [_entry("Completely different thing", 200)]) is None
    entries = [_entry("Foo - Bar (1 hour loop)", 3600), _entry("Foo - Bar", 215)]
    assert resolver.best_candidate(row, entries)["duration"] == 215
    # the song itself being a live/remix version is respected
    live = {"artist": "Foo", "title": "Bar Live", "duration": None}
    assert resolver.best_candidate(live, [_entry("Foo - Bar Live", 250)]) is not None


# --- downloads (network mocked) -----------------------------------------------------------------
def test_cookie_problem_detection_and_strategy(tmp_path):
    assert download.is_cookie_problem("ERROR: Failed to decrypt with DPAPI")
    assert download.is_cookie_problem("Sign in to confirm you're not a bot")
    assert download.is_cookie_problem("ERROR: unable to download video data: HTTP Error 403: Forbidden")
    assert not download.is_cookie_problem("Video unavailable")
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("# Netscape")
    s = download.CookieStrategy("chrome", None, auto=True, extra_files=[cookie_file])
    attempts = s.snapshot()
    # requested browser first, then no cookies (cheap and usually enough), then Firefox/cookies.txt
    assert attempts[0] == ("chrome", None) and attempts[1] == (None, None) and (None, str(cookie_file)) in attempts
    assert download.CookieStrategy(None, None, auto=True, extra_files=[cookie_file]).snapshot()[0] == (None, None)
    s.mark_good((None, str(cookie_file)))
    assert s.snapshot()[0] == (None, str(cookie_file))
    assert download.CookieStrategy("chrome", None, auto=False).snapshot() == [("chrome", None)]


def test_download_missing_and_retry_failed_update_the_log(tmp_path, monkeypatch):
    l = lib()
    l.add_playlist("P", [{"artist": "A", "title": "Good"}, {"artist": "A", "title": "Bad"}])
    calls = []

    def fake(row, dest, cookies_from_browser=None, cookies_file=None, strategy=None, embed_art=True, strict_match=True):
        calls.append(row["title"])
        if row["title"] == "Bad" and len(calls) < 3:
            raise RuntimeError("boom")
        return str(dest / f"{row['title']}.mp3")

    monkeypatch.setattr(download, "download_track", fake)
    log = tmp_path / "failed.json"
    ok, failed = download.download_missing(l, tmp_path, failed_log=str(log), progress=lambda m: None)
    assert ok == 1 and [f["title"] for f in failed] == ["Bad"]
    assert [e["title"] for e in json.loads(log.read_text())] == ["Bad"]
    ok, failed, skipped = download.retry_failed(l, tmp_path, str(log), progress=lambda m: None)
    assert ok == 1 and failed == [] and json.loads(log.read_text()) == []
    assert l.stats()["missing"] == 0
    # nothing left: retry is a harmless no-op
    assert download.retry_failed(l, tmp_path, str(log), progress=lambda m: None)[0] == 0


def test_download_missing_with_explicit_rows_skips_local(tmp_path, monkeypatch):
    l = lib()
    l.add_playlist("P", [{"artist": "A", "title": "One"}, {"artist": "A", "title": "Two"}])
    (tmp_path / "x.mp3").write_bytes(b"x")
    set_cols(l, "One", local_path=str(tmp_path / "x.mp3"))
    seen = []
    monkeypatch.setattr(download, "download_track",
                        lambda row, dest, **kw: seen.append(row["title"]) or str(dest / "f.mp3"))
    download.download_missing(l, tmp_path, rows=l.tracks(), progress=lambda m: None)
    assert seen == ["Two"]


# --- tags --------------------------------------------------------------------------------------
def _wav(path, secs=0.3):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(i / 9))) for i in range(int(8000 * secs))))


def _mp3(path):
    """A few silent MPEG-1 layer III frames (128 kbps, 44.1 kHz): valid for mutagen, no ID3 header."""
    path.write_bytes((bytes([0xFF, 0xFB, 0x90, 0x00]) + bytes(413)) * 12)


def test_write_tags_fills_but_does_not_overwrite_by_default(tmp_path):
    p = tmp_path / "a.mp3"
    _mp3(p)  # valid frames, no ID3 header yet
    assert tags.write_tags(p, "Artist", "Title") == ["artist", "title"]
    assert tags.write_tags(p, "Other", "Other") == []
    assert tags.write_tags(p, "Other", "Title", overwrite=True) == ["artist"]
    import mutagen
    f = mutagen.File(str(p), easy=True)
    assert f["artist"] == ["Other"] and f["title"] == ["Title"]


def test_tag_library_preview_then_apply(tmp_path):
    p = tmp_path / "a.mp3"
    _mp3(p)
    l = lib()
    l.upsert_track("Band", "Song", local_path=str(p))
    todo, changed = tags.tag_library(l)
    assert len(todo) == 1 and changed == []
    todo, changed = tags.tag_library(l, apply=True)
    assert len(changed) == 1
    assert tags.tag_library(l)[0] == []  # nothing left to do


# --- smart playlists ----------------------------------------------------------------------------
def _smart_lib():
    l = lib()
    l.add_playlist("Rock 2019", [{"artist": "Legião Urbana", "title": "Tempo Perdido"},
                                  {"artist": "Titãs", "title": "Comida"}])
    l.add_playlist("Chill", [{"artist": "Titãs", "title": "Comida"}, {"artist": "Gal Costa", "title": "Baby"}])
    l.add_playlist("Third", [{"artist": "Titãs", "title": "Comida"}])
    l.upsert_track("Loner", "Orphan Song")
    set_cols(l, "Tempo Perdido", local_path="a.mp3", play_count=0, duration=300.0)
    set_cols(l, "Comida", local_path="b.mp3", play_count=7, last_played=time.time() - 100 * DAY, duration=200.0)
    return l


def titles(rows):
    return sorted(r["title"] for r in rows)


def test_smart_queries():
    l = _smart_lib()
    q = lambda text: titles(smart.run(l, text))
    assert q("local") == ["Comida", "Tempo Perdido"]
    assert q("missing") == ["Baby", "Orphan Song"]
    assert q("artist:legiao") == ["Tempo Perdido"]            # accents and case ignored
    assert q("tit") == ["Comida"]                              # bare word
    assert q("playlists:>=3") == ["Comida"]
    assert q("orphan") == ["Orphan Song"]
    assert q("playlist:chill") == ["Baby", "Comida"]
    assert q('playlist:chill -title:baby') == ["Comida"]
    assert q("plays:>5") == ["Comida"] and q("plays:0 local") == ["Tempo Perdido"]
    assert q("unplayed:90d") == ["Baby", "Comida", "Orphan Song", "Tempo Perdido"]
    assert q("unplayed:200d") == ["Baby", "Orphan Song", "Tempo Perdido"]   # Comida was heard 100 days ago
    assert q("played:>90d local") == ["Comida", "Tempo Perdido"]   # never-played counts as old
    assert q("played:<30d") == []
    assert q("duration:>250") == ["Tempo Perdido"] and q("duration:4:00..5:30") == ["Tempo Perdido"]
    assert q("-has:file") == ["Baby", "Orphan Song"]
    assert q("added:<1d") == ["Baby", "Comida", "Orphan Song", "Tempo Perdido"]


def test_smart_errors_and_saved_names():
    l = _smart_lib()
    for bad in ("", "nonsense:1", "plays:abc", "has:vinyl", "played:3x", "artist:"):
        with pytest.raises(ValueError):
            smart.run(l, bad)
    l.save_smart("Heard a lot", "plays:>5")
    assert titles(smart.run_named(l, "Heard a lot")) == ["Comida"]
    assert titles(smart.run_named(l, "local")) == ["Comida", "Tempo Perdido"]  # ad-hoc fallback


def test_export_m3u_supports_smart_playlists(tmp_path):
    l = _smart_lib()
    l.save_smart("Heard", "plays:>5")
    out = tmp_path / "x.m3u"
    assert export.export_m3u(l, "Heard", out) == (1, 0)
    assert "b.mp3" in out.read_text()
    assert export.export_m3u(l, "no such list", out) == (0, 0)


# --- dedupe ------------------------------------------------------------------------------------------
def test_dedupe_duration_veto_and_boost():
    l = lib()
    # near-identical names but 40 s apart: a different recording, not a duplicate
    l.add_playlist("A", [{"artist": "Daft Punk", "title": "One More Time", "duration": 320.0},
                         {"artist": "Daft Punk", "title": "One More Tyme", "duration": 280.0}])
    assert dedupe.find_duplicates(l) == []
    # same two, lengths agree: merged
    l2 = lib()
    l2.add_playlist("A", [{"artist": "Daft Punk", "title": "One More Time", "duration": 320.0},
                          {"artist": "Daft Punk", "title": "One More Tyme", "duration": 321.0}])
    assert len(dedupe.find_duplicates(l2)) == 1
    # a slightly weaker name match still merges when the lengths agree, but not when unknown
    l3 = lib()
    l3.add_playlist("A", [{"artist": "Band", "title": "Midnight Rider Song", "duration": 200.0},
                          {"artist": "Band", "title": "Midnight Ryder Song", "duration": 200.5}])
    assert len(dedupe.find_duplicates(l3, threshold=96)) == 1
    l4 = lib()
    l4.add_playlist("A", [{"artist": "Band", "title": "Midnight Rider Song"},
                          {"artist": "Band", "title": "Midnight Ryder Song"}])
    assert dedupe.find_duplicates(l4, threshold=96) == []


# --- fingerprints --------------------------------------------------------------------------------------
def test_fingerprint_similarity_and_roundtrip():
    rnd = random.Random(7)
    a = [rnd.getrandbits(32) for _ in range(400)]
    assert fingerprint.decode(fingerprint.encode(a)) == a
    noisy = [x ^ (1 << rnd.randrange(32)) if rnd.random() < 0.3 else x for x in a]   # ~1% bit errors
    shifted = noisy[3:]
    unrelated = [rnd.getrandbits(32) for _ in range(400)]
    assert fingerprint.similarity(a, a) == 1.0
    assert fingerprint.similarity(a, shifted) > 0.95          # survives re-encode noise and a small offset
    assert fingerprint.similarity(a, unrelated) < 0.6


def test_find_audio_duplicates_from_stored_fingerprints():
    rnd = random.Random(3)
    a = [rnd.getrandbits(32) for _ in range(300)]
    b = [x ^ 1 if i % 10 == 0 else x for i, x in enumerate(a)]
    c = [rnd.getrandbits(32) for _ in range(300)]
    l = lib()
    for title, fp, dur in (("Same A", a, 200.0), ("Same B", b, 200.5), ("Other", c, 200.2)):
        tid = l.upsert_track("X", title, local_path=f"{title}.mp3", duration=dur)
        with l.tx():
            l.conn.execute("UPDATE tracks SET fingerprint=? WHERE id=?", (fingerprint.encode(fp), tid))
    groups = fingerprint.find_audio_duplicates(l)
    assert len(groups) == 1 and sorted(r["title"] for r in groups[0]) == ["Same A", "Same B"]


def test_fingerprint_without_fpcalc_explains(monkeypatch):
    monkeypatch.delenv("MUSICLIB_FPCALC", raising=False)
    monkeypatch.setattr(fingerprint.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="fpcalc"):
        fingerprint.fingerprint_library(lib())


# --- discord share ---------------------------------------------------------------------------------------
def test_share_formats_within_discord_limit_and_never_pings():
    l = lib()
    l.add_playlist("Big", [{"artist": "A" * 30, "title": f"Song {i}", "url": f"https://open.spotify.com/track/{i}"}
                           for i in range(120)])
    msgs = share.format_messages("Big", "https://open.spotify.com/playlist/p", l.tracks())
    assert len(msgs) > 1 and all(len(m) <= 2000 for m in msgs)
    assert msgs[0].startswith("**Big**\nhttps://open.spotify.com/playlist/p")
    assert "<https://open.spotify.com/track/" in msgs[0]            # wrapped: no preview spam


def test_share_post_validates_retries_and_masks():
    good = "https://discord.com/api/webhooks/123456/abc_DEF-ghi"
    assert share.valid_webhook(good) and not share.valid_webhook("https://evil.example/api/webhooks/1/x")
    assert not share.valid_webhook("") and "abc_DEF" not in share.mask(good)

    class Resp:
        def __init__(self, code, body=None):
            self.status_code, self._b, self.text = code, body or {}, "x"

        def json(self):
            return self._b

    class Session:
        def __init__(self):
            self.sent, self.queue = [], [Resp(429, {"retry_after": 0.01}), Resp(204), Resp(204)]

        def post(self, url, json=None, timeout=None):
            self.sent.append(json)
            return self.queue.pop(0)

    s = Session()
    assert share.post(good, ["one", "two"], sleep=lambda t: None, session=s) == 2
    assert len(s.sent) == 3 and all(p["allowed_mentions"] == {"parse": []} for p in s.sent)
    with pytest.raises(ValueError):
        share.post("https://example.com/hook", ["x"], session=s)


# --- stats -------------------------------------------------------------------------------------------------
def test_stats_compute_and_html_escapes():
    l = _smart_lib()
    l.add_playlist("<script>alert(1)</script>", [{"artist": "<b>Evil</b>", "title": "x"}], owner="o&o")
    l.record_play(l.tracks()[0]["id"])
    data = stats.compute(l)
    assert data["totals"]["tracks"] == 5 and data["totals"]["local"] == 2 and data["totals"]["plays"] == 8
    page = stats.render_html(data)
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page
    assert page.count("<script>") == 1  # only our own tooltip script


# --- player ---------------------------------------------------------------------------------------------------
def test_player_queue_seek_counting_and_unplayable(tmp_path):
    pytest.importorskip("pygame")
    from musiclib.player import Player

    l = lib()
    for name in ("a", "b"):
        _wav(tmp_path / f"{name}.wav", 1.0)
        l.upsert_track("T", name, local_path=str(tmp_path / f"{name}.wav"))
    l.upsert_track("T", "c", local_path=str(tmp_path / "c.m4a"))
    (tmp_path / "c.m4a").write_bytes(b"x")
    events, counted, bad = [], [], []
    p = Player(lambda r, s: events.append((r["title"] if r else None, s)), lambda r: counted.append(r["title"]),
               lambda r, why: bad.append(r["title"]))
    try:
        assert p.set_queue(l.tracks(), 0)
        assert p.current["title"] == "a" and 0.9 < p.duration < 1.1
        p.pause()
        pos = p.position()
        time.sleep(0.2)
        assert abs(p.position() - pos) < 0.05          # paused: the clock stands still
        p.resume()
        p.seek(0.5)
        assert p.position() >= 0.45
        deadline = time.time() + 6
        while p.current is not None and time.time() < deadline:
            p.tick()
            time.sleep(0.05)
        assert p.current is None                        # reached the end of the queue
        assert counted == ["a", "b"] and bad == ["c"]   # m4a skipped, never counted
        assert p.set_queue([r for r in l.tracks() if r["title"] == "c"], 0) is False
    finally:
        p.close()


def test_player_shuffle_repeat_and_previous(tmp_path):
    pytest.importorskip("pygame")
    from musiclib.player import Player

    l = lib()
    for name in ("a", "b", "c"):
        _wav(tmp_path / f"{name}.wav", 5.0)
        l.upsert_track("T", name, local_path=str(tmp_path / f"{name}.wav"))
    p = Player()
    try:
        p.set_shuffle(True)
        assert p.set_queue(l.tracks(), 1) and p.current["title"] == "b"   # chosen track plays first
        seen = {p.current["title"]}
        for _ in range(2):
            p.next()
            seen.add(p.current["title"])
        assert seen == {"a", "b", "c"}                                    # shuffle visits each once
        p.set_shuffle(False)
        p.set_queue(l.tracks(), 2)
        p.repeat = "all"
        p.next()
        assert p.current["title"] == "a"                                  # wraps around
        p.seek(0)
        p.previous()
        assert p.current["title"] == "c"                                  # near start: goes to previous
    finally:
        p.close()


# --- spotify page parsing ----------------------------------------------------------------------------------
def test_spotify_item_parsing_current_and_legacy_layouts():
    from musiclib.spotify_scrape import _parse_item

    v3 = {"itemV3": {"data": {
        "uri": "spotify:track:abc123",
        "identityTrait": {"name": "Criminal Influencer", "contributors": {"items": [{"name": "LEALL"}, {"name": "Tarcis"}]}},
        "consumptionExperienceTrait": {"duration": {"seconds": 116}},
    }}}
    assert _parse_item(v3) == {"title": "Criminal Influencer", "artist": "LEALL, Tarcis",
                               "url": "https://open.spotify.com/track/abc123", "duration": 116.0}

    v2 = {"itemV2": {"data": {
        "uri": "spotify:track:xyz", "name": "Old Layout",
        "artists": {"items": [{"profile": {"name": "Band"}}]}, "trackDuration": {"totalMilliseconds": 200500},
    }}}
    assert _parse_item(v2) == {"title": "Old Layout", "artist": "Band",
                               "url": "https://open.spotify.com/track/xyz", "duration": 200.5}

    episode = {"itemV3": {"data": {
        "uri": "spotify:episode:ep1",
        "identityTrait": {"name": "Episode 5", "contributors": {"items": []},
                          "contentHierarchyParent": {"identityTrait": {"name": "The Podcast"}}},
    }}}
    parsed = _parse_item(episode)
    assert parsed["artist"] == "The Podcast" and "duration" not in parsed   # a missing length is fine


def test_spotify_item_parsing_ignores_unknown_entries():
    from musiclib.spotify_scrape import _parse_item

    assert _parse_item({}) is None
    assert _parse_item({"itemV3": {"data": {"uri": "spotify:album:1", "identityTrait": {"name": "X"}}}}) is None
    assert _parse_item({"itemV3": {"data": {"uri": "spotify:track:", "identityTrait": {"name": "X"}}}}) is None
    assert _parse_item({"itemV2": {"data": {"uri": "spotify:track:1", "name": ""}}}) is None


def test_download_track_falls_through_attempts_until_one_works(tmp_path, monkeypatch):
    """Chrome cookies undecryptable -> 403 with other cookies -> works without cookies."""
    row = {"artist": "A", "title": "T", "youtube_url": "https://youtu.be/x", "duration": None, "id": 1, "key": "a|t"}
    tried = []

    def fake_fetch(r, dest, stem, attempt, embed_art, strict):
        tried.append(attempt)
        if attempt == ("chrome", None):
            raise RuntimeError("ERROR: Failed to decrypt with DPAPI")
        if attempt == ("firefox", None):
            raise RuntimeError("unable to download video data: HTTP Error 403: Forbidden")
        (dest / f"{stem}.mp3").write_bytes(b"x")

    monkeypatch.setattr(download, "_fetch", fake_fetch)
    monkeypatch.setattr(download, "_firefox_available", lambda: True)
    monkeypatch.setattr(download.tags, "write_tags", lambda *a, **k: [])
    strategy = download.CookieStrategy("chrome", None, auto=True, extra_files=[])
    assert download.download_track(row, tmp_path, strategy=strategy).endswith("A - T.mp3")
    assert tried == [("chrome", None), (None, None)]          # worked before Firefox was needed
    assert strategy.snapshot()[0] == (None, None)             # and the winner is remembered

    # a real failure (not cookie related) is not retried with other cookies
    tried.clear()
    monkeypatch.setattr(download, "_fetch", lambda *a: tried.append(a[3]) or (_ for _ in ()).throw(RuntimeError("Video unavailable")))
    with pytest.raises(RuntimeError, match="unavailable"):
        download.download_track({**row, "title": "U"}, tmp_path, strategy=download.CookieStrategy("chrome", auto=True, extra_files=[]))
    assert len(tried) == 2   # one attempt plus the single no-artwork retry, no cookie hopping


# --- discord rich presence -------------------------------------------------------------------------------------
class FakeClient:
    """Stands in for pypresence; records what Discord would have been told."""
    log = []
    fail_connect = None

    def __init__(self, client_id):
        self.client_id = client_id

    def connect(self):
        if FakeClient.fail_connect:
            raise FakeClient.fail_connect
        FakeClient.log.append(("connect", self.client_id))

    def update(self, **kw):
        FakeClient.log.append(("update", kw))

    def clear(self):
        FakeClient.log.append(("clear",))

    def close(self):
        FakeClient.log.append(("close",))


class DiscordNotFound(Exception):
    pass


class InvalidID(Exception):
    pass


def wait_for(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def updates():
    return [e[1] for e in FakeClient.log if e[0] == "update"]


@pytest.fixture
def fake_discord():
    FakeClient.log, FakeClient.fail_connect = [], None
    return FakeClient


def row(title="Song", artist="Band"):
    return {"title": title, "artist": artist}


def test_build_activity_shapes():
    from musiclib.presence import build_activity

    a = build_activity(row(), "playing", position=30.0, duration=200.0, now=1000.0)
    assert a == {"details": "Song", "state": "Band", "start": 970, "end": 1170}
    assert "start" not in build_activity(row(), "paused", 30, 200, 1000.0)
    assert build_activity(row(), "paused", 30, 200, 1000.0)["state"] == "Band (paused)"
    assert build_activity(row(), "stopped") is None and build_activity(None, "playing") is None
    assert "end" not in build_activity(row(), "playing", 0, None, 1000.0)          # unknown length: no countdown
    assert build_activity(row(artist=""), "playing", now=5.0)["state"] == "Unknown artist"
    long = build_activity(row("x" * 500), "playing", now=5.0)["details"]
    assert len(long) == 128 and long.endswith("…")
    assert len(build_activity(row("A"), "playing", now=5.0)["details"]) == 2        # Discord minimum is 2 characters
    assert build_activity(row(), "playing", now=5.0, large_image="cover")["large_image"] == "cover"
    leak = str(build_activity({"title": "T", "artist": "A", "local_path": "C:/secret/x.mp3"}, "playing", now=5.0))
    assert "secret" not in leak                                                      # no file paths ever


def test_presence_sends_first_update_immediately_then_coalesces(fake_discord):
    from musiclib.presence import CONNECTED, Presence

    p = Presence("123", min_interval=0.3, factory=fake_discord)
    p.start()
    try:
        p.update(row("One"), "playing", 0, 100)
        assert wait_for(lambda: len(updates()) == 1) and updates()[0]["details"] == "One"
        for t in ("Two", "Three", "Four"):          # a burst inside the rate-limit window
            p.update(row(t), "playing", 0, 100)
        assert wait_for(lambda: len(updates()) == 2)
        assert updates()[1]["details"] == "Four"    # only the latest state is sent
        time.sleep(0.4)
        assert len(updates()) == 2 and p.status == CONNECTED
    finally:
        p.stop()
    assert ("clear",) in FakeClient.log             # leaving clears the activity


def test_presence_clear_is_immediate_and_stop_without_connection_is_quiet(fake_discord):
    from musiclib.presence import Presence

    p = Presence("123", min_interval=60.0, factory=fake_discord)
    p.start()
    try:
        p.update(row(), "playing", 0, 100)
        assert wait_for(lambda: len(updates()) == 1)
        p.clear()                                    # playback stopped: not held back by the 60 s limit
        assert wait_for(lambda: ("clear",) in FakeClient.log)
    finally:
        p.stop()
    FakeClient.log.clear()
    q = Presence("123", factory=fake_discord)
    q.start()
    q.clear()                                        # never connected: nothing to clear, no connection attempt
    q.stop()
    assert FakeClient.log == []


def test_presence_when_discord_is_not_running_retries_then_recovers(fake_discord):
    from musiclib.presence import NOT_RUNNING, Presence

    FakeClient.fail_connect = DiscordNotFound()
    p = Presence("123", min_interval=0.0, retry_interval=0.2, factory=fake_discord)
    p.start()
    try:
        p.update(row(), "playing", 0, 100)
        assert wait_for(lambda: p.status == NOT_RUNNING)
        assert updates() == []
        FakeClient.fail_connect = None               # the user starts Discord
        assert wait_for(lambda: len(updates()) == 1, timeout=3)   # the pending state is delivered
        assert p.status == "connected"
    finally:
        p.stop()


def test_presence_bad_id_or_missing_library_stops_retrying(fake_discord):
    from musiclib.presence import BAD_ID, NO_LIBRARY, Presence

    FakeClient.fail_connect = InvalidID()
    p = Presence("nope", min_interval=0.0, retry_interval=0.05, factory=fake_discord)
    p.start()
    try:
        p.update(row(), "playing", 0, 10)
        assert wait_for(lambda: p.status == BAD_ID)
        FakeClient.log.clear()
        time.sleep(0.3)
        assert FakeClient.log == []                  # no retry storm against a bad ID
    finally:
        p.stop()

    def no_library(client_id):
        raise ImportError("pypresence")

    q = Presence("123", factory=no_library)
    q.start()
    try:
        q.update(row(), "playing", 0, 10)
        assert wait_for(lambda: q.status == NO_LIBRARY)
    finally:
        q.stop()
    assert Presence(None, factory=fake_discord).status == "off"
    r = Presence(None, factory=fake_discord)         # no Application ID configured
    r.start()
    try:
        r.update(row(), "playing", 0, 10)
        assert wait_for(lambda: r.status == BAD_ID)
    finally:
        r.stop()


def test_presence_ignores_updates_while_off(fake_discord):
    from musiclib.presence import Presence

    p = Presence("123", factory=fake_discord)
    p.update(row(), "playing", 0, 10)               # not started: must not connect or queue anything
    time.sleep(0.1)
    assert FakeClient.log == []


# --- filenames from yt-dlp and relinking loose files ---------------------------
_lib = lib


def test_strip_video_id_keeps_real_words():
    from musiclib.normalize import clean_title, split_filename, strip_video_id

    assert strip_video_id("alt-J (∆) Breezeblocks [rVeMiVU77wo]") == "alt-J (∆) Breezeblocks"
    assert strip_video_id("Song [Remastered]") == "Song [Remastered]"  # 11 letters, not an id
    assert strip_video_id("Song [Live Album]") == "Song [Live Album]"
    assert split_filename("Pink Floyd - Time [T13se_2A7c8]") == ("Pink Floyd", "Time")
    assert clean_title("O Terno", "O Terno - Tic Tac") == "Tic Tac"
    assert clean_title("O Terno", "Tic Tac") == "Tic Tac"


def test_scan_matches_artistless_file_with_video_id(tmp_path):
    lib = _lib()
    from musiclib import files

    lib.upsert_track("alt-J", "Breezeblocks")
    (tmp_path / "alt-J (∆) Breezeblocks [rVeMiVU77wo].mp3").write_bytes(b"x")
    out = files.scan_folder(lib, tmp_path)
    # mutagen cannot read the fake file, so the name alone must be enough
    assert out["fuzzy"] == 1 and out["orphans"] == 0
    assert lib.conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 1
    assert lib.conn.execute("SELECT local_path FROM tracks").fetchone()[0].endswith("[rVeMiVU77wo].mp3")


def test_scan_does_not_match_a_different_part(tmp_path):
    lib = _lib()
    from musiclib import files

    lib.upsert_track("Artist", "Song Part 1")
    (tmp_path / "Artist - Song Part 2.mp3").write_bytes(b"x")
    out = files.scan_folder(lib, tmp_path)
    assert out["fuzzy"] == 0 and out["orphans"] == 1


def test_relink_merges_loose_orphans():
    lib = _lib()
    from musiclib import files

    pid = lib.upsert_playlist("Mix")
    lib.link(pid, lib.upsert_track("alt-J", "Breezeblocks", url="https://open.spotify.com/track/1"))
    orphan = lib.upsert_track("", "alt-J (∆) Breezeblocks [rVeMiVU77wo]", local_path="/m/alt-J (∆) Breezeblocks [rVeMiVU77wo].mp3")
    lib.upsert_track("Artist", "Unrelated", local_path="/m/Artist - Unrelated.mp3")  # a real orphan stays
    lib.conn.execute("UPDATE tracks SET play_count=3 WHERE id=?", (orphan,))
    found = files.find_relinks(lib)
    assert [(o["id"], t["title"]) for o, t, _ in found] == [(orphan, "Breezeblocks")]
    assert files.apply_relinks(lib, found) == 1
    row = lib.conn.execute("SELECT * FROM tracks WHERE title='Breezeblocks'").fetchone()
    assert row["local_path"].endswith("[rVeMiVU77wo].mp3") and row["play_count"] == 3
    assert lib.conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 2
    assert files.find_relinks(lib) == []


# --- audio output selection --------------------------------------------------------
def test_player_switches_output_device_and_keeps_playing(tmp_path, monkeypatch):
    import pygame

    from musiclib.player import Player

    opened = []
    real_init = pygame.mixer.init

    def fake_init(*a, devicename=None, **kw):
        if devicename == "Broken":
            raise pygame.error("no such device")
        opened.append(devicename)
        return real_init(*a, **kw)  # the dummy driver ignores the name

    monkeypatch.setattr(pygame.mixer, "init", fake_init)
    l = lib()
    _wav(tmp_path / "a.wav", 5.0)
    l.upsert_track("T", "a", local_path=str(tmp_path / "a.wav"), duration=5.0)
    p = Player()
    p.volume = 0.0
    p.set_queue(l.tracks())
    p.pause()
    p.set_device("Headphones")
    assert p.device == "Headphones" and opened[-1] == "Headphones"
    assert p.current is not None and p.paused  # same track, still paused
    with pytest.raises(pygame.error):
        p.set_device("Broken")
    assert p.device == "Headphones" and p.current is not None  # previous device restored
    p.set_device(None)
    assert p.device is None and opened[-1] is None
    p.close()


def test_player_falls_back_to_default_when_saved_device_is_gone(monkeypatch):
    import pygame

    from musiclib.player import Player

    real_init = pygame.mixer.init

    def fake_init(*a, devicename=None, **kw):
        if devicename:
            raise pygame.error("gone")
        return real_init(*a, **kw)

    monkeypatch.setattr(pygame.mixer, "init", fake_init)
    p = Player()
    p.device = "Unplugged DAC"
    p._mixer()
    assert p.device is None and p._ready
    p.close()


# --- playlists you make yourself ---------------------------------------------------
def test_manual_playlists():
    l = lib()
    a = l.upsert_track("A", "One")
    b = l.upsert_track("B", "Two")
    pid = l.create_playlist("  Road   trip ", [a])
    assert l.playlist_id("Road trip") == pid and l.is_manual("Road trip") and l.manual_playlists() == ["Road trip"]
    assert l.add_to_playlist("Road trip", [a, b, b]) == 1            # a was already there, b counted once
    assert {r["title"] for r in l.tracks(playlist="Road trip")} == {"One", "Two"}
    assert l.remove_from_playlist("Road trip", [a, 9999]) == 1
    l.rename_playlist("Road trip", "Trip")
    assert l.playlist_id("Road trip") is None and l.playlist_id("Trip") == pid
    for bad in ("", "   ", "Trip", "\u2605 Smart"):                  # empty, taken, clashes with the smart prefix
        with pytest.raises(ValueError):
            l.create_playlist(bad)
    l.delete_playlist("Trip")
    assert l.playlist_id("Trip") is None and l.stats()["tracks"] == 2   # songs survive


def test_imported_playlists_cannot_be_edited():
    l = lib()
    l.add_playlist("Mirror", [{"artist": "A", "title": "One"}], source="Spotify", url="https://open.spotify.com/playlist/x")
    tid = l.upsert_track("B", "Two")
    for call in (lambda: l.add_to_playlist("Mirror", [tid]), lambda: l.remove_from_playlist("Mirror", [tid]),
                 lambda: l.rename_playlist("Mirror", "X"), lambda: l.add_to_playlist("Nope", [tid])):
        with pytest.raises(ValueError):
            call()
    assert len(l.tracks(playlist="Mirror")) == 1


def test_any_playlist_can_be_deleted_its_songs_stay_and_the_files_only_it_has_are_told_apart(tmp_path):
    l = lib()
    l.add_playlist("Mirror", [{"artist": "A", "title": "One"}, {"artist": "B", "title": "Two"},
                              {"artist": "C", "title": "Three"}], source="Spotify", url="https://open.spotify.com/playlist/x")
    one, two = l.track_id("A", "One"), l.track_id("B", "Two")
    for tid, name in ((one, "one.mp3"), (two, "two.mp3")):
        l.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (str(tmp_path / name), tid))
    l.create_playlist("Mine", [two])
    # Two is in Mine too, Three has no file: only One's file is Mirror's alone
    assert l.playlist_files("Mirror") == ({one: str(tmp_path / "one.mp3")}, 1)
    assert l.playlist_files("Mine") == ({}, 1) and l.playlist_files("Nope") == ({}, 0)
    l.delete_playlist("Mirror")                                         # imported: it can go too
    assert l.playlist_id("Mirror") is None and l.stats()["tracks"] == 3  # its songs stay
    assert [r["title"] for r in l.tracks(playlist="Mine")] == ["Two"]
    with pytest.raises(ValueError):
        l.delete_playlist("Mirror")


def test_deleting_files_sends_them_to_the_bin_and_tells_which_stayed(tmp_path, monkeypatch):
    a, b = tmp_path / "a.mp3", tmp_path / "b é.mp3"
    a.write_bytes(b"x")
    b.write_bytes(b"y")
    binned = []

    def to_bin(paths):
        binned.append(paths)
        for p in paths:
            if not p.endswith("b é.mp3"):  # b is open in another program
                os.remove(p)

    monkeypatch.setattr(files, "_to_bin", to_bin)
    assert files.trash([str(a), str(b), str(a), str(tmp_path / "never.mp3"), None]) == [str(b)]
    assert binned == [[str(a), str(b)]] and not a.exists() and b.exists()  # once each; what is not there is skipped
    assert files.trash([str(tmp_path / "never.mp3")]) == [] and len(binned) == 1
    monkeypatch.undo()
    if os.name == "nt" and os.environ.get("CI"):  # the real Recycle Bin, on CI's throwaway Windows machines only
        c = tmp_path / "c ♪.mp3"
        c.write_bytes(b"z")
        with open(b, "rb"):                        # an open file stays where it is, and nothing waits for an answer
            assert files.trash([str(c), str(b)]) == [str(b)] and not c.exists()


# --- up next queue ------------------------------------------------------------------
def _queue_player(tmp_path, n=5, secs=5.0):
    from musiclib.player import Player

    l = lib()
    for i in range(n):
        _wav(tmp_path / f"t{i}.wav", secs)
        l.upsert_track("T", f"t{i}", local_path=str(tmp_path / f"t{i}.wav"), duration=secs)
    rows = {r["title"]: r for r in l.tracks()}
    events, queue_events = [], []
    p = Player(lambda r, s: events.append((r["title"] if r else None, s)), on_queue=lambda: queue_events.append(1))
    p.volume = 0.0
    return p, rows, events, queue_events


def test_up_next_plays_before_the_context_then_context_resumes(tmp_path):
    p, rows, events, qe = _queue_player(tmp_path)
    p.set_queue([rows["t0"], rows["t1"], rows["t2"]], 0)          # context: t0 t1 t2
    assert p.add_last([rows["t3"], rows["t4"]]) == 2 and p.add_next([rows["t4"]]) == 1
    assert [r["title"] for r in p.up_next] == ["t4", "t3", "t4"] and qe
    titles = []
    for _ in range(5):
        assert p.next()
        titles.append(p.current["title"])
    assert titles == ["t4", "t3", "t4", "t1", "t2"]               # queue first, then the context after t0
    assert p.up_next == []
    p.close()


def test_up_next_editing_and_jumping(tmp_path):
    p, rows, events, qe = _queue_player(tmp_path)
    p.set_queue([rows["t0"]], 0)
    p.add_last([rows["t1"], rows["t2"], rows["t3"]])
    assert p.move_up_next(0, 1) == 1 and [r["title"] for r in p.up_next] == ["t2", "t1", "t3"]
    assert p.move_up_next(0, -1) == 0                              # cannot move past the top
    p.remove_up_next([0])
    assert [r["title"] for r in p.up_next] == ["t1", "t3"]
    assert p.play_up_next(1) and p.current["title"] == "t3" and [r["title"] for r in p.up_next] == ["t1"]
    assert p.peek_context() is None                                # t0 was the only context track
    p.seek(1.0)                                                    # seeking keeps the queued track, not the context
    assert p.current["title"] == "t3"
    p.previous()
    assert p.current["title"] == "t3"                              # previous restarts a queued track
    p.clear_up_next()
    assert p.up_next == [] and p.add_next([{"local_path": None, "title": "x"}]) == 0   # no file: not queueable
    p.close()


def test_queue_ends_playback_when_nothing_follows(tmp_path):
    p, rows, events, qe = _queue_player(tmp_path)
    p.add_last([rows["t0"]])
    assert p.current is None and p.next() and p.current["title"] == "t0"   # nothing playing: next starts the queue
    p.stop()
    assert p.current is None
    p.close()


# --- album art for Discord -----------------------------------------------------------
def test_art_lookup_spotify_then_itunes_and_rejects_other_versions(monkeypatch):
    from musiclib import art

    art.clear_cache()
    calls = []

    def fake(url, timeout):
        calls.append(url)
        if "oembed" in url:
            return {"thumbnail_url": "https://i.scdn.co/image/abc"}
        return {"results": [
            {"artistName": "Band", "trackName": "Song (Live)", "artworkUrl100": "https://x/100x100bb.jpg", "collectionName": "Live"},
            {"artistName": "Band", "trackName": "Song", "artworkUrl100": "https://x/100x100bb.jpg", "collectionName": "Studio"},
        ]}

    monkeypatch.setattr(art, "_get_json", fake)
    assert art.lookup("Band", "Song", "https://open.spotify.com/track/abc123") == ("https://i.scdn.co/image/abc", None)
    assert art.lookup("Band", "Song") == ("https://i.scdn.co/image/abc", None)            # cached
    art.clear_cache()
    url, album = art.lookup("Band", "Song")                                               # no Spotify link: iTunes
    assert url == "https://x/512x512bb.jpg" and album == "Studio"                         # not the Live version
    art.clear_cache()
    assert art.lookup("Other Band", "Different Tune") == (None, None)   # the only hit is another song
    art.clear_cache()


def test_art_lookup_errors_are_not_remembered(monkeypatch):
    from musiclib import art

    art.clear_cache()
    state = {"fail": True}

    def fake(url, timeout):
        if state["fail"]:
            raise OSError("offline")
        return {"results": [{"artistName": "Band", "trackName": "Song", "artworkUrl100": "https://x/100x100bb.jpg"}]}

    monkeypatch.setattr(art, "_get_json", fake)
    assert art.lookup("Band", "Song") == (None, None)                 # offline: never raises
    state["fail"] = False
    assert art.lookup("Band", "Song")[0] == "https://x/512x512bb.jpg"  # next try works
    art.clear_cache()


def test_presence_adds_cover_on_the_worker_thread_and_leaks_nothing_else(fake_discord):
    from musiclib.presence import Presence

    seen = []

    def lookup(artist, title, spotify):
        seen.append((artist, title, spotify, threading.current_thread().name))
        return "https://img/cover.jpg", "The Album"

    p = Presence("123", min_interval=0.0, factory=fake_discord, art_lookup=lookup)
    p.start()
    try:
        p.update({"title": "Song", "artist": "Band", "spotify_url": "https://open.spotify.com/track/1",
                  "local_path": "C:/secret/x.mp3"}, "playing", 0, 100)
        assert wait_for(lambda: len(updates()) == 1)
    finally:
        p.stop()
    sent = updates()[0]
    assert sent["large_image"] == "https://img/cover.jpg" and sent["large_text"] == "The Album"
    assert "_art" not in sent and "secret" not in str(sent)
    assert seen == [("Band", "Song", "https://open.spotify.com/track/1", "discord-presence")]


def test_presence_without_cover_or_lookup_is_unchanged(fake_discord):
    from musiclib.presence import Presence

    p = Presence("123", min_interval=0.0, factory=fake_discord, art_lookup=lambda *a: (None, None), large_image="logo")
    p.start()
    try:
        p.update(row(), "playing", 0, 100)
        assert wait_for(lambda: len(updates()) == 1)
    finally:
        p.stop()
    assert updates()[0]["large_image"] == "logo"                      # falls back to the configured image


# --- progress and cancelling --------------------------------------------------------
def test_download_reports_counts_and_cancel_skips_the_rest(monkeypatch, tmp_path):
    l = lib()
    for i in range(6):
        l.upsert_track("A", f"s{i}")
    cancel = threading.Event()
    counts = []

    def fake_download(row, dest, **kw):
        time.sleep(0.05)  # real downloads take a while; later tracks must still be waiting when cancel is set
        if row["title"] == "s1":
            raise RuntimeError("boom")
        return str(tmp_path / f"{row['title']}.mp3")

    monkeypatch.setattr(download, "download_track", fake_download)

    def on_count(done, total):
        counts.append((done, total))
        if done == 2:
            cancel.set()

    log = tmp_path / "failed.json"
    ok, failed = download.download_missing(l, tmp_path, workers=1, failed_log=str(log), progress=lambda m: None,
                                           on_count=on_count, cancel=cancel)
    assert counts[0] == (1, 6) and counts[-1][0] < 6       # stopped before the end
    assert ok + len(failed) == counts[-1][0] and len(failed) == 1
    assert [e["title"] for e in download.load_failed(log)] == ["s1"]   # cancelled tracks are not logged as failures


def test_download_without_progress_arguments_still_works(monkeypatch, tmp_path):
    l = lib()
    l.upsert_track("A", "x")
    monkeypatch.setattr(download, "download_track", lambda row, dest, **kw: str(tmp_path / "x.mp3"))
    assert download.download_missing(l, tmp_path, workers=1, progress=lambda m: None) == (1, [])


def test_scan_reports_counts_and_can_be_cancelled(tmp_path):
    from musiclib import files

    for i in range(5):
        (tmp_path / f"Artist - Song {i}.mp3").write_bytes(b"x")
    l = lib()
    counts = []
    out = files.scan_folder(l, tmp_path, on_count=lambda d, t: counts.append((d, t)))
    assert out["orphans"] == 5 and counts[0] == (0, 5) and len(counts) == 5
    cancel = threading.Event()
    l2 = lib()
    out = files.scan_folder(l2, tmp_path, cancel=cancel, on_count=lambda d, t: cancel.set() if d == 2 else None)
    assert out["cancelled"] is True and 0 < out["orphans"] < 5
    assert l2.stats()["tracks"] == out["orphans"]                       # what was done is kept


# --- global hotkeys --------------------------------------------------------------------
def test_hotkeys_table_matches_the_documented_keys():
    from musiclib import hotkeys

    assert {a: k for a, k, _ in hotkeys.KEYS} == {"play_pause": "Up", "next": "Right", "previous": "Left", "random": "Down"}
    assert len({vk for _, _, vk in hotkeys.KEYS}) == 4
    assert hotkeys.combo("Up") == "Ctrl+Alt+Up"


@pytest.mark.skipif(os.name != "nt", reason="RegisterHotKey is a Windows API")
def test_hotkeys_register_dispatch_and_release():
    import ctypes

    from musiclib import hotkeys

    got = []
    h = hotkeys.GlobalHotkeys(got.append)
    h.start()
    try:
        assert len(h.registered) + len(h.failed) == 4          # every key is either active or reported as taken
        ctypes.windll.user32.PostThreadMessageW(h._thread_id, hotkeys.WM_HOTKEY, 2, 0)   # what Windows posts for id 2
        if "Ctrl+Alt+Right" in h.registered:
            assert wait_for(lambda: got == ["next"])
        ctypes.windll.user32.PostThreadMessageW(h._thread_id, hotkeys.WM_HOTKEY, 99, 0)  # unknown id: ignored
    finally:
        h.stop()
    assert not h.running and h.registered == []


def test_hotkeys_do_nothing_where_unsupported(monkeypatch):
    from musiclib import hotkeys

    monkeypatch.setattr(hotkeys, "supported", lambda: False)
    h = hotkeys.GlobalHotkeys(lambda a: None)
    assert h.start() is False and not h.running
    h.stop()


# --- playlist order -----------------------------------------------------------------------
def _ordered_playlist(n=5):
    l = lib()
    ids = [l.upsert_track("A", f"s{i}") for i in range(n)]
    l.create_playlist("Mix", ids)
    return l, ids


def test_playlist_keeps_the_order_songs_were_added_in():
    l, ids = _ordered_playlist()
    assert l.playlist_order("Mix") == ids
    assert [r["title"] for r in l.tracks(playlist="Mix")] == [f"s{i}" for i in range(5)]   # not sorted by name
    assert [r["position"] for r in l.tracks(playlist="Mix")] == [1, 2, 3, 4, 5]
    late = l.upsert_track("A", "late")
    l.add_to_playlist("Mix", [late, ids[0]])                         # already there: keeps its place
    assert l.playlist_order("Mix") == ids + [late]
    l.remove_from_playlist("Mix", [ids[1]])
    assert l.playlist_order("Mix") == [ids[0]] + ids[2:] + [late]


def test_move_in_playlist():
    l, ids = _ordered_playlist()
    a, b, c, d, e = ids
    assert l.move_in_playlist("Mix", [c], a) is True and l.playlist_order("Mix") == [c, a, b, d, e]
    assert l.move_in_playlist("Mix", [b, d], None) and l.playlist_order("Mix") == [c, a, e, b, d]   # to the end
    l2, (a, b, c, d, e) = _ordered_playlist()
    assert l2.move_in_playlist("Mix", [e, c], b) and l2.playlist_order("Mix") == [a, c, e, b, d]    # block keeps its order
    assert l2.move_in_playlist("Mix", [a], a) is False             # dropped on itself: nothing to do
    assert l2.move_in_playlist("Mix", [c, e], c) is False          # in front of itself: still in place
    assert l2.move_in_playlist("Mix", [999], a) is False           # unknown track
    assert l2.playlist_order("Mix") == [a, c, e, b, d]
    assert sorted(r["position"] for r in l2.tracks(playlist="Mix")) == [1, 2, 3, 4, 5]


def test_imported_playlists_cannot_be_reordered_and_keep_their_online_order():
    l = lib()
    l.add_playlist("Mirror", [{"artist": "Z", "title": "first"}, {"artist": "A", "title": "second"}], source="Spotify")
    assert [r["title"] for r in l.tracks(playlist="Mirror")] == ["first", "second"]   # online order, not A-Z
    with pytest.raises(ValueError):
        l.move_in_playlist("Mirror", [1], None)


def test_merging_duplicates_keeps_the_place_in_the_playlist():
    l, ids = _ordered_playlist(3)                                   # Mix: s0 s1 s2
    dup = l.upsert_track("A", "dup")
    l.add_to_playlist("Mix", [dup])                                 # Mix: s0 s1 s2 dup
    l.move_in_playlist("Mix", [dup], ids[1])                        # Mix: s0 dup s1 s2
    keep = l.upsert_track("A", "keep")                              # not in Mix yet
    l.merge_tracks(keep, dup)
    assert l.playlist_order("Mix") == [ids[0], keep, ids[1], ids[2]]   # the kept track took dup's place
    twin = l.upsert_track("A", "twin")
    l.add_to_playlist("Mix", [twin])
    l.merge_tracks(ids[0], twin)                                    # already in the playlist: keeps its own place
    assert l.playlist_order("Mix") == [ids[0], keep, ids[1], ids[2]]


def test_old_database_gets_playlist_positions_in_insertion_order(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE tracks(id INTEGER PRIMARY KEY, artist TEXT NOT NULL, title TEXT NOT NULL, key TEXT NOT NULL UNIQUE,
            spotify_url TEXT, youtube_url TEXT, local_path TEXT, duration REAL);
        CREATE TABLE playlists(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, url TEXT, source TEXT, owner TEXT);
        CREATE TABLE playlist_tracks(playlist_id INTEGER NOT NULL, track_id INTEGER NOT NULL, PRIMARY KEY(playlist_id, track_id));
        INSERT INTO tracks(id,artist,title,key) VALUES (1,'a','z','a|z'),(2,'a','y','a|y'),(3,'a','x','a|x');
        INSERT INTO playlists(id,name) VALUES (1,'P'),(2,'Q');
        INSERT INTO playlist_tracks VALUES (1,3),(2,1),(1,1),(1,2);
    """)
    con.commit()
    con.close()
    l = Library(str(path))
    assert l.playlist_order("P") == [3, 1, 2] and l.playlist_order("Q") == [1]
    assert l.conn.execute("SELECT COUNT(*) FROM playlist_tracks WHERE position IS NULL").fetchone()[0] == 0
    l.close()
    assert Library(str(path)).playlist_order("P") == [3, 1, 2]       # reopening changes nothing


def test_player_insert_and_drag_move_in_up_next(tmp_path):
    p, rows, events, qe = _queue_player(tmp_path)
    p.add_last([rows["t0"], rows["t1"]])
    assert p.insert_up_next(1, [rows["t2"], rows["t3"]]) == 2
    assert [r["title"] for r in p.up_next] == ["t0", "t2", "t3", "t1"]
    assert p.insert_up_next(99, [rows["t4"]]) == 1 and p.up_next[-1]["title"] == "t4"   # clamped to the end
    assert p.move_up_next_to(0, 4) == 3                           # first entry dropped in front of the last
    assert [r["title"] for r in p.up_next] == ["t2", "t3", "t1", "t0", "t4"]
    assert p.move_up_next_to(4, 0) == 0 and p.up_next[0]["title"] == "t4"
    n = len(qe)
    assert p.move_up_next_to(2, 2) == 2 and len(qe) == n          # no move, no notification
    assert p.move_up_next_to(9, 0) == 9
    p.close()


def test_import_spotify_profile_imports_each_listed_playlist_and_survives_a_failure(tmp_path, monkeypatch):
    from musiclib import importers, spotify_scrape

    lib = Library(str(tmp_path / "p.db"))
    monkeypatch.setattr(spotify_scrape, "scrape_profile", lambda url: {
        "owner": "Dozzy", "total": 12,
        "playlists": [{"name": "A", "url": "u/a", "owner": "Dozzy"}, {"name": "B", "url": "u/b", "owner": "Dozzy"},
                      {"name": "C", "url": "u/c", "owner": "Dozzy"}]})

    def fake(lib_, url):
        if url == "u/b":
            raise RuntimeError("boom")
        return {"playlist": url, "tracks": 2, "expected": 2}

    monkeypatch.setattr(importers, "import_spotify", fake)
    seen = []
    r = importers.import_spotify_profile(lib, "https://open.spotify.com/user/x", on_count=lambda n, t: seen.append((n, t)),
                                         log=lambda m: None)
    assert (r["listed"], r["total"], r["tracks"]) == (3, 12, 4)
    assert [f["name"] for f in r["failed"]] == ["B"] and len(r["imported"]) == 2
    assert seen == [(1, 3), (2, 3), (3, 3)]

    import threading
    stop = threading.Event()
    stop.set()
    assert importers.import_spotify_profile(lib, "x", cancel=stop, log=lambda m: None)["imported"] == []
    lib.close()


def test_import_spotify_keeps_two_playlists_with_the_same_name_apart(tmp_path, monkeypatch):
    from musiclib import importers, spotify_scrape

    lib = Library(str(tmp_path / "s.db"))
    pages = {"u/1": ("Mix", [{"artist": "A", "title": "One"}]), "u/2": ("Mix", [{"artist": "B", "title": "Two"}])}
    monkeypatch.setattr(spotify_scrape, "scrape_playlist_tracks", lambda url: {
        "name": pages[url][0], "tracks": pages[url][1], "url": url, "owner": "o", "total_tracks": 1})
    assert importers.import_spotify(lib, "u/1")["playlist"] == "Mix"
    assert importers.import_spotify(lib, "u/2")["playlist"] == "Mix (1)"
    assert importers.import_spotify(lib, "u/2")["playlist"] == "Mix (1)"   # same link again: updated in place
    assert [r["title"] for r in lib.tracks(playlist="Mix")] == ["One"]
    assert [r["title"] for r in lib.tracks(playlist="Mix (1)")] == ["Two"]
    lib.close()


def test_an_import_never_merges_into_your_own_or_a_smart_playlist(tmp_path, monkeypatch):
    from musiclib import importers, spotify_scrape

    lib = Library(str(tmp_path / "s.db"))
    mine = lib.upsert_track("Me", "My song")
    lib.create_playlist("Chill", [mine])
    lib.save_smart("Fresh", "plays:0")
    monkeypatch.setattr(spotify_scrape, "scrape_playlist_tracks", lambda url: {
        "name": url.split("/")[0], "tracks": [{"artist": "Them", "title": "Their song"}], "url": url, "owner": "bob",
        "total_tracks": 1})
    assert importers.import_spotify(lib, "Chill/1")["playlist"] == "Chill (1)"
    row = lib.conn.execute("SELECT source, owner, url FROM playlists WHERE name='Chill'").fetchone()
    assert tuple(row) == (lib.MANUAL, None, None) and lib.is_manual("Chill")  # still yours, still editable
    assert [r["title"] for r in lib.tracks(playlist="Chill")] == ["My song"]
    assert importers.import_spotify(lib, "Fresh/1")["playlist"] == "Fresh (1)"
    assert importers.import_spotify(lib, "Chill/1")["playlist"] == "Chill (1)"  # the same link again: updated

    old = tmp_path / "playlists.json"                    # the old tools' JSON: same rule, and importing it twice
    old.write_text(json.dumps({"Chill": {"songs": [{"artist": "Old", "title": "Tool song"}], "source": "Spotify"},
                               "Fresh": {"songs": [{"artist": "Old", "title": "Another"}]}}), encoding="utf-8")
    importers.import_legacy_json(lib, old)
    importers.import_legacy_json(lib, old)                # adds nothing new
    names = [r["name"] for r in lib.conn.execute("SELECT name FROM playlists ORDER BY name")]
    assert names == ["Chill", "Chill (1)", "Chill (2)", "Fresh (1)", "Fresh (2)"]
    assert [r["title"] for r in lib.tracks(playlist="Chill (2)")] == ["Tool song"]
    assert [r["title"] for r in lib.tracks(playlist="Chill")] == ["My song"]
    lib.close()


def test_a_name_is_a_playlist_or_a_smart_playlist_never_both(tmp_path, capsys):
    from musiclib import cli

    db = str(tmp_path / "n.db")
    l = Library(db)
    l.create_playlist("Road trip")
    l.save_smart("Fresh", "plays:0")
    with pytest.raises(ValueError, match="smart playlist called 'Fresh'"):
        l.create_playlist("Fresh")
    with pytest.raises(ValueError, match="smart playlist called 'Fresh'"):
        l.rename_playlist("Road trip", "Fresh")
    with pytest.raises(ValueError, match="playlist called 'Road trip'"):
        l.save_smart("Road trip", "local")
    with pytest.raises(ValueError, match="smart playlist called 'Fresh'"):
        l.add_playlist("Fresh", [{"artist": "A", "title": "B"}], source="Spotify")
    with pytest.raises(ValueError, match="needs a name"):
        l.save_smart("  ", "local")
    l.save_smart("Fresh", "local")                       # a smart playlist's own query can change
    assert l.smart_query("Fresh") == "local"
    l.rename_playlist("Road trip", "Road trip")          # its own name is not a clash
    l.close()
    assert cli.main(["--db", db, "smart-save", "Road trip", "local"]) == 1
    assert "a playlist called 'Road trip' already exists" in capsys.readouterr().out
    assert Library(db).smart_query("Road trip") is None


def test_cli_builds_your_playlists_from_song_names_and_queries(tmp_path, capsys):
    from musiclib import cli

    db = str(tmp_path / "c.db")
    l = Library(db)
    l.add_playlist("Imported", [{"artist": "Daft Punk", "title": "One More Time"}, {"artist": "Björk", "title": "Jóga"},
                                {"artist": "Air", "title": "Playground Love"}], url="u", source="Spotify")
    l.create_playlist("Road trip")
    l.close()
    run = lambda *a: cli.main(["--db", db, *a])  # noqa: E731
    assert run("playlist-add", "Road trip", "Daft Punk - One More Time", "bjork - JOGA", "Nobody - Nothing") == 1
    out = capsys.readouterr().out
    assert "added 2 song(s) to 'Road trip'" in out and "not in the library: Nobody - Nothing" in out
    assert run("playlist-add", "Road trip", "Daft Punk - One More Time", "--from", "artist:air") == 0
    assert "added 1 song(s) to 'Road trip' (1 already in it)" in capsys.readouterr().out
    assert run("playlist-add", "Road trip", "--from", "bogus:1") == 1
    assert run("playlist-add", "Road trip") == 1                       # nothing named, no query
    assert run("playlist-remove", "Road trip", "Björk - Jóga") == 0
    assert run("playlist-rename", "Road trip", "  Road   trip 2026 ") == 0
    assert "renamed 'Road trip' to 'Road trip 2026'" in capsys.readouterr().out
    assert run("playlist-add", "Imported", "Björk - Jóga") == 1         # imported playlists stay read-only
    assert "only playlists you created here can be edited" in capsys.readouterr().out
    assert run("playlist-rename", "Imported", "Mine now") == 1
    l = Library(db)
    assert [r["title"] for r in l.tracks(playlist="Road trip 2026")] == ["One More Time", "Playground Love"]
    assert l.playlist_id("Imported") is not None and l.playlist_id("Mine now") is None
    l.close()


def test_song_details_call_your_own_playlists_yours():
    from types import SimpleNamespace

    from musiclib import gui

    l = lib()
    tid = l.upsert_track("A", "Song")
    l.create_playlist("Road trip", [tid])
    l.add_playlist("Mix", [{"artist": "A", "title": "Song"}], url="u", source="Spotify", owner="ana")
    l.add_playlist("Old", [{"artist": "A", "title": "Song"}])
    shown = []
    fake = SimpleNamespace(lib=l, _update_preview=lambda: None, tree=SimpleNamespace(selection=lambda: (str(tid),)),
                           membership={tid: [("Mix", "ana"), ("Old", ""), ("Road trip", "")]},
                           detail=SimpleNamespace(set=shown.append))
    gui.App.show_detail(fake)
    assert shown[-1].endswith("In 3 playlist(s): Mix (owner: ana); Old (owner: unknown); Road trip (yours)")


def test_window_tests_fail_instead_of_skipping_where_a_display_is_required(monkeypatch):
    monkeypatch.delenv("MUSICLIB_REQUIRE_DISPLAY", raising=False)
    with pytest.raises(pytest.skip.Exception, match="no display"):
        _no_display(RuntimeError("no $DISPLAY"))
    monkeypatch.setenv("MUSICLIB_REQUIRE_DISPLAY", "1")      # CI's Linux jobs
    with pytest.raises(pytest.fail.Exception, match="no display"):
        _no_display(RuntimeError("no $DISPLAY"))


def test_export_and_discord_take_the_kind_of_playlist_asked_for(tmp_path):
    from musiclib import export

    l = lib()
    plain = l.upsert_track("A", "Plain")
    l.upsert_track("A", "Never played")
    l.create_playlist("Fresh", [plain])
    l.conn.execute("UPDATE tracks SET local_path='/m/' || title || '.mp3'")
    l.record_play(plain)
    # a library from before the name rule: a smart playlist with a playlist's name
    l.conn.execute("INSERT INTO smart_playlists(name, query) VALUES('Fresh', 'plays:0')")
    l.conn.commit()
    titles = lambda rows: [r["title"] for r in rows]  # noqa: E731
    assert titles(export.playlist_rows(l, "Fresh", smart=True)) == ["Never played"]
    assert titles(export.playlist_rows(l, "Fresh", smart=False)) == ["Plain"]
    assert titles(export.playlist_rows(l, "Fresh")) == ["Plain"]          # not said: the playlist, as before
    assert export.playlist_rows(l, "Nope", smart=True) == [] and export.playlist_rows(l, "Nope") == []
    out = tmp_path / "fresh.m3u"
    assert export.export_m3u(l, "Fresh", out, smart=True) == (1, 0)
    assert "Never played.mp3" in out.read_text(encoding="utf-8")


def test_download_playlists_puts_each_playlist_in_its_own_folder(tmp_path, monkeypatch):
    l = lib()
    l.add_playlist("Rock: Best", [{"artist": "A", "title": "Shared"}, {"artist": "A", "title": "OnlyRock"}])
    l.add_playlist("rock best", [{"artist": "B", "title": "Shared2"}, {"artist": "A", "title": "Shared"}])
    seen = []

    def fake(row, dest, cookies_from_browser=None, cookies_file=None, strategy=None, embed_art=True, strict_match=True):
        seen.append((row["title"], dest.name))
        p = dest / f"{row['title']}.mp3"
        p.write_bytes(b"x")
        return str(p)

    monkeypatch.setattr(download, "download_track", fake)
    plan = download.plan_playlists(l, ["Rock: Best", "rock best"])
    assert [r["title"] for r in plan["Rock: Best"]] == ["Shared", "OnlyRock"]
    assert [r["title"] for r in plan["rock best"]] == ["Shared2"]       # Shared is taken once, by the first playlist
    ok, failed = download.download_playlists(l, tmp_path, ["Rock: Best", "rock best"], progress=lambda m: None)
    assert ok == 3 and not failed and len(seen) == 3
    assert sorted(seen) == [("OnlyRock", "Rock Best"), ("Shared", "Rock Best"), ("Shared2", "rock best (2)")]
    # a clean-up that makes two names equal gets a suffix; each folder has an .m3u of everything the playlist has
    assert (tmp_path / "Rock Best" / "Rock Best.m3u").read_text(encoding="utf-8").count(".mp3") == 2
    assert (tmp_path / "rock best (2)" / "rock best (2).m3u").read_text(encoding="utf-8").count(".mp3") == 2
    # only the chosen songs, and nothing to do the second time
    only = [r for r in l.tracks(playlist="Rock: Best") if r["title"] == "OnlyRock"]
    assert download.plan_playlists(l, ["Rock: Best"], rows=only) == {"Rock: Best": []}
    assert download.download_playlists(l, tmp_path, ["Rock: Best"], progress=lambda m: None)[0] == 0


# --- play history -------------------------------------------------------------------------
def test_play_log_records_each_listen_newest_first():
    from musiclib import history

    l = lib()
    a = l.upsert_track("X", "One")
    b = l.upsert_track("Y", "Two")
    l.record_play(a, when=1000.0)
    l.record_play(b, when=2000.0)
    l.record_play(a, when=3000.0)
    rows = l.history()
    assert [(r["title"], r["played_at"]) for r in rows] == [("One", 3000.0), ("Two", 2000.0), ("One", 1000.0)]
    assert l.tracks()[0]["play_count"] == 2 and l.history_count() == 3
    assert [r["title"] for r in l.history(limit=1)] == ["One"]
    assert [r["played_at"] for r in l.history(since=1500.0, until=2500.0)] == [2000.0]
    assert history.lines(rows[:1], now=3000.0) == [history.when_label(3000.0, 3000.0) + "  X - One"]


def test_history_survives_merge_and_clears_without_touching_counts():
    l = lib()
    a = l.upsert_track("X", "Song")
    b = l.upsert_track("X", "Songg")
    l.record_play(a, when=100.0)
    l.record_play(b, when=500.0)
    with l.tx():
        l.merge_tracks(a, b)
    assert [r["played_at"] for r in l.history()] == [500.0, 100.0]
    assert {r["id"] for r in l.history()} == {a}
    assert l.clear_history() == 2 and l.history_count() == 0
    assert l.tracks()[0]["play_count"] == 2          # per-song totals are kept


def test_deleting_a_track_drops_its_history():
    l = lib()
    a = l.upsert_track("X", "Gone")
    l.record_play(a)
    with l.tx():
        l.conn.execute("DELETE FROM tracks WHERE id=?", (a,))
    assert l.history_count() == 0


def test_old_database_gets_its_last_listens_as_history(tmp_path):
    path = tmp_path / "pre.db"
    l = Library(path)
    a = l.upsert_track("X", "Heard")
    l.upsert_track("X", "Never")
    l.record_play(a, when=1234.0)
    l.conn.execute("DROP TABLE plays")        # a database from before the play log
    l.conn.commit()
    l.close()
    l = Library(path)
    assert [(r["title"], r["played_at"]) for r in l.history()] == [("Heard", 1234.0)]
    l.close()
    l = Library(path)                          # reopening must not add the entry again
    assert l.history_count() == 1
    l.close()


def test_when_label_buckets():
    from musiclib import history

    now = time.mktime((2026, 12, 5, 15, 0, 0, 0, 0, -1))
    at = lambda d, h: time.mktime((2026, 12, d, h, 30, 0, 0, 0, -1))
    assert history.when_label(at(5, 9), now) == "today 09:30"
    assert history.when_label(at(4, 23), now) == "yesterday 23:30"
    assert history.when_label(at(1, 8), now).endswith(" 08:30") and "-" not in history.when_label(at(1, 8), now)
    assert history.when_label(at(2, 8) - 40 * DAY, now).startswith("2026-")


def test_history_top_since():
    from musiclib import history

    l = lib()
    a = l.upsert_track("X", "Old")
    b = l.upsert_track("Y", "Hot")
    now = time.time()
    l.record_play(a, when=now - 60 * DAY)
    l.record_play(b, when=now - DAY)
    l.record_play(b, when=now - 2 * DAY)
    assert history.top_since(l, 7) == [("Y - Hot", 2)]
    assert history.top_since(l, 90)[0] == ("Y - Hot", 2) and len(history.top_since(l, 90)) == 2


def test_cli_deletes_imported_playlists_and_with_files_the_files_only_they_have(tmp_path, capsys, monkeypatch):
    from musiclib import cli

    db = str(tmp_path / "c.db")
    l = Library(db)
    l.add_playlist("Mirror", [{"artist": "A", "title": "One"}, {"artist": "B", "title": "Two"}], source="YouTube",
                   url="https://www.youtube.com/playlist?list=PLx")
    l.add_playlist("Keep", [{"artist": "C", "title": "Three"}], source="Spotify")
    one, two = l.track_id("A", "One"), l.track_id("B", "Two")
    for tid, name in ((one, "one.mp3"), (two, "two.mp3")):
        (tmp_path / name).write_bytes(b"x")
        l.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (str(tmp_path / name), tid))
    l.create_playlist("Mine", [two])
    l.close()
    monkeypatch.setattr(files, "_to_bin", lambda paths: [os.remove(p) for p in paths])
    run = lambda *a: cli.main(["--db", db, *a])  # noqa: E731
    assert run("playlist-delete", "Keep") == 0 and run("playlist-delete", "Mirror", "--files") == 0
    out = capsys.readouterr().out
    assert "deleted 'Keep'" in out and "deleted 'Mirror'" in out and "moved 1 file(s)" in out
    assert not (tmp_path / "one.mp3").exists() and (tmp_path / "two.mp3").exists()  # Two is in Mine too
    l = Library(db)
    assert [r[0] for r in l.conn.execute("SELECT name FROM playlists")] == ["Mine"] and l.stats()["tracks"] == 3
    assert _row(l, one)["local_path"] is None and _row(l, two)["local_path"]
    l.close()
    assert run("playlist-delete", "Nope") == 1


def test_cli_history(tmp_path, capsys):
    from musiclib import cli

    db = str(tmp_path / "h.db")
    l = Library(db)
    a = l.upsert_track("Artist", "Tune")
    l.record_play(a)
    l.close()
    assert cli.main(["--db", db, "history"]) == 0
    assert "Artist - Tune" in capsys.readouterr().out
    assert cli.main(["--db", db, "history", "--days", "7", "--top"]) == 0
    assert "1x  Artist - Tune" in capsys.readouterr().out.replace("   ", "")
    assert cli.main(["--db", db, "history", "--clear"]) == 1       # asks for --yes
    assert Library(db).history_count() == 1
    assert cli.main(["--db", db, "history", "--clear", "--yes"]) == 0
    assert Library(db).history_count() == 0


# --- icon and tray ------------------------------------------------------------------------
def test_app_icon_is_a_multi_size_ico_and_png():
    from musiclib import tray

    data = tray.ICON_PATH.read_bytes()                       # ICONDIR: 0, 1, count; then 16 bytes per image (width first)
    count = struct.unpack_from("<HHH", data)[2]
    assert struct.unpack_from("<HH", data) == (0, 1)
    widths = {data[6 + 16 * i] or 256 for i in range(count)}   # a stored width of 0 means 256
    assert {16, 32, 256} <= widths
    assert tray.ICON_PATH.with_suffix(".png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


@pytest.mark.skipif(os.name != "nt", reason="the tray icon is Windows only")
def test_tray_icon_starts_reports_clicks_and_stops():
    import ctypes

    from musiclib import tray

    got = []
    t = tray.Tray(got.append)
    assert t.start() and t.running
    t.set_tooltip("musiclib - test")
    post = ctypes.windll.user32.PostMessageW
    post.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    post(t.hwnd, tray.WM_TRAY, 1, tray.WM_LBUTTONUP)          # a left click on the icon
    deadline = time.time() + 3
    while not got and time.time() < deadline:
        time.sleep(0.02)
    assert got == ["toggle_window"]
    t.stop()
    assert not t.running


def test_tray_menu_actions_are_player_actions():
    from musiclib import hotkeys, tray

    actions = [m[0] for m in tray.MENU if m]
    assert {"toggle_window", "quit"} <= set(actions)
    assert set(actions) - {"toggle_window", "quit"} <= set(hotkeys.ACTION_LABELS)


# --- regressions: database locking, scan matching, merges, YouTube errors, download size guard ---------
def test_scan_saves_in_batches_so_the_app_can_record_a_play_meanwhile(tmp_path):
    from musiclib import files

    db = tmp_path / "lock.db"
    scanner = Library(db)
    assert scanner.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    tid = scanner.upsert_track("Someone", "Playing now")
    scanner.conn.commit()
    music = tmp_path / "music"
    music.mkdir()
    for i in range(4):
        (music / f"Artist - Song {i}.mp3").write_bytes(b"x")
    app = Library(db)                                     # the app's own connection, as in the GUI
    app.conn.execute("PRAGMA busy_timeout=100")           # fail fast instead of the default 5 s wait
    errors, tries = [], []

    def song_passes_30_seconds(done, total):
        if done:                                          # a file has been written by then
            tries.append(done)
            try:
                app.record_play(tid)
            except sqlite3.OperationalError as exc:
                errors.append(str(exc))

    out = files.scan_folder(scanner, music, on_count=song_passes_30_seconds, commit_every=1)
    assert out["orphans"] == 4 and errors == [] and app.history_count() == len(tries) == 3
    scanner.close()
    app.close()


def test_app_keeps_a_play_the_busy_database_refused_and_saves_it_later(tmp_path):
    from types import SimpleNamespace

    from musiclib import gui

    db = tmp_path / "busy.db"
    app_lib = Library(db)
    tid = app_lib.upsert_track("A", "Song")
    app_lib.conn.commit()
    app_lib.conn.execute("PRAGMA busy_timeout=50")
    other = Library(db)
    other.conn.execute("UPDATE tracks SET duration=1")   # a background task in the middle of a write
    refreshed, page = [], []
    fake = SimpleNamespace(lib=app_lib, _unsaved_plays=[(tid, 1000.0)], _plays_retry_at=0.0,
                           tree=SimpleNamespace(exists=lambda iid: False), _refresh_history=lambda: refreshed.append(1),
                           view=SimpleNamespace(get=lambda: "playlists"), pl_page=SimpleNamespace(
                               refresh=lambda: page.append(app_lib.history_count())))
    gui.App._save_plays(fake)
    assert fake._unsaved_plays == [(tid, 1000.0)] and fake._plays_retry_at > time.monotonic()
    assert app_lib.history_count() == 0 and page == []
    other.conn.commit()                                   # the task finishes its batch
    gui.App._save_plays(fake)
    assert fake._unsaved_plays == [] and refreshed == [1]
    assert page == [1]                                    # the Playlists page, when shown, counts the listen too
    assert [r["played_at"] for r in app_lib.history()] == [1000.0]
    other.close()
    app_lib.close()


def test_scan_does_not_hand_an_exactly_matched_song_to_a_similar_file(tmp_path):
    from musiclib import files

    l = lib()
    l.add_playlist("P", [{"artist": "Daft Punk", "title": "One More Time"}])
    (tmp_path / "Daft Punk - One More Time.mp3").write_bytes(b"x")
    (tmp_path / "Daft Punk - One More Tyme.mp3").write_bytes(b"x")   # scanned second: a near miss
    out = files.scan_folder(l, tmp_path)
    assert (out["matched"], out["fuzzy"], out["orphans"]) == (1, 0, 1)
    song = l.tracks(playlist="P")[0]
    assert song["local_path"].endswith("One More Time.mp3")


def test_scan_links_exact_names_first_whatever_order_the_folder_lists_them(tmp_path):
    from musiclib import files

    l = lib()
    l.add_playlist("P", [{"artist": "Daft Punk", "title": "One More Time"}])
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "Daft Punk - One More Tyme.mp3").write_bytes(b"x")  # the near miss comes first
    (tmp_path / "b" / "Daft Punk - One More Time.mp3").write_bytes(b"x")
    out = files.scan_folder(l, tmp_path)
    assert (out["matched"], out["fuzzy"], out["orphans"]) == (1, 0, 1)
    assert l.tracks(playlist="P")[0]["local_path"].endswith("One More Time.mp3")


def test_merged_duplicates_stay_merged_when_imported_updated_or_retried_again(tmp_path, monkeypatch):
    from musiclib import sync

    l = lib()
    l.add_playlist("A", [{"artist": "Daft Punk", "title": "One More Time"}])
    l.add_playlist("B", [{"artist": "Daft Punk", "title": "One More Tyme"}])
    assert dedupe.merge_duplicates(l, dedupe.find_duplicates(l)) == 1
    kept = l.tracks()[0]
    l.add_playlist("B", [{"artist": "Daft Punk", "title": "One More Tyme"}])          # importing B again
    assert l.stats()["tracks"] == 1 and [r["id"] for r in l.tracks(playlist="B")] == [kept["id"]]
    d = sync.diff_playlist(l, "B", [{"artist": "Daft Punk", "title": "One More Tyme"}])
    assert d["new"] == [] and d["gone"] == [] and d["remote_total"] == 1
    sync.apply_diff(l, "B", d, remove_gone=True)
    assert [r["id"] for r in l.tracks(playlist="B")] == [kept["id"]]
    # a merge of a merge: the oldest spelling follows the song to wherever it ends up
    other = l.upsert_track("Daft Punk", "One More Time (Radio Edit)")
    with l.tx():
        l.merge_tracks(other, kept["id"])
    assert l.track_id("Daft Punk", "One More Tyme") == other
    # a failed download logged under the merged-away spelling is retried for the kept song
    log = tmp_path / "failed.json"
    log.write_text(json.dumps([{"artist": "Daft Punk", "title": "One More Tyme", "error": "x"}]))
    monkeypatch.setattr(download, "download_track", lambda row, dest, **kw: str(dest / "f.mp3"))
    ok, failed, skipped = download.retry_failed(l, tmp_path, str(log), progress=lambda m: None)
    assert (ok, failed, skipped) == (1, [], 0)
    assert l.conn.execute("SELECT local_path FROM tracks WHERE id=?", (other,)).fetchone()[0].endswith("f.mp3")


def _fake_youtube(monkeypatch, pages):
    """Replace yt_dlp.YoutubeDL: `pages` maps url -> info dict, or an error text (reported, then None, as
    yt-dlp does with ignoreerrors)."""
    import yt_dlp

    class FakeYDL:
        def __init__(self, params):
            self.params = params

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=False):
            page = pages[url]
            if isinstance(page, str):
                self.params["logger"].error(f"\x1b[0;31mERROR:\x1b[0m {page}")
                return None
            return page

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)


def test_youtube_import_explains_unreadable_links_and_keeps_same_name_playlists_apart(tmp_path, monkeypatch, capsys):
    from musiclib import cli, importers, sync

    entry = lambda t: {"title": t, "id": t.replace(" ", "")[:11], "url": "https://www.youtube.com/watch?v=" + t[:3]}
    _fake_youtube(monkeypatch, {
        "gone": "[youtube:tab] PLx: The playlist does not exist.",
        "video": {"title": "Just a video", "id": "abc"},
        "https://www.youtube.com/playlist?list=PL1": {"title": "Mix", "entries": [entry("A - One")]},
        "https://www.youtube.com/watch?v=zz&list=PL1": {"title": "Mix", "entries": [entry("A - One")]},
        "https://www.youtube.com/playlist?list=PL2": {"title": "Mix", "entries": [entry("B - Two")]},
    })
    l = lib()
    with pytest.raises(ValueError, match="The playlist does not exist"):
        importers.import_youtube(l, "gone")
    with pytest.raises(ValueError, match="does not exist"):
        sync.fetch_remote("gone", "YouTube")
    with pytest.raises(ValueError, match="single video"):
        importers.import_youtube(l, "video")
    assert l.stats()["playlists"] == 0
    assert cli.main(["--db", str(tmp_path / "y.db"), "import-youtube", "gone", "video"]) == 1   # no traceback
    out = capsys.readouterr().out
    assert "The playlist does not exist" in out and "single video" in out
    assert importers.import_youtube(l, "https://www.youtube.com/playlist?list=PL1")["playlist"] == "Mix"
    assert importers.import_youtube(l, "https://www.youtube.com/playlist?list=PL2")["playlist"] == "Mix (1)"
    # the first playlist again, through a link of another shape: updated in place
    assert importers.import_youtube(l, "https://www.youtube.com/watch?v=zz&list=PL1")["playlist"] == "Mix"
    assert [r["title"] for r in l.tracks(playlist="Mix")] == ["One"]
    assert [r["title"] for r in l.tracks(playlist="Mix (1)")] == ["Two"]


def test_cli_download_asks_for_yes_above_the_limit_on_every_path(tmp_path, monkeypatch, capsys):
    from musiclib import cli

    db = str(tmp_path / "d.db")
    l = Library(db)
    l.add_playlist("P", [{"artist": "A", "title": f"Song {i}"} for i in range(3)])
    l.close()
    monkeypatch.setattr(download, "LARGE_DOWNLOAD", 2)
    got = []

    def fake_download(row, dest, **kw):  # writes the file: a song whose file is not there counts as missing
        got.append(row["title"])
        (dest / f"{row['title']}.mp3").write_bytes(b"x")
        return str(dest / f"{row['title']}.mp3")

    monkeypatch.setattr(download, "download_track", fake_download)
    base = ["--db", db, "download", str(tmp_path / "out"), "--failed-log", str(tmp_path / "f.json")]
    assert cli.main(base) == 1                                    # everything missing: 3 > 2
    assert cli.main(base + ["--playlist", "P"]) == 1              # one playlist
    assert cli.main(base + ["--playlist", "P", "--folders"]) == 1
    assert got == [] and "add --yes" in capsys.readouterr().out
    assert cli.main(base + ["--limit", "2"]) == 0 and len(got) == 2  # under the limit: no question
    assert cli.main(base + ["--playlist", "P", "--yes"]) == 0 and len(got) == 3


@pytest.mark.skipif(os.name != "nt", reason="the tray icon is Windows only")
def test_tray_double_click_toggles_the_window_once():
    import ctypes

    from musiclib import tray

    got = []
    t = tray.Tray(got.append)
    assert t.start()
    user32 = ctypes.WinDLL("user32")                          # private copy: argtypes must not leak
    send = user32.SendMessageW                               # synchronous: handled before it returns
    send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    send.restype = ctypes.c_ssize_t

    def mouse(*events):
        got.clear()
        for ev in events:
            send(t.hwnd, tray.WM_TRAY, 1, ev)
        return list(got)

    down, up, dbl = 0x0201, 0x0202, 0x0203                   # WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK
    try:
        assert mouse(down, up) == ["toggle_window"]
        assert mouse(down, up, dbl, up) == ["toggle_window"]  # what Windows sends for a double click
        assert mouse(down, up) == ["toggle_window"]            # and a click after it still works
    finally:
        t.stop()


def test_fpcalc_runs_without_a_console_window_and_its_output_is_read(monkeypatch):
    import subprocess

    calls = []
    answers = iter([(0, "DURATION=215.4\nFINGERPRINT=1,-2,3\n", ""), (1, "", "Error opening the input file"),
                    (0, "DURATION=3\n", "")])

    def fake_run(args, **kw):
        calls.append((args, kw))
        code, out, err = next(answers)
        return subprocess.CompletedProcess(args, code, out, err)

    monkeypatch.setattr(fingerprint.subprocess, "run", fake_run)
    assert fingerprint.compute("song.mp3", exe="fpcalc") == (215.4, [1, 0xFFFFFFFE, 3])
    args, kw = calls[0]
    assert args == ["fpcalc", "-raw", "-length", "120", "song.mp3"]
    assert kw["creationflags"] == fingerprint.NO_WINDOW       # no console window per file from the app
    if os.name == "nt":
        assert fingerprint.NO_WINDOW == subprocess.CREATE_NO_WINDOW
    with pytest.raises(RuntimeError, match="Error opening the input file"):
        fingerprint.compute("broken.mp3", exe="fpcalc")
    with pytest.raises(RuntimeError, match="no fingerprint"):
        fingerprint.compute("silent.mp3", exe="fpcalc")


def test_alt_and_a_menu_letter_opens_that_menu_but_altgr_still_types():
    from types import SimpleNamespace

    from musiclib import gui

    class Button:
        def __init__(self):
            self.underline = -1

        def configure(self, underline):
            self.underline = underline

    class Bar:
        def __init__(self):
            self.opened, self.close = [], None

        def open(self, button, keyboard=False, on_close=None):
            self.opened.append((button, keyboard, button.underline))
            self.close = on_close

    file_btn, player_btn = Button(), Button()
    app = SimpleNamespace(_menu_keys={"f": (file_btn, 0), "y": (player_btn, 3)}, _mnemonics_shown=False,
                          menubar=Bar())
    app._show_mnemonics = lambda on: gui.App._show_mnemonics(app, on)
    key = lambda keysym, state=0: gui.App._menu_key(app, SimpleNamespace(keysym=keysym, state=state))  # noqa: E731

    assert key("F") == "break"                            # Alt+Shift+F too
    assert app.menubar.opened == [(file_btn, True, 0)]    # opened as from the keyboard, letters underlined...
    assert file_btn.underline == 0 and player_btn.underline == 3
    app.menubar.close()                                   # ...until the menu closes
    assert file_btn.underline == player_btn.underline == -1 and not app._mnemonics_shown
    assert key("y") == "break" and app.menubar.opened[-1] == (player_btn, True, 3)
    assert key("q") is None and key("F4") is None         # other Alt keys go on to Windows (Alt+F4 closes)
    assert key("f", state=0x4) is None                    # Ctrl+Alt = AltGr: types a character
    assert len(app.menubar.opened) == 2


def _no_display(error):
    """Skip a window test where there is no display. CI's Linux jobs run under Xvfb and set MUSICLIB_REQUIRE_DISPLAY,
    so there a missing display fails instead of quietly skipping the menu and Playlists page tests."""
    message = f"no display ({str(error).splitlines()[0]})"
    if os.environ.get("MUSICLIB_REQUIRE_DISPLAY"):
        pytest.fail(message)
    pytest.skip(message)


@pytest.fixture
def tk_root(monkeypatch):
    """A Tk window for the menu tests, or a skip where there is no display. Tries a few times: under pytest's output
    capture, Tcl on Windows now and then fails to read its own startup files ("Can't find a usable init.tcl").
    An open menu closes when the app loses the keyboard; whether a test window gets it at all depends on the desktop,
    so here it does not (test_a_menu_closes_when_another_program_takes_the_keyboard checks that on its own)."""
    import tkinter as tk

    from musiclib import menus

    real_check = menus.OpenMenu._focus_check
    monkeypatch.setattr(menus.OpenMenu, "_focus_check", lambda self: None)
    monkeypatch.setattr(menus.OpenMenu, "real_focus_check", real_check, raising=False)
    for attempt in range(3):
        try:
            root = tk.Tk()
            break
        except tk.TclError as e:
            error = e
    else:
        _no_display(error)
    root.geometry("320x200+60+60")
    root.update()
    yield root
    root.destroy()


def _menu(root, p, log, **kw):
    import tkinter as tk

    from musiclib import menus

    shown, pick = tk.BooleanVar(root, value=True), tk.StringVar(root, value="dark")
    sub = menus.Menu(root, lambda: p)
    sub.add_command("Road trip", command=lambda: log.append("road trip"))
    m = menus.Menu(root, lambda: p, postcommand=lambda: log.append("filled"), **kw)
    m.add_command("Open", command=lambda: log.append("open"), accelerator="Ctrl+O")
    m.add_separator()
    m.add_command("(select songs first)", state="disabled")
    m.add_checkbutton("Show on Discord", variable=shown)
    m.add_radiobutton("Dark", variable=pick, value="dark")
    m.add_cascade("Add to playlist", menu=sub)
    return m, shown, pick


def test_menus_are_drawn_in_the_theme_colours(tk_root):
    from musiclib import theme

    log = []
    for name in ("dark", "light"):
        p = theme.apply(tk_root, name)
        m, shown, pick = _menu(tk_root, p, log)
        s = m.post(80, 80)
        tk_root.update()
        level = s.levels[0]
        assert level.win.overrideredirect()               # no window frame of Windows' own: the app draws it all
        assert level.win.cget("bg") == p["border"] and level.canvas.cget("bg") == p["surface"]
        mark, text = level.rows[0][1], level.rows[0][2]
        assert text.cget("text") == "Open" and text.cget("fg") == p["fg"] and text.cget("bg") == p["surface"]
        assert level.rows[1] is None                       # the separator
        assert level.rows[2][2].cget("fg") == p["fg2"]    # a disabled entry is dimmed
        assert level.rows[3][1].cget("text") == "✓" and level.rows[4][1].cget("text") == "•"
        assert level.rows[5][3].cget("text") == "›"       # a submenu
        accel = level.rows[0][4]
        assert accel.cget("text") == "Ctrl+O" and accel.cget("fg") == p["fg2"]  # its key, dimmed at the right
        s.hover(level, 0)
        assert text.cget("bg") == p["select"] and mark.cget("bg") == p["select"]
        s.close()
        assert not level.win.winfo_exists()
    assert log == ["filled", "filled"]                    # postcommand fills the menu on every opening


def test_menus_work_from_the_keyboard(tk_root):
    from types import SimpleNamespace

    from musiclib import theme

    p, log = theme.apply(tk_root, "dark"), []
    m, shown, pick = _menu(tk_root, p, log)
    s = m.post(80, 80, keyboard=True)
    tk_root.update()
    level = s.levels[0]
    assert level.active == 0                              # opened from a key: the first entry is lit
    s._move(1)
    assert level.active == 3                              # over the separator and the disabled entry
    s._move(-1)
    s._move(-1)
    assert level.active == 5                              # round to the last
    s._right()
    assert len(s.levels) == 2 and s.levels[1].active == 0  # Right opens the submenu
    s._left()
    assert len(s.levels) == 1 and level.active == 5        # Left closes only the submenu
    assert s._letter(SimpleNamespace(char="d", state=0)) == "break" and level.active == 4  # a letter jumps
    assert s._letter(SimpleNamespace(char="d", state=0x20000)) is None  # Alt + letter is for the menu bar
    s._move(1, start=True)
    assert level.active == 0                              # Home
    s._move(1)
    s._choose_active()
    assert s.closed and shown.get() is False              # choosing the check entry flips it
    s = m.post(80, 80, keyboard=True)
    tk_root.update()
    s._move(-1, start=True)
    s._right()
    s._choose_active()
    assert s.closed and log[-1] == "road trip"            # an entry of the submenu runs its command
    s = m.post(80, 80)
    tk_root.update()
    s._escape()
    assert s.closed


def test_closing_a_menu_gives_the_keyboard_back(tk_root):
    """The menu takes Tk's keyboard focus while open. Destroying it while it still had the focus left Tk sure that the
    whole app had lost it: every key after the first menu was dropped, typing included."""
    import tkinter as tk

    from musiclib import theme

    entry = tk.Entry(tk_root)
    entry.pack()
    tk_root.focus_force()
    entry.focus_set()
    tk_root.update()
    m, _, _ = _menu(tk_root, theme.apply(tk_root, "dark"), [])
    s = m.post(80, 80)
    tk_root.update()
    if tk_root.focus_get() is not s.keys:
        pytest.skip("this desktop gives the test window no keyboard focus")
    s.close()
    tk_root.update()
    assert tk_root.focus_get() is entry


def test_a_menu_closes_when_another_program_takes_the_keyboard(tk_root):
    import tkinter as tk

    from musiclib import theme

    closed = []
    m, _, _ = _menu(tk_root, theme.apply(tk_root, "dark"), [])
    s = m.post(80, 80)
    s.on_close = lambda: closed.append(True)
    tk_root.update()
    menu_win = s.levels[0].win
    menu_win.focus_get = lambda: s.keys                 # the keyboard on the menu: it stays open
    s.real_focus_check()
    assert not s.closed
    sub_entry = tk.Entry(menu_win)
    menu_win.focus_get = lambda: sub_entry              # on another part of the menu (a submenu): still open
    s.real_focus_check()
    assert not s.closed
    menu_win.focus_get = lambda: None                   # another program has it: the menu goes
    s.real_focus_check()
    assert s.closed and closed == [True]


def test_a_resting_pointer_does_not_pick_an_entry(tk_root):
    from musiclib import theme

    m, _, _ = _menu(tk_root, theme.apply(tk_root, "dark"), [])
    s = m.post(80, 80, keyboard=True)
    tk_root.update()
    level = s.levels[0]
    row = level.rows[3][2]
    s._still = (500, 500)                                 # where the pointer was when the menu opened
    level.win.winfo_pointerxy = lambda: (500, 500)
    level.win.winfo_containing = lambda x, y: row
    s.entered(level, 3)                                   # the menu opened under it: not a choice
    assert level.active == 0
    level.win.winfo_pointerxy = lambda: (501, 500)
    s.entered(level, 3)                                   # it moved: now it picks
    assert level.active == 3
    level.win.winfo_containing = lambda x, y: None
    s.entered(level, 5)                                   # <Enter> from a grab, pointer not on the entry
    assert level.active == 3
    s.close()


def test_menu_bar_opens_switches_and_closes_menus(tk_root):
    from tkinter import ttk
    from types import SimpleNamespace

    from musiclib import menus, theme

    p, log = theme.apply(tk_root, "dark"), []
    bar = menus.MenuBar()
    buttons = []
    for name in ("File", "View"):
        b = ttk.Menubutton(tk_root, text=name, style="Menubar.TMenubutton")
        b.pack(side="left")
        m = menus.Menu(tk_root, lambda: p)
        m.add_command(name + " entry", command=lambda n=name: log.append(n))
        bar.add(b, m)
        buttons.append(b)
    file_btn, view_btn = buttons
    tk_root.update()
    s = bar.open(file_btn)
    tk_root.update()
    assert bar.is_open() and file_btn.instate(["pressed"])
    assert s.levels[0].win.winfo_rooty() >= file_btn.winfo_rooty() + file_btn.winfo_height() - 1  # under its button
    s._right()                                            # Right on a plain entry: the next menu of the bar
    assert bar.current.button is view_btn and s.closed and not file_btn.instate(["pressed"])
    assert view_btn.instate(["pressed"]) and bar.current.levels[0].active == 0
    x, y = file_btn.winfo_rootx() + 3, file_btn.winfo_rooty() + 3
    assert bar.button_at(x, y) is file_btn
    root_win = bar.current.levels[0].win
    bar.current._press_outside(SimpleNamespace(widget=root_win, x_root=x, y_root=y))
    assert bar.current.button is file_btn                 # a click on another menu's name opens that one
    root_win = bar.current.levels[0].win
    bar.current._press_outside(SimpleNamespace(widget=root_win, x_root=5000, y_root=5000))
    assert not bar.is_open() and not file_btn.instate(["pressed"])  # a click anywhere else just closes
    bar.toggle(view_btn)
    bar.toggle(view_btn)
    assert not bar.is_open()                              # a click on the open menu's own name closes it
    assert log == []


def test_title_bar_and_menu_bar_take_the_theme_colours():
    import tkinter as tk
    from tkinter import ttk

    from musiclib import theme

    assert theme.colorref("#1c2b3a") == 0x3A2B1C          # Windows wants 0x00bbggrr
    assert theme.is_dark(theme.PALETTES["dark"]) and not theme.is_dark(theme.PALETTES["light"])
    try:
        root = tk.Tk()
    except tk.TclError as error:
        _no_display(error)
    try:
        root.withdraw()
        p = theme.apply(root, "dark")
        layout = str(ttk.Style(root).layout("Menubar.TMenubutton"))
        assert "label" in layout and "indicator" not in layout  # no drop-down arrow on every menu name
        took = theme.title_bar(root, p)
        assert root.state() == "withdrawn"                # colouring the bar does not show the window early
        if os.name != "nt":
            assert took is False
        elif sys.getwindowsversion().build >= 22000:      # Windows 11 takes caption colours; 10 only dark/light
            assert took is True
            assert theme.title_bar(root, theme.apply(root, "light")) is True
    finally:
        root.destroy()


def test_library_is_found_the_same_way_from_any_folder(tmp_path, monkeypatch):
    from musiclib import cli, db

    proj = tmp_path / "project"
    proj.mkdir()
    (proj / "pyproject.toml").write_text("")
    monkeypatch.setattr(db, "PROJECT_DIR", proj)
    monkeypatch.delenv("MUSICLIB_DB", raising=False)
    elsewhere = tmp_path / "elsewhere"                   # where a taskbar pin starts, say
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    assert db.default_path() == str(proj / "library.db")
    args = cli.parse_args(["download", str(tmp_path / "out")])
    assert args.db == str(proj / "library.db")
    assert args.failed_log == str((proj / "failed_downloads.json").resolve())  # kept with its library
    assert cli.parse_args(["download", "out", "--failed-log", "mine.json"]).failed_log == "mine.json"
    assert cli.main(["history"]) == 0
    assert (proj / "library.db").exists() and not (elsewhere / "library.db").exists()  # no new, empty library

    Library(elsewhere / "library.db").close()            # a folder with a library of its own keeps it
    assert db.default_path() == str((elsewhere / "library.db").resolve())
    monkeypatch.setenv("MUSICLIB_DB", "chosen.db")
    assert db.default_path() == "chosen.db"

    monkeypatch.setattr(db, "PROJECT_DIR", tmp_path / "site-packages")  # installed without the project folder
    monkeypatch.setenv("APPDATA", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert db.home_dir() == tmp_path / "data" / "musiclib"


def test_starting_musiclib_again_brings_up_the_open_window_instead_of_a_second_one(tmp_path, monkeypatch):
    from musiclib import gui, tray

    opened, asked, told = [], [], []

    class FakeApp:
        def __init__(self, db_path):
            opened.append(db_path)

        def mainloop(self):
            pass

    monkeypatch.setattr(gui, "App", FakeApp)
    claims, answers = iter([True, False, False]), iter([True, False])
    monkeypatch.setattr(tray, "first_instance", lambda path: next(claims))
    monkeypatch.setattr(tray, "show_running", lambda path: asked.append(path) or next(answers))
    monkeypatch.setattr(tray, "message_box", lambda text, title="musiclib": told.append(text))
    db = str(tmp_path / "library.db")
    gui.main(["--db", db])                               # first start: the window opens
    gui.main(["--db", db])                               # again: the open one is asked to show itself
    gui.main(["--db", db])                               # it does not answer: say so, still no second window
    assert opened == [db] and asked == [db, db]
    assert len(told) == 1 and db in told[0]


@pytest.mark.skipif(os.name != "nt", reason="single instance through a Windows mutex and the tray window")
def test_one_window_per_library_and_a_second_launch_shows_it(tmp_path):
    from musiclib import tray

    lib_a, lib_b = tmp_path / "a" / "library.db", tmp_path / "b" / "library.db"
    assert tray.first_instance(lib_a)
    assert not tray.first_instance(str(lib_a).upper())   # the same library, however the path is spelled
    assert tray.first_instance(lib_b)                     # another library may have a window of its own
    assert not tray.show_running(lib_a, wait=0.2)         # nobody answering yet
    got = []
    t = tray.Tray(got.append, key=tray.instance_key(lib_a))
    assert t.start()
    try:
        assert tray.show_running(lib_a, wait=1)
        deadline = time.time() + 3
        while not got and time.time() < deadline:
            time.sleep(0.02)
        assert got == ["show_window"]
    finally:
        t.stop()


@pytest.mark.skipif(os.name != "nt", reason="taskbar pinning is Windows only")
def test_window_tells_windows_how_to_pin_and_restart_musiclib(tmp_path):
    import tkinter as tk
    from pathlib import Path

    from musiclib import tray

    try:
        root = tk.Tk()
    except tk.TclError as error:
        _no_display(error)
    try:
        root.withdraw()
        db = tmp_path / "library.db"
        assert tray.enable_pinning(root, db)
        with tray.WindowProperties(int(root.wm_frame(), 16)) as props:
            command = props[tray.PID_RELAUNCH_COMMAND]
            assert props[tray.PID_ID] == tray.APP_ID
            assert props[tray.PID_RELAUNCH_NAME] == "Music Library"
            assert props[tray.PID_RELAUNCH_ICON] == f"{tray.ICON_PATH},0" and tray.ICON_PATH.is_file()
        assert f'"{tray.LAUNCHER}" --db "{db}"' in command   # the pin reopens this library, from any folder
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        if pythonw.is_file():
            assert command.startswith(f'"{pythonw}"')         # no console window behind the app
    finally:
        root.destroy()


def test_launcher_starts_the_app_from_any_folder(tmp_path):
    import subprocess

    from musiclib import tray

    out = subprocess.run([sys.executable, str(tray.LAUNCHER), "--help"], cwd=tmp_path, capture_output=True,
                         text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert "musiclib-gui" in out.stdout and "--db" in out.stdout


def _page_library(tmp_path):
    """Three playlists of each kind, with files, lengths and listens, for the Playlists page tests."""
    lib = Library(tmp_path / "page.db")
    day = 86400
    songs = [{"artist": "A", "title": f"Song {i}"} for i in range(6)]
    lib.add_playlist("Brazil Rock", songs[:4], url="https://open.spotify.com/playlist/x", source="Spotify", owner="ana")
    lib.add_playlist("Mix", songs[3:], url="https://www.youtube.com/playlist?list=y", source="YouTube", owner="bob")
    ids = [lib.track_id("A", f"Song {i}") for i in range(6)]
    lib.create_playlist("Road trip", ids[:2])
    lib.create_playlist("Empty")
    for i, tid in enumerate(ids):
        lib.conn.execute("UPDATE tracks SET duration=?, local_path=? WHERE id=?",
                         (200 + i, f"/music/{i}.mp3" if i % 2 == 0 else None, tid))
    lib.conn.commit()
    lib.record_play(ids[0], when=1_000_000)
    lib.record_play(ids[0], when=1_000_000 + 3 * day)
    lib.record_play(ids[4], when=1_000_000 + 9 * day)
    lib.save_smart("Unheard", "plays:0")
    lib.save_smart("Broken", "bogus:1")              # a query that no longer works
    return lib, ids


def test_each_playlist_is_summed_up_for_the_playlists_page(tmp_path):
    lib, ids = _page_library(tmp_path)
    rows = {r["name"]: r for r in lib.playlist_summaries()}
    assert list(rows) == ["Brazil Rock", "Empty", "Mix", "Road trip"]  # by name, any case
    br = rows["Brazil Rock"]
    assert (br["songs"], br["local"], br["seconds"], br["plays"]) == (4, 2, 200 + 201 + 202 + 203, 2)
    assert br["last_played"] == 1_000_000 + 3 * 86400 and br["owner"] == "ana" and br["source"] == "Spotify"
    empty = rows["Empty"]
    assert (empty["songs"], empty["local"], empty["seconds"], empty["plays"], empty["last_played"]) == (0, 0, 0, 0, None)
    assert rows["Mix"]["last_played"] == 1_000_000 + 9 * 86400  # Song 4 is in Mix, not in Brazil Rock


def test_playlists_page_data_filters_sorts_and_formats(tmp_path):
    from musiclib import playlist_page as pp

    lib, ids = _page_library(tmp_path)
    rows = pp.summaries(lib)
    by = {(r["kind"], r["name"]): r for r in rows}
    assert {k for k, _ in by} == {"mine", "imported", "smart"}
    assert by[("imported", "Mix")]["source"] == "YouTube" and by[("mine", "Road trip")]["source"] == "Mine"
    assert by[("mine", "Road trip")]["missing"] == 1             # Song 1 has no file
    unheard = by[("smart", "Unheard")]
    assert unheard["songs"] == 4 and unheard["plays"] == 0 and unheard["last_played"] is None  # Songs 1, 2, 3, 5
    assert by[("smart", "Broken")]["songs"] is None             # shown as "?", not an error dialog
    assert pp.key(unheard) == "smart:Unheard" and pp.key(by[("mine", "Road trip")]) == "list:Road trip"

    names = lambda **kw: sorted(r["name"] for r in rows if pp.matches(r, **kw))  # noqa: E731
    assert names(kind="mine") == ["Empty", "Road trip"]
    assert names(text="ana") == ["Brazil Rock"]                 # the owner counts
    assert names(text="youtube") == ["Mix"]                     # and the source
    assert names(text="ROAD tr", kind="all") == ["Road trip"]  # every word, any case
    assert names(text="road", kind="imported") == []

    order = lambda col, rev=False: [r["name"] for r in pp.sort_rows(rows, col, rev)]  # noqa: E731
    assert order("songs", rev=True)[:3] == ["Brazil Rock", "Unheard", "Mix"]  # 4, 4 (A to Z between them), 3
    assert order("songs")[:2] == ["Broken", "Empty"]          # no songs: also A to Z
    assert order("last", rev=True)[0] == "Mix" and order("name")[0] == "Brazil Rock"

    assert pp.fmt_length(0) == "" and pp.fmt_length(125) == "2:05" and pp.fmt_length(3 * 3600 + 7) == "3:00:07"
    now = time.mktime((2026, 12, 9, 15, 0, 0, 0, 0, -1))
    assert pp.fmt_last(None) == "never"
    assert pp.fmt_last(now - 3600, now) == "today" and pp.fmt_last(now - 86400, now) == "yesterday"
    assert pp.fmt_last(now - 10 * 86400, now) == "2026-11-29"
    br = by[("imported", "Brazil Rock")]
    assert pp.values(br, now)[:5] == ("Brazil Rock", 4, 2, "13:26", 2)
    line = pp.describe(br)
    assert line.startswith("Spotify playlist by ana") and "2 without a file" in line and br["url"] in line
    assert "query no longer works" in pp.describe(by[("smart", "Broken")])


def test_playlists_page_table(tk_root, tmp_path):
    import tkinter as tk
    from types import SimpleNamespace

    from musiclib import playlist_page as pp
    from musiclib import theme

    lib, ids = _page_library(tmp_path)
    done = []

    from musiclib import playlist_ops

    def rename(name):
        playlist_ops.rename_any_playlist(lib, name, name + " 2")
        return name + " 2"

    def delete(name):
        lib.delete_playlist(name)
        return True

    app = SimpleNamespace(lib=lib, p=theme.apply(tk_root, "dark"), status=tk.StringVar(tk_root),
                          detail=tk.StringVar(tk_root), rename_playlist=rename, delete_playlist=delete,
                          open_playlist_page_item=lambda r: done.append(("open", r["name"])),
                          new_playlist=lambda: lib.create_playlist("Fresh") and "Fresh")
    bar, body = tk.Frame(tk_root), tk.Frame(tk_root)
    bar.pack()
    body.pack()
    page = pp.PlaylistsPage(app, bar, body)
    page.bar.pack()
    page.frame.pack()
    page.refresh()
    tree = page.tree
    assert list(tree.get_children()) == ["list:Brazil Rock", "smart:Broken", "list:Empty", "list:Mix",
                                         "list:Road trip", "smart:Unheard"]
    assert app.status.get() == "6 playlist(s) shown | 2 yours, 2 imported, 2 smart"
    assert tree.heading("name", "text").endswith("▲")
    assert tree.item("smart:Broken", "values")[1] == "?" and "broken" in tree.item("smart:Broken", "tags")
    page.sort_by("songs")                                  # numbers: biggest first on the first click
    assert tree.get_children()[0] == "list:Brazil Rock" and tree.heading("songs", "text").endswith("▼")
    assert tree.heading("name", "text") == "Playlist"
    page.sort_by("songs")
    assert tree.get_children()[0] == "smart:Broken"        # then smallest first: "?" counts as none
    page.kind.set("mine")
    page.refresh()
    assert list(tree.get_children()) == ["list:Empty", "list:Road trip"]
    assert app.status.get().startswith("2 playlist(s) shown")
    page.kind.set("all")
    page.filter.set("brazil")                              # typing filters at once
    assert list(tree.get_children()) == ["list:Brazil Rock"]
    tree.selection_set("list:Brazil Rock")
    tree.update()
    assert app.detail.get().startswith("Spotify playlist by ana")
    page.open_selected()
    assert done == [("open", "Brazil Rock")]

    page.filter.set("")
    page.sort_by("name")
    tree.selection_set("list:Road trip")
    page.rename_selected()                                 # F2
    assert tree.selection() == ("list:Road trip 2",)       # the renamed one stays highlighted
    tree.selection_set("list:Empty")
    page.delete_selected()                                 # Del
    assert "list:Empty" not in tree.get_children()
    assert tree.selection() == ("list:Mix",)               # the next one takes its place, ready for the next key
    page.rename_selected()                                 # imported playlists can now be renamed too
    assert tree.selection() == ("list:Mix 2",)
    tree.selection_set("smart:Broken")
    page.delete_selected()                                 # smart ones are deleted in their own window
    assert "smart:Broken" in tree.get_children()
    tree.selection_set("list:Mix 2")
    page.delete_selected()                                 # Del deletes an imported one
    assert "list:Mix 2" not in tree.get_children()
    page.new_playlist()
    assert tree.selection() == ("list:Fresh",)


def test_playlists_page_reads_the_library_once_per_refresh_not_per_key(tk_root, tmp_path, monkeypatch):
    import tkinter as tk
    from types import SimpleNamespace

    from musiclib import playlist_page as pp
    from musiclib import theme

    lib, ids = _page_library(tmp_path)
    reads, real_tracks = [], lib.tracks
    monkeypatch.setattr(lib, "tracks", lambda *a, **kw: reads.append(1) or real_tracks(*a, **kw))
    rows = {r["name"]: r for r in pp.summaries(lib)}
    assert len(reads) == 1                                # one read for both smart playlists
    assert rows["Unheard"]["songs"] == 4 and rows["Broken"]["songs"] is None

    app = SimpleNamespace(lib=lib, p=theme.apply(tk_root, "dark"), status=tk.StringVar(tk_root),
                          detail=tk.StringVar(tk_root))
    page = pp.PlaylistsPage(app, tk.Frame(tk_root), tk.Frame(tk_root))
    page.refresh()
    reads.clear()
    for text in ("r", "ro", "roa", "road"):              # typing in the filter
        page.filter.set(text)
    page.kind.set("mine")
    page.redraw()                                         # what the Show buttons do
    page.sort_by("songs")
    assert reads == [] and list(page.tree.get_children()) == ["list:Road trip"]
    lib.create_playlist("Road works")
    page.refresh()                                        # the app's refresh reads it again
    assert len(reads) == 1 and set(page.tree.get_children()) == {"list:Road trip", "list:Road works"}


# ---- the real desktop app ----------------------------------------------------------------------------------------
def _long_mp3(path, seconds=31):
    """Silent MPEG frames lasting `seconds`: long enough that a song is still playing when a test looks."""
    path.write_bytes((bytes([0xFF, 0xFB, 0x90, 0x00]) + bytes(413)) * int(seconds * 44100 / 1152 + 1))


class _NoTray:
    running = False

    def __init__(self, *a, **kw):
        pass

    def start(self, timeout=3.0):
        pass

    stop = set_tooltip = notify = lambda self, *a: None


@pytest.fixture
def make_app(monkeypatch):
    """Start the real desktop app on a library: make_app(db_path). No tray icon, global hotkeys or Discord; sound goes
    to SDL's silent driver; the screen is 1920x1080. Every app made is closed at the end."""
    import tkinter as tk

    from musiclib import gui, tray
    from musiclib.ui import placement

    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    monkeypatch.setattr(tray, "Tray", _NoTray)
    # one 1920x1080 screen, whatever this machine has (CI's virtual display is 640x480)
    monkeypatch.setattr(placement, "work_area_at", lambda root, x, y: (0, 0, 1920, 1040))
    apps = []

    def make(db):
        lib = Library(db)
        lib.set_settings({"global_hotkeys": "0", "close_to_tray": "0"})
        lib.close()
        for attempt in range(3):  # see tk_root: Tcl on Windows sometimes fails to start under pytest's capture
            try:
                app = gui.App(str(db))
                break
            except tk.TclError as e:
                error = e
        else:
            _no_display(error)
        apps.append(app)
        try:  # keys and clicks meant for another window (someone using this PC during the tests) must not play songs
            app.attributes("-disabled", True)
        except tk.TclError:
            pass  # Windows only; CI's Linux display has no one typing
        app.update()
        return app

    yield make
    for app in apps:
        try:
            app._close()
        except tk.TclError:
            pass  # closed by the test


def _wait(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.update()
        time.sleep(0.01)


def test_search_ignores_accents_and_word_order_everywhere(tmp_path, make_app):
    from musiclib import playlist_page
    from musiclib.normalize import fold, has_words, search_words

    assert fold("Legião Urbana – Índios") == "legiao urbana – indios" and fold("ABC") == "abc"
    assert has_words(fold("Legião Urbana - Tempo Perdido"), search_words("  TEMPO legiao "))
    assert not has_words(fold("Legião Urbana - Tempo Perdido"), search_words("legiao faroeste"))
    db = tmp_path / "lib.db"
    lib = Library(db)
    tempo = lib.upsert_track("Legião Urbana", "Tempo Perdido")
    lib.upsert_track("Legião Urbana", "Índios")
    epitafio = lib.upsert_track("Titãs", "Epitáfio")
    rock = lib.upsert_playlist("Rock Brasil", source="Spotify", owner="Caetano")
    lib.link(rock, tempo)
    lib.link(rock, epitafio)
    lib.conn.commit()
    lib.close()
    app = make_app(db)
    titles = lambda: sorted(r["title"] for r in app._shown)  # noqa: E731
    assert titles() == ["Epitáfio", "Tempo Perdido", "Índios"]

    calls = []
    real_refresh = app.refresh
    app.refresh = lambda typed=False: (calls.append(typed), real_refresh(typed=typed))
    for text in ("t", "ti", "tit", "titas"):  # typing: the list waits for a pause
        app.search.set(text)
        app._search_soon()
    assert calls == [] and len(app._shown) == 3
    _wait(app, 0.5)
    assert calls == [True] and titles() == ["Epitáfio"]
    app._search_soon()  # a key that changes nothing (an arrow) searches nothing
    _wait(app, 0.3)
    assert calls == [True]

    for text, want in (("tempo legiao", ["Tempo Perdido"]),           # any order, no accents
                       ("INDIOS", ["Índios"]),
                       ("brasil caetano", ["Epitáfio", "Tempo Perdido"]),  # the playlist and its owner count too
                       ("legiao epitafio", [])):
        app.search.set(text)
        app._search_now()  # Enter: at once
        assert titles() == want, text
    app.pl_filter.set("brasil ROCK")  # the Playlists tab's filter
    assert app._pl_names == ["Rock Brasil"]
    app.pl_filter.set("caetano")
    assert app._pl_names == ["Rock Brasil"]
    summary = {"name": "Rock Brasil", "owner": "Caetano", "source": "Spotify", "kind": "imported"}
    assert playlist_page.matches(summary, "brasil rock") and not playlist_page.matches(summary, "rock pop")


def test_your_own_playlists_are_yours_in_the_owner_filter_dashboard_and_cli(tmp_path, make_app, capsys):
    from musiclib import cli
    from musiclib.ui.common import YOURS

    db = tmp_path / "lib.db"
    lib = Library(db)
    a, b, c = (lib.upsert_track("A", t) for t in ("One", "Two", "Three"))
    lib.create_playlist("Mine", [a])
    lib.link(lib.upsert_playlist("Theirs", source="Spotify", owner="Ana"), b)
    lib.link(lib.upsert_playlist("Old", source="Spotify"), c)  # imported before owners were read: no owner
    lib.conn.commit()
    owners = {o: (pl, tr) for o, pl, tr in stats.compute(lib)["owners"]}
    assert owners == {"(yours)": (1, 1), "Ana": (1, 1), "(unknown)": (1, 1)}
    lib.close()
    assert cli.main(["--db", str(db), "playlists"]) in (None, 0)
    out = capsys.readouterr().out
    assert "Mine  [yours]" in out and "Theirs  [Spotify]" in out
    app = make_app(db)
    assert list(app.owner_box["values"]) == ["(all)", YOURS, "(unknown)", "Ana"]
    app.owner.set(YOURS)
    app._owner_changed()
    assert list(app.pl_box["values"]) == ["(all)", "Mine"] and [r["title"] for r in app._shown] == ["One"]
    online = next(m for btn, m in app.menubar.entries if btn.cget("text") == "Online")
    assert {"Open song in Spotify / YouTube", "Open playlist in Spotify / YouTube"} <= set(online.labels())


def test_a_restored_queue_leaves_out_songs_that_are_gone_and_waits_for_play(monkeypatch):
    from musiclib import player as audio

    rows = {i: {"id": i, "local_path": f"/music/{i}.mp3", "duration": 100, "title": str(i), "artist": ""}
            for i in (1, 2, 4, 5)}  # song 3 was deleted since
    p = audio.Player()
    row = p.restore({"queue": [1, 2, 3, 4], "order": [3, 1, 0, 2], "index": 1, "extra": None, "up_next": [5, 3],
                     "pos": 42.5, "counted": True}, rows)
    assert row["id"] == 2 and p.current is row and p.paused and p.position() == 42.5
    assert [r["id"] for r in p.queue] == [1, 2, 4] and p._order == [2, 1, 0]  # same shuffled order, without song 3
    assert [r["id"] for r in p.up_next] == [5]
    assert p.seek(10) and p.position() == 10 and not p._ready  # moves the cue; nothing is loaded yet
    started = []
    monkeypatch.setattr(p, "_start", lambda r, start=0.0: started.append((r["id"], start)) or True)
    p.toggle()
    assert started == [(2, 10.0)]
    assert p._counted  # the listen counted last time is not counted again
    snap = audio.Player()
    assert snap.restore({"queue": "garbage", "index": 7}, rows) is None and snap.queue == []


def test_the_app_carries_on_where_it_left_off(tmp_path, make_app):
    db = tmp_path / "lib.db"
    lib = Library(db)
    ids = []
    for n in range(4):
        f = tmp_path / f"song{n}.mp3"
        _long_mp3(f)
        ids.append(lib.upsert_track(f"Artist {n}", f"Song {n}", local_path=str(f), duration=31))
    lib.create_playlist("Mix", ids)
    lib.close()

    app = make_app(db)
    assert app.player.current is None and app.shuffle_var.get() is False and app.player.repeat == "off"
    app.playlist.set("Mix")
    app.refresh()
    app.shuffle_var.set(True)
    app.player.set_shuffle(True)
    app._cycle_repeat()
    app.player.set_queue(app._shown, 1)
    app.player.seek(12.0)
    app.player.add_last([app._shown[3]])
    app.geometry("1010x660+60+40")  # fits CI's 1024x768 screens: Windows keeps a window no wider than the screen
    app.update()
    geometry = app.geometry()
    order = list(app.player._order)

    app.busy = True  # a background task is writing to the library: the half-minute save waits
    app._save_session()
    assert Library(db).get_setting("session") is None
    app.busy = False
    app._save_session()
    saved = json.loads(Library(db).get_setting("session"))  # saved while playing: a power cut loses little
    assert saved["index"] == 1 and saved["up_next"] == [ids[3]] and 12 <= saved["pos"] < 16
    app.player.pause()  # so the spot it is closed at stays put for the checks below
    pos = app.player.position()
    app._close()

    app = make_app(db)
    p = app.player
    assert p.current["title"] == "Song 1" and p.paused and abs(p.position() - pos) < 0.2
    assert [r["title"] for r in p.up_next] == ["Song 3"] and p._order == order
    assert app.shuffle_var.get() is True and p.repeat == "all" and app.repeat_text.get() == "Repeat: all"
    assert app.playlist.get() == "Mix" and app.geometry() == geometry == "1010x660+60+40"
    assert app.now_title.get() == "Song 1" and app.play_btn.cget("text") == "▶"
    app.toggle_play()  # Play carries on from where it was
    assert not p.paused and p._ready and pos - 0.2 < p.position() < pos + 3 and app.play_btn.cget("text") == "⏸"
    app._close()

    lib = Library(db)
    lib.conn.execute("UPDATE tracks SET local_path=NULL WHERE title='Song 3'")  # its file went away
    lib.conn.commit()
    lib.close()
    app = make_app(db)
    assert app.player.current["title"] == "Song 1" and app.player.up_next == []
    app._close()
    lib = Library(db)
    lib.set_setting("session", "{not json")
    lib.close()
    app = make_app(db)
    assert app.player.current is None and "Could not put back the last queue" in app.status.get()


def test_the_window_opens_where_it_was_but_never_off_screen():
    from musiclib.ui.placement import fit_geometry

    def screen(x, y):  # one 1920x1080 monitor with a 40 px taskbar
        return (0, 0, 1920, 1040) if 0 <= x < 1920 and 0 <= y < 1080 else None

    assert fit_geometry("1100x700+60+40", screen) == "1100x700+60+40"
    assert fit_geometry("1100x700+3000+40", screen) == "1100x700"            # its monitor is gone: size only
    assert fit_geometry("1100x700+1000+500", screen) == "1100x700+804+300"   # partly off: moved back in
    assert fit_geometry("2500x1400+0+0", screen) == "1904x1000+0+0"          # bigger than this screen: shrunk
    assert fit_geometry("400x300+10+10", screen) == "1000x640+10+10"         # never under the minimum size
    assert fit_geometry("1100x700+-8+-8", screen) == "1100x700+0+0"
    assert fit_geometry(None, screen) is None and fit_geometry("zoomed", screen) is None


def test_each_part_of_the_window_has_its_own_method_names():
    """gui.App is put together from mixins (musiclib/ui/); a method defined in two of them, or one that hides a Tk
    method, would silently replace the other."""
    import tkinter as tk

    from musiclib import gui

    parts = [c for c in gui.App.__mro__ if c.__module__.startswith("musiclib.")]
    assert len(parts) == 11
    seen = {}
    for cls in parts:
        for name in vars(cls):
            if name.startswith("__"):
                continue
            assert name not in seen, f"{name} is in both {seen[name]} and {cls.__name__}"
            assert not hasattr(tk.Tk, name), f"{cls.__name__}.{name} hides Tk's"
            seen[name] = cls.__name__


# ---- files deleted outside musiclib, and retrying failed downloads ------------------------------------------------
def _on_a_missing_drive():
    """A path on a drive (or disk) that is not connected here."""
    if os.name == "nt":
        letter = next(c for c in "ZYXWVUTSRQPONMLKJIHG" if not os.path.exists(f"{c}:\\"))
        return f"{letter}:\\Music\\A - Away.mp3"
    return "/mnt/musiclib-no-such-disk/A - Away.mp3"


def _writing_download(got):
    """A stand-in for download_track that writes the file, as the real one does."""
    def fake(row, dest, **kw):
        got.append(row["title"])
        (dest / f"{row['title']}.mp3").write_bytes(b"x")
        return str(dest / f"{row['title']}.mp3")
    return fake


def test_a_deleted_file_makes_its_song_missing_but_an_unplugged_drive_does_not(tmp_path, monkeypatch):
    l = lib()
    l.add_playlist("P", [{"artist": "A", "title": t} for t in ("Kept", "Deleted", "Away", "Never")])
    (tmp_path / "kept.mp3").write_bytes(b"x")
    set_cols(l, "Kept", local_path=str(tmp_path / "kept.mp3"))
    set_cols(l, "Deleted", local_path=str(tmp_path / "deleted.mp3"))  # downloaded, then deleted in Explorer
    set_cols(l, "Away", local_path=_on_a_missing_drive())              # on an external disk that is unplugged
    assert sorted(r["title"] for r in l.tracks() if download.is_missing(r)) == ["Deleted", "Never"]
    assert sorted(r["title"] for r in download.plan_playlists(l, ["P"])["P"]) == ["Deleted", "Never"]
    got = []
    monkeypatch.setattr(download, "download_track", _writing_download(got))
    download.download_missing(l, tmp_path / "out", playlist="P", progress=lambda m: None)
    assert sorted(got) == ["Deleted", "Never"]                         # downloaded again, into its new file
    local = {r["title"]: r["local_path"] for r in l.tracks()}
    assert local["Deleted"] == str(tmp_path / "out" / "Deleted.mp3")

    (tmp_path / "out" / "Deleted.mp3").unlink()
    assert files.gone_files(files.local_paths(l)) == {l.track_id("A", "Deleted"): local["Deleted"]}
    assert files.prune_missing_files(l) == 1                           # Library > Forget deleted files
    local = {r["title"]: r["local_path"] for r in l.tracks()}
    assert local["Deleted"] is None and local["Away"] == _on_a_missing_drive() and local["Kept"]


def test_retry_failed_retries_only_the_songs_chosen_and_drops_entries_no_longer_needed(tmp_path, monkeypatch):
    l = lib()
    l.add_playlist("Mine", [{"artist": "A", "title": "Here"}])
    l.add_playlist("Other", [{"artist": "B", "title": "There"}, {"artist": "C", "title": "Done"}])
    (tmp_path / "done.mp3").write_bytes(b"x")
    set_cols(l, "Done", local_path=str(tmp_path / "done.mp3"))
    log = tmp_path / "failed.json"
    log.write_text(json.dumps([
        {"artist": "A", "title": "Here", "error": "ERROR: unable to download video data: HTTP Error 403: Forbidden"},
        {"artist": "B", "title": "There", "error": "no convincing YouTube match (use --loose to take the first ...)"},
        {"artist": "B", "title": "There", "error": "logged twice"},
        {"artist": "C", "title": "Done", "error": "it has a file now"},
        {"artist": "Z", "title": "No longer in the library", "error": "x"}]), encoding="utf-8")
    todo, stale = download.failed_rows(l, log)
    assert [r["title"] for r, _ in todo] == ["Here", "There"] and len(stale) == 2
    assert download.failure_reason(todo[0][1]["error"]).startswith("YouTube refused the download (403)")
    assert download.failure_reason(todo[1][1]["error"]) == "no YouTube video matched well enough"
    assert download.failure_reason("something new") == "something new" and download.failure_reason(None) == "unknown"
    got = []
    monkeypatch.setattr(download, "download_track", _writing_download(got))
    here = todo[0][0]["id"]
    assert download.retry_failed(l, tmp_path / "out", log, progress=lambda m: None, only={here}) == (1, [], 2)
    assert got == ["Here"]
    assert [e["title"] for e in download.load_failed(log)] == ["There", "There"]  # not chosen: still listed


def _wait_until(app, ok, seconds=3.0):
    """Let the app run until ok() holds (True), or `seconds` pass (False)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.update()
        if ok():
            return True
        time.sleep(0.01)
    return False


def test_the_app_notices_files_deleted_while_it_runs(tmp_path, make_app):
    db = tmp_path / "lib.db"
    lib = Library(db)
    for n in range(2):
        _mp3(tmp_path / f"s{n}.mp3")
        lib.upsert_track("A", f"S{n}", local_path=str(tmp_path / f"s{n}.mp3"))
    lib.conn.commit()
    lib.close()
    app = make_app(db)
    local = lambda: {r["title"]: r["local_path"] for r in app.lib.tracks()}  # noqa: E731

    app._files_checked_at = 0.0
    app._check_files_soon()                    # a look is under way (at start the app looks too)...
    assert app._files_checking
    (tmp_path / "s1.mp3").unlink()             # ...when a file is deleted in Explorer
    app._files_checked_at = 0.0
    app._check_files_soon()                    # coming back to the window asks again: done after the first look
    assert _wait_until(app, lambda: local()["S1"] is None) and local()["S0"]
    _wait_until(app, lambda: not app._files_checking)
    assert "1 song(s) lost their file" in app.status.get()
    app.show.set("missing")
    app.refresh()
    assert [r["title"] for r in app._shown] == ["S1"]

    (tmp_path / "s0.mp3").unlink()
    app._check_files_soon()                    # looked a moment ago: not again yet
    _wait(app, 0.3)
    assert local()["S0"]
    app._unplayable(app.lib.tracks()[0], "file not found")  # but a song that can't be played looks at once
    assert _wait_until(app, lambda: local()["S0"] is None)


def test_retry_failed_in_the_app_starts_with_the_shown_playlists_songs(tmp_path, make_app):
    db = tmp_path / "lib.db"
    lib = Library(db)
    lib.add_playlist("Mine", [{"artist": "A", "title": "Here"}])
    lib.add_playlist("Other", [{"artist": "B", "title": "There"}])
    lib.close()
    (tmp_path / "failed_downloads.json").write_text(json.dumps([
        {"artist": "A", "title": "Here", "error": "HTTP Error 403: Forbidden"},
        {"artist": "B", "title": "There", "error": "Private video"}]), encoding="utf-8")
    app = make_app(db)
    asked = {}
    real_choose = app.choose_tracks
    app.choose_tracks = lambda rows, pre, **kw: asked.update(rows=rows, pre=list(pre), **kw)  # cancel
    app.playlist.set("Other")
    app.refresh()
    app.retry_failed()
    there = app.lib.track_id("B", "There")
    assert [r["title"] for r in asked["rows"]] == ["Here", "There"] and asked["pre"] == [there] and asked["exact"]
    assert "1 of them are in 'Other'" in asked["header"]
    (_, where, _), (_, why, _) = asked["extra"]
    assert where[there] == "Other" and why[there] == "private video"

    lib = Library(db)
    lib.create_playlist("Empty")
    lib.close()
    app.refresh_playlists()
    app.playlist.set("Empty")
    app.retry_failed()
    assert asked["pre"] == [] and "None of them is in 'Empty'" in asked["header"]

    seen = {}

    def press_ok():  # the real dialog: only the preselected song is ticked, with its playlist and reason shown
        tree = app._last_chooser.choose["tree"]
        seen["values"] = [list(tree.item(i, "values")) for i in tree.get_children()]
        seen["selected"] = tree.selection()
        app._last_chooser.choose["ok"]()

    app.after(300, press_ok)
    chosen = real_choose(asked["rows"], [there], exact=True, extra=asked["extra"])
    assert [r["title"] for r in chosen] == ["There"] and seen["selected"] == (str(there),)
    assert seen["values"][1] == ["B", "There", "Other", "private video"]


def _row(lib, tid):
    return lib.conn.execute("SELECT * FROM tracks WHERE id=?", (tid,)).fetchone()


def _texts(widget):
    """The text of every label and button in a window."""
    out = []
    for w in widget.winfo_children():
        try:
            out.append(str(w.cget("text")))
        except Exception:
            pass
        out += _texts(w)
    return out


def test_the_app_deletes_imported_playlists_and_songs_files_to_the_bin(tmp_path, make_app, monkeypatch):
    from tkinter import messagebox

    db = tmp_path / "lib.db"
    lib = Library(db)
    lib.add_playlist("Mirror", [{"artist": "A", "title": t} for t in ("One", "Two", "Three", "Four")],
                     source="Spotify", url="https://open.spotify.com/playlist/x")
    ids = {t: lib.track_id("A", t) for t in ("One", "Two", "Three", "Four")}
    for t in ("One", "Two", "Four"):                       # Three has no file
        _long_mp3(tmp_path / f"{t}.mp3")
        lib.conn.execute("UPDATE tracks SET local_path=? WHERE id=?", (str(tmp_path / f"{t}.mp3"), ids[t]))
    lib.create_playlist("Mine", [ids["Two"]])
    lib.conn.commit()
    lib.close()
    app = make_app(db)

    def to_bin(paths):  # a stand-in for the Recycle Bin that, like it, cannot take a file some program has open
        for p in paths:
            try:
                os.remove(p)
            except OSError:
                pass

    monkeypatch.setattr(files, "_to_bin", to_bin)
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **kw: True)
    warned = []
    monkeypatch.setattr(messagebox, "showwarning", lambda *a, **kw: warned.append(a))
    local = lambda t: _row(app.lib, ids[t])["local_path"]  # noqa: E731

    one = _row(app.lib, ids["One"])
    app.player.set_queue([one], 0)                         # it is playing: the player lets go of it first
    app.delete_song_files([one, _row(app.lib, ids["Three"])])
    assert _wait_until(app, lambda: not app.busy) and app.player.current is None
    assert not (tmp_path / "One.mp3").exists() and local("One") is None and not warned
    assert "moved 1 file(s) to the" in app.status.get()

    seen = {}

    def answer():  # the real dialog: an imported playlist; the box for the files only it has
        win = app._last_ask
        seen["texts"] = " ".join(_texts(win))
        win.ask["files"].set(True)
        win.ask["delete"]()

    app.after(300, answer)
    assert app.delete_playlist("Mirror") is True
    assert "It was imported" in seen["texts"] and "files of the 1 song(s) no other" in seen["texts"]  # Four
    assert "1 song(s) are in another playlist too" in seen["texts"]                        # Two, in Mine
    assert _wait_until(app, lambda: not app.busy)
    assert app.lib.playlist_id("Mirror") is None and app.lib.stats()["tracks"] == 4
    assert not (tmp_path / "Four.mp3").exists() and local("Four") is None
    assert (tmp_path / "Two.mp3").exists() and local("Two")
    assert app.status.get().startswith("Deleted the playlist 'Mirror'; moved 1 file(s)")

    app.after(300, lambda: app._last_ask.destroy())        # closing the dialog keeps the playlist
    assert app.delete_playlist("Mine") is False and app.lib.playlist_id("Mine")
    app.busy = True                                        # a task may be using it: wait for it
    monkeypatch.setattr(messagebox, "showinfo", lambda *a, **kw: warned.append(a))
    assert app.delete_playlist("Mine") is False and "Wait for the task" in warned[-1][1]
    app.busy = False


# --- the song list draws only the rows on screen ------------------------------------------------------------------
def test_the_song_table_holds_any_number_of_rows_but_draws_only_those_on_screen(tk_root):
    from types import SimpleNamespace
    from tkinter import ttk

    from musiclib.ui.song_table import SongTable

    tk_root.geometry("420x320")
    table = SongTable(tk_root, columns=("n", "name"), show="headings")
    table.pack(fill="both", expand=True)
    scrolled = []
    table.set_scroll_command(lambda *f: scrolled.append(tuple(float(x) for x in f)))
    selects = []
    table.bind("<<TreeviewSelect>>", lambda e: selects.append(table.selection()))
    made = []

    def values_of(i):
        made.append(i)
        return (i, f"song {i}")

    ids = [str(i) for i in range(100_000)]
    table.set_rows(ids, values_of)
    _wait_for(tk_root, lambda: table._row_h)              # the real row height, once it is on screen
    assert ttk.Treeview.identify_region(table, 5, table._head_h - 2) == "heading"  # measured below the headings
    assert table._head_h + table._fit * table._row_h <= table.winfo_height()     # every row it counts is whole
    slots = ttk.Treeview.get_children(table)
    assert len(table.get_children()) == 100_000 and 3 <= len(slots) <= table._fit + 1 < 40
    assert len(set(made)) <= 21                           # only rows on screen were made (20 before it knew)
    assert table.identify_row(table.bbox("0")[1] + 2) == "0" and table.bbox("500") == ""
    assert scrolled[-1][0] == 0.0 and scrolled[-1][1] < 0.001

    table.yview_moveto(0.5)                               # the scrollbar dragged halfway
    top = table.yview()[0]
    assert abs(top - 0.5) < 0.001 and table.identify_row(table.bbox(str(table._top))[1] + 2) == str(table._top)
    table.see("99999")
    assert table.yview()[1] == 1.0 and table.bbox("99999")
    table._wheel(SimpleNamespace(delta=120))              # one notch up: three rows
    assert table._top == 100_000 - table._fit - 3

    def click(iid, how="one"):
        table.see(iid)
        x, y, w, h = table.bbox(iid)
        return table._click(SimpleNamespace(x=x + 5, y=y + h // 2), how)

    assert click("10") == "break" and table.selection() == ("10",)
    click("14", "range")                                  # Shift+click
    assert table.selection() == ("10", "11", "12", "13", "14")
    click("12", "toggle")                                 # Ctrl+click
    assert table.selection() == ("10", "11", "13", "14")
    table._key(1)                                         # Down from the last click
    assert table.selection() == ("13",) and table.focus() == "13"
    table._key("last", extend=True)                       # Shift+End: from 13 to the end
    assert len(table.selection()) == 100_000 - 13 and table.yview()[1] == 1.0
    table._key("first")
    assert table.selection() == ("0",) and table.yview()[0] == 0.0
    table._select_all()                                   # Ctrl+A
    assert table.selection() == tuple(ids)
    tk_root.update()
    assert selects and selects[-1] == tuple(ids)          # <<TreeviewSelect>> as the Treeview's own selection sends

    table.selection_set("3")
    table.mark("3")                                       # the song playing: its own colours, also when selected
    tk_root.update()
    tag_of = {table.identify_row(ttk.Treeview.bbox(table, s)[1] + 2): ttk.Treeview.item(table, s, "tags")[0]
              for s in ttk.Treeview.get_children(table) if ttk.Treeview.bbox(table, s)}  # the extra one may be hidden
    assert tag_of["3"] == "sel_playing" and tag_of["4"] == "even" and tag_of["5"] == "odd"
    table.set("4", "name", "renamed")
    assert table.set("4", "name") == "renamed" and table.set("4") == {"n": 4, "name": "renamed"}
    table.set_rows(["3", "x", "4"], lambda i: (i, "again"))  # rows still there stay selected
    assert table.selection() == ("3",) and table.get_children() == ("3", "x", "4") and table.index("x") == 1
    assert table.next("x") == "4" and table.next("4") == "" and not table.exists("5")
    assert len(ttk.Treeview.get_children(table)) == 3 and table.yview() == (0.0, 1.0)


def _wait_for(root, ok, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not ok():
        root.update()
        time.sleep(0.01)
    assert ok()


def test_the_song_list_shows_every_song_of_a_big_library(tmp_path, make_app, monkeypatch):
    from tkinter import ttk

    db = tmp_path / "lib.db"
    lib = Library(db)
    for n in range(5000):                                 # more than the 3000 the list used to stop at
        lib.upsert_track(f"Artist {n % 97:02d}", f"Song {n:04d}")
    lib.conn.commit()
    lib.close()
    app = make_app(db)
    assert len(app._shown) == 5000 and len(app.tree.get_children()) == 5000
    assert app.status.get().startswith("5000 shown | 5000 tracks")
    assert len(ttk.Treeview.get_children(app.tree)) < 60  # the Treeview itself holds only what is on screen

    reads = []
    real_tracks = app.lib.tracks
    monkeypatch.setattr(app.lib, "tracks", lambda *a, **kw: (reads.append(1), real_tracks(*a, **kw))[1])
    app._sort_by("title")                                 # another order: the songs are not read again
    assert reads == [] and [r["title"] for r in app._shown[:2]] == ["Song 0000", "Song 0001"]
    app._sort_by("title")
    assert app._shown[0]["title"] == "Song 4999" and app.tree.get_children()[0] == str(app._shown[0]["id"])
    app.search.set("song 4321")
    app.refresh(typed=True)
    assert reads == [] and [r["title"] for r in app._shown] == ["Song 4321"]
    app.search.set("")
    app.refresh(typed=True)

    app.tree.selection_set(app.tree.get_children())       # all 5000 selected: read in list order
    rows = app._selected_rows()
    assert len(rows) == 5000 and [r["id"] for r in rows] == [r["id"] for r in app._shown]
    last = app._shown[-1]
    app._mark_playing(last)                               # the playing song comes into view, marked
    assert app._playing_iid == str(last["id"]) and app.tree.bbox(str(last["id"]))
    assert _wait_until(app, lambda: len(app._hay) == 5000)  # the search texts are made while the app is idle
