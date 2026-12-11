"""Safe compressed SQLite database backups (manual and automatic before bulk edits)."""
import re
import sqlite3
import tempfile
import time
import zipfile
from pathlib import Path

DEFAULT_KEEP = 5
_REASON_RE = re.compile(r"[^A-Za-z0-9_-]+")


def backup_dir(db_path) -> Path:
    return Path(db_path).resolve().parent / "backups"


def list_backups(db_path) -> list[Path]:
    """Return existing backup zip files for `db_path`, newest first."""
    if not db_path or str(db_path) == ":memory:":
        return []
    bdir = backup_dir(db_path)
    if not bdir.is_dir():
        return []
    stem = Path(db_path).stem
    files = sorted(
        bdir.glob(f"{stem}_*.zip"),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    return files


def backup_database(db_path, reason: str = "manual", keep: int = DEFAULT_KEEP) -> Path | None:
    """Create a compressed SQLite backup of `db_path` using sqlite3's online backup API.

    Prunes older backups beyond `keep`. Returns the created zip Path, or None if `db_path`
    is `:memory:` or does not exist yet.
    """
    if not db_path or str(db_path) == ":memory:":
        return None
    src_path = Path(db_path).resolve()
    if not src_path.is_file():
        return None

    bdir = backup_dir(src_path)
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    safe_reason = _REASON_RE.sub("-", (reason or "manual").strip()).strip("-") or "manual"
    out_zip = bdir / f"{src_path.stem}_{stamp}_{safe_reason}.zip"
    n = 1
    while out_zip.exists():
        out_zip = bdir / f"{src_path.stem}_{stamp}_{safe_reason}_{n}.zip"
        n += 1

    with tempfile.TemporaryDirectory(dir=str(bdir)) as tmp_dir:
        tmp_db = Path(tmp_dir) / src_path.name
        src_conn = sqlite3.connect(str(src_path), timeout=30.0)
        dst_conn = sqlite3.connect(str(tmp_db))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(tmp_db, arcname=src_path.name)

    if keep > 0:
        existing = list_backups(src_path)
        for old in existing[keep:]:
            try:
                old.unlink()
            except OSError:
                pass

    return out_zip
