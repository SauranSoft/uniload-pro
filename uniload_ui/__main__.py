"""Package entrypoint enabling `python -m uniload_ui`."""

from __future__ import annotations

import sys

from uniload_ui.v13_app import run_v13_ui

if __name__ == "__main__":
    sys.exit(run_v13_ui())
