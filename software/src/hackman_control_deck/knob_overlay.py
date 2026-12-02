from __future__ import annotations

import base64
import sys
import time

from PySide6.QtCore import QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFontMetrics,
    QIcon,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QWidget

from .models import Action


class KnobOverlay(QWidget):
    """Always-on-top horizontal selector operated by the Knob Deck."""

    dismissed = Signal()

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle("HackMan3D Knob Selector")
        self._actions: list[tuple[str, Action, QIcon]] = []
        self._selected = 0
        self._animation_offset = 0.0
        self._animation_start_offset = 0.0
        self._animation_duration = 0.26
        self._animation_started_at = 0.0
        self._animation = QTimer(self)
        self._animation.setTimerType(Qt.PreciseTimer)
        self._animation.setInterval(8)
        self._animation.timeout.connect(self._animate)
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.setInterval(10_000)
        self._timeout.timeout.connect(self.dismiss)
        self.resize(820, 250)

    def open_menu(
        self,
        actions: list[tuple[str, Action, QIcon]],
        preferred_identifier: str = "",
    ) -> None:
        self._actions = list(actions)
        self._selected = 0
        if preferred_identifier:
            for index, (identifier, _action, _icon) in enumerate(self._actions):
                if identifier == preferred_identifier:
                    self._selected = index
                    break
        # The selector belongs to the application currently used by the user,
        # not necessarily to macOS' primary display. The pointer reliably tells
        # us which display is active when the hardware button is pressed.
        screen = QApplication.screenAt(QCursor.pos())
        if screen is None:
            screen = QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self.resize(min(820, max(520, area.width() - 64)), 250)
            self.move(
                area.center().x() - self.width() // 2,
                area.center().y() - self.height() // 2,
            )
        self.show()
        # raise_() activates the owning application on macOS. The native
        # order-front call displays only this utility window and leaves the
        # user's current application in the foreground.
        if sys.platform == "darwin":
            self._order_front_without_activation()
        else:
            self.raise_()
        self.restart_timeout()
        self.update()

    def restart_timeout(self) -> None:
        if self.isVisible():
            self._timeout.start()

    def dismiss(self) -> None:
        was_visible = self.isVisible()
        self._timeout.stop()
        self.hide()
        if was_visible:
            self.dismissed.emit()

    def step(self, amount: int) -> None:
        if not self._actions:
            return
        self._selected = (self._selected + amount) % len(self._actions)
        # The newly selected card starts from the side it occupied before the
        # logical selection changed, then glides into the centre. Keeping the
        # remaining offset preserves momentum when several detents arrive while
        # the previous movement is still visible.
        combined_offset = self._animation_offset + float(amount)
        self._animation_start_offset = max(-3.0, min(3.0, combined_offset))
        self._animation_offset = self._animation_start_offset
        self._animation_duration = min(
            0.38,
            0.25 + max(0.0, abs(self._animation_start_offset) - 1.0) * 0.045,
        )
        self._animation_started_at = time.monotonic()
        self._animation.start()
        self.restart_timeout()
        self.update()

    def _animate(self) -> None:
        elapsed = time.monotonic() - self._animation_started_at
        progress = min(1.0, elapsed / self._animation_duration)
        # Calculate every frame from the original position. The previous code
        # multiplied the already-reduced value, which made the first frames jump
        # and the last frames crawl. A direct cubic curve stays continuous.
        eased = 1.0 - (1.0 - progress) ** 3
        self._animation_offset = self._animation_start_offset * (1.0 - eased)
        if progress >= 1.0 or abs(self._animation_offset) < 0.01:
            self._animation_offset = 0.0
            self._animation_start_offset = 0.0
            self._animation.stop()
        self.update()

    def _order_front_without_activation(self) -> None:
        try:
            from AppKit import NSApplication, NSStatusWindowLevel

            for window in NSApplication.sharedApplication().windows():
                if str(window.title()) != self.windowTitle():
                    continue
                window.setLevel_(NSStatusWindowLevel)
                window.setHidesOnDeactivate_(False)
                window.orderFrontRegardless()
                break
        except (ImportError, AttributeError):
            pass

    def current(self) -> tuple[str, Action] | None:
        if not self._actions:
            return None
        identifier, action, _icon = self._actions[self._selected]
        return identifier, action

    @staticmethod
    def _icon(action: Action, resolved_icon: QIcon, size: int) -> QPixmap:
        if not resolved_icon.isNull():
            return resolved_icon.pixmap(size, size)
        pixmap = QPixmap()
        if action.icon_data:
            try:
                pixmap.loadFromData(base64.b64decode(action.icon_data))
            except (ValueError, TypeError):
                pass
        if pixmap.isNull():
            return pixmap
        return pixmap.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)

    def paintEvent(self, event) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        panel = self.rect().adjusted(8, 8, -8, -8)
        panel_fill = QLinearGradient(panel.topLeft(), panel.bottomRight())
        panel_fill.setColorAt(0.0, QColor(41, 42, 46, 222))
        panel_fill.setColorAt(0.52, QColor(21, 22, 25, 230))
        panel_fill.setColorAt(1.0, QColor(34, 35, 39, 220))
        painter.setPen(QPen(QColor(255, 255, 255, 58), 1))
        painter.setBrush(panel_fill)
        painter.drawRoundedRect(panel, 38, 38)
        painter.setPen(QPen(QColor(255, 255, 255, 18), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(panel.adjusted(3, 3, -3, -3), 35, 35)
        painter.setClipPath(self._rounded_clip(panel, 38))

        if not self._actions:
            painter.setPen(QColor("#F4F4F4"))
            font = painter.font()
            font.setPixelSize(25)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(panel, Qt.AlignCenter, "No action configured")
            return

        candidate_offsets = (0, -1, 1, -2, 2)
        visible_offsets: list[int] = []
        seen_indices: set[int] = set()
        for offset in candidate_offsets:
            index = (self._selected + offset) % len(self._actions)
            if index in seen_indices:
                continue
            seen_indices.add(index)
            visible_offsets.append(offset)
        visible_offsets.sort()

        for offset in visible_offsets:
            index = (self._selected + offset) % len(self._actions)
            _identifier, action, resolved_icon = self._actions[index]
            visual_offset = offset + self._animation_offset
            distance = abs(visual_offset)
            selected = offset == 0
            card_width = round(self._interpolate_by_distance(distance, (176, 142, 120)))
            card_height = round(self._interpolate_by_distance(distance, (204, 166, 146)))
            animated_x = round(self._carousel_position(visual_offset))
            card = QRect(
                self.rect().center().x() - card_width // 2 + animated_x,
                self.rect().center().y() - card_height // 2,
                card_width,
                card_height,
            )
            if card.right() < panel.left() + 10 or card.left() > panel.right() - 10:
                continue

            if selected:
                for spread, alpha in ((8, 16), (5, 28), (2, 48)):
                    glow = card.adjusted(-spread, -spread, spread, spread)
                    painter.setPen(QPen(QColor(87, 207, 255, alpha), max(1, spread // 4)))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawRoundedRect(glow, 27, 27)

            card_fill = QLinearGradient(card.topLeft(), card.bottomRight())
            if selected:
                card_fill.setColorAt(0.0, QColor(69, 75, 84, 218))
                card_fill.setColorAt(1.0, QColor(40, 44, 51, 230))
                border = QColor(101, 211, 255, 205)
            else:
                card_fill.setColorAt(0.0, QColor(255, 255, 255, 16))
                card_fill.setColorAt(1.0, QColor(255, 255, 255, 6))
                border = QColor(255, 255, 255, 30)
            painter.setPen(QPen(border, 1.5 if selected else 1))
            painter.setBrush(card_fill)
            painter.drawRoundedRect(card, 24, 24)
            painter.setPen(QPen(QColor(255, 255, 255, 18), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(card.adjusted(3, 3, -3, -3), 21, 21)

            icon_size = round(self._interpolate_by_distance(distance, (92, 62, 50)))
            icon = self._icon(action, resolved_icon, icon_size)
            if not icon.isNull():
                pixel_ratio = max(1.0, icon.devicePixelRatio())
                logical_icon_width = round(icon.width() / pixel_ratio)
                logical_icon_height = round(icon.height() / pixel_ratio)
                icon_area_top = card.top() + (20 if selected else 18)
                icon_area_height = round(card.height() * (0.59 if selected else 0.56))
                painter.drawPixmap(
                    card.center().x() - logical_icon_width // 2,
                    icon_area_top + (icon_area_height - logical_icon_height) // 2,
                    icon,
                )
            painter.setPen(QColor("#FFFFFF") if selected else QColor("#D0D0D2"))
            font = painter.font()
            font.setPixelSize(17 if selected else 13)
            font.setBold(selected)
            painter.setFont(font)
            metrics = QFontMetrics(font)
            label = metrics.elidedText(
                action.label or "Unassigned",
                Qt.ElideRight,
                max(20, card.width() - 22),
            )
            painter.drawText(
                card.adjusted(11, round(card.height() * 0.73), -11, -11),
                Qt.AlignHCenter | Qt.AlignTop,
                label,
            )

    @staticmethod
    def _interpolate_by_distance(distance: float, values: tuple[float, float, float]) -> float:
        clamped = max(0.0, min(2.0, distance))
        lower = min(1, int(clamped))
        fraction = clamped - lower
        return values[lower] + (values[lower + 1] - values[lower]) * fraction

    @staticmethod
    def _carousel_position(offset: float) -> float:
        """Place cards with an exact 16 px edge gap at rest."""
        anchors = (0.0, 177.0, 326.0, 465.0)
        sign = -1.0 if offset < 0 else 1.0
        distance = min(3.0, abs(offset))
        lower = min(2, int(distance))
        fraction = distance - lower
        position = anchors[lower] + (anchors[lower + 1] - anchors[lower]) * fraction
        return sign * position

    @staticmethod
    def _rounded_clip(rect: QRect, radius: int):
        from PySide6.QtGui import QPainterPath

        path = QPainterPath()
        path.addRoundedRect(QRectF(rect), radius, radius)
        return path

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key_Escape:
            self.dismiss()
            event.accept()
            return
        super().keyPressEvent(event)
