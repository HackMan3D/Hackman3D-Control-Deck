from __future__ import annotations

import base64
import time
import zlib
from collections import deque

from PySide6.QtCore import QObject, QTimer, Signal, Slot
from PySide6.QtSerialPort import QSerialPort, QSerialPortInfo

from .constants import (
    BAUD_RATE,
    CONNECTION_TIMEOUT_MS,
    HEARTBEAT_INTERVAL_MS,
    PORT_PROBE_TIMEOUT_MS,
    PORT_SCAN_INTERVAL_MS,
)
from .protocol import DeviceEvent, DeviceInfo, parse_line


# Keep one newly enumerated CDC port open while the ESP32 finishes booting.
# PING and GET_INFO are idempotent on every HCD firmware, so retrying them is
# both faster and safer than closing the port after a single early packet.
PROBE_HANDSHAKE_RETRY_DELAYS_MS = (160, 480, 900)


class HcdDeviceManager(QObject):
    connection_changed = Signal(bool, str)
    status_changed = Signal(str)
    event_received = Signal(object)
    info_received = Signal(object)
    heartbeat_changed = Signal(bool)
    probe_failed = Signal(str)

    def __init__(
        self,
        parent: QObject | None = None,
        fixed_port: str = "",
    ) -> None:
        super().__init__(parent)
        self._fixed_port = fixed_port
        self._serial = QSerialPort(self)
        self._serial.setBaudRate(BAUD_RATE)
        self._serial.readyRead.connect(self._read_available)
        self._serial.errorOccurred.connect(self._handle_error)

        self._scan_timer = QTimer(self)
        self._scan_timer.setInterval(PORT_SCAN_INTERVAL_MS)
        self._scan_timer.timeout.connect(self._scan)

        self._heartbeat_timer = QTimer(self)
        self._heartbeat_timer.setInterval(HEARTBEAT_INTERVAL_MS)
        self._heartbeat_timer.timeout.connect(self._heartbeat)

        self._probe_timer = QTimer(self)
        self._probe_timer.setSingleShot(True)
        self._probe_timer.setInterval(PORT_PROBE_TIMEOUT_MS)
        self._probe_timer.timeout.connect(self._probe_timed_out)

        self._buffer = bytearray()
        self._candidate_ports: list[str] = []
        self._candidate_index = 0
        self._connected = False
        self._last_pong = 0.0
        self._heartbeat_active = False
        self._device_info_received = False
        self._last_device_info: DeviceInfo | None = None
        self._transport = ""
        self._running = False
        self._pro_icon_signatures: dict[str, int | None] = {}
        self._pro_label_values: dict[str, str] = {}
        self._pro_display_state: tuple[int, bool, int, bool, int] | None = None
        self._pro_color_state: tuple[str, str, str, str, str] | None = None
        self._pro_upload_queue: deque[str] = deque()
        self._pro_upload_warming = False
        self._pro_icon_ack_pending: dict[str, tuple[int, tuple[str, ...], int]] = {}
        self._pro_icon_waiting_id = ""
        self._pro_icon_ack_timer = QTimer(self)
        self._pro_icon_ack_timer.setSingleShot(True)
        # One native 84x84 RGB565A8 icon expands to roughly 28 KiB on the ASCII
        # protocol. Leave enough time for that drain plus the display/cache
        # update before treating a missing acknowledgement as a real failure.
        self._pro_icon_ack_timer.setInterval(3500)
        self._pro_icon_ack_timer.timeout.connect(self._retry_unacknowledged_icons)
        self._pro_upload_timer = QTimer(self)
        # USB CDC can sustain a short interval. Per-icon acknowledgements now
        # provide the backpressure, so transfers remain reliable without the
        # former long, repeated display updates.
        self._pro_upload_timer.setInterval(6)
        self._pro_upload_timer.timeout.connect(self._send_next_pro_upload)
        self._pro_sync_finish_timer = QTimer(self)
        self._pro_sync_finish_timer.setSingleShot(True)
        self._pro_sync_finish_timer.setInterval(350)
        self._pro_sync_finish_timer.timeout.connect(self._repeat_pro_sync_end)
        self._pro_sync_finish_retries = 0

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def pro_sync_busy(self) -> bool:
        return self._pro_upload_timer.isActive() or bool(self._pro_upload_queue)

    @property
    def port_name(self) -> str:
        return self._serial.portName() if self._serial.isOpen() else ""

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._scan_timer.start()
        self._heartbeat_timer.start()
        self._scan()

    def stop(self) -> None:
        self._running = False
        self._scan_timer.stop()
        self._heartbeat_timer.stop()
        self._probe_timer.stop()
        self._close_connection()

    def set_feedback_hold_ms(self, duration_ms: int) -> None:
        duration = max(0, min(2000, int(duration_ms)))
        self._write_line(f"HCD_SET_LED_HOLD|{duration}")

    def set_knob_menu_active(self, active: bool) -> None:
        """Tell a Knob Deck whether its selector overlay is currently open."""
        if self._connected:
            self._write_line(f"HCD_KNOB_MENU|{int(bool(active))}")

    def flash_knob_validation(self) -> None:
        if self._connected:
            self._write_line("HCD_KNOB_VALIDATE")

    def set_pro_slider_value(self, value: int, slider_id: int = 1) -> None:
        if not self._connected:
            return
        normalized = max(0, min(100, int(value)))
        self._write_line(
            f"HCD_PRO_SLIDER_STATE|{max(1, min(2, int(slider_id)))}|"
            f"{round(normalized * 1023 / 100)}"
        )

    def set_pro_feedback_brightness(self, percentage: int) -> None:
        if not self._connected:
            return
        normalized = max(0, min(100, int(percentage)))
        self._write_line(f"HCD_PRO_FEEDBACK_BRIGHTNESS|{normalized}")

    def finish_pro_display_sync(self) -> None:
        """Release the Pro startup overlay without retransmitting its cache.

        A freshly flashed ESP32-S3 can expose its USB port just before the
        display task is fully ready.  Repeating this idempotent command for a
        short period prevents the first packet from being lost and leaving the
        physical deck on ``DISPLAY UPDATE``.
        """
        if not self._connected:
            return
        self._write_line("HCD_PRO_SYNC_END")
        self._arm_pro_sync_end_retries()

    def _arm_pro_sync_end_retries(self) -> None:
        self._pro_sync_finish_retries = 2
        self._pro_sync_finish_timer.start()

    @Slot()
    def _repeat_pro_sync_end(self) -> None:
        if not self._connected or self._pro_sync_finish_retries <= 0:
            self._pro_sync_finish_retries = 0
            return
        self._write_line("HCD_PRO_SYNC_END")
        self._pro_sync_finish_retries -= 1
        if self._pro_sync_finish_retries:
            self._pro_sync_finish_timer.start()

    def set_led_brightness(
        self,
        connection_percentage: int,
        feedback_percentage: int,
    ) -> None:
        if not self._connected:
            return
        connection = max(0, min(100, int(connection_percentage)))
        feedback = max(0, min(100, int(feedback_percentage)))
        self._write_line(f"HCD_SET_CONNECTION_BRIGHTNESS|{connection}")
        self._write_line(f"HCD_SET_FEEDBACK_BRIGHTNESS|{feedback}")

    def _pro_appearance_commands(
        self,
        icon_size: int,
        show_labels: bool,
        theme: int,
        second_fader: bool,
        slider_mode: str,
        colors: dict[str, str] | None,
        *,
        force: bool = False,
    ) -> deque[str]:
        """Build the tiny RAM-only Pro appearance update."""

        commands: deque[str] = deque()
        slider_mode_id = {"off": 0, "volume": 1, "brightness": 2}.get(
            slider_mode,
            0,
        )
        display_state = (
            max(0, min(2, icon_size)),
            bool(show_labels),
            max(0, min(2, theme)),
            bool(second_fader),
            slider_mode_id,
        )
        if force or display_state != self._pro_display_state:
            commands.append(
                f"HCD_PRO_DISPLAY|{display_state[0]}|{int(display_state[1])}|"
                f"{display_state[2]}|{int(display_state[3])}|{display_state[4]}"
            )
            self._pro_display_state = display_state
        if colors:
            values = [
                str(colors.get(name, fallback)).lstrip("#").upper()
                for name, fallback in (
                    ("screen", "080808"),
                    ("key", "171717"),
                    ("border", "404040"),
                    ("header", "FFFFFF"),
                    ("led", "F02020"),
                )
            ]
            color_state = tuple(values)
            if force or self._pro_color_state != color_state:
                commands.append("HCD_PRO_COLORS|" + "|".join(values))
                self._pro_color_state = color_state
        return commands

    def set_pro_appearance(
        self,
        icon_size: int = 1,
        show_labels: bool = False,
        theme: int = 1,
        second_fader: bool = False,
        slider_mode: str = "volume",
        colors: dict[str, str] | None = None,
        *,
        force: bool = False,
    ) -> bool:
        """Apply Pro display settings immediately without an icon transfer."""

        if not self._connected:
            return False
        # A real icon transfer can restart the controller. The reconnect path
        # will resend the current appearance, so do not interleave it here.
        if self.pro_sync_busy:
            return False
        for command in self._pro_appearance_commands(
            icon_size,
            show_labels,
            theme,
            second_fader,
            slider_mode,
            colors,
            force=force,
        ):
            self._write_line(command)
        return True

    def set_pro_layout(
        self,
        labels: dict[str, str],
        icons: dict[str, bytes],
        icon_size: int = 1,
        show_labels: bool = False,
        theme: int = 1,
        second_fader: bool = False,
        slider_mode: str = "volume",
        colors: dict[str, str] | None = None,
    ) -> bool:
        if not self._connected:
            return False
        # A cache commit restarts the ESP32. Do not append or interleave a
        # second snapshot behind one already being transferred: the newest
        # state is sent after reconnect and the fresh HCD_INFO response.
        if self._pro_upload_timer.isActive() or self._pro_upload_queue:
            return False
        commands = self._pro_appearance_commands(
            icon_size,
            show_labels,
            theme,
            second_fader,
            slider_mode,
            colors,
        )
        cache_changed = False
        for identifier in labels:
            if not identifier.isdigit():
                continue
            label = str(labels.get(identifier, ""))[:24]
            if show_labels and self._pro_label_values.get(identifier) != label:
                encoded_label = base64.b64encode(label.encode("utf-8")).decode("ascii")
                commands.append(f"HCD_PRO_LABEL|{identifier}|{encoded_label}")
                self._pro_label_values[identifier] = label
            icon = icons.get(identifier, b"")
            signature = zlib.crc32(icon) if icon else None
            if (
                identifier in self._pro_icon_signatures
                and self._pro_icon_signatures[identifier] == signature
            ):
                continue
            if not icon:
                commands.append(f"HCD_PRO_ICON_CLEAR|{identifier}")
                cache_changed = True
            else:
                icon_commands = [
                    f"HCD_PRO_ICON_BEGIN|{identifier}|{len(icon)}|{signature:08x}"
                ]
                for offset in range(0, len(icon), 336):
                    chunk = base64.b64encode(icon[offset : offset + 336]).decode("ascii")
                    icon_commands.append(f"HCD_PRO_ICON_CHUNK|{chunk}")
                icon_commands.append(f"HCD_PRO_ICON_END|{identifier}")
                commands.extend(icon_commands)
                cache_changed = True
            if icon:
                self._pro_icon_ack_pending[identifier] = (
                    int(signature or 0),
                    tuple(icon_commands),
                    0,
                )
            else:
                self._pro_icon_signatures[identifier] = None
        if cache_changed:
            # The firmware restarts after a real cache write. If an uploaded
            # icon was already present, CACHE_COMMIT is a harmless no-op; keep
            # SYNC_END as a fallback so DISPLAY UPDATE can never remain stuck.
            commands.append("HCD_PRO_CACHE_COMMIT")
            commands.append("HCD_PRO_SYNC_END")
            commands.appendleft("HCD_PRO_SYNC_BEGIN")
            self._pro_upload_queue.extend(commands)
        else:
            # Labels and appearance are RAM-only updates. Sending them directly
            # makes theme, scale and fader changes effectively instantaneous.
            for command in commands:
                self._write_line(command)
        if self._pro_upload_queue and not self._pro_upload_timer.isActive():
            self._pro_upload_timer.start()
        return True

    @Slot()
    def _send_next_pro_upload(self) -> None:
        if not self._connected:
            self._pro_upload_queue.clear()
            self._pro_upload_timer.stop()
            return
        if not self._pro_upload_queue:
            self._pro_upload_timer.stop()
            if self._pro_icon_ack_pending:
                self._pro_icon_ack_timer.start()
            return
        if self._pro_upload_warming:
            self._pro_upload_warming = False
            self._pro_upload_timer.setInterval(6)
        # Keep the final SYNC_END and heartbeats responsive while USB applies
        # backpressure during a large icon transfer.
        if self._serial.bytesToWrite() > 16_384:
            return
        command = self._pro_upload_queue.popleft()
        self._write_line(command)
        if command == "HCD_PRO_SYNC_END":
            # The queued path is used after real icon/style transfers.  It
            # needs the same protection as the cache-match fast path; losing
            # this final packet otherwise leaves DISPLAY UPDATE visible until
            # the firmware watchdog expires.
            self._arm_pro_sync_end_retries()
        if command == "HCD_PRO_SYNC_BEGIN":
            # Give LVGL time to render and lock the update overlay before the
            # first 8 KiB icon starts crossing the USB-UART bridge.
            self._pro_upload_warming = True
            self._pro_upload_timer.setInterval(80)
        elif command.startswith("HCD_PRO_ICON_END|"):
            # Wait for this icon's acknowledgement before starting the next
            # one. This keeps one continuous DISPLAY UPDATE instead of
            # launching whole-sync retries after an overloaded transfer.
            self._pro_icon_waiting_id = command.rsplit("|", 1)[-1]
            self._pro_upload_timer.stop()
            self._pro_icon_ack_timer.start()

    @Slot()
    def _retry_unacknowledged_icons(self) -> None:
        if not self._connected or not self._pro_icon_waiting_id:
            return
        identifier = self._pro_icon_waiting_id
        pending = self._pro_icon_ack_pending.get(identifier)
        if pending is None:
            self._pro_icon_waiting_id = ""
            self._pro_upload_timer.start()
            return
        signature, commands, attempts = pending
        if attempts >= 3:
            self.status_changed.emit(f"Icon {identifier} was not confirmed by HCD Pro")
            del self._pro_icon_ack_pending[identifier]
            self._pro_icon_waiting_id = ""
            self._pro_upload_timer.start()
            return
        self._pro_icon_ack_pending[identifier] = (signature, commands, attempts + 1)
        for command in reversed(commands):
            self._pro_upload_queue.appendleft(command)
        self._pro_icon_waiting_id = ""
        self._pro_upload_timer.start()

    def _accept_icon_acknowledgement(self, line: str) -> bool:
        parts = line.split("|")
        if len(parts) == 3 and parts[0] == "HCD_PRO_ICON_ACK":
            identifier = parts[1]
            try:
                signature = int(parts[2], 16)
            except ValueError:
                return True
            pending = self._pro_icon_ack_pending.get(identifier)
            if pending is not None and pending[0] == signature:
                self._pro_icon_signatures[identifier] = signature
                del self._pro_icon_ack_pending[identifier]
                if identifier == self._pro_icon_waiting_id:
                    self._pro_icon_waiting_id = ""
                    self._pro_icon_ack_timer.stop()
                    self._pro_upload_timer.start()
            return True
        if len(parts) == 2 and parts[0] == "HCD_PRO_ICON_NACK":
            if parts[1] in self._pro_icon_ack_pending:
                self._pro_icon_ack_timer.start(50)
            return True
        return False

    @Slot()
    def _scan(self) -> None:
        if not self._running:
            return
        if self._connected and self._transport == "serial":
            available_names = {
                port.portName() for port in QSerialPortInfo.availablePorts()
            }
            if self._serial.portName() not in available_names:
                self._close_connection()
                self.status_changed.emit("Device disconnected")
            else:
                return
        if self._connected or self._serial.isOpen():
            return

        port_infos = sorted(
            (
                port
                for port in QSerialPortInfo.availablePorts()
                if self._is_usb_candidate(port)
                and (not self._fixed_port or port.portName() == self._fixed_port)
            ),
            key=self._port_priority,
        )
        ports = [port.portName() for port in port_infos]
        if ports != self._candidate_ports:
            self._candidate_ports = ports
            self._candidate_index = 0

        if not self._candidate_ports:
            self.status_changed.emit("Waiting for USB Control Deck")
            return

        if self._candidate_index >= len(self._candidate_ports):
            self._candidate_index = 0

        name = self._candidate_ports[self._candidate_index]
        self._candidate_index += 1
        self._try_port(name)

    @staticmethod
    def _is_usb_candidate(port: QSerialPortInfo) -> bool:
        identity = (
            f"{port.portName()} {port.description()} {port.manufacturer()}"
        ).casefold()
        vendor = port.vendorIdentifier() if port.hasVendorIdentifier() else 0
        product = port.productIdentifier() if port.hasProductIdentifier() else 0
        return vendor in {0x2341, 0x2A03, 0x1B4F, 0x303A} or (
            vendor,
            product,
        ) == (0x1A86, 0x55D3) or any(
            marker in identity
            for marker in (
                "usbmodem",
                "usbserial",
                "arduino",
                "leonardo",
                "caterina",
                "32u4",
                "pro micro",
                "sparkfun",
                "hackman control deck",
                "esp32",
                "espressif",
                "usb jtag",
                "usb single serial",
            )
        )

    def _try_port(self, name: str) -> None:
        self._transport = "serial"
        self._serial.setPortName(name)
        if not self._serial.open(QSerialPort.ReadWrite):
            return
        # Arduino CDC firmware only transmits while the host asserts DTR.
        # pySerial does this by default, while QSerialPort does not on Windows.
        self._serial.setDataTerminalReady(True)
        self._serial.clear()
        self._buffer.clear()
        self._last_pong = time.monotonic()
        self._write_line("HCD_PING")
        # Native ESP32 USB can enumerate before display/cache initialization
        # has completed on macOS and Windows too. Retry the lightweight
        # handshake on every platform while the same probe is still open.
        self._arm_probe_handshake_retries()
        self._probe_timer.start()

    def _arm_probe_handshake_retries(self) -> None:
        for delay_ms in PROBE_HANDSHAKE_RETRY_DELAYS_MS:
            QTimer.singleShot(delay_ms, self._retry_probe_handshake)

    @Slot()
    def _retry_probe_handshake(self) -> None:
        if (
            self._running
            and self._serial.isOpen()
            and not self._connected
            and self._transport == "serial"
        ):
            self._write_line("HCD_PING")
            self._write_line("HCD_GET_INFO")

    @staticmethod
    def _port_priority(port: QSerialPortInfo) -> int:
        identity = (
            f"{port.portName()} {port.description()} {port.manufacturer()}"
        ).casefold()
        if any(
            marker in identity
            for marker in ("usbmodem", "arduino", "leonardo", "pro micro", "atmega32u4")
        ):
            return 0
        if any(marker in identity for marker in ("usbserial", "wchusbserial", "sparkfun")):
            return 1
        return 2

    @Slot()
    def _probe_timed_out(self) -> None:
        if not self._running:
            return
        if self._connected:
            return
        self._close_connection()
        if self._fixed_port:
            self.probe_failed.emit(self._fixed_port)
            return
        QTimer.singleShot(20, self._scan)

    @Slot()
    def _heartbeat(self) -> None:
        if not self._running:
            return
        if not self._transport_open():
            return

        now = time.monotonic()
        if (now - self._last_pong) * 1_000 > CONNECTION_TIMEOUT_MS:
            self._close_connection()
            self.status_changed.emit("Device disconnected")
            QTimer.singleShot(100, self._scan)
            return
        self._write_line("HCD_PING")
        # A lit connection LED proves PING/PONG works, but the first INFO reply
        # can still be lost while Windows finishes enumerating the CDC device.
        # Keep requesting identity until it has actually been parsed.
        if self._connected:
            self._write_line("HCD_GET_INFO")

    @Slot()
    def _read_available(self) -> None:
        self._consume_data(bytes(self._serial.readAll()), self._buffer, "serial")

    def _consume_data(self, data: bytes, buffer: bytearray, transport: str) -> None:
        buffer.extend(data)
        while b"\n" in buffer:
            raw_line, _, remainder = buffer.partition(b"\n")
            buffer[:] = remainder
            line = raw_line.rstrip(b"\r").decode("utf-8", errors="replace")
            if self._accept_icon_acknowledgement(line):
                continue
            message = parse_line(line)
            if message == "HCD_PONG":
                if transport != self._transport:
                    continue
                self._probe_timer.stop()
                self._last_pong = time.monotonic()
                if not self._heartbeat_active:
                    self._heartbeat_active = True
                    self.heartbeat_changed.emit(True)
                if not self._connected:
                    self._connected = True
                    endpoint = self.port_name
                    self.connection_changed.emit(True, endpoint)
                    self.status_changed.emit(f"Connected on {endpoint}")
                    self._write_line("HCD_GET_INFO")
            elif message == "HCD_READY":
                # The ESP32 can reboot without its USB CDC port disappearing.
                # Its icons survive in flash, but its appearance starts again
                # from the firmware's dark defaults.  Forget the desktop-side
                # appearance cache as well as the identity so the next INFO
                # synchronization always resends theme and colours.  Without
                # this reset, choosing Light appeared to work only after an
                # unrelated setting (such as icon size) was changed.
                self._device_info_received = False
                self._last_device_info = None
                self._pro_display_state = None
                self._pro_color_state = None
                self._pro_label_values.clear()
                self._write_line("HCD_PING")
                self._write_line("HCD_GET_INFO")
            elif isinstance(message, DeviceEvent):
                self.event_received.emit(message)
            elif isinstance(message, DeviceInfo):
                self._device_info_received = True
                if message == self._last_device_info:
                    continue
                self._last_device_info = message
                if message.model_identifier == "HCD-PRO" and message.icon_signatures:
                    self._pro_icon_signatures = {
                        str(index): signature or None
                        for index, signature in enumerate(message.icon_signatures, start=1)
                    }
                self.info_received.emit(message)

    def _write_line(self, text: str) -> None:
        if self._serial.isOpen():
            self._serial.write((text + "\n").encode("ascii"))

    def _transport_open(self) -> bool:
        return self._serial.isOpen()

    @Slot(QSerialPort.SerialPortError)
    def _handle_error(self, error: QSerialPort.SerialPortError) -> None:
        if self._transport == "serial" and error in {
            QSerialPort.ResourceError,
            QSerialPort.DeviceNotFoundError,
        }:
            self._close_connection()
            if self._running:
                QTimer.singleShot(100, self._scan)

    def _close_connection(self) -> None:
        self._probe_timer.stop()
        was_connected = self._connected
        self._connected = False
        self._device_info_received = False
        self._last_device_info = None
        self._candidate_ports.clear()
        self._candidate_index = 0
        self._transport = ""
        if self._heartbeat_active:
            self._heartbeat_active = False
            self.heartbeat_changed.emit(False)
        self._buffer.clear()
        if self._serial.isOpen():
            self._serial.close()
        self._pro_upload_timer.stop()
        self._pro_icon_ack_timer.stop()
        self._pro_sync_finish_timer.stop()
        self._pro_sync_finish_retries = 0
        self._pro_upload_timer.setInterval(6)
        self._pro_upload_warming = False
        self._pro_upload_queue.clear()
        self._pro_icon_ack_pending.clear()
        self._pro_icon_waiting_id = ""
        self._pro_icon_signatures.clear()
        self._pro_label_values.clear()
        self._pro_display_state = None
        self._pro_color_state = None
        if was_connected:
            self.connection_changed.emit(False, "")


class MultiHcdDeviceManager(QObject):
    """Keep one serial manager alive per compatible USB controller."""

    connection_changed = Signal(bool, str)
    status_changed = Signal(str)
    event_received = Signal(object)
    info_received = Signal(object)
    heartbeat_changed = Signal(bool)
    devices_changed = Signal(object)
    device_event_received = Signal(str, object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._managers: dict[str, HcdDeviceManager] = {}
        self._infos: dict[str, DeviceInfo] = {}
        self._connected_ports: set[str] = set()
        self._ignored_ports: set[str] = set()
        self._last_candidates: set[str] = set()
        self._active_port = ""
        self._running = False
        self._scan_timer = QTimer(self)
        self._scan_timer.setInterval(PORT_SCAN_INTERVAL_MS)
        self._scan_timer.timeout.connect(self._scan_ports)

    @property
    def active_port(self) -> str:
        return self._active_port

    @property
    def is_connected(self) -> bool:
        manager = self._active_manager()
        return bool(manager and manager.is_connected)

    @property
    def pro_sync_busy(self) -> bool:
        manager = self._active_manager()
        return bool(manager and manager.pro_sync_busy)

    @property
    def port_name(self) -> str:
        return self._active_port

    def devices(self) -> list[tuple[str, DeviceInfo | None]]:
        return [
            (port, self._infos.get(port))
            for port in sorted(self._connected_ports)
        ]

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._scan_timer.start()
        self._scan_ports()

    def retry_failed_probes(self) -> None:
        """Retry ports that appeared before their controller finished booting."""
        if not self._running:
            return
        self._ignored_ports.clear()
        self._last_candidates.clear()
        self._scan_ports()

    def stop(self) -> None:
        self._running = False
        self._scan_timer.stop()
        for manager in self._managers.values():
            manager.stop()
        self._managers.clear()
        self._infos.clear()
        self._connected_ports.clear()
        self._ignored_ports.clear()
        self._last_candidates.clear()
        self._active_port = ""
        self.devices_changed.emit([])
        self.connection_changed.emit(False, "")

    def select_device(self, port: str) -> None:
        if port not in self._connected_ports or port == self._active_port:
            return
        self._active_port = port
        self.connection_changed.emit(True, port)
        info = self._infos.get(port)
        if info is not None:
            self.info_received.emit(info)
        self.heartbeat_changed.emit(True)
        self.devices_changed.emit(self.devices())

    @Slot()
    def _scan_ports(self) -> None:
        if not self._running:
            return
        candidates = {
            port.portName()
            for port in QSerialPortInfo.availablePorts()
            if HcdDeviceManager._is_usb_candidate(port)
        }
        if candidates != self._last_candidates:
            # A plug/unplug or bootloader transition deserves a fresh probe.
            self._ignored_ports.intersection_update(candidates)
            if candidates - self._last_candidates:
                self._ignored_ports.difference_update(candidates - self._last_candidates)
            self._last_candidates = set(candidates)
        for port in sorted(candidates):
            if port in self._managers or port in self._ignored_ports:
                continue
            manager = HcdDeviceManager(self, fixed_port=port)
            manager.connection_changed.connect(
                lambda connected, endpoint, source=port: self._connection_for(
                    source, connected, endpoint
                )
            )
            manager.info_received.connect(
                lambda info, source=port: self._info_for(source, info)
            )
            manager.event_received.connect(
                lambda event, source=port: self._event_for(source, event)
            )
            manager.status_changed.connect(self.status_changed.emit)
            manager.probe_failed.connect(self._probe_failed)
            self._managers[port] = manager
            manager.start()

        for port in tuple(self._managers):
            if port in candidates:
                continue
            manager = self._managers.pop(port)
            manager.stop()
            self._connected_ports.discard(port)
            self._infos.pop(port, None)
            if self._active_port == port:
                self._active_port = ""
                self._choose_active()
            self.devices_changed.emit(self.devices())

    def _probe_failed(self, port: str) -> None:
        manager = self._managers.pop(port, None)
        if manager is not None:
            manager.stop()
            manager.deleteLater()
        self._ignored_ports.add(port)
        # ESP32 controllers often expose their final USB port before the
        # application firmware is ready to answer.  A failed first probe must
        # therefore be a cooldown, not a permanent ignore that requires the
        # user to restart the desktop application.
        QTimer.singleShot(2500, lambda candidate=port: self._retry_ignored_port(candidate))

    def _retry_ignored_port(self, port: str) -> None:
        if not self._running or port not in self._ignored_ports:
            return
        self._ignored_ports.discard(port)
        self._scan_ports()

    def _connection_for(self, port: str, connected: bool, endpoint: str) -> None:
        del endpoint
        if connected:
            self._connected_ports.add(port)
            if not self._active_port:
                self._active_port = port
                self.connection_changed.emit(True, port)
                self.heartbeat_changed.emit(True)
        else:
            self._connected_ports.discard(port)
            self._infos.pop(port, None)
            if self._active_port == port:
                self._active_port = ""
                self._choose_active()
        self.devices_changed.emit(self.devices())

    def _choose_active(self) -> None:
        if self._connected_ports:
            self._active_port = sorted(self._connected_ports)[0]
            self.connection_changed.emit(True, self._active_port)
            info = self._infos.get(self._active_port)
            if info is not None:
                self.info_received.emit(info)
            self.heartbeat_changed.emit(True)
        else:
            self.connection_changed.emit(False, "")
            self.heartbeat_changed.emit(False)

    def _info_for(self, port: str, info: DeviceInfo) -> None:
        self._infos[port] = info
        self.devices_changed.emit(self.devices())
        if port == self._active_port:
            self.info_received.emit(info)

    def _event_for(self, port: str, event: DeviceEvent) -> None:
        self.device_event_received.emit(port, event)

    def _active_manager(self) -> HcdDeviceManager | None:
        return self._managers.get(self._active_port)

    def _call(self, name: str, *args, default=None, **kwargs):
        manager = self._active_manager()
        if manager is None:
            return default
        return getattr(manager, name)(*args, **kwargs)

    def set_feedback_hold_ms(self, duration_ms: int) -> None:
        self._call("set_feedback_hold_ms", duration_ms)

    def set_knob_menu_active(self, active: bool) -> None:
        self._call("set_knob_menu_active", active)

    def flash_knob_validation(self) -> None:
        self._call("flash_knob_validation")

    def set_pro_slider_value(self, value: int, slider_id: int = 1) -> None:
        self._call("set_pro_slider_value", value, slider_id)

    def set_pro_feedback_brightness(self, percentage: int) -> None:
        self._call("set_pro_feedback_brightness", percentage)

    def finish_pro_display_sync(self) -> None:
        self._call("finish_pro_display_sync")

    def set_led_brightness(self, connection: int, feedback: int) -> None:
        self._call("set_led_brightness", connection, feedback)

    def set_pro_appearance(self, *args, **kwargs) -> bool:
        return bool(self._call("set_pro_appearance", *args, default=False, **kwargs))

    def set_pro_layout(self, *args, **kwargs) -> bool:
        return bool(self._call("set_pro_layout", *args, default=False, **kwargs))
