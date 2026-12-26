"""On a Mac: skip the tests of the Windows API, and let the shared ones use the Mac's own key objects."""

import sys
import types

if sys.platform == "darwin":
    from src import mac_keys

    collect_ignore = ["test_win32_backend.py", "test_desktops.py", "test_popups_and_stop.py", "test_safe_playback.py"]
    pynput = types.ModuleType("pynput")  # the tests import it; the Mac app doesn't use it
    pynput.keyboard = pynput.mouse = mac_keys
    sys.modules.setdefault("pynput", pynput)
