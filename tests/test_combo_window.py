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
    assert window.model.rowCount() == 3  # Ctrl + C, Ctrl + V, A
    assert window.summary_vals["steps"].text().startswith("3 steps")
    assert "6 steps" in window.lbl_estimate.text()  # 2 loops x 3

    window._update_play_progress(1, 2, 5, 8)
    assert "step 2/3" in window.lbl_status.text()

    window.table.selectRow(0)
    window.delete_selected()
    assert [e.vk_code for e in window.macro.events] == [CTRL, 0x56, 0x56, CTRL, 0x41, 0x41]
    assert window.model.rowCount() == 2
    window.table.selectRow(0)
    window.delete_selected()
    assert [e.vk_code for e in window.macro.events] == [0x41, 0x41]


def mouse(t: float, what: str, x: int) -> MacroEvent:
    return MacroEvent(timestamp=t, event_type=f"mouse_{what}", target=TARGET, button="left", rel_x=x, rel_y=5)


def record(window) -> None:
    window.macro.events = [mouse(0, "down", 10), mouse(.1, "up", 10), mouse(1, "move", 30),
                           mouse(2, "down", 50), mouse(2.1, "up", 50)]
    window._set_dirty(True)
    window._rebuild_steps()


def test_every_edit_can_be_undone(window, monkeypatch) -> None:
    from src.gui import window as module

    record(window)
    before = list(window.macro.events)
    window.undo()  # nothing to undo yet
    assert window.macro.events == before and not window.btn_undo.isEnabled()

    class Dialog:
        def __init__(self, title, wait, where, parent):
            assert (title, round(wait, 3), where) == ("Step 3 · Left Click", 1.0, (50, 5))

        def exec(self):
            return True

        def values(self):
            return 3.0, (80, 5)

    monkeypatch.setattr(module, "StepDialog", Dialog)
    window.table.selectRow(2)
    window.edit_selected()
    edited = list(window.macro.events)
    assert [(e.timestamp, e.rel_x) for e in edited[3:]] == [(4, 80), (pytest.approx(4.1), 80)]
    window.trim_mouse_moves()
    window.table.selectRow(0)
    window.delete_selected()
    assert window.model.rowCount() == 1
    window.undo()
    window.undo()
    assert window.macro.events == edited
    window.undo()
    assert window.macro.events == before
    window.redo()
    assert window.macro.events == edited
    window.trim_mouse_moves()
    assert not window.btn_redo.isEnabled()  # a new edit replaces what was undone


def test_saved_macros_open_from_the_side_panel(window, monkeypatch) -> None:
    from src.gui import window as module

    record(window)
    asked = []
    path = module.MACROS_DIR / "One.json"
    monkeypatch.setattr(module.QFileDialog, "getSaveFileName", lambda *a: asked.append(1) or (str(path), ""))
    assert window.save_macro() and path.exists()
    window.trim_mouse_moves()
    assert window.lbl_macro.toolTip() == "Not saved yet"
    assert window.save_macro() and len(asked) == 1  # the second save goes into the same file
    items = window.library.list
    assert [items.item(i).text() for i in range(items.count())] == ["One"]

    window.new_macro()
    assert window.model.rowCount() == 0 and window.library.current is None
    window.library.chosen.emit(str(path))
    assert window.model.rowCount() == 2 and window.library.current == path
    assert not window._undo and not window._dirty

    window.trim_mouse_moves()
    window.table.selectRow(0)
    window.delete_selected()
    monkeypatch.setattr(window, "_confirm_discard", lambda _what: False)
    window.library.chosen.emit(str(path))  # "Cancel" keeps the unsaved work
    assert window.model.rowCount() == 1


def test_the_step_being_played_is_marked(window) -> None:
    record(window)
    window._update_play_progress(1, 1, 4, 5)
    assert window.model.playing_row == 2
    window._runs_left = 1
    window._update_play_ui(False, "Playback complete.")
    assert window.model.playing_row == -1
    window._show_step_at(1)
    assert [i.row() for i in window.table.selectionModel().selectedRows()] == [0]


def test_panels_fit_a_small_window(window) -> None:
    window.resize(1000, 620)
    window._fit_panels()
    assert window.sidebar.isHidden() and not window.right.isHidden()
    window._toggle_sidebar()
    assert not window.sidebar.isHidden() and window.right.isHidden()
    window.resize(1300, 800)
    window._fit_panels()
    assert not window.sidebar.isHidden() and not window.right.isHidden()
