from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSerialPort import QSerialPortInfo
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .constants import ASSET_DIR, COMPATIBLE_PRODUCT_NAMES
from .firmware_updater import (
    FIRMWARE_TARGETS,
    FirmwareUpdater,
    firmware_target,
    firmware_version_tuple,
)
from .protocol import DeviceInfo


# Order follows the Deck range, with the rotary model at the end.
_MODEL_CARDS = {
    "HCD-BASE": ("HCD Base", "hcd_device_render_off.png", "firmware_hardware_base"),
    "HCD-C3-TEST": ("HCD Base Slim", "hcd_base_slim.png", "firmware_hardware_slim"),
    "HCD-PLUS": ("HCD Plus", "hcd_firmware_plus.png", "firmware_hardware_plus"),
    "HCD-PRO": ("HCD Pro", "hcd_firmware_pro.png", "firmware_hardware_pro"),
    "HCD-KNOB": ("Knob Deck", "hcd_firmware_knob.svg", "firmware_hardware_knob"),
}
_BETA_MODELS = {"HCD-PLUS", "HCD-PRO", "HCD-KNOB"}


def firmware_display_name(model: str) -> str:
    target = firmware_target(model)
    if target is None:
        return model
    card = _MODEL_CARDS.get(target.model_identifier)
    return card[0] if card else target.display_name


def _firmware_model_icon(filename: str) -> QIcon:
    path = ASSET_DIR / filename
    if path.suffix != ".svg":
        return QIcon(str(path))
    # Render the vector without relying on the optional SVG image format plugin.
    renderer = QSvgRenderer(str(path))
    if not renderer.isValid():
        return QIcon()
    image = QPixmap(renderer.defaultSize())
    image.fill(Qt.transparent)
    with QPainter(image) as painter:
        renderer.render(painter)
    return QIcon(image)


class FirmwareDialog(QDialog):
    update_requested = Signal(str, str)
    install_requested = Signal(str, str)

    def __init__(
        self,
        device_info: DeviceInfo | None,
        connected_port: str,
        text: Callable[..., str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._text = text
        self._device_info = device_info
        self._connected_port = connected_port
        self._busy = False
        self._finished_successfully = False
        self._selected_model = ""
        self._manual_model_selection = False
        self._model_buttons: dict[str, QToolButton] = {}
        self.setWindowTitle(text("firmware_manager"))
        self.setMinimumWidth(660)
        self.setModal(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 16)
        outer.setSpacing(12)

        title = QLabel(text("firmware_manager"), objectName="title")
        outer.addWidget(title)

        scroll = QScrollArea(objectName="firmwareScroll")
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll, 1)
        content = QWidget()
        scroll.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 4, 2)
        layout.setSpacing(8)

        detected_title = QLabel(text("detected_device"), objectName="sectionTitle")
        layout.addWidget(detected_title)
        info_frame = QFrame(objectName="firmwareCard")
        info_layout = QGridLayout(info_frame)
        info_layout.setContentsMargins(12, 9, 12, 9)
        info_layout.setColumnStretch(1, 1)
        self._detected_image = QLabel()
        self._detected_image.setAlignment(Qt.AlignCenter)
        info_layout.addWidget(self._detected_image, 0, 0, 2, 1)
        self._detected_device_value = QLabel()
        self._detected_device_value.setWordWrap(True)
        info_layout.addWidget(self._detected_device_value, 0, 1)
        self._detected_versions = QLabel(objectName="subtitle")
        self._detected_versions.setWordWrap(True)
        info_layout.addWidget(self._detected_versions, 1, 1)
        self._update_button = QPushButton(objectName="firmwareUpdate")
        self._update_button.setAutoDefault(False)
        self._update_button.clicked.connect(self._request_update)
        info_layout.addWidget(self._update_button, 0, 2, 2, 1, Qt.AlignVCenter)
        layout.addWidget(info_frame)

        install_title = QLabel(text("firmware_choose_model"), objectName="sectionTitle")
        layout.addWidget(install_title)
        install_help = QLabel(text("firmware_choose_model_help"), objectName="subtitle")
        install_help.setWordWrap(True)
        layout.addWidget(install_help)

        model_row = QHBoxLayout()
        model_row.setSpacing(8)
        self._model_group = QButtonGroup(self)
        self._model_group.setExclusive(True)
        for model, (name, image, hardware_key) in _MODEL_CARDS.items():
            if model not in FIRMWARE_TARGETS:
                continue
            button = QToolButton(objectName="firmwareModelCard")
            button.setText(name)
            button.setToolTip(text(hardware_key))
            button.setAccessibleDescription(text(hardware_key))
            button.setCheckable(True)
            button.setFocusPolicy(Qt.StrongFocus)
            button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            button.setIcon(_firmware_model_icon(image))
            button.setIconSize(QSize(96, 68))
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            button.setMinimumWidth(104)
            button.setFixedHeight(110)
            if model in _BETA_MODELS:
                beta = text("firmware_beta_badge")
                button.setAccessibleName(f"{name} · {beta}")
                badge = QLabel(beta, objectName="firmwareBetaBadge")
                badge.setAttribute(Qt.WA_TransparentForMouseEvents)
                badge_layout = QVBoxLayout(button)
                badge_layout.setContentsMargins(6, 6, 6, 6)
                badge_layout.addWidget(badge, 0, Qt.AlignTop | Qt.AlignRight)
                badge_layout.addStretch()
            button.clicked.connect(lambda _checked, identifier=model: self._select_model(identifier))
            self._model_group.addButton(button)
            self._model_buttons[model] = button
            model_row.addWidget(button, 1)
        layout.addLayout(model_row)

        selection_frame = QFrame(objectName="firmwareCard")
        selection_layout = QVBoxLayout(selection_frame)
        selection_layout.setContentsMargins(12, 8, 12, 8)
        selection_layout.setSpacing(4)
        self._model_description = QLabel(objectName="subtitle")
        self._model_description.setWordWrap(True)
        selection_layout.addWidget(self._model_description)
        self._beta_note = QLabel(text("firmware_beta_note"), objectName="subtitle")
        self._beta_note.setWordWrap(True)
        selection_layout.addWidget(self._beta_note)
        layout.addWidget(selection_frame)

        port_title = QLabel(text("firmware_choose_port"), objectName="sectionTitle")
        layout.addWidget(port_title)
        port_row = QHBoxLayout()
        self._port_combo = QComboBox()
        self._port_combo.setAccessibleName(text("firmware_choose_port"))
        self._port_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._port_combo.currentIndexChanged.connect(self._update_install_enabled)
        port_row.addWidget(self._port_combo, 1)
        self._refresh_button = QPushButton(text("refresh_ports"))
        self._refresh_button.clicked.connect(self.refresh_ports)
        port_row.addWidget(self._refresh_button)
        layout.addLayout(port_row)

        self._progress = QProgressBar()
        self._progress.setRange(0, 100)
        self._progress.setValue(0)
        self._progress.setTextVisible(False)
        self._progress.setVisible(False)
        self._progress_label = QLabel("0%", objectName="subtitle")
        self._progress_label.setAlignment(Qt.AlignCenter)
        self._progress_label.setFixedWidth(48)
        self._progress_label.setVisible(False)
        progress_row = QHBoxLayout()
        progress_row.addWidget(self._progress, 1)
        progress_row.addWidget(self._progress_label)
        outer.addLayout(progress_row)
        self._status = QLabel(objectName="subtitle")
        self._status.setWordWrap(True)
        self._status.setAlignment(Qt.AlignCenter)
        self._status.setVisible(False)
        outer.addWidget(self._status)

        self._details_button = QPushButton(text("show_firmware_details"))
        self._details_button.setVisible(False)
        self._details_button.clicked.connect(self._toggle_details)
        outer.addWidget(self._details_button)
        self._details = QPlainTextEdit()
        self._details.setReadOnly(True)
        self._details.setMaximumHeight(150)
        self._details.setVisible(False)
        outer.addWidget(self._details)
        layout.addStretch()

        close_row = QHBoxLayout()
        close_row.addStretch()
        self._close_button = QPushButton(text("close"))
        self._close_button.clicked.connect(self.accept)
        close_row.addWidget(self._close_button)
        self._install_button = QPushButton(text("install_firmware"), objectName="firmwareInstall")
        self._install_button.setAutoDefault(False)
        self._install_button.clicked.connect(self._request_install)
        close_row.addWidget(self._install_button)
        outer.addLayout(close_row)
        self.update_detected_device(device_info, connected_port)
        self.resize(772, 585)

    def update_detected_device(
        self,
        device_info: DeviceInfo | None,
        connected_port: str,
    ) -> None:
        """Refresh a dialog that was opened before the controller connected."""
        self._device_info = device_info
        self._connected_port = connected_port
        target = firmware_target(device_info.model_identifier) if device_info else None
        compatible = bool(
            target is not None
            and device_info is not None
            and device_info.product.startswith(COMPATIBLE_PRODUCT_NAMES)
        )
        model = target.model_identifier if compatible and target is not None else ""
        if model:
            name = firmware_display_name(model)
            if model in _BETA_MODELS:
                name = f"{name} · {self._text('firmware_beta_badge')}"
        else:
            name = device_info.product if device_info is not None else self._text("no_hcd_detected")
        self._detected_device_value.setText(name)
        image = self._model_buttons.get(model)
        self._detected_image.setVisible(image is not None)
        if image is not None:
            self._detected_image.setPixmap(
                image.icon().pixmap(QSize(92, 60), self.devicePixelRatioF())
            )
        else:
            self._detected_image.clear()
        self._detected_versions.setVisible(device_info is not None)
        self._detected_versions.setText(
            self._text(
                "firmware_detected_versions",
                installed=device_info.firmware_version if device_info else "—",
                included=target.version if target is not None else "—",
            )
        )
        self._update_button.setText(
            self._text(
                "firmware_reinstall_short"
                if device_info and target and device_info.firmware_version == target.version
                else "firmware_update_short"
            )
        )
        self._update_button.setVisible(compatible)
        if not self._manual_model_selection and not self._busy and not self._finished_successfully:
            self._set_selected_model(model)
        self.refresh_ports()

    def _can_update_connected_device(self) -> bool:
        if self._device_info is None or not self._connected_port:
            return False
        target = firmware_target(self._device_info.model_identifier)
        compatible_product = self._device_info.product.startswith(COMPATIBLE_PRODUCT_NAMES)
        return (
            target is not None
            and compatible_product
            and bool(self._connected_update_port())
            and firmware_version_tuple(self._device_info.firmware_version)
            <= firmware_version_tuple(target.version)
        )

    def _connected_update_port(self) -> str:
        if self._device_info is None:
            return ""
        return self._connected_port

    def refresh_ports(self) -> None:
        selected = self._port_combo.currentData()
        with QSignalBlocker(self._port_combo):
            self._port_combo.clear()
            for info in QSerialPortInfo.availablePorts():
                if not FirmwareUpdater.is_compatible_port(info):
                    continue
                name = info.portName()
                description = info.description().strip()
                self._port_combo.addItem(f"{description} — {name}" if description else name, name)
            self._port_combo.setPlaceholderText(
                self._text(
                    "firmware_select_usb_port"
                    if self._port_combo.count()
                    else "firmware_no_usb_port"
                )
            )
            matching_index = self._port_combo.findData(selected)
            if matching_index < 0 and self._device_info is not None and self._connected_port:
                matching_index = self._port_combo.findData(self._connected_port)
            if matching_index < 0 and self._port_combo.count() == 1:
                matching_index = 0
            self._port_combo.setCurrentIndex(matching_index)
        self._update_install_enabled()

    def _request_update(self) -> None:
        if self._update_button.isEnabled() and self._device_info is not None:
            self.update_requested.emit(self._connected_update_port(), self._device_info.model_identifier)

    def _request_install(self) -> None:
        port = str(self._port_combo.currentData() or "")
        if self._install_button.isEnabled() and port and self._selected_model:
            self.install_requested.emit(port, self._selected_model)

    def _select_model(self, model: str) -> None:
        if not self._busy and not self._finished_successfully and model in self._model_buttons:
            self._manual_model_selection = True
            self._set_selected_model(model)

    def _set_selected_model(self, model: str) -> None:
        button = self._model_buttons.get(model)
        self._selected_model = model if button is not None else ""
        if button is not None:
            button.setChecked(True)
        elif checked := self._model_group.checkedButton():
            self._model_group.setExclusive(False)
            checked.setChecked(False)
            self._model_group.setExclusive(True)
        target = FIRMWARE_TARGETS.get(self._selected_model)
        if target is not None:
            name, _image, details = _MODEL_CARDS[self._selected_model]
            self._model_description.setText(
                self._text(
                    "firmware_selected_model",
                    model=name,
                    details=self._text(details),
                    version=target.version,
                )
            )
        else:
            self._model_description.setText(self._text("firmware_no_model_selected"))
        self._beta_note.setVisible(self._selected_model in _BETA_MODELS)
        self._update_install_enabled()

    def _update_install_enabled(self, value: int = -1) -> None:
        del value
        available = not self._busy and not self._finished_successfully
        self._install_button.setEnabled(
            available and bool(self._port_combo.currentData()) and bool(self._selected_model)
        )
        self._install_button.setText(
            self._text("firmware_install_model", model=firmware_display_name(self._selected_model))
            if self._selected_model
            else self._text("install_firmware")
        )
        self._update_button.setEnabled(available and self._can_update_connected_device())
        self._refresh_button.setEnabled(available)
        self._port_combo.setEnabled(available and self._port_combo.count() > 0)
        for button in self._model_buttons.values():
            button.setEnabled(available)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_install_enabled()
        self._close_button.setEnabled(not busy)
        self._progress.setVisible(busy)
        self._progress_label.setVisible(busy)
        if busy:
            self.set_status("")
            self._progress.setValue(0)
            self._progress_label.setText("0%")
            self._details_button.setVisible(False)
            self._details.setVisible(False)

    def set_progress(self, value: int) -> None:
        self._progress.setValue(value)
        self._progress_label.setText(f"{value}%")

    def set_status(self, message: str) -> None:
        self._status.setText(message)
        self._status.setVisible(bool(message))

    def set_log(self, log: str) -> None:
        self._details.setPlainText(log)

    def _toggle_details(self) -> None:
        visible = not self._details.isVisible()
        self._details.setVisible(visible)
        self._details_button.setText(
            self._text("hide_firmware_details") if visible else self._text("show_firmware_details")
        )

    def finish(self, successful: bool, message: str) -> None:
        self._finished_successfully = successful
        self.set_busy(False)
        self._progress.setVisible(True)
        self._progress_label.setVisible(True)
        final_progress = 100 if successful else 0
        self._progress.setValue(final_progress)
        self._progress_label.setText(f"{final_progress}%")
        self.set_status(message)
        self._details_button.setVisible(not successful and bool(self._details.toPlainText()))

    def reject(self) -> None:
        if not self._busy:
            super().reject()
