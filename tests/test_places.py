"""Bookmarks and visited pages of the browser."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from uniload_core.places import PLACES_NAME, VISITS_KEPT_DAYS, Places
from uniload_core.web_address import normalize_home_page, start_page


@pytest.fixture
def places(tmp_path: Path) -> Places:
    return Places(tmp_path / "browser")


def test_nothing_is_written_until_there_is_something(places: Places, tmp_path: Path) -> None:
    assert places.visits() == places.bookmarks() == []
    assert not places.is_bookmark("https://example.com/")
    assert places.clear_visits()
    assert not (tmp_path / "browser").exists()


def test_bookmark_is_saved_once_and_removed(places: Places) -> None:
    assert places.add_bookmark("https://a.example/", "A")
    assert places.add_bookmark("https://b.example/", "B")
    assert places.add_bookmark("https://a.example/", "New name")
    assert [(p.address, p.title) for p in places.bookmarks()] == [
        ("https://a.example/", "New name"),
        ("https://b.example/", "B"),
    ]
    assert places.remove_bookmark("https://a.example/")
    assert not places.is_bookmark("https://a.example/")


def test_last_visit_comes_first_and_gets_its_title_later(places: Places) -> None:
    for address in ("https://a.example/", "https://b.example/", "https://a.example/"):
        places.add_visit(address, "")
    places.name_visit("https://a.example/", "Новости")
    places.name_visit("https://a.example/", "")
    assert [(p.address, p.title) for p in places.visits()] == [
        ("https://a.example/", "Новости"),
        ("https://b.example/", ""),
    ]
    assert places.visits()[0].matches("НОВОСТИ a.exam")
    assert not places.visits()[0].matches("новости b.example")


def test_only_web_pages_are_remembered(places: Places) -> None:
    for address in ("about:blank", "", "file:///C:/x", "data:text/html,x"):
        places.add_visit(address, "x")
        assert not places.add_bookmark(address, "x")
    assert places.visits() == places.bookmarks() == []


def test_old_visits_go_and_bookmarks_stay(places: Places, tmp_path: Path) -> None:
    places.add_visit("https://old.example/", "")
    places.add_bookmark("https://old.example/", "")
    old = (datetime.now(UTC) - timedelta(days=VISITS_KEPT_DAYS + 1)).isoformat()
    file = tmp_path / "browser" / PLACES_NAME
    with sqlite3.connect(file) as connection:
        connection.execute("UPDATE visits SET saved_at = ?", (old,))
        connection.execute("UPDATE bookmarks SET saved_at = ?", (old,))
    connection.close()
    places.add_visit("https://new.example/", "")
    assert [p.address for p in places.visits()] == ["https://new.example/"]
    assert places.is_bookmark("https://old.example/")


def test_cleared_history_cannot_be_read_in_the_file(places: Places, tmp_path: Path) -> None:
    places.add_visit("https://secret.example/", "Secret")
    places.add_bookmark("https://kept.example/", "")
    assert places.clear_visits()
    assert places.visits() == []
    assert places.is_bookmark("https://kept.example/")
    assert b"secret.example" not in (tmp_path / "browser" / PLACES_NAME).read_bytes()


def test_damaged_file_is_set_aside(places: Places, tmp_path: Path) -> None:
    folder = tmp_path / "browser"
    folder.mkdir()
    (folder / PLACES_NAME).write_bytes(b"not a database " * 500)
    assert places.bookmarks() == []
    assert places.add_bookmark("https://a.example/", "A")
    assert places.is_bookmark("https://a.example/")
    assert (folder / "places.damaged").is_file()


@pytest.mark.parametrize(
    ("typed", "address"),
    [
        ("", ""),
        ("  ", ""),
        ("example.com", "https://example.com"),
        ("http://example.com/a", "http://example.com/a"),
        ("javascript:alert(1)", None),
        ("two words.com", None),
        ("word", None),
    ],
)
def test_home_page_is_an_address_or_nothing(typed: str, address: str | None) -> None:
    assert normalize_home_page(typed) == address


def test_every_search_engine_has_a_first_page() -> None:
    assert start_page("duckduckgo") == start_page("unknown") == "https://duckduckgo.com/"
    assert start_page("yandex") == "https://yandex.com/"
