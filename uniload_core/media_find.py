"""Finds the video, audio and streams that a page of the browser plays.

Works on replies of servers that the browser has already received; asks for nothing itself.
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Final

from yt_dlp.extractor import gen_extractor_classes

from uniload_core.file_marks import mime_type
from uniload_core.inspector import derive_filename

# Smaller ones are sounds of buttons, and the silent previews in lists of videos
MIN_AUDIO_BYTES: Final[int] = 300 * 1024
MIN_VIDEO_BYTES: Final[int] = 1024 * 1024
MAX_PLAYLIST_CHARS: Final[int] = 5 * 1024 * 1024

_HLS_TYPES: Final[frozenset[str]] = frozenset(
    {
        "application/vnd.apple.mpegurl",
        "application/x-mpegurl",
        "audio/mpegurl",
        "audio/x-mpegurl",
        "video/mpegurl",
    }
)
_DASH_TYPE: Final[str] = "application/dash+xml"
_WHOLE_FILES: Final[frozenset[str]] = frozenset(
    {".mp4", ".webm", ".mkv", ".mov", ".m4v", ".mp3", ".m4a", ".ogg", ".oga", ".opus"}
    | {".flac", ".wav", ".aac"}
)
# A file opened by its address comes as a document first and as media then
_DATA_TYPES: Final[frozenset[str]] = frozenset({"Media", "Fetch", "XHR"})
_PIECES: Final[frozenset[str]] = frozenset({".ts", ".m4s", ".cmfv", ".cmfa", ".m2ts"})
_PIECE_TYPES: Final[frozenset[str]] = frozenset({"video/mp2t", "video/iso.segment"})
_PIECE_NAME_RE: Final = re.compile(
    r"(?:^|[-_./])(?:seg|segment|chunk|frag|fragment|init|part)[-_.]?\d*(?=[-_./]|$)", re.I
)
_VIMEO_PATH_RE: Final = re.compile(r"/(\d+)(?:/([0-9a-f]+))?/?")
# So many files whose addresses differ only in numbers are pieces of one recording
_MAX_ALIKE: Final[int] = 2
# Sites where one post is one video, though yt-dlp does not promise it
_POST_EXTRACTORS: Final[frozenset[str]] = frozenset({"twitter", "Instagram", "facebook", "Reddit"})


class FoundKind(StrEnum):
    """Where a recording comes from, which decides how it is downloaded."""

    PAGE = "page"  # yt-dlp knows the site
    HLS = "hls"
    DASH = "dash"
    VIDEO = "video"
    AUDIO = "audio"


@dataclass(frozen=True, slots=True)
class NetworkReply:
    """A reply that a page has received."""

    url: str
    status: int
    resource_type: str  # As the engine calls it: "Media", "Fetch", "XHR"...
    headers: Mapping[str, str] = field(default_factory=dict)  # Names in lower case
    content_type: str = ""
    referer: str = ""

    @property
    def size(self) -> int | None:
        """Size of the whole file, also when the reply brings a part of it."""
        total = self.headers.get("content-range", "").rpartition("/")[2]
        if self.status != 206:
            total = self.headers.get("content-length", "")
        return int(total) if total.isdecimal() else None


@dataclass(frozen=True, slots=True)
class FoundMedia:
    """One line of the list that the download button shows."""

    url: str
    kind: FoundKind
    name: str = ""  # Empty for a stream: its file name says nothing
    container: str = ""  # "MP4"
    height: int | None = None
    duration_sec: float | None = None
    size_bytes: int | None = None
    is_size_exact: bool = True
    is_audio: bool = False  # A page of music; files have a kind of their own
    referer: str = ""


@dataclass(frozen=True, slots=True)
class PlaylistInfo:
    """What the list of a stream says about it."""

    parts: frozenset[str] = frozenset()  # Lists of the single qualities
    height: int | None = None
    bandwidth: int | None = None
    duration_sec: float | None = None
    is_live: bool = False
    is_protected: bool = False


def is_playlist(reply: NetworkReply) -> bool:
    """True for the list of an HLS or DASH stream, but not of radio stations."""
    suffix = _suffix(reply.url)
    if reply.status >= 400 or suffix == ".m3u":
        return False
    kind = mime_type(reply.content_type)
    return suffix in {".m3u8", ".mpd"} or kind in _HLS_TYPES or kind == _DASH_TYPE


def _suffix(url: str) -> str:
    return PurePosixPath(urllib.parse.urlsplit(url).path).suffix.lower()


def _same(url: str) -> str:
    """The address without what changes from request to request of the same file."""
    parts = urllib.parse.urlsplit(url)
    return f"{parts.netloc}{parts.path}"


def _short_side(size: re.Match[str] | None) -> int | None:
    return min(int(size[1]), int(size[2])) if size else None


def read_hls(text: str, url: str) -> PlaylistInfo:
    """Read an HLS list: that of the qualities, or that of the pieces of one."""
    is_protected = "METHOD=SAMPLE-AES" in text
    if "#EXT-X-STREAM-INF" not in text:
        lengths = re.findall(r"^#EXTINF:\s*(\d+(?:\.\d+)?)", text, re.M)
        return PlaylistInfo(
            duration_sec=sum(map(float, lengths)) or None,
            is_live="#EXT-X-ENDLIST" not in text,
            is_protected=is_protected,
        )
    parts, height, bandwidth = set(), 0, 0
    is_variant = False
    for line in map(str.strip, text.splitlines()):
        if line.startswith("#EXT-X-STREAM-INF"):
            is_variant = True
            height = max(height, _short_side(re.search(r"RESOLUTION=(\d+)x(\d+)", line)) or 0)
            rate = re.search(r"[:,]BANDWIDTH=(\d+)", line)
            bandwidth = max(bandwidth, int(rate[1]) if rate else 0)
        elif line.startswith("#EXT-X-MEDIA") and (link := re.search(r'URI="([^"]+)"', line)):
            parts.add(_join(url, link[1]))
        elif line and not line.startswith("#") and is_variant:
            parts.add(_join(url, line))
            is_variant = False
    return PlaylistInfo(
        parts=frozenset(parts),
        height=height or None,
        bandwidth=bandwidth or None,
        is_protected=is_protected,
    )


def _join(base: str, link: str) -> str:
    try:
        return _same(urllib.parse.urljoin(base, link))
    except ValueError:
        return ""


def read_dash(text: str) -> PlaylistInfo:
    """Read what is needed from a DASH list, without an XML parser for foreign data."""
    length = re.search(
        r'mediaPresentationDuration="P(?:(\d+)D)?T(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?"', text
    )
    seconds = 0.0
    if length:
        days, hours, minutes = (int(value or 0) for value in length.groups()[:3])
        rest = re.match(r"\d+(?:\.\d+)?", length[4] or "0")
        seconds = days * 86400 + hours * 3600 + minutes * 60 + float(rest[0] if rest else 0)
    heights = [
        min(int(high[1]), int(wide[1]) if wide else int(high[1]))
        for tag in re.findall(r"<Representation\b[^>]*>", text)
        if (high := re.search(r'\bheight="(\d+)"', tag))
        for wide in [re.search(r'\bwidth="(\d+)"', tag)]
    ]
    rates = [int(rate) for rate in re.findall(r'\bbandwidth="(\d+)"', text)]
    return PlaylistInfo(
        height=max(heights, default=None),
        bandwidth=max(rates, default=None),
        duration_sec=seconds or None,
        is_live='type="dynamic"' in text,
        is_protected="<ContentProtection" in text,
    )


class MediaFinder:
    """Collects what one page plays. Pieces of streams and small sounds are left out."""

    def __init__(self) -> None:
        self._items: dict[str, FoundMedia] = {}
        self._pages: dict[str, FoundMedia] = {}
        self._parts: dict[str, str] = {}  # The list of a quality -> the list of all
        self._bandwidth: dict[str, int] = {}
        self._refused: set[str] = set()
        self._alike: dict[str, set[str]] = {}
        self._scripted: set[str] = set()  # Files that a script has loaded
        self._has_stream = False

    @property
    def items(self) -> list[FoundMedia]:
        """What can be downloaded, the best source first."""
        order = {FoundKind.PAGE: 0, FoundKind.HLS: 1, FoundKind.DASH: 1, FoundKind.VIDEO: 2}
        found = sorted(self._items.values(), key=lambda item: order.get(item.kind, 3))
        return [*self._pages.values(), *found]

    def clear(self) -> None:
        """The browser shows another page."""
        self._items.clear()
        for known in (self._pages, self._parts, self._bandwidth, self._refused, self._alike):
            known.clear()
        self._scripted.clear()
        self._has_stream = False

    def add_page(self, page: FoundMedia) -> None:
        """Add what yt-dlp found by the address of the page or of a player built into it."""
        same = (page.name, page.duration_sec)
        if same not in {(item.name, item.duration_sec) for item in self._pages.values()}:
            self._pages[page.url] = page

    def remove_page(self, url: str) -> None:
        """The page has moved on to another video."""
        self._pages.pop(url, None)

    def add_reply(self, reply: NetworkReply) -> None:
        """Look at a reply that is not the list of a stream."""
        kind = mime_type(reply.content_type) or ""
        family = kind.partition("/")[0]
        suffix = _suffix(reply.url)
        if (
            reply.status not in {200, 206}
            or reply.resource_type not in _DATA_TYPES
            or family not in {"video", "audio"}
            or kind in _PIECE_TYPES
            or suffix in _PIECES
            or not reply.url.lower().startswith(("http://", "https://"))
        ):
            return
        size = reply.size
        smallest = MIN_VIDEO_BYTES if family == "video" else MIN_AUDIO_BYTES
        if size is not None and size < smallest:
            return
        key = _same(reply.url)
        if reply.resource_type != "Media" and not self._is_whole_file(reply, key, suffix, size):
            return
        if key in self._items:
            return
        name = derive_filename(
            reply.url, reply.headers.get("content-disposition"), reply.content_type
        )
        self._items[key] = FoundMedia(
            url=reply.url,
            kind=FoundKind.VIDEO if family == "video" else FoundKind.AUDIO,
            name=name,
            container=PurePosixPath(name).suffix[1:].upper(),
            size_bytes=size,
            referer=reply.referer,
        )

    def _is_whole_file(self, reply: NetworkReply, key: str, suffix: str, size: int | None) -> bool:
        """Tell a file that a script has loaded from a piece of a stream."""
        if self._has_stream or reply.status != 200 or size is None or suffix not in _WHOLE_FILES:
            return False
        if _PIECE_NAME_RE.search(urllib.parse.urlsplit(reply.url).path):
            return False
        pattern = re.sub(r"\d+", "#", key)
        alike = self._alike.setdefault(pattern, set())
        alike.add(key)
        if len(alike) <= _MAX_ALIKE:
            self._scripted.add(key)
            return True
        for other in alike:
            self._items.pop(other, None)
        return False

    def add_playlist(self, reply: NetworkReply, text: str | None) -> None:
        """Add a stream by its list; the text is None if it could not be read."""
        key = _same(reply.url)
        is_dash = _suffix(reply.url) == ".mpd" or mime_type(reply.content_type) == _DASH_TYPE
        info = PlaylistInfo()
        if text is not None:
            if ("<MPD" if is_dash else "#EXTM3U") not in text:
                return
            info = read_dash(text) if is_dash else read_hls(text, reply.url)
        # On a page with a stream the files that a script loads are its pieces
        self._has_stream = True
        for piece in self._scripted:
            self._items.pop(piece, None)
        self._scripted.clear()
        whole = self._parts.get(key, key)
        if info.is_live or info.is_protected:
            # Neither can be saved, and offering them would only lead to an error
            self._refused.add(whole)
            self._items.pop(whole, None)
            return
        if whole in self._refused:
            return
        if whole != key:
            known = self._items.get(whole)
            if known is not None and known.duration_sec is None:
                self._items[whole] = self._with_length(known, info.duration_sec)
            return
        length = info.duration_sec
        for part in info.parts:
            self._parts[part] = key
            if part in self._refused:
                self._refused.add(key)
            if (single := self._items.pop(part, None)) is not None:
                length = length or single.duration_sec
        if key in self._refused:
            return
        self._bandwidth[key] = info.bandwidth or 0
        known = self._items.get(key)
        item = FoundMedia(
            url=reply.url,
            kind=FoundKind.DASH if is_dash else FoundKind.HLS,
            container="DASH" if is_dash else "HLS",
            height=info.height,
            is_size_exact=False,
            referer=reply.referer,
        )
        self._items[key] = self._with_length(
            item, length or (known.duration_sec if known else None)
        )

    def _with_length(self, item: FoundMedia, seconds: float | None) -> FoundMedia:
        rate = self._bandwidth.get(_same(item.url), 0)
        size = int(rate / 8 * seconds) if rate and seconds else None
        return replace(item, duration_sec=seconds, size_bytes=size)


def video_page_address(url: str) -> str | None:
    """Return the address to give to yt-dlp if a page is one video, else None.

    The first call takes a while: yt-dlp loads its list of sites.
    """
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
    if host == "youtube.com" and parts.path == "/watch":
        # Out of a playlist only the video that is on the screen
        shown = urllib.parse.parse_qs(parts.query).get("v")
        return f"https://www.youtube.com/watch?v={shown[0]}" if shown else None
    if host == "vimeo.com" and (video := _VIMEO_PATH_RE.fullmatch(parts.path)):
        # The page itself is read only after a login, its player without one
        secret = f"?h={video[2]}" if video[2] else ""
        return f"https://player.vimeo.com/video/{video[1]}{secret}"
    for extractor in gen_extractor_classes():
        if extractor.suitable(url):
            name = str(extractor.IE_NAME)
            if name == "generic":
                return None
            is_video = extractor.is_single_video(url) or name in _POST_EXTRACTORS
            return url if is_video else None
    return None
