from musiclib import dedupe, files, importers, pick
from musiclib.db import Library
from musiclib.normalize import norm, track_key
import json


def lib():
    return Library(":memory:")


def test_norm_strips_noise_and_accents():
    assert norm("Héllo (Official Video)") == "hello"
    assert track_key("AC/DC", "Back In Black") == track_key("ac dc", "back in black")


def test_add_playlist_merges_by_key_and_keeps_both_urls():
    l = lib()
    l.add_playlist("A", [{"artist": "X", "title": "Song", "url": "https://open.spotify.com/track/1"}])
    l.add_playlist("B", [{"artist": "x", "title": "Song (Official Audio)", "url": "https://youtu.be/abc"}])
    assert l.stats()["tracks"] == 1 and l.stats()["playlists"] == 2
    t = l.tracks()[0]
    assert t["spotify_url"] and t["youtube_url"]


def test_fuzzy_dedupe_merge_keeps_links_and_local(tmp_path):
    l = lib()
    l.add_playlist("A", [{"artist": "Daft Punk", "title": "One More Time"}])
    l.add_playlist("B", [{"artist": "Daft Punk", "title": "One More Tyme"}])
    with l.tx():
        l.conn.execute("UPDATE tracks SET local_path='f.mp3' WHERE title='One More Tyme'")
    groups = dedupe.find_duplicates(l)
    assert len(groups) == 1
    assert dedupe.merge_duplicates(l, groups) == 1
    assert l.stats()["tracks"] == 1
    t = l.tracks()[0]
    assert t["local_path"] == "f.mp3"
    assert len(l.tracks(playlist="A")) == 1 and len(l.tracks(playlist="B")) == 1


def test_dedupe_does_not_merge_different_numbers():
    l = lib()
    l.add_playlist("A", [{"artist": "Band", "title": "Song Part 1"}, {"artist": "Band", "title": "Song Part 2"}])
    assert dedupe.find_duplicates(l) == []


def test_scan_matches_files_and_missing(tmp_path):
    l = lib()
    l.add_playlist("A", [{"artist": "Foo", "title": "Bar"}, {"artist": "Foo", "title": "Baz"}])
    (tmp_path / "Foo - Bar.mp3").write_bytes(b"x")
    (tmp_path / "Other - Thing.mp3").write_bytes(b"x")
    s = files.scan_folder(l, tmp_path)
    assert s["matched"] == 1 and s["orphans"] == 1
    assert [r["title"] for r in l.tracks(playlist="A", local=False)] == ["Baz"]
    (tmp_path / "Foo - Bar.mp3").unlink()
    assert files.prune_missing_files(l) == 1


def test_import_legacy_both_shapes(tmp_path):
    l = lib()
    p1 = tmp_path / "pl.json"
    p1.write_text(json.dumps({"Mix": {"url": "u", "source": "Spotify",
                  "songs": [{"artist": "A", "title": "T", "url": "https://open.spotify.com/track/9"}]}}))
    p2 = tmp_path / "ml.json"
    p2.write_text(json.dumps([{"artist": "A", "title": "T", "filepath": "a.mp3", "duration": 3.0}]))
    importers.import_legacy_json(l, p1)
    importers.import_legacy_json(l, p2)
    assert l.stats() == {"tracks": 1, "playlists": 1, "local": 1, "missing": 0}


def test_random_pick_filters():
    l = lib()
    l.add_playlist("A", [{"artist": "A", "title": "One"}, {"artist": "A", "title": "Two"}])
    assert pick.random_track(l, "A", local=True) == []
    assert len(pick.random_track(l, "A", n=5)) == 2


def test_dedupe_respects_roman_numerals_and_versions():
    l = lib()
    l.add_playlist("A", [{"artist": "Meth", "title": "Guillotine II"}, {"artist": "Meth", "title": "Guillotine"},
                         {"artist": "Amy", "title": "Valerie"}, {"artist": "Amy", "title": "Valerie Live"}])
    assert dedupe.find_duplicates(l) == []


def test_sync_diff_and_apply():
    from musiclib import sync
    l = lib()
    l.add_playlist("P", [{"artist": "A", "title": "Old"}, {"artist": "A", "title": "Keep"}], url="u")
    remote = [{"artist": "A", "title": "Keep"}, {"artist": "B", "title": "New", "url": "https://open.spotify.com/track/1"}]
    d = sync.diff_playlist(l, "P", remote)
    assert [t["title"] for t in d["new"]] == ["New"] and [r["title"] for r in d["gone"]] == ["Old"]
    assert sync.apply_diff(l, "P", d, remove_gone=False) == {"added": 1, "removed": 0}
    assert len(l.tracks(playlist="P")) == 3
    assert sync.apply_diff(l, "P", d, remove_gone=True)["removed"] == 1
    assert sorted(r["title"] for r in l.tracks(playlist="P")) == ["Keep", "New"]
    assert l.stats()["tracks"] == 3  # 'Old' stays in the library
