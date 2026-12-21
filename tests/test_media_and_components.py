"""Unit tests for MediaEngine format selection, pinned FFmpeg sources, and checksums."""

from __future__ import annotations

import base64
import hashlib

from uniload_core.components import detect_windows_arch
from uniload_core.config import FFMPEG_PINS_BY_ARCH
from uniload_core.engines.media_engine import build_ytdlp_format_selector
from uniload_core.inspector import parse_server_checksum


def test_ytdlp_format_selector_respects_720p_and_custom_id() -> None:
    assert "height<=720" in build_ytdlp_format_selector("video", "720p")
    assert "height<=1080" in build_ytdlp_format_selector("video", "1080p (Full HD)")
    assert "height<=2160" in build_ytdlp_format_selector("video", "4K (Ultra HD)")
    assert build_ytdlp_format_selector("audio", "MP3 (320k)") == "bestaudio/best"
    assert (
        build_ytdlp_format_selector("video", "Максимальное", selected_format_id="248")
        == "248+bestaudio/248/best"
    )


def test_ffmpeg_sources_are_pinned_with_sha256() -> None:
    assert detect_windows_arch() in {"amd64", "arm64"}
    for arch in ("amd64", "arm64"):
        pins = FFMPEG_PINS_BY_ARCH[arch]
        assert pins
        for pin in pins:
            assert pin.url.startswith("https://github.com/BtbN/FFmpeg-Builds/releases/")
            assert "/latest/" not in pin.url  # never a moving target
            assert len(pin.sha256) == 64
            assert all(ch in "0123456789abcdef" for ch in pin.sha256)


def test_parse_server_checksum_headers() -> None:
    raw = hashlib.sha256(b"payload").digest()
    b64 = base64.b64encode(raw).decode("ascii")
    assert parse_server_checksum({"Repr-Digest": f"sha-256=:{b64}:"}) == (
        "sha256",
        raw.hex(),
    )
    assert parse_server_checksum({"X-Amz-Checksum-Sha256": b64}) == (
        "sha256",
        raw.hex(),
    )

    md5_raw = hashlib.md5(b"payload", usedforsecurity=False).digest()
    md5_b64 = base64.b64encode(md5_raw).decode("ascii")
    assert parse_server_checksum({"Content-MD5": md5_b64}) == ("md5", md5_raw.hex())
