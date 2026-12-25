"""FFmpeg works only with local files; whatever comes from the Internet goes through yt-dlp."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yt_dlp
from yt_dlp.downloader.external import FFmpegFD
from yt_dlp.downloader.hls import HlsFD
from yt_dlp.downloader.rtmp import RtmpFD

from tests.file_site import running_site
from uniload_core import ytdlp_guard
from uniload_core.i18n import tr


@pytest.fixture(autouse=True)
def guard() -> None:
    ytdlp_guard.install_guard()


@pytest.mark.parametrize("downloader", [FFmpegFD, RtmpFD])
def test_other_downloaders_are_refused(downloader: Any) -> None:
    with (
        ytdlp_guard.open_youtube_dl({"quiet": True}, enforce_ssrf=True) as ydl,
        pytest.raises(yt_dlp.utils.DownloadError, match=tr("media.error.transport")),
    ):
        downloader(ydl, {}).real_download("x.mp4", {"url": "http://127.0.0.1/x"})


def test_an_encrypted_playlist_does_not_go_to_ffmpeg() -> None:
    manifest = (
        "#EXTM3U\n#EXT-X-TARGETDURATION:1\n"
        '#EXT-X-KEY:METHOD=SAMPLE-AES,URI="http://127.0.0.1/key"\n'
        "#EXTINF:1,\n1.ts\n#EXT-X-ENDLIST\n"
    )
    with running_site() as site:
        site.body, site.mime = manifest.encode(), "application/vnd.apple.mpegurl"
        with (
            ytdlp_guard.open_youtube_dl(
                {"quiet": True, "ffmpeg_location": shutil.which("ffmpeg") or "ffmpeg"},
                enforce_ssrf=False,
            ) as ydl,
            pytest.raises(yt_dlp.utils.DownloadError, match=tr("media.error.transport")),
        ):
            HlsFD(ydl, ydl.params).real_download("x.mp4", {"url": site.url, "ext": "mp4"})


def _command(monkeypatch: pytest.MonkeyPatch, command: list[str]) -> list[str]:
    seen: list[Any] = []
    monkeypatch.setattr(
        subprocess.Popen, "__init__", lambda _self, args, *_a, **_k: seen.append(args)
    )
    monkeypatch.setattr(subprocess.Popen, "__del__", lambda _self: None, raising=False)
    monkeypatch.setattr(ytdlp_guard.ProcessGroup, "add", lambda _self, _process: None)
    yt_dlp.utils.Popen(command)
    return list(seen[0])


def test_ffmpeg_gets_only_files(monkeypatch: pytest.MonkeyPatch) -> None:
    only = ["-protocol_whitelist", "file,pipe"]
    command = ["C:/bin/ffmpeg.exe", "-y", "-i", "file:a", "-i", "file:b", "c"]
    expected = [*command[:2], *only, *command[2:4], *only, *command[4:]]
    assert _command(monkeypatch, command) == expected


def test_ffprobe_gets_only_files(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _command(monkeypatch, ["ffprobe", "-show_streams", "file:a"]) == [
        "ffprobe", "-protocol_whitelist", "file,pipe", "-show_streams", "file:a",
    ]


@pytest.mark.parametrize(
    "content",
    ["#EXTM3U\nhttp://127.0.0.1/a", "\ufeff#EXTM3U\n", '<?xml version="1.0"?>\n<MPD>', "ffconcat"],
)
def test_a_list_of_addresses_is_not_given_to_ffmpeg(tmp_path: Path, content: str) -> None:
    video = tmp_path / "video.mp4"
    video.write_text(content, encoding="utf-8")
    with pytest.raises(yt_dlp.utils.DownloadError, match=tr("media.error.transport")):
        yt_dlp.utils.Popen(["ffmpeg", "-i", f"file:{video}", "file:out.mp4"])
