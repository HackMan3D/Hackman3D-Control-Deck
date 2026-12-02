from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QIcon,
    QPaintEvent,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
    QResizeEvent,
    QDragEnterEvent,
    QDropEvent,
    QMouseEvent,
)
from PySide6.QtWidgets import QSizePolicy, QToolButton, QWidget


class DropKeyButton(QToolButton):
    application_dropped = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        urls = event.mimeData().urls()
        if urls and urls[0].isLocalFile():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if not urls or not urls[0].isLocalFile():
            return
        self.application_dropped.emit(urls[0].toLocalFile())
        event.acceptProposedAction()


class DevicePreview(QWidget):
    control_selected = Signal(str)
    long_press_control_selected = Signal(str)
    application_dropped = Signal(str, str)
    add_control_requested = Signal()

    _SOURCE_WIDTH = 1536
    _SOURCE_HEIGHT = 1024
    _KEY_CENTERS = (
        (620, 230),
        (794, 260),
        (966, 292),
        (555, 363),
        (726, 397),
        (892, 432),
        (489, 511),
        (658, 545),
        (821, 579),
    )
    _CONNECTION_LED_CENTER = QPointF(1161, 191)
    _FEEDBACK_LED_START = QPointF(438, 718)
    _FEEDBACK_LED_END = QPointF(870, 816)
    _SLIM_SOURCE_WIDTH = 1450
    _SLIM_SOURCE_HEIGHT = 1086
    _SLIM_KEY_CENTERS = (
        (559, 350),
        (747, 390),
        (930, 433),
        (476, 505),
        (660, 552),
        (843, 602),
        (395, 663),
        (579, 716),
        (769, 773),
    )
    _SLIM_CONNECTION_LED_CENTER = QPointF(1112, 273)

    def __init__(self, image_path: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 250)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self._source = QPixmap(str(image_path))
        self._slim_source = QPixmap(str(image_path.with_name("hcd_base_slim.png")))
        self._slim_feedback_source = QPixmap(
            str(image_path.with_name("hcd_base_slim_feedback.png"))
        )
        self._scaled = QPixmap()
        self._slim_scaled = QPixmap()
        self._slim_feedback_scaled = QPixmap()
        self._image_rect = QRect()
        self._slim_image_rect = QRect()
        self._connection_active = False
        self._feedback_active = False
        self._model_identifier = ""
        self._key_count = 0
        self._potentiometer_count = 0
        self._pro_slider_value = 50
        self._pro_microphone_value = 50
        self._pro_second_fader = False
        self._pro_icon_size = 1
        self._base_long_press_icons: dict[str, QIcon] = {}
        self._base_long_press_cells: dict[str, QRect] = {}
        self._base_long_press_label = "Long press"
        self._knob_visible_controls: set[str] | None = None
        self._pro_colors = {
            "screen": "#080808",
            "key": "#171717",
            "border": "#404040",
            "header": "#FFFFFF",
            "led": "#F02020",
        }

        self.buttons: dict[str, QToolButton] = {}
        self._add_button: QToolButton | None = None
        self._configure_controls()

    def clear_model(self) -> None:
        """Show an empty detection area until a controller identifies itself."""
        self._model_identifier = ""
        self._key_count = 0
        self._potentiometer_count = 0
        self._connection_active = False
        self._feedback_active = False
        self._configure_controls()
        self.update()

    def set_model(
        self,
        model_identifier: str,
        key_count: int,
        potentiometer_count: int = 0,
    ) -> None:
        normalized_model = (
            model_identifier
            if model_identifier in {"HCD-BASE", "HCD-C3-TEST", "HCD-KNOB", "HCD-PLUS", "HCD-PRO"}
            else "HCD-BASE"
        )
        if (
            normalized_model == self._model_identifier
            and key_count == self._key_count
            and potentiometer_count == self._potentiometer_count
        ):
            return
        self._model_identifier = normalized_model
        self._key_count = max(1, key_count)
        self._potentiometer_count = max(0, potentiometer_count)
        self._configure_controls()
        self._layout_controls()
        self.update()

    def _configure_controls(self) -> None:
        for button in self.buttons.values():
            button.deleteLater()
        self.buttons.clear()
        if self._add_button is not None:
            self._add_button.deleteLater()
            self._add_button = None
        identifiers = [str(index) for index in range(1, self._key_count + 1)]
        identifiers.extend(
            f"P{index}" for index in range(1, self._potentiometer_count + 1)
        )
        for identifier in identifiers:
            button = DropKeyButton(self)
            button.setObjectName("deviceKey")
            button.setText(identifier)
            button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            button.setIconSize(QSize(28, 28))
            button.setProperty("selected", False)
            button.setProperty("active", False)
            button.clicked.connect(
                lambda checked=False, item=identifier: self.control_selected.emit(item)
            )
            button.application_dropped.connect(
                lambda path, item=identifier: self.application_dropped.emit(item, path)
            )
            self.buttons[identifier] = button
            button.show()
        if self._model_identifier == "HCD-KNOB":
            self._add_button = QToolButton(self)
            self._add_button.setObjectName("deviceKey")
            self._add_button.setText("+")
            self._add_button.setToolTip("Add a new carousel action")
            self._add_button.setProperty("addAction", True)
            self._add_button.clicked.connect(self.add_control_requested.emit)
            self._add_button.show()
        self._apply_pro_button_colors()

    def set_pro_colors(self, colors: dict[str, str]) -> None:
        for name in self._pro_colors:
            color = QColor(colors.get(name, self._pro_colors[name]))
            if color.isValid():
                self._pro_colors[name] = color.name(QColor.NameFormat.HexRgb).upper()
        self._apply_pro_button_colors()
        self.update()

    def set_base_long_press_preview(
        self,
        icons: dict[str, QIcon],
        label: str,
    ) -> None:
        self._base_long_press_icons = dict(icons)
        self._base_long_press_label = label
        if self._model_identifier in {"HCD-BASE", "HCD-C3-TEST"}:
            self.update()

    def set_knob_visible_controls(self, identifiers: set[str]) -> None:
        """Only show configured carousel entries, followed by the add button."""
        normalized = {str(identifier) for identifier in identifiers}
        if normalized == self._knob_visible_controls:
            return
        self._knob_visible_controls = normalized
        if self._model_identifier == "HCD-KNOB":
            self._layout_knob_controls()
            self.update()

    def _apply_pro_button_colors(self) -> None:
        if self._model_identifier != "HCD-PRO":
            for button in self.buttons.values():
                button.setStyleSheet("")
            return
        key = self._pro_colors["key"]
        header = self._pro_colors["header"]
        key_color = QColor(key)
        hover = (
            key_color.darker(106).name()
            if key_color.lightness() > 145
            else key_color.lighter(118).name()
        )
        pressed = (
            key_color.darker(114).name()
            if key_color.lightness() > 145
            else key_color.lighter(130).name()
        )
        style = f"""
            QToolButton#deviceKey {{
                background: {key};
                color: {header};
                border: none;
                border-radius: 10px;
                padding: 2px;
            }}
            QToolButton#deviceKey:hover {{
                background: {hover};
                border: none;
            }}
            QToolButton#deviceKey[selected=\"true\"] {{
                background: {key};
                border: 2px solid {header};
            }}
            QToolButton#deviceKey[active=\"true\"] {{
                background: {pressed};
                color: {header};
                border: 2px solid {header};
            }}
            QToolButton#deviceKey:pressed {{
                background: {pressed};
                border: 2px solid {header};
            }}
        """
        for button in self.buttons.values():
            # Mirror the physical Pro display: all three sizes are icon-only.
            button.setToolButtonStyle(Qt.ToolButtonIconOnly)
            button.setStyleSheet(style)

    def set_connection_active(self, active: bool) -> None:
        if self._connection_active == active:
            return
        self._connection_active = active
        self.update()

    def set_feedback_active(self, active: bool) -> None:
        if self._feedback_active == active:
            return
        self._feedback_active = active
        self.update()

    def set_pro_slider_value(self, value: int) -> None:
        normalized = max(0, min(100, int(value)))
        if normalized != self._pro_slider_value:
            self._pro_slider_value = normalized
            self.update()

    def set_pro_microphone_value(self, value: int) -> None:
        normalized = max(0, min(100, int(value)))
        if normalized != self._pro_microphone_value:
            self._pro_microphone_value = normalized
            self.update()

    def set_pro_second_fader(self, enabled: bool) -> None:
        normalized = bool(enabled)
        if normalized == self._pro_second_fader:
            return
        self._pro_second_fader = normalized
        self._layout_controls()
        self.update()

    def set_pro_icon_size(self, size: int) -> None:
        normalized = max(0, min(2, int(size)))
        if normalized == self._pro_icon_size:
            return
        self._pro_icon_size = normalized
        if self._model_identifier == "HCD-PRO":
            self._apply_pro_button_colors()
            self._layout_pro_controls()
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        if self._model_identifier == "HCD-PLUS":
            self._paint_plus_device(painter)
        elif self._model_identifier == "HCD-KNOB":
            self._paint_knob_device(painter)
        elif self._model_identifier == "HCD-PRO":
            self._paint_pro_device(painter)
        elif self._model_identifier == "HCD-C3-TEST":
            slim = (
                self._slim_feedback_scaled
                if self._feedback_active and not self._slim_feedback_scaled.isNull()
                else self._slim_scaled
            )
            if not slim.isNull():
                painter.drawPixmap(self._slim_image_rect, slim)
            self._paint_base_long_press_preview(painter)
        elif not self._scaled.isNull():
            if self._model_identifier == "HCD-BASE":
                painter.drawPixmap(self._image_rect, self._scaled)
                self._paint_base_long_press_preview(painter)

        scale = (
            self._slim_image_rect.width() / self._SLIM_SOURCE_WIDTH
            if self._model_identifier == "HCD-C3-TEST"
            else self._image_rect.width() / self._SOURCE_WIDTH
            if self._model_identifier == "HCD-BASE"
            else max(0.45, min(self.width() / 900, self.height() / 600))
        )
        if self._connection_active and self._model_identifier != "HCD-KNOB":
            self._paint_connection_led(painter, scale)
        if self._feedback_active and self._model_identifier not in {"HCD-C3-TEST", "HCD-KNOB"}:
            self._paint_feedback_led(painter, scale)

    def _paint_base_long_press_preview(self, painter: QPainter) -> None:
        self._base_long_press_cells.clear()
        image_rect = (
            self._slim_image_rect
            if self._model_identifier == "HCD-C3-TEST"
            else self._image_rect
        )
        source_width = (
            self._SLIM_SOURCE_WIDTH
            if self._model_identifier == "HCD-C3-TEST"
            else self._SOURCE_WIDTH
        )
        if image_rect.isEmpty():
            return
        scale = image_rect.width() / source_width
        cell_size = max(38, round(92 * scale))
        gap = max(4, round(9 * scale))
        padding = max(10, round(16 * scale))
        label_height = max(21, round(34 * scale))
        grid_size = cell_size * 3 + gap * 2
        panel_width = grid_size + padding * 2
        panel_height = grid_size + label_height + padding * 2
        margin = max(12, round(24 * scale))
        horizontal_offset = max(28, round(104 * scale))
        panel_left = image_rect.right() - panel_width - margin + horizontal_offset
        panel_left = min(panel_left, self.width() - panel_width - margin)
        panel = QRect(
            panel_left,
            image_rect.top() + margin,
            panel_width,
            panel_height,
        )

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(255, 255, 255, 145), max(1, round(scale))))
        painter.setBrush(QColor(8, 8, 8, 215))
        painter.drawRoundedRect(panel, max(6, round(10 * scale)), max(6, round(10 * scale)))
        painter.setPen(QColor(245, 245, 245))
        font = painter.font()
        font.setPixelSize(max(13, round(20 * scale)))
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(
            QRect(panel.left() + padding, panel.top() + padding, grid_size, label_height),
            Qt.AlignCenter,
            self._base_long_press_label,
        )

        grid_top = panel.top() + padding + label_height
        for index in range(1, 10):
            row = (index - 1) // 3
            column = (index - 1) % 3
            cell = QRect(
                panel.left() + padding + column * (cell_size + gap),
                grid_top + row * (cell_size + gap),
                cell_size,
                cell_size,
            )
            self._base_long_press_cells[str(index)] = cell
            painter.setPen(QPen(QColor(255, 255, 255, 115), 1))
            painter.setBrush(QColor(28, 28, 28, 235))
            painter.drawRoundedRect(cell, max(2, round(4 * scale)), max(2, round(4 * scale)))
            icon = self._base_long_press_icons.get(str(index))
            if icon is not None and not icon.isNull():
                inset = max(2, round(cell_size * 0.05))
                icon.paint(painter, cell.adjusted(inset, inset, -inset, -inset))
        painter.restore()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if (
            self._model_identifier in {"HCD-BASE", "HCD-C3-TEST"}
            and event.button() == Qt.LeftButton
        ):
            for identifier, cell in self._base_long_press_cells.items():
                if cell.contains(event.position().toPoint()):
                    self.long_press_control_selected.emit(identifier)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def _paint_plus_device(self, painter: QPainter) -> None:
        panel = self.rect().adjusted(
            max(20, self.width() // 18),
            max(24, self.height() // 16),
            -max(20, self.width() // 18),
            -max(24, self.height() // 16),
        )
        painter.save()
        painter.setPen(QPen(QColor("#555555"), 2))
        painter.setBrush(QColor("#111111"))
        painter.drawRoundedRect(panel, 30, 30)
        painter.setPen(QColor("#f1f1f1"))
        painter.drawText(
            panel.adjusted(24, 14, -24, -14),
            Qt.AlignTop | Qt.AlignLeft,
            "HCD PLUS",
        )
        pot_area_x = panel.left() + round(panel.width() * 0.14)
        for row in range(self._potentiometer_count):
            center = QPointF(
                pot_area_x,
                panel.top() + round(panel.height() * (0.36 + row * 0.35)),
            )
            radius = max(28, round(min(panel.width(), panel.height()) * 0.075))
            painter.setPen(QPen(QColor("#7a7a7a"), 3))
            painter.setBrush(QColor("#252525"))
            painter.drawEllipse(center, radius, radius)
        painter.restore()

    def _paint_knob_device(self, painter: QPainter) -> None:
        panel = self.rect().adjusted(22, max(36, self.height() // 4), -22, -max(36, self.height() // 4))
        painter.save()
        painter.setPen(QPen(QColor(255, 255, 255, 70), 2))
        painter.setBrush(QColor(8, 8, 10, 238))
        painter.drawRoundedRect(panel, 24, 24)
        painter.setPen(QColor("#FFFFFF"))
        font = painter.font()
        font.setBold(True)
        font.setPixelSize(max(16, round(panel.height() * 0.10)))
        painter.setFont(font)
        painter.drawText(panel.adjusted(24, 12, -24, -12), Qt.AlignTop, "KNOB DECK · CAROUSEL")
        painter.setPen(QColor(255, 255, 255, 110))
        painter.drawText(panel.adjusted(14, 0, -14, 0), Qt.AlignVCenter | Qt.AlignLeft, "‹")
        painter.drawText(panel.adjusted(14, 0, -14, 0), Qt.AlignVCenter | Qt.AlignRight, "›")
        painter.restore()

    def _paint_pro_device(self, painter: QPainter) -> None:
        panel = self._pro_panel()
        painter.save()
        screen_color = QColor(self._pro_colors["screen"])
        painter.setPen(QPen(QColor(self._pro_colors["border"]), 2))
        painter.setBrush(screen_color.darker(108))
        painter.drawRoundedRect(panel, 24, 24)

        screen = panel.adjusted(18, 18, -18, -18)
        painter.setPen(QPen(QColor(self._pro_colors["border"]), 1))
        painter.setBrush(screen_color)
        painter.drawRoundedRect(screen, 14, 14)

        painter.setPen(QColor(self._pro_colors["header"]))
        header_font = painter.font()
        header_font.setBold(True)
        header_font.setPixelSize(max(12, round(screen.height() * 0.035)))
        painter.setFont(header_font)
        painter.drawText(
            screen.adjusted(18, 8, -18, -8),
            Qt.AlignTop | Qt.AlignLeft,
            "HCD PRO · USB TOUCH DISPLAY",
        )
        slider_area = screen.adjusted(round(screen.width() * 0.92), 50, -14, -24)
        rail_x = slider_area.center().x()
        painter.setPen(QPen(QColor(self._pro_colors["border"]), 3))
        painter.drawLine(rail_x, slider_area.top(), rail_x, slider_area.bottom())
        knob_y = round(
            slider_area.bottom()
            - slider_area.height() * (self._pro_slider_value / 100.0)
        )
        painter.setPen(QPen(QColor(self._pro_colors["border"]), 2))
        painter.setBrush(QColor(self._pro_colors["header"]))
        painter.drawRoundedRect(rail_x - 12, knob_y - 7, 24, 14, 5, 5)
        if self._pro_second_fader:
            keys_area = screen.adjusted(20, 50, -round(screen.width() * 0.11), -24)
            microphone_x = round(keys_area.left() + keys_area.width() * 0.93)
            painter.setPen(QPen(QColor(self._pro_colors["border"]), 3))
            painter.drawLine(
                microphone_x, slider_area.top(), microphone_x, slider_area.bottom()
            )
            microphone_y = round(
                slider_area.bottom()
                - slider_area.height() * (self._pro_microphone_value / 100.0)
            )
            painter.setPen(QPen(QColor(self._pro_colors["border"]), 2))
            painter.setBrush(QColor(self._pro_colors["header"]))
            painter.drawRoundedRect(
                microphone_x - 12, microphone_y - 7, 24, 14, 5, 5
            )
        painter.restore()

    def _map_point(self, point: QPointF, scale: float) -> QPointF:
        return QPointF(
            self._image_rect.left() + point.x() * scale,
            self._image_rect.top() + point.y() * scale,
        )

    def _paint_connection_led(self, painter: QPainter, scale: float) -> None:
        if self._model_identifier == "HCD-PRO":
            panel = self._pro_panel().adjusted(18, 18, -18, -18)
            center = QPointF(panel.right() - 26, panel.top() + 22)
        elif self._model_identifier == "HCD-PLUS":
            panel = self._plus_panel()
            center = QPointF(panel.right() - 32, panel.top() + 32)
        elif self._model_identifier == "HCD-KNOB":
            panel = self.rect().adjusted(
                max(22, self.width() // 12),
                max(24, self.height() // 12),
                -max(22, self.width() // 12),
                -max(24, self.height() // 12),
            )
            center = QPointF(panel.right() - 30, panel.top() + 30)
        elif self._model_identifier == "HCD-C3-TEST":
            center = self._map_slim_point(self._SLIM_CONNECTION_LED_CENTER, scale)
        else:
            center = self._map_point(self._CONNECTION_LED_CENTER, scale)
        painter.save()
        painter.setCompositionMode(QPainter.CompositionMode_Screen)
        painter.setPen(Qt.NoPen)

        # Illuminate the plastic around the physical lens with a broad,
        # continuous falloff.
        glow_radius = max(14.0, 78.0 * scale)
        led = QColor(
            self._pro_colors["led"]
            if self._model_identifier == "HCD-PRO"
            else "#F02020"
        )
        glow = QRadialGradient(center, glow_radius)
        glow.setColorAt(0.0, QColor(led.red(), led.green(), led.blue(), 200))
        glow.setColorAt(0.2, QColor(led.red(), led.green(), led.blue(), 120))
        glow.setColorAt(0.48, QColor(led.red(), led.green(), led.blue(), 55))
        glow.setColorAt(0.75, QColor(led.red(), led.green(), led.blue(), 16))
        glow.setColorAt(1.0, QColor(led.red(), led.green(), led.blue(), 0))
        painter.setBrush(glow)
        painter.drawEllipse(center, glow_radius, glow_radius)
        painter.restore()

        # Saturate the lens in normal source-over mode. Screen blending here
        # would wash it out to pink or white.
        painter.save()
        painter.setPen(Qt.NoPen)
        core_radius = max(3.0, 9.0 * scale)
        core = QRadialGradient(center, core_radius)
        dark = led.darker(140)
        core.setColorAt(0.0, QColor(255, 255, 255, 245))
        core.setColorAt(0.22, QColor(led.red(), led.green(), led.blue(), 245))
        core.setColorAt(0.68, QColor(dark.red(), dark.green(), dark.blue(), 225))
        core.setColorAt(1.0, QColor(dark.red(), dark.green(), dark.blue(), 80))
        painter.setBrush(core)
        painter.drawEllipse(center, core_radius, core_radius)
        painter.restore()

    def _paint_feedback_led(self, painter: QPainter, scale: float) -> None:
        if self._model_identifier == "HCD-PRO":
            panel = self._pro_panel().adjusted(18, 18, -18, -18)
            start = QPointF(panel.left() + panel.width() * 0.38, panel.bottom() - 10)
            end = QPointF(panel.left() + panel.width() * 0.62, panel.bottom() - 10)
        elif self._model_identifier == "HCD-PLUS":
            panel = self._plus_panel()
            start = QPointF(panel.left() + panel.width() * 0.28, panel.bottom() - 18)
            end = QPointF(panel.left() + panel.width() * 0.68, panel.bottom() - 18)
        else:
            start = self._map_point(self._FEEDBACK_LED_START, scale)
            end = self._map_point(self._FEEDBACK_LED_END, scale)
        painter.save()
        painter.setCompositionMode(QPainter.CompositionMode_Screen)
        painter.setPen(Qt.NoPen)
        painter.setBrush(Qt.NoBrush)

        # Do not redraw the diffuser as a line: it already exists in the
        # product render. Overlapping radial blooms create an area of light
        # that spills naturally onto the front panel above and below it.
        sample_count = 13
        for index in range(sample_count):
            amount = index / (sample_count - 1)
            point = QPointF(
                start.x() + (end.x() - start.x()) * amount,
                start.y() + (end.y() - start.y()) * amount,
            )
            for radius, center_alpha in ((100.0, 24), (66.0, 38), (40.0, 60)):
                scaled_radius = max(8.0, radius * scale)
                bloom = QRadialGradient(point, scaled_radius)
                bloom.setColorAt(0.0, QColor(248, 252, 255, center_alpha))
                bloom.setColorAt(0.32, QColor(238, 247, 255, center_alpha * 2 // 3))
                bloom.setColorAt(0.7, QColor(220, 235, 255, center_alpha // 5))
                bloom.setColorAt(1.0, QColor(210, 230, 255, 0))
                painter.setBrush(bloom)
                painter.drawEllipse(point, scaled_radius, scaled_radius)
        painter.restore()

    def _map_slim_point(self, point: QPointF, scale: float) -> QPointF:
        return QPointF(
            self._slim_image_rect.left() + point.x() * scale,
            self._slim_image_rect.top() + point.y() * scale,
        )

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._source.isNull():
            return

        scaled = self._source.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        offset_x = (self.width() - scaled.width()) // 2
        offset_y = (self.height() - scaled.height()) // 2
        self._scaled = scaled
        self._image_rect = QRect(offset_x, offset_y, scaled.width(), scaled.height())
        if not self._slim_source.isNull():
            slim_scaled = self._slim_source.scaled(
                self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
            slim_offset_x = (self.width() - slim_scaled.width()) // 2
            slim_offset_y = (self.height() - slim_scaled.height()) // 2
            self._slim_scaled = slim_scaled
            self._slim_image_rect = QRect(
                slim_offset_x, slim_offset_y, slim_scaled.width(), slim_scaled.height()
            )
        if not self._slim_feedback_source.isNull():
            self._slim_feedback_scaled = self._slim_feedback_source.scaled(
                self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
        self._layout_controls()
        self.update()

    def _layout_controls(self) -> None:
        if not self.buttons:
            return
        if self._model_identifier == "HCD-PLUS":
            self._layout_plus_controls()
            return
        if self._model_identifier == "HCD-KNOB":
            self._layout_knob_controls()
            return
        if self._model_identifier == "HCD-PRO":
            self._layout_pro_controls()
            return
        if self._model_identifier == "HCD-C3-TEST":
            self._layout_slim_controls()
            return
        scale = self._scaled.width() / self._SOURCE_WIDTH
        button_width = max(48, round(148 * scale))
        button_height = max(42, round(118 * scale))
        icon_size = max(20, round(62 * scale))
        for index, center in enumerate(self._KEY_CENTERS, start=1):
            center_x = self._image_rect.left() + round(center[0] * scale)
            center_y = self._image_rect.top() + round(center[1] * scale)
            button = self.buttons[str(index)]
            button.setIconSize(QSize(icon_size, icon_size))
            button.setGeometry(
                QRect(
                    center_x - button_width // 2,
                    center_y - button_height // 2,
                    button_width,
                    button_height,
                )
            )
            button.raise_()

    def _layout_slim_controls(self) -> None:
        if self._slim_scaled.isNull():
            return
        scale = self._slim_scaled.width() / self._SLIM_SOURCE_WIDTH
        button_width = max(48, round(155 * scale))
        button_height = max(42, round(124 * scale))
        icon_size = max(20, round(66 * scale))
        for index, center in enumerate(self._SLIM_KEY_CENTERS, start=1):
            button = self.buttons.get(str(index))
            if button is None:
                continue
            center_x = self._slim_image_rect.left() + round(center[0] * scale)
            center_y = self._slim_image_rect.top() + round(center[1] * scale)
            button.setIconSize(QSize(icon_size, icon_size))
            button.setGeometry(
                center_x - button_width // 2,
                center_y - button_height // 2,
                button_width,
                button_height,
            )
            button.raise_()

    def _layout_knob_controls(self) -> None:
        panel = self.rect().adjusted(22, max(36, self.height() // 4), -22, -max(36, self.height() // 4))
        area = panel.adjusted(42, 46, -42, -22)
        visible_ids = self._knob_visible_controls
        ordered = [
            self.buttons[key]
            for key in sorted(self.buttons, key=lambda value: int(value))
            if visible_ids is None or key in visible_ids
        ]
        for key, button in self.buttons.items():
            button.setVisible(visible_ids is None or key in visible_ids)
        if self._add_button is not None:
            ordered.append(self._add_button)
            self._add_button.show()
        item_count = len(ordered)
        columns = max(1, item_count)
        rows = 1
        cell_width = area.width() / columns
        cell_height = area.height() / rows
        button_width = max(46, round(cell_width * 0.84))
        button_height = max(46, round(cell_height * 0.80))
        icon_size = max(20, round(min(button_width, button_height) * 0.42))
        for position, button in enumerate(ordered):
            row, column = divmod(position, columns)
            center_x = round(area.left() + (column + 0.5) * cell_width)
            center_y = round(area.top() + (row + 0.5) * cell_height)
            button.setIconSize(QSize(icon_size, icon_size))
            button.setGeometry(
                center_x - button_width // 2,
                center_y - button_height // 2,
                button_width,
                button_height,
            )
            button.raise_()

    def _layout_plus_controls(self) -> None:
        panel = self._plus_panel()
        encoder_width = round(panel.width() * 0.25)
        keys_left = panel.left() + encoder_width
        keys_width = panel.width() - encoder_width - round(panel.width() * 0.04)
        columns = 4
        rows = max(1, (self._key_count + columns - 1) // columns)
        cell_width = keys_width / columns
        usable_height = panel.height() * 0.78
        cell_height = usable_height / rows
        button_width = max(54, round(cell_width * 0.72))
        button_height = max(48, round(cell_height * 0.68))
        icon_size = max(20, round(min(button_width, button_height) * 0.42))
        for index in range(1, self._key_count + 1):
            row = (index - 1) // columns
            column = (index - 1) % columns
            center_x = keys_left + round((column + 0.5) * cell_width)
            center_y = panel.top() + round(
                panel.height() * 0.16 + (row + 0.5) * cell_height
            )
            button = self.buttons[str(index)]
            button.setVisible(not self._pro_second_fader or column != 6)
            button.setIconSize(QSize(icon_size, icon_size))
            button.setGeometry(
                center_x - button_width // 2,
                center_y - button_height // 2,
                button_width,
                button_height,
            )
            button.raise_()

        pot_x = panel.left() + round(panel.width() * 0.13)
        for index in range(1, self._potentiometer_count + 1):
            center_y = panel.top() + round(
                panel.height() * (0.36 + (index - 1) * 0.35)
            )
            click_button = self.buttons[f"P{index}"]
            click_button.setText(f"ENCODER {index}")
            click_button.setGeometry(pot_x - 52, center_y - 42, 104, 84)
            click_button.raise_()

    def _plus_panel(self) -> QRect:
        return self.rect().adjusted(
            max(20, self.width() // 18),
            max(24, self.height() // 16),
            -max(20, self.width() // 18),
            -max(24, self.height() // 16),
        )

    def _layout_pro_controls(self) -> None:
        panel = self._pro_panel()
        screen = panel.adjusted(26, 58, -round(panel.width() * 0.11), -34)
        columns = 7
        rows = max(1, (self._key_count + columns - 1) // columns)
        gap = max(6, round(min(screen.width(), screen.height()) * 0.018))
        cell_width = (screen.width() - gap * (columns - 1)) / columns
        cell_height = (screen.height() - gap * (rows - 1)) / rows
        # Match the clearly separated physical footprints: small, medium and
        # full-key.  The old 0.84/1.0 pair looked virtually identical once an
        # app icon's transparent margins were taken into account.
        icon_ratio = {0: 0.53, 1: 0.75, 2: 1.0}[self._pro_icon_size]
        for index in range(1, self._key_count + 1):
            row = (index - 1) // columns
            column = (index - 1) % columns
            button = self.buttons[str(index)]
            button.setVisible(not self._pro_second_fader or column != 6)
            button.setIconSize(
                QSize(
                    max(24, round(min(cell_width, cell_height) * icon_ratio)),
                    max(24, round(min(cell_width, cell_height) * icon_ratio)),
                )
            )
            button.setGeometry(
                round(screen.left() + column * (cell_width + gap)),
                round(screen.top() + row * (cell_height + gap)),
                round(cell_width),
                round(cell_height),
            )
            button.raise_()

    def _pro_panel(self) -> QRect:
        horizontal = max(18, self.width() // 20)
        vertical = max(24, self.height() // 14)
        return self.rect().adjusted(horizontal, vertical, -horizontal, -vertical)
