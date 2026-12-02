from types import SimpleNamespace

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage, QPainter

from hackman_control_deck.constants import PRO_ICON_DATA_SIZE, PRO_ICON_DIMENSION
from hackman_control_deck.main_window import (
    POST_FLASH_DEVICE_START_DELAY_MS,
    POST_FLASH_PROBE_RETRY_DELAYS_MS,
    PRO_THEME_COLORS,
    MainWindow,
)


def test_pro_icon_renderer_outputs_native_hd_rgb565a8_payload() -> None:
    source = QImage(256, 256, QImage.Format.Format_ARGB32)
    source.fill(QColor(0, 0, 0, 0))
    painter = QPainter(source)
    painter.fillRect(QRect(64, 64, 128, 128), QColor("#35C759"))
    painter.end()

    class Icon:
        @staticmethod
        def pixmap(size):  # noqa: ANN001
            assert size.width() == 256
            assert size.height() == 256
            return SimpleNamespace(toImage=lambda: source.copy())

    window = SimpleNamespace(_pro_colors={"key": "#171A20"})
    payload = MainWindow._pro_icon_data(window, Icon())  # type: ignore[arg-type]

    assert PRO_ICON_DIMENSION == 84
    assert PRO_ICON_DATA_SIZE == 21_168
    assert len(payload) == PRO_ICON_DATA_SIZE
    alpha = payload[PRO_ICON_DIMENSION * PRO_ICON_DIMENSION * 2 :]
    assert len(alpha) == PRO_ICON_DIMENSION * PRO_ICON_DIMENSION
    assert min(alpha) == 0
    assert max(alpha) == 255


def test_application_icon_normalization_equalizes_transparent_margins() -> None:
    full = QImage(256, 256, QImage.Format.Format_ARGB32)
    full.fill(QColor(0, 0, 0, 0))
    full_painter = QPainter(full)
    full_painter.fillRect(QRect(0, 0, 256, 256), QColor("#35C759"))
    full_painter.end()

    padded = QImage(256, 256, QImage.Format.Format_ARGB32)
    padded.fill(QColor(0, 0, 0, 0))
    padded_painter = QPainter(padded)
    padded_painter.fillRect(QRect(80, 80, 96, 96), QColor("#35C759"))
    padded_painter.end()

    normalized_full = MainWindow._normalized_icon_image(full)
    normalized_padded = MainWindow._normalized_icon_image(padded)

    def visible_bounds(image: QImage) -> QRect:
        points = [
            (x, y)
            for y in range(image.height())
            for x in range(image.width())
            if image.pixelColor(x, y).alpha() > 8
        ]
        left = min(x for x, _ in points)
        right = max(x for x, _ in points)
        top = min(y for _, y in points)
        bottom = max(y for _, y in points)
        return QRect(left, top, right - left + 1, bottom - top + 1)

    full_bounds = visible_bounds(normalized_full)
    padded_bounds = visible_bounds(normalized_padded)
    assert full_bounds == padded_bounds
    assert abs(full_bounds.width() - round(256 * 0.9)) <= 1
    assert abs(full_bounds.center().x() - 127) <= 1
    assert abs(full_bounds.center().y() - 127) <= 1


def test_automatic_app_update_waits_for_startup_notices() -> None:
    calls: list[bool] = []
    window = SimpleNamespace(
        _startup_notices_complete=False,
        _start_release_check=lambda *, manual: calls.append(manual),
    )

    MainWindow._check_release_feed_if_due(window)  # type: ignore[arg-type]

    assert calls == []
    window._startup_notices_complete = True
    MainWindow._check_release_feed_if_due(window)  # type: ignore[arg-type]
    assert calls == [False]


def test_automatic_firmware_update_waits_for_startup_notices() -> None:
    window = SimpleNamespace(
        _startup_notices_complete=False,
        _device_info_data=object(),
    )

    # The method must return before it attempts to inspect the connected deck
    # or construct a modal message.
    MainWindow._offer_firmware_update(window)  # type: ignore[arg-type]


def test_finishing_startup_schedules_each_update_check_once(monkeypatch) -> None:
    scheduled: list[tuple[int, str]] = []
    monkeypatch.setattr(
        "hackman_control_deck.main_window.QTimer.singleShot",
        lambda delay, callback: scheduled.append((delay, callback.__name__)),
    )
    window = SimpleNamespace(
        _startup_notices_complete=False,
        _startup_update_sequence_pending=False,
        _begin_startup_update_sequence=lambda: None,
    )

    MainWindow._finish_startup_notices(window)  # type: ignore[arg-type]
    MainWindow._finish_startup_notices(window)  # type: ignore[arg-type]

    assert window._startup_notices_complete is True
    assert window._startup_update_sequence_pending is True
    assert scheduled == [
        (250, "<lambda>"),
    ]


def test_post_flash_reconnect_starts_early_and_keeps_slow_boot_fallbacks(
    monkeypatch,
) -> None:
    scheduled: list[tuple[int, str]] = []
    monkeypatch.setattr(
        "hackman_control_deck.main_window.QTimer.singleShot",
        lambda delay, callback: scheduled.append((delay, callback.__name__)),
    )
    device = SimpleNamespace(
        start=lambda: None,
        retry_failed_probes=lambda: None,
    )
    window = SimpleNamespace(_device=device)

    MainWindow._schedule_post_flash_device_reconnect(window)  # type: ignore[arg-type]

    assert scheduled == [
        (POST_FLASH_DEVICE_START_DELAY_MS, "<lambda>"),
        *[
            (delay, "<lambda>")
            for delay in POST_FLASH_PROBE_RETRY_DELAYS_MS
        ],
    ]


def test_pro_icon_payloads_are_reused_between_cache_check_and_upload() -> None:
    class Icon:
        @staticmethod
        def isNull() -> bool:
            return False

    rendered: list[str] = []
    info = SimpleNamespace(model_identifier="HCD-PRO", key_count=3)
    window = SimpleNamespace(
        _device_info_data=info,
        _pro_icon_payload_cache_fingerprint="",
        _pro_icon_payload_cache={},
        _pro_layout_fingerprint=lambda: "layout-a",
        _action_for=lambda identifier: identifier,
        _action_icon=lambda action: Icon(),
        _pro_icon_data=lambda icon: rendered.append("render") or b"icon",
    )

    first = MainWindow._pro_icon_payloads(window)  # type: ignore[arg-type]
    second = MainWindow._pro_icon_payloads(window)  # type: ignore[arg-type]

    assert first is second
    assert first == {"1": b"icon", "2": b"icon", "3": b"icon"}
    assert rendered == ["render", "render", "render"]


def test_pro_automatic_theme_follows_connected_computer() -> None:
    dark_window = SimpleNamespace(
        _pro_theme_mode="auto",
        _system_prefers_dark=lambda: True,
    )
    light_window = SimpleNamespace(
        _pro_theme_mode="auto",
        _system_prefers_dark=lambda: False,
    )
    dark_window._resolved_pro_theme_name = lambda: MainWindow._resolved_pro_theme_name(dark_window)
    light_window._resolved_pro_theme_name = lambda: MainWindow._resolved_pro_theme_name(light_window)

    assert MainWindow._resolved_pro_theme_name(dark_window) == "dark"  # type: ignore[arg-type]
    assert MainWindow._effective_pro_theme(dark_window) == 1  # type: ignore[arg-type]
    assert MainWindow._effective_pro_colors(dark_window) == PRO_THEME_COLORS["dark"]  # type: ignore[arg-type]
    assert MainWindow._resolved_pro_theme_name(light_window) == "light"  # type: ignore[arg-type]
    assert MainWindow._effective_pro_theme(light_window) == 2  # type: ignore[arg-type]
    assert MainWindow._effective_pro_colors(light_window) == PRO_THEME_COLORS["light"]  # type: ignore[arg-type]


def test_pro_explicit_theme_ignores_system_appearance() -> None:
    window = SimpleNamespace(
        _pro_theme_mode="light",
        _system_prefers_dark=lambda: True,
    )
    window._resolved_pro_theme_name = lambda: MainWindow._resolved_pro_theme_name(window)

    assert MainWindow._resolved_pro_theme_name(window) == "light"  # type: ignore[arg-type]
    assert MainWindow._effective_pro_theme(window) == 2  # type: ignore[arg-type]
