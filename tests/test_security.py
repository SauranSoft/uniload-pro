"""Unit tests for SSRF defense, path sanitization, log redaction, and hashing."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from uniload_core.security import (
    InvalidURLError,
    PathSecurityError,
    SecurityError,
    SSRFBlockedError,
    compute_file_sha256,
    ensure_path_within_base,
    extract_filename_from_disposition,
    host_matches_domain,
    sanitize_filename,
    sanitize_folder_name,
    sanitize_log_text,
    sanitize_url_for_log,
    validate_redirect,
    validate_url,
    verify_file_checksum,
)


def test_validate_url_normalization() -> None:
    cleaned = validate_url(
        "\ufeff  HTTPS://Example.COM/Path/File.ZIP?k=1#section ",
        resolve_dns=False,
    )
    assert cleaned == "https://example.com/Path/File.ZIP?k=1"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "file:///C:/Windows/win.ini",
        "ftp://example.com/file.zip",
        "javascript:alert(1)",
        "http://example.com/a\r\nb",
        "https://example.com:99999/test",
    ],
)
def test_validate_url_rejects_malformed_and_bad_schemes(bad_url: str) -> None:
    with pytest.raises(InvalidURLError):
        validate_url(bad_url, resolve_dns=False)


@pytest.mark.parametrize(
    "ssrf_url",
    [
        "http://127.0.0.1/secret",
        "http://localhost/admin",
        "http://sub.localhost/test",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal",
        "http://192.168.1.1/router",
        "http://[::1]/loopback",
    ],
)
def test_validate_url_blocks_ssrf_targets(ssrf_url: str) -> None:
    with pytest.raises(SSRFBlockedError):
        validate_url(ssrf_url, allow_private_ips=False, resolve_dns=True)


def test_validate_redirect_blocks_https_downgrade() -> None:
    with pytest.raises(SecurityError):
        validate_redirect(
            "https://127.0.0.1/file.zip",
            "http://127.0.0.1/file.zip",
            allow_private_ips=True,
        )


def test_sanitize_filename_and_folder_windows_rules() -> None:
    assert sanitize_filename("../../CON.exe") == "_CON.exe"
    assert sanitize_filename("..\\..\\NUL.txt") == "_NUL.txt"
    assert sanitize_filename("...") == "downloaded_file.bin"
    assert sanitize_filename("bad:name*?.zip") == "bad_name__.zip"
    assert sanitize_folder_name("COM1") == "_COM1"
    assert sanitize_folder_name("..") == "unknown_source"


def test_extract_filename_from_disposition() -> None:
    header = "attachment; filename*=UTF-8''my%20archive%20v1.zip"
    assert extract_filename_from_disposition(header) == "my archive v1.zip"
    assert extract_filename_from_disposition('attachment; filename="../../CON.exe"') == "_CON.exe"
    assert extract_filename_from_disposition(None) is None


def test_ensure_path_within_base(tmp_path: Path) -> None:
    inside = tmp_path / "sub" / "file.bin"
    assert ensure_path_within_base(tmp_path, inside) == inside.resolve()

    with pytest.raises(PathSecurityError):
        ensure_path_within_base(tmp_path, tmp_path / ".." / "escape.bin")

    with pytest.raises(PathSecurityError):
        ensure_path_within_base(tmp_path, tmp_path, allow_equal=False)


def test_log_sanitization_redacts_tokens_and_newlines() -> None:
    raw = "https://user:pass@cdn.example.com/dl?token=secret123&sig=abc#frag"
    assert sanitize_url_for_log(raw) == "https://cdn.example.com/dl?<redacted>"
    log_line = sanitize_log_text(f"Failed {raw}\r\nINJECTED")
    assert "secret123" not in log_line
    assert "pass" not in log_line
    assert "\n" not in log_line


def test_host_matches_domain_exact_and_subdomain() -> None:
    assert host_matches_domain("youtube.com", "youtube.com") is True
    assert host_matches_domain("music.youtube.com", "youtube.com") is True
    assert host_matches_domain("notyoutube.com", "youtube.com") is False
    assert host_matches_domain("youtube.com.evil.org", "youtube.com") is False


def test_checksum_verification(tmp_path: Path) -> None:
    sample = tmp_path / "sample.bin"
    payload = b"UniLoad Pro integrity test payload"
    sample.write_bytes(payload)

    expected_sha256 = hashlib.sha256(payload).hexdigest()
    expected_md5 = hashlib.md5(payload, usedforsecurity=False).hexdigest()

    assert compute_file_sha256(sample) == expected_sha256
    assert verify_file_checksum(sample, expected_sha256, "sha256") is True
    assert verify_file_checksum(sample, "0" * 64, "sha256") is False
    assert verify_file_checksum(sample, expected_md5, "md5") is True

    with pytest.raises(SecurityError):
        verify_file_checksum(sample, expected_sha256, "sha1")
