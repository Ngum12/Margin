import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

from app import backup
from app.config import Settings


def _settings(data: Path) -> Settings:
    return Settings(_env_file=None, env="test", data_dir=data)


def _make_install(data: Path) -> None:
    (data / "uploads" / "1").mkdir(parents=True)
    (data / "uploads" / "1" / "original.pdf").write_bytes(b"%PDF-1.7 test")
    (data / "logs").mkdir()
    (data / "logs" / "app.log").write_text("not backed up", encoding="utf-8")
    # closing(): sqlite3's own context manager commits but leaves the file open (locked on Windows).
    with closing(sqlite3.connect(data / "margin.db")) as db, db:
        db.execute("create table t (v text)")
        db.execute("insert into t values ('kept')")


def test_backup_and_restore_round_trip(tmp_path: Path) -> None:
    source = tmp_path / "a"
    _make_install(source)
    archive = backup.backup(_settings(source), tmp_path / "b.zip")

    target = tmp_path / "restored"
    backup.restore(_settings(target), archive)

    assert (target / "uploads" / "1" / "original.pdf").read_bytes() == b"%PDF-1.7 test"
    assert not (target / "logs").exists()
    with closing(sqlite3.connect(target / "margin.db")) as db:
        assert db.execute("select v from t").fetchall() == [("kept",)]


def test_restore_never_overwrites_without_force(tmp_path: Path) -> None:
    source = tmp_path / "a"
    _make_install(source)
    archive = backup.backup(_settings(source), tmp_path / "b.zip")
    with pytest.raises(FileExistsError):
        backup.restore(_settings(source), archive)
    backup.restore(_settings(source), archive, force=True)


def test_restore_refuses_a_zip_that_is_not_a_backup(tmp_path: Path) -> None:
    import zipfile

    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("../evil.txt", "x")
    with pytest.raises(ValueError, match="not a Margin backup"):
        backup.restore(_settings(tmp_path / "t"), bad)


def test_backup_in_data_directory_does_not_include_itself(tmp_path: Path) -> None:
    import json
    import zipfile

    source = tmp_path / "school"
    _make_install(source)
    target = source / "manual.zip"
    backup.backup(_settings(source), target)
    with zipfile.ZipFile(target) as archive:
        assert "manual.zip" not in archive.namelist()
        assert not any(name.endswith(".partial") for name in archive.namelist())
        manifest = json.loads(archive.read("backup-manifest.json"))
        assert "margin.db" in manifest["sha256"]


def _snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _write_raw(archive: zipfile.ZipFile, name: str, data: bytes) -> None:
    # ZipInfo(name) would normalise "\\" to "/" on Windows and cut at a null byte, so the
    # fixture would not hold the name under test. Store it byte for byte instead.
    info = zipfile.ZipInfo("placeholder")
    info.filename = name
    archive.writestr(info, data)


def _database_bytes(tmp_path: Path) -> bytes:
    path = tmp_path / "fresh.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("create table t (v text)")
        db.execute("insert into t values ('restored')")
    return path.read_bytes()


@pytest.mark.parametrize(
    "unsafe",
    [
        "../escape",
        "C:/escape",
        "folder\\escape",
        "CON.txt",
        "file:stream",
        "notes\x00.txt",
        "uploads/1/original.pdf\x00.exe",
    ],
)
def test_restore_rejects_unsafe_paths_before_touching_existing_data(
    tmp_path: Path, unsafe: str
) -> None:
    source = tmp_path / "school"
    _make_install(source)
    before = _snapshot(source)
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("margin.db", _database_bytes(tmp_path))
        _write_raw(archive, unsafe, b"untrusted")
    with zipfile.ZipFile(bad) as archive:
        assert archive.infolist()[1].orig_filename == unsafe  # the fixture holds the raw name
    with pytest.raises(ValueError, match=r"Unsafe path|Windows device"):
        backup.restore(_settings(source), bad, force=True)
    assert _snapshot(source) == before
    assert not list(tmp_path.glob("school.before-restore-*"))
    assert not list(tmp_path.glob("margin-restore-*"))


def test_raw_backslash_is_stored_in_both_zip_headers_and_refused(tmp_path: Path) -> None:
    source = tmp_path / "school"
    _make_install(source)
    before = _snapshot(source)
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("margin.db", _database_bytes(tmp_path))
        _write_raw(archive, "uploads\\1\\original.pdf", b"replaced")
    # Local file header and central directory both carry the backslash bytes.
    assert bad.read_bytes().count(b"uploads\\1\\original.pdf") == 2
    with pytest.raises(ValueError, match="Unsafe path"):
        backup.restore(_settings(source), bad, force=True)
    assert _snapshot(source) == before


def test_null_byte_cannot_pose_as_the_database(tmp_path: Path) -> None:
    # Normalised, "margin.db\x00old" would read as margin.db and pass the backup check.
    source = tmp_path / "school"
    _make_install(source)
    before = _snapshot(source)
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as archive:
        _write_raw(archive, "margin.db\x00old", _database_bytes(tmp_path))
    with pytest.raises(ValueError, match="Unsafe path"):
        backup.restore(_settings(source), bad, force=True)
    assert _snapshot(source) == before


def test_legitimate_nested_folder_path_is_restored(tmp_path: Path) -> None:
    source = tmp_path / "school"
    _make_install(source)
    original = (source / "margin.db").read_bytes()
    good = tmp_path / "good.zip"
    with zipfile.ZipFile(good, "w") as archive:
        archive.writestr("margin.db", _database_bytes(tmp_path))
        archive.writestr("folder/escape", b"kept inside")
    backup.restore(_settings(source), good, force=True)
    assert (source / "folder" / "escape").read_bytes() == b"kept inside"
    assert not (tmp_path / "escape").exists()
    with closing(sqlite3.connect(source / "margin.db")) as db:
        assert db.execute("select v from t").fetchall() == [("restored",)]
    previous = list(tmp_path.glob("school.before-restore-*"))
    assert len(previous) == 1
    assert (previous[0] / "margin.db").read_bytes() == original


def test_corrupt_backup_never_replaces_live_data_and_success_keeps_rollback(tmp_path: Path) -> None:
    import json
    import zipfile

    source = tmp_path / "school"
    _make_install(source)
    original = (source / "margin.db").read_bytes()
    valid = backup.backup(_settings(source), tmp_path / "valid.zip")
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(valid) as archive, zipfile.ZipFile(bad, "w") as changed:
        for name in archive.namelist():
            content = archive.read(name)
            if name == "backup-manifest.json":
                manifest = json.loads(content)
                manifest["sha256"]["margin.db"] = "0" * 64
                content = json.dumps(manifest).encode()
            changed.writestr(name, content)
    with pytest.raises(ValueError, match="checksum"):
        backup.restore(_settings(source), bad, force=True)
    assert (source / "margin.db").read_bytes() == original
    backup.restore(_settings(source), valid, force=True)
    previous = list(tmp_path.glob("school.before-restore-*"))
    assert len(previous) == 1
    assert (previous[0] / "margin.db").read_bytes() == original
