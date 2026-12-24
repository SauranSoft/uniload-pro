"""15.2.1: addresses as in browsers, no foreign code in yt-dlp, a question before risky files."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication

import uniload_ui.v13_app as app_module
from tests.file_site import download, open_manager, running_site
from uniload_core import i18n
from uniload_core.models import DownloadTask, TaskStatus
from uniload_core.security import InvalidURLError, validate_url
from uniload_ui.v13_app import UniLoadV13Window

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# --- Addresses --------------------------------------------------------------------------

# What Chromium opens for these names
HOSTS = {
    "straße.de": "xn--strae-oqa.de",
    "STRAßE.de.": "xn--strae-oqa.de",
    "strasse.de": "strasse.de",
    "my_host.straße.de": "my_host.xn--strae-oqa.de",
    "straße\u2603.de": "xn--strae-oqa1767d.de",
    "\u03b2\u03cc\u03bb\u03bf\u03c2.com": "xn--nxasmm1c.com",
    "\u0392\u038c\u039b\u039f\u03a3.com": "xn--nxasmq6b.com",
    "\u0646\u0627\u0645\u0647\u200c\u0627\u06cc.com": "xn--mgba3gch31f060k.com",
    "қазақстан.қаз": "xn--80aaa0a6awh12ed.xn--80ao21a",
    "ҚАЗАҚСТАН.ҚАЗ": "xn--80aaa0a6awh12ed.xn--80ao21a",
    "ПРИМЕР.рф": "xn--e1afmkfd.xn--p1ai",
    "bücher.de": "xn--bcher-kva.de",
    "münchen_1.de": "xn--mnchen_1-65a.de",
    "日本語。jp": "xn--wgv71a119e.jp",
    "\u2603.net": "xn--n3h.net",
    "i\u2764\ufe0f.ws": "xn--i-7iq.ws",
    "a_b.example.com": "a_b.example.com",
    "xn--strae-oqa.de": "xn--strae-oqa.de",
    "ex\u200bample.com": "example.com",
    "\uff11.\uff12.\uff13.\uff14": "1.2.3.4",
}


@pytest.mark.parametrize(("typed", "opened"), HOSTS.items())
def test_a_name_leads_to_the_same_site_as_in_a_browser(typed: str, opened: str) -> None:
    url = validate_url(f"https://me@{typed}:8443/Ä?q=ß", resolve_dns=False)
    assert url == f"https://me@{opened}:8443/Ä?q=ß"


@pytest.mark.parametrize(
    "url",
    [
        "http://[abc]/",
        "http://user:secret@[abc]/file.zip",
        "http://exa\u2100mple.com/",
        "http://ex\u200dample.com/",
        "http://\ud800.com/",
        "https://example.com/\ud800.zip",
        "http://straße..de/",
        "http://" + "ä" * 63 + ".de/",
        "http://" + "a" * 500 + "/",
    ],
)
def test_a_link_with_a_mistake_gets_a_clear_answer(url: str) -> None:
    i18n.set_language("en")
    try:
        with pytest.raises(InvalidURLError) as caught:
            validate_url(url, resolve_dns=False)
    finally:
        i18n.set_language("ru")
    message = str(caught.value)
    assert message.startswith(("Invalid site address: ", "The link contains"))
    assert message.isprintable()
    assert len(message) < 150
    assert "secret" not in message


@pytest.mark.parametrize("url", ["http://[abc]/", "https://example.com/\ud800.zip"])
def test_a_download_of_such_a_link_ends_with_this_answer(tmp_path: Path, url: str) -> None:
    with open_manager(tmp_path) as manager:
        task = download(manager, url)
        assert task.status is TaskStatus.FAILED
        assert "ValueError" not in task.error_message
        assert "UnicodeEncodeError" not in task.error_message
        assert manager.list_history()[0].error_message == task.error_message


def test_a_redirect_to_a_wrong_address_gets_a_clear_answer(tmp_path: Path) -> None:
    with running_site() as site, open_manager(tmp_path) as manager:
        site.on_request = lambda _number: (302, {"Location": "http://[abc]/"}, b"")
        task = download(manager, site.url)
        assert task.status is TaskStatus.FAILED
        assert "[abc]" in task.error_message
        assert "ValueError" not in task.error_message


# --- yt-dlp runs only its own code --------------------------------------------------------

_PLUGIN = """
import os
from pathlib import Path
from yt_dlp.extractor.common import InfoExtractor

Path(os.environ["SEEN"], __file__.replace(os.sep, "_").replace(":", "_")).touch()


class PlantedIE(InfoExtractor):
    _VALID_URL = "planted:"
"""

_OPEN_YTDLP = """
import sys
from pathlib import Path

# As in the installed program: yt-dlp also looks in the folder of the EXE
sys.frozen = True
sys.executable = str(Path(sys.argv[1], "UniLoadPro.exe"))

from uniload_core import ytdlp_guard

with ytdlp_guard.open_youtube_dl({"quiet": True}, enforce_ssrf=True) as ydl:
    names = [ie.ie_key() for ie in ydl._ies.values()]
print("Youtube" in names, "Planted" in names)
"""


def test_ytdlp_loads_no_plugins(tmp_path: Path) -> None:
    program, profile, path, seen = (tmp_path / n for n in ("program", "profile", "path", "seen"))
    seen.mkdir()
    places = (
        profile / "yt-dlp" / "plugins" / "a" / "yt_dlp_plugins",
        profile / "yt-dlp-plugins" / "b" / "yt_dlp_plugins",
        program / "yt-dlp-plugins" / "c" / "yt_dlp_plugins",
        path / "yt_dlp_plugins",
    )
    for number, place in enumerate(places):
        for kind in ("extractor", "postprocessor"):
            (place / kind).mkdir(parents=True)
            (place / kind / f"planted{number}.py").write_text(_PLUGIN, encoding="utf-8")
    old_style = program / "ytdlp_plugins" / "extractor"
    old_style.mkdir(parents=True)
    (old_style / "__init__.py").write_text(_PLUGIN, encoding="utf-8")

    env = os.environ | {
        "APPDATA": str(profile),
        "XDG_CONFIG_HOME": str(profile),
        "PYTHONPATH": os.pathsep.join((str(PROJECT_ROOT), str(path))),
        "SEEN": str(seen),
    }
    env.pop("YTDLP_NO_PLUGINS", None)
    result = subprocess.run(
        [sys.executable, "-c", _OPEN_YTDLP, str(program)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert [file.name for file in seen.iterdir()] == []
    assert result.stdout.split() == ["True", "False"]


# --- Files that can run code ------------------------------------------------------------


@pytest.fixture
def window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[UniLoadV13Window]:
    if not isinstance(QApplication.instance(), QApplication):
        QApplication([])
    i18n.set_language("ru")
    with open_manager(tmp_path) as manager:
        view = UniLoadV13Window(manager, owns_manager=False)
        yield view
        view.close()


@pytest.mark.parametrize(
    ("name", "asks"),
    [
        *((f"setup.{kind}", True) for kind in ("exe", "PY", "pyw", "pyz", "jnlp", "msu", "mst")),
        *((f"report.{kind}", True) for kind in ("docm", "XLSM", "pptm", "dotm", "mdb", "xll")),
        *((f"link.{kind}", True) for kind in ("rdp", "website", "url", "crt", "theme", "sh")),
        *((f"film.{kind}", False) for kind in ("mp4", "mkv", "mp3", "srt", "jpg", "zip", "7z")),
        *((f"text.{kind}", False) for kind in ("pdf", "docx", "xlsx", "pptx", "txt", "epub")),
    ],
)
def test_a_question_before_opening_a_file_that_can_run_code(
    window: UniLoadV13Window,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    asks: bool,
) -> None:
    file = tmp_path / name
    file.write_bytes(b"x")
    window.manager.db.upsert_task(
        DownloadTask(
            url=f"https://example.com/{name}",
            task_id="one",
            filename=name,
            target_path=file,
            status=TaskStatus.COMPLETED,
        )
    )
    opened: list[QUrl] = []
    questions: list[str] = []

    def answer(_parent: object, _title: str, text: str, **_labels: Any) -> bool:
        questions.append(text)
        return len(questions) > 1

    class Desktop:
        openUrl = staticmethod(opened.append)  # noqa: N815

    monkeypatch.setattr(app_module, "QDesktopServices", Desktop)
    monkeypatch.setattr(app_module.messages, "confirm_destructive", answer)
    window.open_task_file("one")
    assert (len(questions), len(opened)) == ((1, 0) if asks else (0, 1))
    if asks:
        assert name in questions[0]
        window.open_task_file("one")  # This time the answer is yes
        assert [Path(url.toLocalFile()) for url in opened] == [file.resolve()]
