"""Entry point of Ghost's engine. The window (app/) starts it; see src/engine.py."""

from __future__ import annotations

import sys

from src.app_paths import get_user_data_dir
from src.backend import enable_dpi_awareness


def _install_error_log() -> None:
    """Nobody sees this program's output: write any error to error.log in the settings folder."""
    import time
    import traceback

    log_path = get_user_data_dir() / "error.log"

    def hook(exc_type, exc, tb) -> None:
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
                f.write("".join(traceback.format_exception(exc_type, exc, tb)))
        except OSError:
            pass

    sys.excepthook = hook


if __name__ == "__main__":
    _install_error_log()
    enable_dpi_awareness()  # recording uses physical pixels
    from src.engine import main

    main()
