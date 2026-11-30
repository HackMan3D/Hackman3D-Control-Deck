from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


class ShortcutRecorderEdit(QLineEdit):
    shortcut_captured = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._recording = False
        self.setPlaceholderText("Click 'Record' or type e.g. CMD+A")

    def start_recording(self) -> None:
        self._recording = True
        self.clear()
        self.setPlaceholderText("Press your key combination now...")
        self.setFocus()

    def stop_recording(self) -> None:
        self._recording = False
        self.setPlaceholderText("Click 'Record' or type e.g. CMD+A")

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self._recording:
            super().keyPressEvent(event)
            return

        key = event.key()
        if key in (
            Qt.Key.Key_unknown,
            Qt.Key.Key_Control,
            Qt.Key.Key_Shift,
            Qt.Key.Key_Alt,
            Qt.Key.Key_Meta,
        ):
            return

        parts: list[str] = []
        mods = event.modifiers()
        # Note: On macOS Qt maps Command to ControlModifier and physical Ctrl to MetaModifier.
        if mods & Qt.KeyboardModifier.ControlModifier:
            parts.append("CMD")
        if mods & Qt.KeyboardModifier.MetaModifier:
            parts.append("CTRL")
        if mods & Qt.KeyboardModifier.AltModifier:
            parts.append("ALT")
        if mods & Qt.KeyboardModifier.ShiftModifier:
            parts.append("SHIFT")

        special_names = {
            Qt.Key.Key_Return: "ENTER",
            Qt.Key.Key_Enter: "ENTER",
            Qt.Key.Key_Escape: "ESC",
            Qt.Key.Key_Space: "SPACE",
            Qt.Key.Key_Tab: "TAB",
            Qt.Key.Key_Backspace: "BACKSPACE",
            Qt.Key.Key_Delete: "DELETE",
            Qt.Key.Key_Up: "UP",
            Qt.Key.Key_Down: "DOWN",
            Qt.Key.Key_Left: "LEFT",
            Qt.Key.Key_Right: "RIGHT",
            Qt.Key.Key_Comma: "COMMA",
        }
        for n in range(1, 13):
            special_names[getattr(Qt.Key, f"Key_F{n}")] = f"F{n}"

        if key in special_names:
            parts.append(special_names[key])
        else:
            text = event.text().strip().upper()
            if text and text.isprintable():
                parts.append("COMMA" if text == "," else text)
            elif Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
                parts.append(chr(key))
            elif Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
                parts.append(chr(key))

        if parts:
            combo = "+".join(parts)
            self.setText(combo)
            self.stop_recording()
            self.shortcut_captured.emit(combo)


class MacroBuilderDialog(QDialog):
    def __init__(self, initial_value: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Shortcut Sequence & Macro Builder")
        self.resize(460, 420)

        layout = QVBoxLayout(self)

        intro = QLabel(
            "Build a multi-step sequence of keyboard shortcuts and delays. "
            "Record keys directly or add steps below."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        # Row 1: Shortcut recorder + Add button
        shortcut_row = QHBoxLayout()
        self._recorder = ShortcutRecorderEdit(self)
        self._record_btn = QPushButton("Record")
        self._record_btn.clicked.connect(self._toggle_record)
        self._add_shortcut_btn = QPushButton("+ Add Shortcut")
        self._add_shortcut_btn.clicked.connect(self._add_shortcut)
        self._recorder.shortcut_captured.connect(self._on_shortcut_captured)
        shortcut_row.addWidget(self._recorder, 1)
        shortcut_row.addWidget(self._record_btn)
        shortcut_row.addWidget(self._add_shortcut_btn)
        layout.addLayout(shortcut_row)

        # Row 2: Delay spinbox + Add button
        delay_row = QHBoxLayout()
        delay_row.addWidget(QLabel("Pause / Delay:"))
        self._delay_spin = QSpinBox()
        self._delay_spin.setRange(10, 10000)
        self._delay_spin.setSingleStep(50)
        self._delay_spin.setValue(100)
        self._delay_spin.setSuffix(" ms")
        self._add_delay_btn = QPushButton("+ Add Delay")
        self._add_delay_btn.clicked.connect(self._add_delay)
        delay_row.addWidget(self._delay_spin)
        delay_row.addWidget(self._add_delay_btn)
        delay_row.addStretch()
        layout.addLayout(delay_row)

        # Step list
        self._list = QListWidget()
        layout.addWidget(self._list, 1)

        # Reorder / Remove controls
        edit_row = QHBoxLayout()
        up_btn = QPushButton("Move Up")
        up_btn.clicked.connect(self._move_up)
        down_btn = QPushButton("Move Down")
        down_btn.clicked.connect(self._move_down)
        remove_btn = QPushButton("Remove")
        remove_btn.clicked.connect(self._remove_selected)
        clear_btn = QPushButton("Clear All")
        clear_btn.clicked.connect(self._list.clear)
        edit_row.addWidget(up_btn)
        edit_row.addWidget(down_btn)
        edit_row.addWidget(remove_btn)
        edit_row.addStretch()
        edit_row.addWidget(clear_btn)
        layout.addLayout(edit_row)

        # Dialog buttons
        bottom_row = QHBoxLayout()
        bottom_row.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        apply_btn = QPushButton("Apply Sequence", objectName="accent")
        apply_btn.clicked.connect(self.accept)
        bottom_row.addWidget(cancel_btn)
        bottom_row.addWidget(apply_btn)
        layout.addLayout(bottom_row)

        self._load_initial(initial_value)

    def _load_initial(self, value: str) -> None:
        for raw in (part.strip() for part in value.split(",")):
            if not raw:
                continue
            upper = raw.upper()
            if upper.startswith(("DELAY:", "WAIT:", "SLEEP:")):
                token = raw.split(":", 1)[1].strip().lower()
                if token.endswith("ms"):
                    ms = int(float(token[:-2].strip()))
                elif token.endswith("s"):
                    ms = int(float(token[:-1].strip()) * 1000)
                else:
                    ms = int(float(token))
                self._append_step(f"DELAY:{ms}", f"Delay: {ms} ms")
            else:
                self._append_step(upper, f"Shortcut: {upper}")

    def _append_step(self, raw_token: str, display_text: str) -> None:
        item = QListWidgetItem(display_text)
        item.setData(Qt.ItemDataRole.UserRole, raw_token)
        self._list.addItem(item)
        self._list.setCurrentItem(item)

    def _toggle_record(self) -> None:
        self._record_btn.setText("Listening...")
        self._recorder.start_recording()

    def _on_shortcut_captured(self, combo: str) -> None:
        self._record_btn.setText("Record")
        self._append_step(combo, f"Shortcut: {combo}")
        self._recorder.clear()

    def _add_shortcut(self) -> None:
        self._recorder.stop_recording()
        self._record_btn.setText("Record")
        combo = self._recorder.text().strip().upper()
        if not combo:
            return
        self._append_step(combo, f"Shortcut: {combo}")
        self._recorder.clear()

    def _add_delay(self) -> None:
        ms = self._delay_spin.value()
        self._append_step(f"DELAY:{ms}", f"Delay: {ms} ms")

    def _move_up(self) -> None:
        row = self._list.currentRow()
        if row > 0:
            item = self._list.takeItem(row)
            self._list.insertItem(row - 1, item)
            self._list.setCurrentRow(row - 1)

    def _move_down(self) -> None:
        row = self._list.currentRow()
        if 0 <= row < self._list.count() - 1:
            item = self._list.takeItem(row)
            self._list.insertItem(row + 1, item)
            self._list.setCurrentRow(row + 1)

    def _remove_selected(self) -> None:
        row = self._list.currentRow()
        if row >= 0:
            self._list.takeItem(row)

    def sequence_value(self) -> str:
        tokens: list[str] = []
        for i in range(self._list.count()):
            item = self._list.item(i)
            if item is not None:
                tokens.append(str(item.data(Qt.ItemDataRole.UserRole)))
        return ", ".join(tokens)
