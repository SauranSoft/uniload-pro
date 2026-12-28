"""Unit tests for Explorer folder routing, staging cleanup, SQLite, and URL import."""

from __future__ import annotations

from pathlib import Path

from uniload_core.database import TaskDatabase
from uniload_core.manager import load_urls_from_text_file
from uniload_core.models import DownloadTask, MediaCategory, TaskStatus
from uniload_core.storage import (
    classify_media_category,
    cleanup_orphaned_staging,
    create_staging_dir,
    initialize_app_paths,
    promote_staging_file,
    resolve_unique_target_path,
)


def test_classify_media_category() -> None:
    assert classify_media_category("track.mp3") == MediaCategory.AUDIO
    assert classify_media_category("lossless.FLAC") == MediaCategory.AUDIO
    assert classify_media_category("movie.mp4") == MediaCategory.VIDEO
    assert classify_media_category("clip.mkv") == MediaCategory.VIDEO
    assert classify_media_category("installer.exe") == MediaCategory.FILE
    assert classify_media_category("archive.zip") == MediaCategory.FILE
    assert classify_media_category("stream.bin", content_type="audio/ogg") == MediaCategory.AUDIO
    assert classify_media_category("stream.bin", content_type="video/mp4") == MediaCategory.VIDEO


def test_unique_target_path_avoids_overwrite_and_skips_exact_match(tmp_path: Path) -> None:
    existing = tmp_path / "report.pdf"
    existing.write_bytes(b"12345")

    same_path, already_complete = resolve_unique_target_path(
        tmp_path,
        "report.pdf",
        expected_size=5,
    )
    assert same_path == existing.resolve()
    assert already_complete is True

    new_path, already_complete_diff = resolve_unique_target_path(
        tmp_path,
        "report.pdf",
        expected_size=10,
    )
    assert new_path.name == "report (1).pdf"
    assert already_complete_diff is False


def test_staging_cleanup_and_atomic_promote(tmp_path: Path) -> None:
    paths = initialize_app_paths(tmp_path / "appdata")
    active_dir = create_staging_dir(paths, "active_task")
    orphan_dir = create_staging_dir(paths, "orphan_task")

    staged = active_dir / "payload.bin"
    staged.write_bytes(b"clean payload")
    target = tmp_path / "dest" / "final.bin"

    moved = promote_staging_file(staged, target, "https://example.com/final.bin")
    assert moved.is_file()
    assert moved.read_bytes() == b"clean payload"
    assert not staged.exists()

    removed = cleanup_orphaned_staging(paths, {"active_task"})
    assert removed == 1
    assert active_dir.exists()
    assert not orphan_dir.exists()


def test_task_database_crud_and_filtering(tmp_path: Path) -> None:
    with TaskDatabase(tmp_path / "state.db") as db:
        t1 = DownloadTask(
            url="https://example.com/song.mp3",
            category=MediaCategory.AUDIO,
            status=TaskStatus.COMPLETED,
            filename="song.mp3",
            sha256="a" * 64,
        )
        t2 = DownloadTask(
            url="https://example.com/setup.exe",
            category=MediaCategory.FILE,
            status=TaskStatus.PAUSED,
            filename="setup.exe",
        )
        db.upsert_task(t1)
        db.upsert_task(t2)

        fetched = db.get_task(t1.task_id)
        assert fetched is not None
        assert fetched.filename == "song.mp3"
        assert fetched.sha256 == "a" * 64

        assert db.get_active_task_ids() == {t2.task_id}
        audio_only = db.list_tasks(category=MediaCategory.AUDIO)
        assert [t.task_id for t in audio_only] == [t1.task_id]

        deleted = db.clear_finished()
        assert deleted == 1
        assert db.get_task(t1.task_id) is None
        assert db.get_task(t2.task_id) is not None


def test_load_urls_from_text_file_handles_utf8_bom(tmp_path: Path) -> None:
    txt_file = tmp_path / "list.txt"
    txt_file.write_bytes(
        b"\xef\xbb\xbfhttps://example.com/a.zip\r\n"
        b"# comment line\r\n"
        b"   \r\n"
        b"https://youtu.be/test123\r\n"
    )
    urls = load_urls_from_text_file(txt_file).urls
    assert urls == ["https://example.com/a.zip", "https://youtu.be/test123"]
