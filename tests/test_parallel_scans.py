"""Tests for parallel file scanning across invalid_files, organizer, and tag_fixer."""
import sqlite3
from unittest import mock

from musiclib import invalid_files, organizer, tag_fixer


class _FakeLib:
    def __init__(self, rows):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            "CREATE TABLE tracks (id INTEGER PRIMARY KEY, artist TEXT, title TEXT, "
            "album TEXT, year TEXT, genre TEXT, track_number TEXT, local_path TEXT)"
        )
        for r in rows:
            self.conn.execute(
                "INSERT INTO tracks (id, artist, title, album, year, genre, track_number, local_path) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    r["id"], r.get("artist", ""), r.get("title", ""), r.get("album", ""),
                    r.get("year", ""), r.get("genre", ""), r.get("track_number", ""), r.get("local_path"),
                ),
            )
        self.conn.commit()

    def tracks(self, local=True):
        q = "SELECT * FROM tracks WHERE local_path IS NOT NULL ORDER BY id" if local else "SELECT * FROM tracks ORDER BY id"
        return self.conn.execute(q).fetchall()

    def tx(self):
        return self.conn


def test_scan_invalid_files_parallel_preserves_order(tmp_path):
    rows = []
    for i in range(40):
        p = tmp_path / f"song_{i:02d}.mp3"
        p.write_bytes(b"ok" if i % 5 else b"")
        rows.append({"id": i + 1, "artist": f"A{i}", "title": f"T{i}", "local_path": str(p)})
    lib = _FakeLib(rows)
    checked = []
    counts = []

    with mock.patch.object(invalid_files, "inspect_audio_file", side_effect=lambda p: "Empty file (0 bytes)" if p.endswith(("00.mp3", "05.mp3", "10.mp3")) else None):
        found = invalid_files.scan_invalid_files(
            lib,
            on_checked=checked.append,
            on_count=lambda d, t: counts.append((d, t)),
            workers=4,
        )

    assert [x["track_id"] for x in found] == [1, 6, 11]
    assert checked == list(range(1, 41))
    assert counts[-1] == (40, 40)


def test_plan_organize_parallel_deterministic(tmp_path):
    src_dir = tmp_path / "src"
    dst_dir = tmp_path / "dst"
    src_dir.mkdir()
    rows = []
    for i in range(40):
        p = src_dir / f"track_{i:02d}.mp3"
        p.write_bytes(b"audio")
        rows.append({"id": i + 1, "artist": f"Artist {i % 3}", "title": f"Title {i}", "local_path": str(p)})
    lib = _FakeLib(rows)

    with mock.patch.object(organizer, "_read_file_album_year", side_effect=lambda p: (f"Album {int(p.stem.split('_')[1]) % 4}", "2020")):
        moves, stats = organizer.plan_organize(lib, dst_dir, layout="artist_album_year", workers=4)

    assert stats["total"] == 40
    assert stats["to_move"] == 40
    assert stats["missing"] == 0
    assert [m["track_id"] for m in moves] == list(range(1, 41))
    assert moves[0]["dst"].endswith("Artist 0\\Album 0 (2020)\\track_00.mp3") or moves[0]["dst"].endswith("Artist 0/Album 0 (2020)/track_00.mp3")


def test_sync_db_tags_from_files_parallel_updates_db(tmp_path):
    rows = []
    for i in range(40):
        p = tmp_path / f"s_{i:02d}.mp3"
        p.write_bytes(b"audio")
        rows.append({"id": i + 1, "artist": f"A{i}", "title": f"T{i}", "local_path": str(p)})
    lib = _FakeLib(rows)
    checked = []
    counts = []

    def _fake_read(lp):
        idx = int(lp.rsplit("_", 1)[1].split(".")[0])
        return {"album": f"Alb {idx}", "year": "2021", "genre": "Rock", "track_number": str(idx + 1)}

    with mock.patch.object(tag_fixer, "_read_file_tags", side_effect=_fake_read):
        res = tag_fixer.sync_db_tags_from_files(
            lib,
            on_checked=checked.append,
            on_count=lambda d, t: counts.append((d, t)),
            workers=4,
        )

    assert res["checked"] == 40
    assert res["updated"] == 40
    assert res["cancelled"] is False
    assert checked == list(range(1, 41))
    row1 = lib.conn.execute("SELECT album, year, genre, track_number FROM tracks WHERE id=1").fetchone()
    assert tuple(row1) == ("Alb 0", "2021", "Rock", "1")
