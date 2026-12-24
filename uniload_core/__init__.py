"""UniLoad Pro core package."""

from __future__ import annotations

import os

from uniload_core.config import APP_NAME, APP_VERSION, APP_VERSION_NUMBER

__all__ = ["APP_NAME", "APP_VERSION", "APP_VERSION_NUMBER"]

# yt-dlp runs plugins from the user's folders and from the folder of the EXE. Nobody checks
# them, unlike yt-dlp and its updates. Set here because this runs before yt-dlp is imported.
os.environ["YTDLP_NO_PLUGINS"] = "1"
