"""Window and input functions for the system Ghost runs on. The rest of the app imports them from here."""

from __future__ import annotations

import sys

IS_MAC = sys.platform == "darwin"

if IS_MAC:
    from src.mac_backend import (  # noqa: F401
        MK_LBUTTON, MK_MBUTTON, MK_RBUTTON, InputListener, client_to_screen, enable_dpi_awareness, find_popup,
        get_client_size, get_foreground_root_window, get_root_window_at_point, get_window_target, is_key_down,
        is_on_other_desktop, is_sensitive_window, is_window_matching_target, list_visible_windows,
        resolve_target_hwnd, screen_to_client, window_exists,
    )
    from src.mac_backend import MacBackend as InputBackend  # noqa: F401
else:
    from src.win32_backend import (  # noqa: F401
        MK_LBUTTON, MK_MBUTTON, MK_RBUTTON, InputListener, client_to_screen, enable_dpi_awareness, find_popup,
        get_client_size, get_foreground_root_window, get_root_window_at_point, get_window_target, is_key_down,
        is_on_other_desktop, is_sensitive_window, is_window_matching_target, list_visible_windows,
        resolve_target_hwnd, screen_to_client, window_exists,
    )
    from src.win32_backend import Win32Backend as InputBackend  # noqa: F401
