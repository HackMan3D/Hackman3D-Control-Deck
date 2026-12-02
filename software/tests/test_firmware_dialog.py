import stat
import sys
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QLibraryInfo, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from hackman_control_deck.firmware_dialog import FirmwareDialog
from hackman_control_deck.firmware_updater import FIRMWARE_TARGETS
from hackman_control_deck.protocol import DeviceInfo
from hackman_control_deck.translations import translate


@pytest.fixture(scope="module")
def qapp(tmp_path_factory: pytest.TempPathFactory) -> QApplication:
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        if sys.platform == "darwin" and QApplication.instance() is None:
            plugins = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath))
            offscreen = plugins / "platforms" / "libqoffscreen.dylib"
            # Qt skips files with the macOS hidden flag during plugin discovery.
            if offscreen.is_file() and offscreen.stat().st_flags & stat.UF_HIDDEN:
                visible_plugins = tmp_path_factory.mktemp("qt-platforms")
                (visible_plugins / offscreen.name).symlink_to(offscreen)
                monkeypatch.setenv("QT_QPA_PLATFORM_PLUGIN_PATH", str(visible_plugins))
        return QApplication.instance() or QApplication([])


def _port(name: str, description: str = "ESP32-C3 Super Mini") -> SimpleNamespace:
    return SimpleNamespace(
        portName=lambda: name,
        description=lambda: description,
        manufacturer=lambda: "",
        hasVendorIdentifier=lambda: False,
    )


@pytest.fixture
def serial_ports(monkeypatch) -> list[SimpleNamespace]:
    ports = [_port("port-1")]
    monkeypatch.setattr(
        "hackman_control_deck.firmware_dialog.QSerialPortInfo.availablePorts",
        lambda: ports,
    )
    return ports


def _dialog(device: DeviceInfo | None = None, port: str = "") -> FirmwareDialog:
    return FirmwareDialog(device, port, partial(translate, "en"))


def _device(model: str) -> DeviceInfo:
    return DeviceInfo(
        product="HackMan3D Control Deck",
        firmware_version="1.0.0",
        key_count=9,
        model_identifier=model,
    )


def test_firmware_gallery_has_an_image_for_each_model(qapp, serial_ports) -> None:
    dialog = _dialog()

    assert set(dialog._model_buttons) == set(FIRMWARE_TARGETS)
    assert len(dialog._model_buttons) == 5
    for model, button in dialog._model_buttons.items():
        assert button.isCheckable()
        assert button.text()
        assert not button.icon().pixmap(button.iconSize()).isNull(), model


def test_only_plus_pro_and_knob_are_marked_beta(qapp, serial_ports) -> None:
    dialog = _dialog()

    badges = {
        model: badge.text()
        for model, button in dialog._model_buttons.items()
        if (badge := button.findChild(QLabel, "firmwareBetaBadge")) is not None
    }

    assert badges == {"HCD-PLUS": "Beta", "HCD-PRO": "Beta", "HCD-KNOB": "Beta"}


def test_knob_product_name_is_recognized_for_firmware_updates(qapp, serial_ports) -> None:
    info = DeviceInfo("HackMan3D Knob Deck", "0.1.0", 9, "HCD-KNOB")
    dialog = _dialog(info, "port-1")

    assert dialog._model_buttons["HCD-KNOB"].isChecked()
    assert dialog._update_button.isEnabled()
    assert dialog._detected_device_value.text() == "Knob Deck · Beta"


def test_unidentified_esp32_port_requires_an_explicit_model_selection(qapp, serial_ports) -> None:
    dialog = _dialog()
    requests: list[tuple[str, str]] = []
    dialog.install_requested.connect(lambda port, model: requests.append((port, model)))

    assert dialog._port_combo.currentData() == "port-1"
    assert not any(button.isChecked() for button in dialog._model_buttons.values())
    assert not dialog._install_button.isEnabled()
    assert not dialog._update_button.isEnabled()

    knob = dialog._model_buttons["HCD-KNOB"]
    QTest.keyClick(knob, Qt.Key.Key_Space)
    assert knob.isChecked()
    assert dialog._install_button.isEnabled()
    dialog._install_button.click()

    slim = dialog._model_buttons["HCD-C3-TEST"]
    slim.click()
    assert slim.isChecked()
    assert not knob.isChecked()
    dialog._install_button.click()

    assert requests == [("port-1", "HCD-KNOB"), ("port-1", "HCD-C3-TEST")]


@pytest.mark.parametrize(
    ("reported_model", "canonical_model"),
    [("HCD-LEGACY", "HCD-BASE"), ("HCD-PRO", "HCD-PRO")],
)
def test_known_deck_preselects_its_model(qapp, serial_ports, reported_model, canonical_model) -> None:
    dialog = _dialog(_device(reported_model), "port-1")

    assert dialog._model_buttons[canonical_model].isChecked()
    assert dialog._update_button.isEnabled()


def test_refresh_and_late_detection_keep_the_users_choice(qapp, serial_ports) -> None:
    serial_ports.append(_port("port-2", "Pro Micro"))
    dialog = _dialog()
    dialog._model_buttons["HCD-KNOB"].click()
    dialog._port_combo.setCurrentIndex(dialog._port_combo.findData("port-1"))
    requests: list[tuple[str, str]] = []
    dialog.update_requested.connect(lambda port, model: requests.append((port, model)))

    serial_ports.reverse()
    dialog.refresh_ports()
    assert dialog._port_combo.currentData() == "port-1"
    assert dialog._model_buttons["HCD-KNOB"].isChecked()

    dialog.update_detected_device(_device("HCD-PLUS"), "port-2")
    assert dialog._model_buttons["HCD-KNOB"].isChecked()
    dialog._update_button.click()
    assert requests == [("port-2", "HCD-PLUS")]


def test_install_requires_a_usb_port_even_after_model_selection(qapp, serial_ports) -> None:
    serial_ports.clear()
    dialog = _dialog()
    dialog._model_buttons["HCD-BASE"].click()

    assert not dialog._install_button.isEnabled()

    serial_ports.append(_port("port-1", "Pro Micro"))
    dialog.refresh_ports()
    assert dialog._install_button.isEnabled()


def test_multiple_unidentified_usb_ports_require_a_choice(qapp, serial_ports) -> None:
    serial_ports.append(_port("port-2", "Pro Micro"))
    dialog = _dialog()
    dialog._model_buttons["HCD-BASE"].click()

    assert dialog._port_combo.currentData() is None
    assert not dialog._install_button.isEnabled()

    dialog._port_combo.setCurrentIndex(dialog._port_combo.findData("port-2"))
    assert dialog._install_button.isEnabled()


def test_late_detection_suggests_a_model_and_port_if_nothing_is_selected(qapp, serial_ports) -> None:
    serial_ports.append(_port("port-2", "Pro Micro"))
    dialog = _dialog()

    dialog.update_detected_device(_device("HCD-PLUS"), "port-2")

    assert dialog._model_buttons["HCD-PLUS"].isChecked()
    assert dialog._port_combo.currentData() == "port-2"
    assert dialog._install_button.isEnabled()


def test_model_cards_and_flash_actions_are_locked_during_installation(qapp, serial_ports) -> None:
    dialog = _dialog(_device("HCD-BASE"), "port-1")

    dialog.set_busy(True)
    assert not any(button.isEnabled() for button in dialog._model_buttons.values())
    assert not dialog._install_button.isEnabled()
    assert not dialog._update_button.isEnabled()

    dialog.finish(False, "Try again")
    assert all(button.isEnabled() for button in dialog._model_buttons.values())
    assert dialog._install_button.isEnabled()
    assert dialog._update_button.isEnabled()

    dialog.finish(True, "Installed")
    assert not any(button.isEnabled() for button in dialog._model_buttons.values())
    assert not dialog._install_button.isEnabled()
    assert not dialog._update_button.isEnabled()
