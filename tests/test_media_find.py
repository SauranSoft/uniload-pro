"""Finding video, audio and streams among the replies that a page receives."""

from __future__ import annotations

import pytest

from uniload_core.engines.media_engine import media_title
from uniload_core.media_find import (
    FoundKind,
    MediaFinder,
    NetworkReply,
    is_playlist,
    read_dash,
    read_hls,
    video_page_address,
)
from uniload_core.models import RequestContext

_MB = 1024 * 1024
_MASTER = """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="ru",URI="audio/ru.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=800000,AVERAGE-BANDWIDTH=1,RESOLUTION=640x360
360/list.m3u8
#EXT-X-STREAM-INF:AVERAGE-BANDWIDTH=5,BANDWIDTH=4000000,RESOLUTION=1920x1080

1080/list.m3u8?x=1
"""
_LIST = "#EXTM3U\n#EXTINF:10.0,\na.ts\n#EXTINF:5.5,\nb.ts\n#EXT-X-ENDLIST\n"


def _reply(
    url: str,
    mime: str = "video/mp4",
    size: int | None = 50 * _MB,
    *,
    kind: str = "Media",
    status: int = 200,
) -> NetworkReply:
    headers = {} if size is None else {"content-length": str(size)}
    return NetworkReply(url, status, kind, headers, mime, "https://site.example/")


def _names(*replies: NetworkReply) -> list[str]:
    finder = MediaFinder()
    for reply in replies:
        finder.add_reply(reply)
    return [item.name for item in finder.items]


def test_video_and_audio_of_a_player_are_found() -> None:
    found = _names(
        _reply("https://cdn.example/film.mp4?t=1"),
        _reply("https://cdn.example/film.mp4?t=2"),
        _reply("https://cdn.example/song.mp3", "audio/mpeg", 4 * _MB),
        _reply("https://cdn.example/play", "audio/mpeg", None),
    )
    assert found == ["film.mp4", "song.mp3", "play.mp3"]


def test_size_is_that_of_the_whole_file() -> None:
    part = NetworkReply(
        "https://cdn.example/a.mp4",
        206,
        "Media",
        {"content-length": "10", "content-range": "bytes 0-9/2000000"},
        "video/mp4",
    )
    assert part.size == 2_000_000
    unknown = NetworkReply("https://x/a", 206, "Media", {"content-range": "bytes 0-9/*"})
    assert unknown.size is None


@pytest.mark.parametrize(
    "reply",
    [
        _reply("https://duckduckgo.com/preview.mp4", size=400_000),
        _reply("https://www.youtube.com/s/search/audio/open.mp3", "audio/mpeg", 9_000),
        _reply("https://cdn.example/1.ts", "video/mp2t"),
        _reply("https://cdn.example/1.m4s"),
        _reply("https://cdn.example/gone.mp4", status=404),
        _reply("https://cdn.example/cat.png", "image/png"),
        _reply("blob:https://cdn.example/1"),
        _reply("https://r1.googlevideo.com/videoplayback?id=1", kind="Fetch"),
        _reply("https://cdn.example/a.mp4", kind="Fetch", status=206),
        _reply("https://cdn.example/seg-12.mp4", kind="Fetch"),
        _reply("https://cdn.example/opened.mp4", kind="Document"),
        _reply("https://cdn.example/v/init.mp4", kind="XHR"),
    ],
)
def test_pieces_previews_and_sounds_of_buttons_are_left_out(reply: NetworkReply) -> None:
    assert _names(reply) == []


def test_numbered_files_of_a_script_are_pieces_of_a_stream() -> None:
    pieces = [_reply(f"https://cdn.example/v/{n}.mp4", kind="Fetch") for n in range(1, 6)]
    assert _names(pieces[0]) == ["1.mp4"]
    assert _names(*pieces) == []


@pytest.mark.parametrize("is_list_first", [True, False])
def test_files_of_a_script_next_to_a_stream_are_its_pieces(is_list_first: bool) -> None:
    finder = MediaFinder()
    stream = _reply("https://cdn.example/a.m3u8")
    if is_list_first:
        finder.add_playlist(stream, _LIST)
    finder.add_reply(_reply("https://cdn.example/bbb_720_2.m4v", kind="XHR"))
    finder.add_reply(_reply("https://cdn.example/trailer.mp4"))
    if not is_list_first:
        finder.add_playlist(stream, _LIST)
    assert [item.url for item in finder.items] == [stream.url, "https://cdn.example/trailer.mp4"]


def test_lists_of_streams_are_told_from_lists_of_stations() -> None:
    assert is_playlist(_reply("https://a/x.m3u8", "audio/mpegurl"))
    assert is_playlist(_reply("https://a/x", "application/vnd.apple.mpegurl; charset=utf-8"))
    assert is_playlist(_reply("https://a/x.mpd", "text/xml"))
    assert not is_playlist(_reply("https://a/radio.m3u", "audio/x-mpegurl"))
    assert not is_playlist(_reply("https://a/x.m3u8", status=403))


def test_hls_list_tells_quality_and_length() -> None:
    info = read_hls(_MASTER, "https://cdn.example/v/master.m3u8")
    assert (info.height, info.bandwidth) == (1080, 4_000_000)
    assert info.parts == {
        "cdn.example/v/audio/ru.m3u8",
        "cdn.example/v/360/list.m3u8",
        "cdn.example/v/1080/list.m3u8",
    }
    one = read_hls(_LIST, "https://cdn.example/a.m3u8")
    assert one.duration_sec == 15.5
    assert not one.is_live


@pytest.mark.parametrize("is_master_first", [True, False])
def test_stream_with_many_qualities_is_one_line(is_master_first: bool) -> None:
    finder = MediaFinder()
    lists = [
        (_reply("https://cdn.example/v/master.m3u8"), _MASTER),
        (_reply("https://cdn.example/v/1080/list.m3u8?x=1"), _LIST),
    ]
    for reply, text in lists if is_master_first else reversed(lists):
        finder.add_playlist(reply, text)
    (item,) = finder.items
    assert item.url.endswith("master.m3u8")
    assert (item.kind, item.height, item.duration_sec) == (FoundKind.HLS, 1080, 15.5)
    assert item.size_bytes == 7_750_000
    assert not item.is_size_exact


@pytest.mark.parametrize(
    "text",
    [
        _LIST.replace("#EXT-X-ENDLIST\n", ""),
        _LIST.replace("#EXTINF:10", '#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://x"\n#EXTINF:10'),
    ],
)
@pytest.mark.parametrize("is_master_first", [True, False])
def test_live_and_protected_streams_are_not_offered(text: str, is_master_first: bool) -> None:
    finder = MediaFinder()
    lists = [
        (_reply("https://cdn.example/v/master.m3u8"), _MASTER),
        (_reply("https://cdn.example/v/360/list.m3u8"), text),
        (_reply("https://cdn.example/v/1080/list.m3u8"), text),
    ]
    for reply, body in lists if is_master_first else reversed(lists):
        finder.add_playlist(reply, body)
    assert finder.items == []


def test_stream_whose_list_cannot_be_read_is_still_offered() -> None:
    finder = MediaFinder()
    finder.add_playlist(_reply("https://cdn.example/a.m3u8"), None)
    finder.add_playlist(_reply("https://cdn.example/error.m3u8"), "<html>")
    assert [item.url for item in finder.items] == ["https://cdn.example/a.m3u8"]


def test_dash_list_tells_quality_and_length() -> None:
    text = """<MPD type="static" mediaPresentationDuration="PT1H2M3.5S">
    <Representation id="1" bandwidth="900000" width="1280" height="720"/>
    <Representation id="2" width="720" height="1280" bandwidth="800000"/>
    <Representation id="3" bandwidth="128000"/></MPD>"""
    info = read_dash(text)
    assert (info.height, info.bandwidth, info.duration_sec) == (720, 900_000, 3723.5)
    assert not info.is_live and not info.is_protected
    assert read_dash('<MPD type="dynamic">').is_live
    assert read_dash("<MPD><ContentProtection/></MPD>").is_protected


def test_another_page_starts_from_nothing() -> None:
    finder = MediaFinder()
    finder.add_playlist(_reply("https://cdn.example/a.m3u8"), "#EXTM3U\n#EXTINF:1,\na.ts")
    finder.clear()
    finder.add_playlist(_reply("https://cdn.example/a.m3u8"), _LIST)
    assert len(finder.items) == 1


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://www.youtube.com/watch?v=aqz-KE-bpKQ",
            "https://www.youtube.com/watch?v=aqz-KE-bpKQ",
        ),
        (
            "https://www.youtube.com/watch?v=aqz-KE-bpKQ&list=PL1&index=2",
            "https://www.youtube.com/watch?v=aqz-KE-bpKQ",
        ),
        ("https://vk.com/video-1_2", "https://vk.com/video-1_2"),
        ("https://vimeo.com/76979871", "https://player.vimeo.com/video/76979871"),
        ("https://vimeo.com/1/ab12", "https://player.vimeo.com/video/1?h=ab12"),
        ("https://rutube.ru/play/embed/10631925", "https://rutube.ru/play/embed/10631925"),
        ("https://x.com/a/status/123", "https://x.com/a/status/123"),
        ("https://www.youtube.com/", None),
        ("https://www.youtube.com/@channel", None),
        ("https://www.youtube.com/watch", None),
        ("https://ru.wikipedia.org/wiki/A", None),
    ],
)
def test_only_pages_of_one_video_are_asked_about(url: str, expected: str | None) -> None:
    assert video_page_address(url) == expected


def test_stream_is_named_after_the_page() -> None:
    context = RequestContext(title="Лекция 5")
    assert media_title({"title": "master", "extractor_key": "Generic"}, context) == "Лекция 5"
    assert media_title({"title": "Кот", "extractor_key": "Youtube"}, context) == "Кот"
    assert media_title({"title": "master"}, RequestContext()) == "master"
    assert media_title({}, RequestContext()) is None
