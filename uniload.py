"""UniLoad Pro v13.0 application launcher.

Delegates directly to the decoupled Windows Explorer-style UI (uniload_ui) backed
by the hardened core foundation (uniload_core). Legacy v12.0 UI code is removed.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _configure_frozen_runtime() -> None:
    """Append bundled runtime tool directories to PATH when running from a frozen EXE."""
    if not getattr(sys, "frozen", False):
        return

    candidates: list[Path] = [Path(sys.executable).resolve().parent]
    meipass = getattr(sys, "_MEIPASS", None)
    if isinstance(meipass, str) and meipass:
        candidates.append(Path(meipass).resolve())

    current_path = os.environ.get("PATH", "")
    existing_entries = {p.lower() for p in current_path.split(os.pathsep) if p}
    additions: list[str] = []

    for folder in candidates:
        has_tools = (folder / "deno.exe").is_file() or (folder / "ffmpeg.exe").is_file()
        folder_str = str(folder)
        if has_tools and folder_str.lower() not in existing_entries:
            additions.append(folder_str)
            existing_entries.add(folder_str.lower())

    if additions:
        suffix = os.pathsep.join(additions)
        os.environ["PATH"] = f"{current_path}{os.pathsep}{suffix}" if current_path else suffix


def main() -> int:
    """Launch UniLoad Pro."""
    _configure_frozen_runtime()

    # yt-dlp is chosen before anything imports it: a verified update, or the bundled copy
    from uniload_core import ytdlp_update

    if len(sys.argv) == 5 and sys.argv[1] == ytdlp_update.SELF_TEST_FLAG:
        # Separate process started by the updater to test a downloaded copy; no window
        return ytdlp_update.run_self_test(Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]))
    ytdlp_update.activate_installed_update()

    from uniload_ui.v13_app import run_v13_ui

    return run_v13_ui()


if __name__ == "__main__":
    sys.exit(main())
