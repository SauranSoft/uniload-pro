"""Which stream of a video is offered and downloaded, and under which name it is saved."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication
from yt_dlp.extractor.common import InfoExtractor

from tests.file_site import OLD, Site, content_of, download, open_manager, running_site
from uniload_core import ytdlp_guard
from uniload_core.components import ComponentManager
from uniload_core.engines import media_engine
from uniload_core.inspector import _extract_ytdlp_formats
from uniload_core.manager import DownloadManager
from uniload_core.models import EngineKind, MediaCategory, MediaFormat, ProbeResult, TaskStatus
from uniload_core.settings import AppSettings
from uniload_ui import add_dialog

# Name, width and height; the last one of a size is the best, as yt-dlp sorts them
WIDE = (("360low", 640, 360), ("360high", 640, 360), ("480", 854, 480), ("720", 1280, 720))
TALL = (("270", 270, 480), ("480", 480, 854), ("720", 720, 1280))


class _VideoIE(InfoExtractor):  # type: ignore[misc]
    IE_NAME = "test:sizes"
    _VALID_URL = r"(?P<base>https?://127\.0\.0\.1:\d+)/data\.bin"
    streams = WIDE

    def _real_extract(self, url: str) -> dict[str, Any]:
        base = self._match_valid_url(url)["base"]
        formats = [
            {
                "format_id": name,
                "url": f"{base}/{name}",
                "ext": "mp4",
                "width": width,
                "height": height,
                "tbr": 100 * number,
                "vcodec": "avc1",
                "acodec": "mp4a",
            }
            for number, (name, width, height) in enumerate(self.streams, 1)
        ]
        return {"id": "one", "title": "Clip", "formats": formats}


@pytest.fixture
def site() -> Iterator[Site]:
    with running_site() as running:
        yield running


@pytest.fixture
def sizes(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """Short sides of the saved videos by file name: the test files are not real videos."""
    known: dict[str, int] = {}
    monkeypatch.setattr(
        media_engine, "_saved_quality", lambda _ydl, path: known.get(path.name)
    )
    return known


@pytest.fixture
def videos(
    tmp_path: Path, sizes: dict[str, int], monkeypatch: pytest.MonkeyPatch
) -> Iterator[DownloadManager]:
    del sizes

    def prepare(ydl: Any, *args: Any, **kwargs: Any) -> None:
        original(ydl, *args, **kwargs)
        ydl._ies = {}
        ydl.add_info_extractor(_VideoIE())

    original = ytdlp_guard.GuardedYoutubeDL.__init__
    monkeypatch.setattr(ytdlp_guard.GuardedYoutubeDL, "__init__", prepare)
    monkeypatch.setattr(_VideoIE, "streams", WIDE)
    tool = tmp_path / "ffmpeg.exe"
    status = SimpleNamespace(ffmpeg_path=tool, ffprobe_path=tool, deno_path=None)
    monkeypatch.setattr(ComponentManager, "inspect_status", lambda _self: status)
    monkeypatch.setattr("uniload_core.inspector.MEDIA_SITE_DOMAINS", frozenset({"127.0.0.1"}))
    with open_manager(tmp_path) as opened:
        opened.apply_settings(
            AppSettings(threads=1, video_dir=tmp_path / "videos", files_dir=tmp_path / "files")
        )
        yield opened


def test_the_best_stream_of_a_size_is_offered(videos: DownloadManager, site: Site) -> None:
    probe = asyncio.run(videos.inspect_url(site.url))
    assert [fmt.format_id for fmt in probe.formats] == ["720", "480", "360high"]


def test_a_higher_frame_rate_still_wins() -> None:
    video = {"vcodec": "avc1", "ext": "mp4", "width": 1280, "height": 720}
    (chosen,) = _extract_ytdlp_formats(
        {
            "formats": [
                video | {"format_id": "a", "fps": 60},
                video | {"format_id": "b", "fps": 30},
            ]
        }
    )
    assert chosen.format_id == "a"


def test_a_vertical_video_is_measured_by_its_short_side(
    videos: DownloadManager, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_VideoIE, "streams", TALL)
    probe = asyncio.run(videos.inspect_url(site.url))
    assert [fmt.label for fmt in probe.formats] == ["720p (MP4)", "480p (MP4)", "270p (MP4)"]
    download(videos, site.url, quality_label="720p")
    assert site.paths[-1] == "/720"


@pytest.mark.parametrize(
    ("label", "stream"),
    [("360p (MP4)", "/360high"), ("480p", "/480"), ("240p", "/360high"), ("", "/720")],
)
def test_a_stream_that_is_gone_is_replaced_by_one_of_its_size(
    videos: DownloadManager, site: Site, label: str, stream: str
) -> None:
    task = download(videos, site.url, quality_label=label, selected_format_id="gone")
    assert content_of(task) == OLD
    assert site.paths[-1] == stream


def test_another_quality_gets_a_file_of_its_own(
    videos: DownloadManager, site: Site, sizes: dict[str, int]
) -> None:
    first = download(videos, site.url)
    assert first.filename == "Clip [one].mp4"
    sizes[first.filename] = 720
    second = download(videos, site.url, quality_label="480p")
    assert content_of(second) == OLD
    assert second.filename == "Clip [one] 480p.mp4"
    assert site.paths[-1] == "/480"

    requests = len(site.paths)
    for quality, known in (("", first), ("480p", second)):
        again = download(videos, site.url, quality_label=quality)
        assert again.status is TaskStatus.SKIPPED
        assert again.target_path == known.target_path
        assert again.filename == known.filename
        assert again.downloaded_bytes == len(OLD)
    assert len(site.paths) == requests


def test_a_file_whose_quality_is_unknown_is_not_downloaded_twice(
    videos: DownloadManager, site: Site
) -> None:
    first = download(videos, site.url)
    again = download(videos, site.url, quality_label="480p")
    assert again.status is TaskStatus.SKIPPED
    assert again.target_path == first.target_path


def test_an_unavailable_folder_stops_the_queue_of_videos(
    videos: DownloadManager, site: Site
) -> None:
    videos.paths.videos_dir.write_bytes(b"a file where the folder should be")
    task = download(videos, site.url)
    assert task.status is TaskStatus.FAILED and task.blocks_queue


def test_sound_is_offered_as_what_it_is_saved(
    videos: DownloadManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(add_dialog, "play_ui_sound", lambda _name: None)
    dialog = add_dialog.AddDownloadDialog(videos, initial_url="", auto_inspect=False)
    dialog.url_input.setText("https://example.com/v")
    probe = ProbeResult(
        source_url="https://example.com/v",
        final_url="https://example.com/v",
        engine=EngineKind.MEDIA,
        category=MediaCategory.VIDEO,
        filename="clip.mp4",
        site_key="example.com",
        formats=[
            MediaFormat("22", "720p (MP4)", "mp4", MediaCategory.VIDEO),
            MediaFormat("140", "Audio 128 kbps (M4A)", "m4a", MediaCategory.AUDIO),
        ],
    )
    dialog._on_probe_ready(dialog._inspect_seq, probe)
    combo = dialog.combo_format
    assert [combo.itemData(row) for row in range(combo.count())] == [None, "22"]
    dialog.radio_audio.setChecked(True)
    assert [combo.itemText(row) for row in range(combo.count())] == [
        "MP3 (320k)",
        "MP3 (192k)",
        "WAV (Lossless)",
    ]
    combo.setCurrentIndex(0)
    dialog._accept_download()
    request = dialog.download_request
    assert request is not None
    assert (request.quality_label, request.selected_format_id) == ("MP3 (320k)", None)
    del app
