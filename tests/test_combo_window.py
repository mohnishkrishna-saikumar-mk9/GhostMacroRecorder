"""The main window counts, shows and deletes combos as single steps."""

from __future__ import annotations

import pytest

from src.models import AppSettings, MacroEvent, WindowTarget

CTRL = 0xA2
TARGET = WindowTarget(hwnd=555, title="T", process_name="t.exe")


@pytest.fixture
def window(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from src.gui import window as module

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(module, "SETTINGS_PATH", tmp_path / "config.json")
    monkeypatch.setattr(module, "MACROS_DIR", tmp_path / "macros")
    monkeypatch.setattr(module.GlobalHotkeyManager, "start", lambda self: None)
    monkeypatch.setattr(module.QtTray, "start", lambda self: None)
    win = module.MainWindow(start_hidden=True)
    win.settings = AppSettings(repeat_count=2)
    yield win
    win._is_closing = True
    win.ticker.stop()
    win.deleteLater()
    app.processEvents()


def test_speed_goes_in_steps_of_five_hundredths(window) -> None:
    from src.gui import window as module

    window.settings = AppSettings(speed=1.35)
    window._load_settings_into_ui()
    assert window.lbl_speed.text() == "1.35×"
    window.btn_faster.click()
    assert window.settings.speed == 1.4 and window.lbl_speed.text() == "1.40×"
    window.btn_slower.click()
    window.btn_slower.click()
    assert window.settings.speed == 1.3
    assert AppSettings.load(module.SETTINGS_PATH).speed == 1.3  # survives a restart
    window.slider_speed.setValue(0)
    assert window.settings.speed == 0.25
    window.slider_speed.setValue(999)
    window.btn_faster.click()
    assert window.settings.speed == 5.0


def key(t: float, down: bool, vk: int) -> MacroEvent:
    return MacroEvent(timestamp=t, event_type="key_down" if down else "key_up", target=TARGET, vk_code=vk)


def test_window_counts_and_deletes_combos_as_steps(window) -> None:
    window.macro.events = [
        key(0, True, CTRL), key(.1, True, 0x43), key(.2, False, 0x43), key(.3, True, 0x56), key(.4, False, 0x56),
        key(.5, False, CTRL), key(1, True, 0x41), key(1.1, False, 0x41),
    ]
    window._rebuild_steps()
    assert window.model.rowCount() == 4  # Ctrl + C, Ctrl + V, A down, A up
    assert window.summary_vals["steps"].text().startswith("4 steps")
    assert "8 steps" in window.lbl_estimate.text()  # 2 loops x 4

    window._update_play_progress(1, 2, 5, 8)
    assert "step 2/4" in window.lbl_status.text()

    window.table.selectRow(0)
    window.delete_selected()
    assert [e.vk_code for e in window.macro.events] == [CTRL, 0x56, 0x56, CTRL, 0x41, 0x41]
    assert window.model.rowCount() == 3
    window.table.selectRow(0)
    window.delete_selected()
    assert [e.vk_code for e in window.macro.events] == [0x41, 0x41]
