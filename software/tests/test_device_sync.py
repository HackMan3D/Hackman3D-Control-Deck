from __future__ import annotations

from hackman_control_deck.device import (
    PROBE_HANDSHAKE_RETRY_DELAYS_MS,
    HcdDeviceManager,
    MultiHcdDeviceManager,
)
from hackman_control_deck.constants import PRO_ICON_DATA_SIZE
from hackman_control_deck.protocol import DeviceInfo


def test_pro_feedback_brightness_is_clamped_and_sent_separately() -> None:
    manager = HcdDeviceManager()
    manager._connected = True
    written: list[str] = []
    manager._write_line = written.append  # type: ignore[method-assign]

    manager.set_pro_feedback_brightness(42)
    manager.set_pro_feedback_brightness(120)

    assert written == [
        "HCD_PRO_FEEDBACK_BRIGHTNESS|42",
        "HCD_PRO_FEEDBACK_BRIGHTNESS|100",
    ]


def test_model_led_brightness_commands_are_clamped() -> None:
    manager = HcdDeviceManager()
    manager._connected = True
    written: list[str] = []
    manager._write_line = written.append  # type: ignore[method-assign]

    manager.set_led_brightness(-5, 73)

    assert written == [
        "HCD_SET_CONNECTION_BRIGHTNESS|0",
        "HCD_SET_FEEDBACK_BRIGHTNESS|73",
    ]


def test_pro_icon_is_confirmed_only_after_ack() -> None:
    manager = HcdDeviceManager()
    manager._connected = True
    icon = bytes(PRO_ICON_DATA_SIZE)
    signature = __import__("zlib").crc32(icon)

    manager.set_pro_layout({"1": "One"}, {"1": icon})

    assert manager._pro_icon_signatures.get("1") is None
    assert "1" in manager._pro_icon_ack_pending
    assert manager._accept_icon_acknowledgement(
        f"HCD_PRO_ICON_ACK|1|{signature:08x}"
    )
    assert manager._pro_icon_signatures["1"] == signature
    assert "1" not in manager._pro_icon_ack_pending
    manager._pro_upload_timer.stop()


def test_pro_layout_is_paced_and_not_duplicated_during_upload() -> None:
    manager = HcdDeviceManager()
    manager._connected = True
    manager._running = True
    manager._transport = "wifi"
    written: list[str] = []
    manager._write_line = written.append  # type: ignore[method-assign]

    colors = {
        "screen": "#080808",
        "key": "#171717",
        "border": "#404040",
        "header": "#FFFFFF",
        "led": "#F02020",
    }
    manager.set_pro_layout(
        {"1": "One"},
        {"1": bytes(PRO_ICON_DATA_SIZE)},
        colors=colors,
    )

    assert written == []
    assert manager._pro_upload_queue[0] == "HCD_PRO_SYNC_BEGIN"
    assert manager._pro_upload_queue[1].startswith("HCD_PRO_DISPLAY|")
    assert manager._pro_upload_queue[2] == (
        "HCD_PRO_COLORS|080808|171717|404040|FFFFFF|F02020"
    )
    assert manager._pro_upload_queue[3].startswith(
        f"HCD_PRO_ICON_BEGIN|1|{PRO_ICON_DATA_SIZE}|"
    )
    assert sum(
        command.startswith("HCD_PRO_ICON_CHUNK|")
        for command in manager._pro_upload_queue
    ) == 63
    assert sum(
        command.startswith("HCD_PRO_ICON_BEGIN|1|")
        for command in manager._pro_upload_queue
    ) == 1
    assert list(manager._pro_upload_queue)[-2:] == [
        "HCD_PRO_CACHE_COMMIT",
        "HCD_PRO_SYNC_END",
    ]
    initial_queue = tuple(manager._pro_upload_queue)

    manager.set_pro_layout(
        {"1": "Changed"},
        {"1": bytes([1]) * PRO_ICON_DATA_SIZE},
        colors=colors,
    )
    assert tuple(manager._pro_upload_queue) == initial_queue
    manager._pro_upload_timer.stop()


def test_pro_startup_overlay_can_finish_without_uploading_icons() -> None:
    manager = HcdDeviceManager()
    manager._connected = True
    written: list[str] = []
    manager._write_line = written.append  # type: ignore[method-assign]

    manager.finish_pro_display_sync()
    manager._pro_sync_finish_timer.stop()
    manager._repeat_pro_sync_end()
    manager._pro_sync_finish_timer.stop()
    manager._repeat_pro_sync_end()
    manager._pro_sync_finish_timer.stop()

    assert written == ["HCD_PRO_SYNC_END"] * 3
    assert not manager._pro_upload_queue


def test_pro_style_only_sync_is_immediate_and_has_no_overlay() -> None:
    manager = HcdDeviceManager()
    manager._connected = True
    manager._transport = "wifi"
    manager._pro_icon_signatures = {"1": None}
    written: list[str] = []
    manager._write_line = written.append  # type: ignore[method-assign]

    assert manager.set_pro_layout(
        {"1": "One"},
        {},
        colors={"screen": "#111111", "key": "#222222"},
    )
    assert written == [
        "HCD_PRO_DISPLAY|1|0|1|0|1",
        "HCD_PRO_COLORS|111111|222222|404040|FFFFFF|F02020",
    ]
    assert not manager._pro_upload_queue
    assert not manager._pro_upload_timer.isActive()


def test_pro_appearance_is_immediate_and_unchanged_state_is_not_resent() -> None:
    manager = HcdDeviceManager()
    manager._connected = True
    written: list[str] = []
    manager._write_line = written.append  # type: ignore[method-assign]
    colors = {
        "screen": "#F2F3F5",
        "key": "#FFFFFF",
        "border": "#C8CDD4",
        "header": "#16181D",
        "led": "#FF3B30",
    }

    assert manager.set_pro_appearance(
        icon_size=2,
        theme=2,
        second_fader=True,
        slider_mode="brightness",
        colors=colors,
    )
    assert written == [
        "HCD_PRO_DISPLAY|2|0|2|1|2",
        "HCD_PRO_COLORS|F2F3F5|FFFFFF|C8CDD4|16181D|FF3B30",
    ]
    assert manager.set_pro_appearance(
        icon_size=2,
        theme=2,
        second_fader=True,
        slider_mode="brightness",
        colors=colors,
    )
    assert len(written) == 2
    assert all("SYNC" not in command for command in written)
    assert all("ICON" not in command for command in written)


def test_pro_small_icon_mode_sends_labels_once() -> None:
    manager = HcdDeviceManager()
    manager._connected = True
    manager._pro_icon_signatures = {"1": None}
    written: list[str] = []
    manager._write_line = written.append  # type: ignore[method-assign]

    assert manager.set_pro_layout(
        {"1": "Creality Print"},
        {},
        icon_size=0,
        show_labels=True,
    )
    assert written == [
        "HCD_PRO_DISPLAY|0|1|1|0|1",
        "HCD_PRO_LABEL|1|Q3JlYWxpdHkgUHJpbnQ=",
    ]

    assert manager.set_pro_layout(
        {"1": "Creality Print"},
        {},
        icon_size=0,
        show_labels=True,
    )
    assert len(written) == 2


def test_stopped_manager_ignores_delayed_scans(monkeypatch) -> None:
    manager = HcdDeviceManager()
    attempts: list[str] = []
    monkeypatch.setattr(
        "hackman_control_deck.device.QSerialPortInfo.availablePorts",
        lambda: [],
    )
    monkeypatch.setattr(manager, "_try_port", attempts.append)

    manager.start()
    manager.stop()
    manager._scan()

    assert not manager._running


def test_disconnect_resets_usb_candidates_for_immediate_rescan() -> None:
    manager = HcdDeviceManager()
    manager._candidate_ports = ["COM9"]
    manager._candidate_index = 1

    manager._close_connection()

    assert manager._candidate_ports == []
    assert manager._candidate_index == 0


def test_probe_handshake_retries_cover_esp32_startup_on_every_platform(
    monkeypatch,
) -> None:
    manager = HcdDeviceManager(fixed_port="cu.usbmodemPRO")
    scheduled: list[tuple[int, str]] = []
    monkeypatch.setattr(
        "hackman_control_deck.device.QTimer.singleShot",
        lambda delay, callback: scheduled.append((delay, callback.__name__)),
    )

    manager._arm_probe_handshake_retries()

    assert scheduled == [
        (delay, "_retry_probe_handshake")
        for delay in PROBE_HANDSHAKE_RETRY_DELAYS_MS
    ]


def test_multi_manager_can_retry_a_port_that_booted_after_the_first_probe(
    monkeypatch,
) -> None:
    manager = MultiHcdDeviceManager()
    manager._running = True
    manager._ignored_ports = {"cu.usbmodemPRO"}
    manager._last_candidates = {"cu.usbmodemPRO"}
    rescans: list[bool] = []
    monkeypatch.setattr(manager, "_scan_ports", lambda: rescans.append(True))

    manager.retry_failed_probes()

    assert not manager._ignored_ports
    assert not manager._last_candidates
    assert rescans == [True]


def test_multi_manager_automatically_retries_an_ignored_port(monkeypatch) -> None:
    manager = MultiHcdDeviceManager()
    manager._running = True
    manager._ignored_ports = {"cu.usbmodemPRO"}
    rescans: list[bool] = []
    monkeypatch.setattr(manager, "_scan_ports", lambda: rescans.append(True))

    manager._retry_ignored_port("cu.usbmodemPRO")

    assert not manager._ignored_ports
    assert rescans == [True]


def test_pro_upload_waits_for_usb_backpressure(monkeypatch) -> None:
    manager = HcdDeviceManager()
    manager._connected = True
    manager._transport = "serial"
    manager._pro_upload_queue.append("HCD_PRO_SYNC_END")
    written: list[str] = []
    monkeypatch.setattr(manager, "_write_line", written.append)
    monkeypatch.setattr(manager._serial, "bytesToWrite", lambda: 20_000)

    manager._send_next_pro_upload()

    assert written == []
    assert list(manager._pro_upload_queue) == ["HCD_PRO_SYNC_END"]


def test_queued_pro_sync_end_is_repeated_after_a_real_transfer(monkeypatch) -> None:
    manager = HcdDeviceManager()
    manager._connected = True
    manager._transport = "serial"
    manager._pro_upload_queue.append("HCD_PRO_SYNC_END")
    written: list[str] = []
    monkeypatch.setattr(manager, "_write_line", written.append)
    monkeypatch.setattr(manager._serial, "bytesToWrite", lambda: 0)

    manager._send_next_pro_upload()
    manager._pro_sync_finish_timer.stop()
    manager._repeat_pro_sync_end()
    manager._pro_sync_finish_timer.stop()
    manager._repeat_pro_sync_end()
    manager._pro_sync_finish_timer.stop()

    assert written == ["HCD_PRO_SYNC_END"] * 3


def test_identity_is_requested_until_info_reply(monkeypatch) -> None:
    manager = HcdDeviceManager()
    manager._connected = True
    manager._running = True
    manager._transport = "serial"
    manager._last_pong = __import__("time").monotonic()
    written: list[str] = []
    received: list[DeviceInfo] = []
    monkeypatch.setattr(manager, "_transport_open", lambda: True)
    monkeypatch.setattr(manager, "_write_line", written.append)
    manager.info_received.connect(received.append)

    manager._heartbeat()
    assert written == ["HCD_PING", "HCD_GET_INFO"]

    manager._consume_data(
        b"HCD_INFO|HackMan3D Control Deck|HCD-BASE|1.7.0|9\n",
        manager._buffer,
        "serial",
    )
    manager._heartbeat()

    assert received and received[0].model_identifier == "HCD-BASE"
    assert written[-2:] == ["HCD_PING", "HCD_GET_INFO"]


def test_ready_forces_identity_refresh_after_reboot_on_same_port(monkeypatch) -> None:
    manager = HcdDeviceManager()
    written: list[str] = []
    received: list[DeviceInfo] = []
    monkeypatch.setattr(manager, "_write_line", written.append)
    manager.info_received.connect(received.append)
    info_line = (
        b"HCD_INFO|HackMan3D Control Deck Pro|HCD-PRO|1.3.8|28|0|"
        b"11111111,22222222\n"
    )

    manager._consume_data(info_line, manager._buffer, "serial")
    manager._pro_display_state = (1, False, 2, False, 1)
    manager._pro_color_state = (
        "F2F3F5",
        "FFFFFF",
        "C8CDD4",
        "16181D",
        "FF3B30",
    )
    manager._pro_label_values = {"1": "Browser"}
    manager._consume_data(b"HCD_READY\n", manager._buffer, "serial")

    assert not manager._device_info_received
    assert manager._last_device_info is None
    assert manager._pro_display_state is None
    assert manager._pro_color_state is None
    assert manager._pro_label_values == {}
    assert written == ["HCD_PING", "HCD_GET_INFO"]

    manager._consume_data(info_line, manager._buffer, "serial")

    assert manager._device_info_received
    assert len(received) == 2
    assert received[0] == received[1]


def test_same_com_port_accepts_a_different_deck_identity() -> None:
    manager = HcdDeviceManager()
    received: list[DeviceInfo] = []
    manager.info_received.connect(received.append)

    manager._consume_data(
        b"HCD_INFO|HackMan3D Control Deck Plus|HCD-PLUS|1.1.1|12|2\n",
        manager._buffer,
        "serial",
    )
    manager._consume_data(
        b"HCD_INFO|HackMan3D Control Deck Plus|HCD-PLUS|1.1.1|12|2\n",
        manager._buffer,
        "serial",
    )
    manager._consume_data(
        b"HCD_INFO|HackMan3D Control Deck|HCD-BASE|1.7.0|9\n",
        manager._buffer,
        "serial",
    )

    assert [info.model_identifier for info in received] == ["HCD-PLUS", "HCD-BASE"]
