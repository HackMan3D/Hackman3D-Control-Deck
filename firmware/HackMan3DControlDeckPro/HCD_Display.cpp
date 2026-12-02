#include "HCD_Display.h"

#include <esp_display_panel.hpp>
#include <esp_heap_caps.h>
#include <lvgl.h>
#include <misc/cache/instance/lv_image_cache.h>

#include "HCD_Config.h"
#include "HCD_LvglAdapter.h"

using namespace esp_panel::board;
using namespace esp_panel::drivers;

namespace {

Board* board = nullptr;
lv_obj_t* keyButtons[HcdConfig::KEY_COUNT] = {};
lv_obj_t* keyLabels[HcdConfig::KEY_COUNT] = {};
lv_obj_t* keyImages[HcdConfig::KEY_COUNT] = {};
lv_image_dsc_t keyImageDescriptors[HcdConfig::KEY_COUNT] = {};
uint8_t* keyImageData[HcdConfig::KEY_COUNT] = {};
lv_obj_t* connectionDot = nullptr;
lv_obj_t* usbLabel = nullptr;
lv_obj_t* titleLabel = nullptr;
lv_obj_t* keybed = nullptr;
lv_obj_t* levelSlider = nullptr;
lv_obj_t* sliderTouchArea = nullptr;
lv_obj_t* volumeHighIcon = nullptr;
lv_obj_t* volumeMuteIcon = nullptr;
lv_obj_t* microphoneSlider = nullptr;
lv_obj_t* microphoneTouchArea = nullptr;
lv_obj_t* microphoneHighIcon = nullptr;
lv_obj_t* microphoneMuteIcon = nullptr;
lv_obj_t* firmwareOverlay = nullptr;
lv_obj_t* overlayMessage = nullptr;
lv_obj_t* overlayHelp = nullptr;
HcdDisplay::KeyEventCallback keyEventCallback = nullptr;
HcdDisplay::SliderEventCallback sliderEventCallback = nullptr;
uint8_t currentIconSize = 1;
bool labelsVisible = false;
uint8_t currentTheme = 1;
uint16_t displayedSliderValue = 512;
uint16_t displayedMicrophoneValue = 512;
unsigned long lastSliderRefreshAt = 0;
unsigned long lastMicrophoneRefreshAt = 0;
unsigned long lastSliderSendAt = 0;
unsigned long lastMicrophoneSendAt = 0;
bool secondFaderVisible = false;
uint8_t currentSliderMode = 1;
bool appIsConnected = false;
uint32_t screenColor = 0x0D0D0F;
uint32_t keyColor = 0x1B1C1F;
uint32_t keyBorderColor = 0x34363B;
uint32_t headerColor = 0xF5F5F7;
uint32_t connectionColor = 0xF02020;

void applyThemePreset(uint8_t theme) {
  // 1 = dark, 2 = light. Automatic mode is resolved by the desktop app from
  // the host OS and reaches the firmware as one of these two concrete modes.
  if (theme == 2) {
    screenColor = 0xF2F2F7;
    keyColor = 0xFFFFFF;
    keyBorderColor = 0xD1D1D6;
    headerColor = 0x1C1C1E;
  } else {
    screenColor = 0x0D0D0F;
    keyColor = 0x1B1C1F;
    keyBorderColor = 0x34363B;
    headerColor = 0xF5F5F7;
  }
}

uint32_t blendColor(uint32_t first, uint32_t second, uint8_t secondWeight) {
  const uint8_t firstWeight = 255 - secondWeight;
  const uint8_t red = static_cast<uint8_t>(
      (((first >> 16) & 0xFF) * firstWeight + ((second >> 16) & 0xFF) * secondWeight) /
      255);
  const uint8_t green = static_cast<uint8_t>(
      (((first >> 8) & 0xFF) * firstWeight + ((second >> 8) & 0xFF) * secondWeight) /
      255);
  const uint8_t blue = static_cast<uint8_t>(
      ((first & 0xFF) * firstWeight + (second & 0xFF) * secondWeight) / 255);
  return (static_cast<uint32_t>(red) << 16) |
      (static_cast<uint32_t>(green) << 8) |
      blue;
}

void styleKey(uint8_t index, bool pressed) {
  if (index >= HcdConfig::KEY_COUNT || keyButtons[index] == nullptr) {
    return;
  }
  lv_obj_t* button = keyButtons[index];
  // Keep press feedback deliberately flat and local. The fill alone changes:
  // this removes the visible outline around every key and avoids multi-object
  // redraws that made rapid taps feel delayed on the RGB panel.
  const uint32_t pressedColor = blendColor(keyColor, keyBorderColor, 72);
  lv_obj_set_style_bg_color(
      button,
      lv_color_hex(pressed ? pressedColor : keyColor),
      0);
  lv_obj_set_style_bg_grad_dir(button, LV_GRAD_DIR_NONE, 0);
  lv_obj_set_style_border_width(button, 0, 0);
}

// 0 = small, 1 = medium, 2 = large. The Pro keys are 91 px square and icon
// sources are 84 px. Keep the three footprints deliberately far apart so the
// difference remains obvious even when artwork contains transparent margins:
// roughly 48 px, 68 px and 91 px.
constexpr uint16_t iconScales[] = {146, 207, 277};

uint16_t currentImageScale() {
  return iconScales[currentIconSize];
}

void positionKeyContent(uint8_t index) {
  const bool hasIcon = !lv_obj_has_flag(keyImages[index], LV_OBJ_FLAG_HIDDEN);
  // The physical deck is icon-only in every size. Keep the hidden label
  // objects for protocol compatibility with older desktop releases, but never
  // let them reappear (including the former "Key 22...28" bottom row).
  lv_obj_add_flag(keyLabels[index], LV_OBJ_FLAG_HIDDEN);
  if (hasIcon) {
    lv_obj_center(keyImages[index]);
  }
}

void applyTheme() {
  lv_obj_t* screen = lv_screen_active();
  lv_obj_set_style_bg_color(screen, lv_color_hex(screenColor), 0);
  if (keybed != nullptr) {
    lv_obj_set_style_bg_color(keybed, lv_color_hex(screenColor), 0);
    lv_obj_set_style_border_color(keybed, lv_color_hex(keyBorderColor), 0);
    lv_obj_set_style_shadow_width(keybed, 0, 0);
  }
  if (titleLabel != nullptr) {
    lv_obj_set_style_text_color(titleLabel, lv_color_hex(headerColor), 0);
  }
  if (usbLabel != nullptr) {
    lv_obj_set_style_text_color(usbLabel, lv_color_hex(headerColor), 0);
  }
  if (connectionDot != nullptr) {
    lv_obj_set_style_bg_color(
        connectionDot,
        lv_color_hex(appIsConnected ? connectionColor : 0x3A3A3A),
        0);
    lv_obj_set_style_shadow_color(
        connectionDot,
        lv_color_hex(appIsConnected ? connectionColor : 0x3A3A3A),
        0);
  }
  for (lv_obj_t* slider : {levelSlider, microphoneSlider}) {
    if (slider == nullptr) {
      continue;
    }
    lv_obj_set_style_bg_color(slider, lv_color_hex(keyBorderColor), LV_PART_MAIN);
    lv_obj_set_style_bg_color(slider, lv_color_hex(headerColor), LV_PART_KNOB);
    lv_obj_set_style_border_color(slider, lv_color_hex(headerColor), LV_PART_KNOB);
  }
  for (lv_obj_t* icon : {
           volumeHighIcon,
           volumeMuteIcon,
           microphoneHighIcon,
           microphoneMuteIcon,
       }) {
    if (icon != nullptr) {
      lv_obj_set_style_text_color(icon, lv_color_hex(headerColor), 0);
    }
  }
  for (uint8_t index = 0; index < HcdConfig::KEY_COUNT; ++index) {
    styleKey(index, false);
    lv_obj_set_style_text_color(keyLabels[index], lv_color_hex(headerColor), 0);
    lv_obj_set_style_shadow_width(keyButtons[index], 0, 0);
    lv_obj_set_style_shadow_color(keyButtons[index], lv_color_hex(0x000000), 0);
    lv_obj_set_style_shadow_offset_y(keyButtons[index], 0, 0);
  }
}

void keyEvent(lv_event_t* event) {
  if (keyEventCallback == nullptr) {
    return;
  }
  const uintptr_t value = reinterpret_cast<uintptr_t>(lv_event_get_user_data(event));
  const uint8_t keyId = static_cast<uint8_t>(value);
  const lv_event_code_t code = lv_event_get_code(event);
  if (code == LV_EVENT_PRESSED) {
    // Queue the user action first, then paint the small local feedback state.
    // This keeps command latency independent of display refresh time.
    keyEventCallback(keyId, true);
    styleKey(keyId - 1, true);
  } else if (code == LV_EVENT_RELEASED || code == LV_EVENT_PRESS_LOST) {
    keyEventCallback(keyId, false);
    styleKey(keyId - 1, false);
  }
}

void updateSliderFromTouch(
    uint8_t sliderId,
    bool force,
    bool interactionEnded = false) {
  lv_indev_t* input = lv_indev_active();
  lv_obj_t* slider = sliderId == 2 ? microphoneSlider : levelSlider;
  uint16_t& displayedValue = sliderId == 2
      ? displayedMicrophoneValue
      : displayedSliderValue;
  unsigned long& lastRefreshAt = sliderId == 2
      ? lastMicrophoneRefreshAt
      : lastSliderRefreshAt;
  unsigned long& lastSendAt = sliderId == 2
      ? lastMicrophoneSendAt
      : lastSliderSendAt;
  if (input == nullptr || slider == nullptr) {
    return;
  }
  const unsigned long now = millis();
  if (!force && now - lastRefreshAt < HcdConfig::SLIDER_REFRESH_INTERVAL_MS) {
    return;
  }
  lv_point_t point = {};
  lv_indev_get_point(input, &point);
  const int32_t top = lv_obj_get_y(slider);
  int32_t height = lv_obj_get_height(slider) - 1;
  if (height < 1) {
    height = 1;
  }
  const int32_t distanceFromBottom = constrain(top + height - point.y, 0L, height);
  const uint16_t value = static_cast<uint16_t>(distanceFromBottom * 1023 / height);
  if (!force && abs(static_cast<int>(value) - static_cast<int>(displayedValue)) < 4) {
    return;
  }
  displayedValue = value;
  lastRefreshAt = now;
  lv_slider_set_value(slider, value, LV_ANIM_OFF);
  if (sliderEventCallback != nullptr &&
      (force || now - lastSendAt >= HcdConfig::SLIDER_SEND_INTERVAL_MS)) {
    lastSendAt = now;
    sliderEventCallback(sliderId, value, interactionEnded);
  }
}

void sliderTouchEvent(lv_event_t* event) {
  const lv_event_code_t code = lv_event_get_code(event);
  const uint8_t sliderId = static_cast<uint8_t>(
      reinterpret_cast<uintptr_t>(lv_event_get_user_data(event)));
  if (code == LV_EVENT_PRESSED) {
    updateSliderFromTouch(sliderId, true);
  } else if (code == LV_EVENT_RELEASED || code == LV_EVENT_PRESS_LOST) {
    // Forward the release explicitly.  The protocol uses it to cancel any
    // queued light pulses immediately instead of finishing a stale sequence
    // after the user's finger has already left the fader.
    updateSliderFromTouch(sliderId, true, true);
  } else if (code == LV_EVENT_PRESSING) {
    updateSliderFromTouch(sliderId, false);
  }
}

void styleFader(lv_obj_t* slider) {
  lv_obj_set_style_bg_color(slider, lv_color_hex(0x555555), LV_PART_MAIN);
  lv_obj_set_style_bg_opa(slider, LV_OPA_COVER, LV_PART_MAIN);
  lv_obj_set_style_border_width(slider, 0, LV_PART_MAIN);
  lv_obj_set_style_radius(slider, 2, LV_PART_MAIN);
  lv_obj_set_style_bg_opa(slider, LV_OPA_TRANSP, LV_PART_INDICATOR);
  lv_obj_set_style_pad_left(slider, 20, LV_PART_KNOB);
  lv_obj_set_style_pad_right(slider, 20, LV_PART_KNOB);
  lv_obj_set_style_pad_top(slider, 10, LV_PART_KNOB);
  lv_obj_set_style_pad_bottom(slider, 10, LV_PART_KNOB);
  lv_obj_set_style_radius(slider, 8, LV_PART_KNOB);
  lv_obj_set_style_bg_color(slider, lv_color_hex(0xE8E8E8), LV_PART_KNOB);
  lv_obj_set_style_border_color(slider, lv_color_hex(0xFFFFFF), LV_PART_KNOB);
  lv_obj_set_style_border_width(slider, 2, LV_PART_KNOB);
  lv_obj_clear_flag(slider, LV_OBJ_FLAG_CLICKABLE);
}

void buildInterface() {
  lv_obj_t* screen = lv_screen_active();
  lv_obj_set_style_bg_color(screen, lv_color_hex(0x080808), 0);
  lv_obj_set_style_bg_opa(screen, LV_OPA_COVER, 0);

  titleLabel = lv_label_create(screen);
  lv_label_set_text(titleLabel, "HackMan3D  CONTROL DECK PRO");
  lv_obj_set_style_text_color(titleLabel, lv_color_hex(headerColor), 0);
  lv_obj_align(titleLabel, LV_ALIGN_TOP_LEFT, 32, 16);

  connectionDot = lv_obj_create(screen);
  lv_obj_set_size(connectionDot, 18, 18);
  lv_obj_set_style_radius(connectionDot, LV_RADIUS_CIRCLE, 0);
  lv_obj_set_style_border_width(connectionDot, 0, 0);
  lv_obj_set_style_bg_color(connectionDot, lv_color_hex(0x3A3A3A), 0);
  lv_obj_set_style_shadow_color(connectionDot, lv_color_hex(connectionColor), 0);
  lv_obj_set_style_shadow_width(connectionDot, 0, 0);
  lv_obj_set_style_shadow_opa(connectionDot, LV_OPA_TRANSP, 0);
  lv_obj_align(connectionDot, LV_ALIGN_TOP_RIGHT, -30, 15);

  usbLabel = lv_label_create(screen);
  lv_label_set_text(usbLabel, "USB waiting...");
  lv_obj_set_style_text_color(usbLabel, lv_color_hex(0xA0A0A0), 0);
  lv_obj_align(usbLabel, LV_ALIGN_TOP_RIGHT, -62, 18);

  constexpr int columns = 7;
  constexpr int rows = 4;
  // The enclosure overlaps the display with a 10 mm radius at all four
  // corners. Keep interactive content inside the resulting safe area.
  constexpr int marginX = 28;
  constexpr int top = 66;
  constexpr int bottom = 30;
  constexpr int gap = 6;
  constexpr int faderWidth = 58;
  constexpr int faderGap = 10;
  constexpr int sliderRailWidth = 4;
  constexpr int sliderIconSpace = 28;
  constexpr int gridRight = HcdConfig::DISPLAY_WIDTH - marginX - faderWidth - faderGap;
  constexpr int buttonWidth =
      (gridRight - marginX - gap * (columns - 1)) / columns;
  constexpr int buttonHeight =
      (HcdConfig::DISPLAY_HEIGHT - top - bottom - gap * (rows - 1)) / rows;

  keybed = lv_obj_create(screen);
  lv_obj_set_pos(keybed, 18, 48);
  lv_obj_set_size(keybed, HcdConfig::DISPLAY_WIDTH - 36, HcdConfig::DISPLAY_HEIGHT - 66);
  lv_obj_set_style_radius(keybed, 24, 0);
  lv_obj_set_style_clip_corner(keybed, true, 0);
  lv_obj_set_style_border_width(keybed, 0, 0);
  lv_obj_set_style_pad_all(keybed, 0, 0);
  lv_obj_clear_flag(keybed, LV_OBJ_FLAG_SCROLLABLE);

  for (uint8_t index = 0; index < HcdConfig::KEY_COUNT; ++index) {
    const int row = index / columns;
    const int column = index % columns;
    // A plain object has no button-theme press transform or transition. It is
    // still clickable, but rapid taps cannot trigger animated repaint storms.
    lv_obj_t* button = lv_obj_create(screen);
    keyButtons[index] = button;
    lv_obj_add_flag(button, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_clear_flag(button, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_pos(
        button,
        marginX + column * (buttonWidth + gap),
        top + row * (buttonHeight + gap));
    lv_obj_set_size(button, buttonWidth, buttonHeight);
    lv_obj_set_style_radius(button, 12, 0);
    lv_obj_set_style_clip_corner(button, true, 0);
    lv_obj_set_style_bg_color(button, lv_color_hex(keyColor), 0);
    lv_obj_set_style_bg_grad_dir(button, LV_GRAD_DIR_NONE, 0);
    lv_obj_set_style_border_width(button, 0, 0);
    lv_obj_set_style_shadow_width(button, 0, 0);
    lv_obj_add_event_cb(
        button,
        keyEvent,
        LV_EVENT_ALL,
        reinterpret_cast<void*>(static_cast<uintptr_t>(index + 1)));

    lv_obj_t* label = lv_label_create(button);
    keyLabels[index] = label;
    String defaultLabel = "Key " + String(index + 1);
    lv_label_set_text(label, defaultLabel.c_str());
    lv_label_set_long_mode(label, LV_LABEL_LONG_DOT);
    lv_obj_set_width(label, buttonWidth - 8);
    lv_obj_set_height(label, 18);
    lv_obj_set_style_text_align(label, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_color(label, lv_color_hex(headerColor), 0);
    lv_obj_set_style_text_letter_space(label, -1, 0);
    lv_obj_center(label);

    lv_obj_t* image = lv_image_create(button);
    keyImages[index] = image;
    // Small and large modes scale the native 84 px bitmap. Let LVGL filter the
    // transformation so diagonal edges and small app artwork remain smooth.
    lv_image_set_antialias(image, true);
    lv_obj_add_flag(image, LV_OBJ_FLAG_HIDDEN);
    lv_obj_align(image, LV_ALIGN_TOP_MID, 0, 10);
  }

  levelSlider = lv_slider_create(screen);
  lv_obj_set_pos(
      levelSlider,
      gridRight + faderGap + (faderWidth - sliderRailWidth) / 2,
      top + sliderIconSpace);
  lv_obj_set_size(
      levelSlider,
      sliderRailWidth,
      HcdConfig::DISPLAY_HEIGHT - top - bottom - sliderIconSpace * 2);
  lv_slider_set_range(levelSlider, 0, 1023);
  lv_slider_set_value(levelSlider, displayedSliderValue, LV_ANIM_OFF);
  styleFader(levelSlider);

  volumeHighIcon = lv_label_create(screen);
  lv_label_set_text(volumeHighIcon, LV_SYMBOL_VOLUME_MAX);
  lv_obj_set_style_text_color(volumeHighIcon, lv_color_hex(0xE8E8E8), 0);
  lv_obj_align_to(volumeHighIcon, levelSlider, LV_ALIGN_OUT_TOP_MID, 0, -8);

  volumeMuteIcon = lv_label_create(screen);
  lv_label_set_text(volumeMuteIcon, LV_SYMBOL_MUTE);
  lv_obj_set_style_text_color(volumeMuteIcon, lv_color_hex(0x8A8A8A), 0);
  lv_obj_align_to(volumeMuteIcon, levelSlider, LV_ALIGN_OUT_BOTTOM_MID, 0, 8);

  sliderTouchArea = lv_obj_create(screen);
  lv_obj_set_pos(sliderTouchArea, gridRight + faderGap, top - 5);
  lv_obj_set_size(sliderTouchArea, faderWidth, HcdConfig::DISPLAY_HEIGHT - top - bottom + 10);
  lv_obj_set_style_bg_opa(sliderTouchArea, LV_OPA_TRANSP, 0);
  lv_obj_set_style_border_width(sliderTouchArea, 0, 0);
  lv_obj_set_style_pad_all(sliderTouchArea, 0, 0);
  lv_obj_clear_flag(sliderTouchArea, LV_OBJ_FLAG_SCROLLABLE);
  lv_obj_add_flag(sliderTouchArea, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(
      sliderTouchArea,
      sliderTouchEvent,
      LV_EVENT_ALL,
      reinterpret_cast<void*>(static_cast<uintptr_t>(1)));

  const int microphoneColumnX = marginX + 6 * (buttonWidth + gap);
  microphoneSlider = lv_slider_create(screen);
  lv_obj_set_pos(
      microphoneSlider,
      microphoneColumnX + (buttonWidth - sliderRailWidth) / 2,
      top + sliderIconSpace);
  lv_obj_set_size(
      microphoneSlider,
      sliderRailWidth,
      HcdConfig::DISPLAY_HEIGHT - top - bottom - sliderIconSpace * 2);
  lv_slider_set_range(microphoneSlider, 0, 1023);
  lv_slider_set_value(microphoneSlider, displayedMicrophoneValue, LV_ANIM_OFF);
  styleFader(microphoneSlider);

  microphoneHighIcon = lv_label_create(screen);
  lv_label_set_text(microphoneHighIcon, "MIC");
  lv_obj_set_style_text_color(microphoneHighIcon, lv_color_hex(0xE8E8E8), 0);
  lv_obj_align_to(microphoneHighIcon, microphoneSlider, LV_ALIGN_OUT_TOP_MID, 0, -8);

  microphoneMuteIcon = lv_label_create(screen);
  lv_label_set_text(microphoneMuteIcon, LV_SYMBOL_MUTE);
  lv_obj_set_style_text_color(microphoneMuteIcon, lv_color_hex(0x8A8A8A), 0);
  lv_obj_align_to(microphoneMuteIcon, microphoneSlider, LV_ALIGN_OUT_BOTTOM_MID, 0, 8);

  microphoneTouchArea = lv_obj_create(screen);
  lv_obj_set_pos(
      microphoneTouchArea,
      microphoneColumnX + (buttonWidth - faderWidth) / 2,
      top - 5);
  lv_obj_set_size(
      microphoneTouchArea,
      faderWidth,
      HcdConfig::DISPLAY_HEIGHT - top - bottom + 10);
  lv_obj_set_style_bg_opa(microphoneTouchArea, LV_OPA_TRANSP, 0);
  lv_obj_set_style_border_width(microphoneTouchArea, 0, 0);
  lv_obj_set_style_pad_all(microphoneTouchArea, 0, 0);
  lv_obj_clear_flag(microphoneTouchArea, LV_OBJ_FLAG_SCROLLABLE);
  lv_obj_add_flag(microphoneTouchArea, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(
      microphoneTouchArea,
      sliderTouchEvent,
      LV_EVENT_ALL,
      reinterpret_cast<void*>(static_cast<uintptr_t>(2)));
  for (lv_obj_t* object : {
           microphoneSlider,
           microphoneHighIcon,
           microphoneMuteIcon,
           microphoneTouchArea,
       }) {
    lv_obj_add_flag(object, LV_OBJ_FLAG_HIDDEN);
  }
  applyTheme();

  firmwareOverlay = lv_obj_create(screen);
  lv_obj_set_pos(firmwareOverlay, 0, 0);
  lv_obj_set_size(firmwareOverlay, HcdConfig::DISPLAY_WIDTH, HcdConfig::DISPLAY_HEIGHT);
  lv_obj_set_style_bg_color(firmwareOverlay, lv_color_hex(0x080808), 0);
  lv_obj_set_style_bg_opa(firmwareOverlay, LV_OPA_COVER, 0);
  lv_obj_set_style_border_width(firmwareOverlay, 0, 0);
  lv_obj_set_style_radius(firmwareOverlay, 0, 0);
  lv_obj_clear_flag(firmwareOverlay, LV_OBJ_FLAG_SCROLLABLE);

  lv_obj_t* updateTitle = lv_label_create(firmwareOverlay);
  lv_label_set_text(updateTitle, "HACKMAN3D  CONTROL DECK PRO");
  lv_obj_set_style_text_color(updateTitle, lv_color_hex(0xA0A0A0), 0);
  lv_obj_align(updateTitle, LV_ALIGN_TOP_MID, 0, 76);

  overlayMessage = lv_label_create(firmwareOverlay);
  lv_label_set_text(overlayMessage, "FIRMWARE UPDATE");
  lv_obj_set_style_text_color(overlayMessage, lv_color_hex(0xFFFFFF), 0);
  lv_obj_align(overlayMessage, LV_ALIGN_CENTER, 0, -24);

  overlayHelp = lv_label_create(firmwareOverlay);
  lv_label_set_text(
      overlayHelp,
      "Installing the update...\nDo not unplug the Control Deck.\nThe screen will restart automatically.");
  lv_obj_set_style_text_align(overlayHelp, LV_TEXT_ALIGN_CENTER, 0);
  lv_obj_set_style_text_color(overlayHelp, lv_color_hex(0xB0B0B0), 0);
  lv_obj_align(overlayHelp, LV_ALIGN_CENTER, 0, 48);
  lv_label_set_text(overlayMessage, "WAITING FOR USB SYNC");
  lv_label_set_text(
      overlayHelp,
      "Connect the desktop application.\nYour layout will appear when synchronization is complete.");
  // Keep the blank key grid hidden until the desktop has delivered a complete
  // snapshot and explicitly closes the synchronization transaction.
  lv_obj_remove_flag(firmwareOverlay, LV_OBJ_FLAG_HIDDEN);
  lv_obj_move_foreground(firmwareOverlay);
}

}  // namespace

namespace HcdDisplay {

bool begin(KeyEventCallback callback, SliderEventCallback sliderCallback) {
  keyEventCallback = callback;
  sliderEventCallback = sliderCallback;
  board = new Board();
  if (board == nullptr || !board->init()) {
    return false;
  }

  LCD* lcd = board->getLCD();
  if (lcd == nullptr) {
    return false;
  }
  // Use one scan-out framebuffer and a small internal-RAM render buffer.
  // Continuous full-frame swaps make this ESP32-S3 panel sensitive to PSRAM
  // contention while icon decoding and USB transfers are active. Partial copies are
  // bounded and leave the RGB engine with a single stable scan-out buffer.
  lcd->configFrameBufferNumber(1);
  if (lcd->getBus()->getBasicAttributes().type == ESP_PANEL_BUS_TYPE_RGB) {
    BusRGB* rgb = static_cast<BusRGB*>(lcd->getBus());
    // Keep the timing validated for the Waveshare/Caturda 7-inch RGB panel.
    // A lower clock and an oversized bounce buffer can leave this controller
    // active but displaying only its white idle state.
    rgb->configRGB_FreqHz(16000000);
    // Twenty lines are the last configuration validated without persistent
    // drift on this panel while icon transfers are active. The
    // height divides 480 into an even number of blocks, as
    // required by the ESP32-S3 RGB driver.
    rgb->configRGB_BounceBufferSize(HcdConfig::DISPLAY_WIDTH * 20);
  }
  if (!board->begin()) {
    return false;
  }
  if (!HcdLvglAdapter::begin(
          lcd,
          board->getTouch(),
          HcdConfig::DISPLAY_WIDTH,
          HcdConfig::DISPLAY_HEIGHT)) {
    return false;
  }
  if (!HcdLvglAdapter::lock()) {
    return false;
  }
  buildInterface();
  HcdLvglAdapter::unlock();
  return true;
}

void setAppConnected(bool connected) {
  appIsConnected = connected;
  if (connectionDot == nullptr || !HcdLvglAdapter::lock(50)) {
    return;
  }
  lv_obj_set_style_bg_color(
      connectionDot,
      lv_color_hex(connected ? connectionColor : 0x3A3A3A),
      0);
  lv_obj_set_style_shadow_color(
      connectionDot,
      lv_color_hex(connected ? connectionColor : 0x3A3A3A),
      0);
  HcdLvglAdapter::unlock();
}

void setColors(
    uint32_t screen,
    uint32_t key,
    uint32_t border,
    uint32_t header,
    uint32_t led) {
  // Theme changes arrive while the display may still be completing a frame.
  // Do not update the remembered palette unless LVGL can apply it as well:
  // otherwise a short lock timeout leaves the old colours on screen while
  // subsequent identical commands appear to have already been handled.
  if (!HcdLvglAdapter::lock(-1)) {
    return;
  }
  screenColor = screen & 0xFFFFFF;
  keyColor = key & 0xFFFFFF;
  keyBorderColor = border & 0xFFFFFF;
  headerColor = header & 0xFFFFFF;
  connectionColor = led & 0xFFFFFF;
  applyTheme();
  lv_obj_invalidate(lv_screen_active());
  HcdLvglAdapter::unlock();
}

void setUsbStatus(bool connected) {
  if (usbLabel == nullptr || !HcdLvglAdapter::lock(50)) {
    return;
  }
  lv_label_set_text(usbLabel, connected ? "USB connected" : "USB waiting...");
  HcdLvglAdapter::unlock();
}

void setKeyLabel(uint8_t keyId, const String& label) {
  if (keyId == 0 || keyId > HcdConfig::KEY_COUNT || !HcdLvglAdapter::lock(50)) {
    return;
  }
  const uint8_t index = keyId - 1;
  lv_label_set_text(keyLabels[index], label.substring(0, 24).c_str());
  positionKeyContent(index);
  lv_obj_invalidate(keyLabels[index]);
  HcdLvglAdapter::unlock();
}

void setKeyIcon(uint8_t keyId, const uint8_t* data, size_t size) {
  if (keyId == 0 || keyId > HcdConfig::KEY_COUNT) {
    return;
  }
  const uint8_t index = keyId - 1;
  uint8_t* replacement = nullptr;
  if (data != nullptr && size == HcdConfig::ICON_DATA_SIZE) {
    replacement = static_cast<uint8_t*>(
        heap_caps_malloc(size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (replacement == nullptr) {
      replacement = static_cast<uint8_t*>(malloc(size));
    }
    if (replacement == nullptr) {
      return;
    }
    memcpy(replacement, data, size);
  }
  if (!HcdLvglAdapter::lock(100)) {
    free(replacement);
    return;
  }

  uint8_t* previous = keyImageData[index];
  lv_image_dsc_t& descriptor = keyImageDescriptors[index];
  if (previous != nullptr) {
    // The descriptor address is stable for the lifetime of the key.  Drop any
    // decoded/cache entry before changing its data pointer and freeing the old
    // allocation so LVGL can never draw from released icon memory.
    lv_image_cache_drop(&descriptor);
    lv_image_set_src(keyImages[index], nullptr);
  }
  keyImageData[index] = replacement;
  if (replacement == nullptr) {
    lv_obj_add_flag(keyImages[index], LV_OBJ_FLAG_HIDDEN);
  } else {
    memset(&descriptor, 0, sizeof(descriptor));
    descriptor.header.magic = LV_IMAGE_HEADER_MAGIC;
    descriptor.header.cf = LV_COLOR_FORMAT_RGB565A8;
    descriptor.header.w = HcdConfig::ICON_WIDTH;
    descriptor.header.h = HcdConfig::ICON_HEIGHT;
    descriptor.header.stride = HcdConfig::ICON_WIDTH * 2;
    descriptor.data_size = size;
    descriptor.data = replacement;
    lv_image_set_src(keyImages[index], &descriptor);
    lv_image_set_scale(keyImages[index], currentImageScale());
    lv_obj_clear_flag(keyImages[index], LV_OBJ_FLAG_HIDDEN);
  }
  positionKeyContent(index);
  HcdLvglAdapter::unlock();
  free(previous);
}

void refresh() {
  if (!HcdLvglAdapter::lock(250)) {
    return;
  }
  lv_obj_t* screen = lv_screen_active();
  if (screen == nullptr) {
    HcdLvglAdapter::unlock();
    return;
  }
  lv_obj_invalidate(screen);
  lv_refr_now(nullptr);
  HcdLvglAdapter::unlock();
}

void setAppearance(
    uint8_t iconSize,
    bool showLabels,
    uint8_t theme,
    bool secondFader,
    uint8_t sliderMode) {
  const uint8_t nextIconSize = min(iconSize, static_cast<uint8_t>(2));
  // Labels were removed from the Pro display. Ignore the legacy flag so an
  // older desktop client cannot bring them back.
  (void)showLabels;
  const bool nextLabelsVisible = false;
  const uint8_t nextTheme = min(theme, static_cast<uint8_t>(2));
  const uint8_t nextSliderMode = min(sliderMode, static_cast<uint8_t>(2));
  if (
      currentIconSize == nextIconSize && labelsVisible == nextLabelsVisible &&
      currentTheme == nextTheme && secondFaderVisible == secondFader &&
      currentSliderMode == nextSliderMode) {
    return;
  }
  // Wait until the display is available before committing the new state.
  // Updating currentTheme first used to lose a light/dark change whenever
  // LVGL was busy: the screen stayed unchanged and retries were then ignored
  // by the equality check above.
  if (!HcdLvglAdapter::lock(-1)) {
    return;
  }
  currentIconSize = nextIconSize;
  labelsVisible = nextLabelsVisible;
  const bool themeChanged = currentTheme != nextTheme;
  currentTheme = nextTheme;
  secondFaderVisible = secondFader;
  currentSliderMode = nextSliderMode;
  if (themeChanged) {
    applyThemePreset(currentTheme);
  }
  applyTheme();
  if (currentSliderMode == 2) {
    lv_label_set_text(volumeHighIcon, LV_SYMBOL_EYE_OPEN);
    lv_label_set_text(volumeMuteIcon, LV_SYMBOL_EYE_CLOSE);
  } else {
    lv_label_set_text(volumeHighIcon, LV_SYMBOL_VOLUME_MAX);
    lv_label_set_text(volumeMuteIcon, LV_SYMBOL_MUTE);
  }
  for (lv_obj_t* object : {
           levelSlider,
           volumeHighIcon,
           volumeMuteIcon,
           sliderTouchArea,
       }) {
    if (currentSliderMode == 0) {
      lv_obj_add_flag(object, LV_OBJ_FLAG_HIDDEN);
    } else {
      lv_obj_remove_flag(object, LV_OBJ_FLAG_HIDDEN);
    }
  }
  for (uint8_t index = 0; index < HcdConfig::KEY_COUNT; ++index) {
    lv_image_set_scale(keyImages[index], currentImageScale());
    positionKeyContent(index);
    if (secondFaderVisible && index % 7 == 6) {
      lv_obj_add_flag(keyButtons[index], LV_OBJ_FLAG_HIDDEN);
    } else {
      lv_obj_remove_flag(keyButtons[index], LV_OBJ_FLAG_HIDDEN);
    }
  }
  for (lv_obj_t* object : {
           microphoneSlider,
           microphoneHighIcon,
           microphoneMuteIcon,
           microphoneTouchArea,
       }) {
    if (secondFaderVisible) {
      lv_obj_remove_flag(object, LV_OBJ_FLAG_HIDDEN);
    } else {
      lv_obj_add_flag(object, LV_OBJ_FLAG_HIDDEN);
    }
  }
  lv_obj_invalidate(lv_screen_active());
  HcdLvglAdapter::unlock();
}

void setSliderValue(uint8_t sliderId, uint16_t value) {
  const uint16_t normalized = min(value, static_cast<uint16_t>(1023));
  lv_obj_t* slider = sliderId == 2 ? microphoneSlider : levelSlider;
  uint16_t& displayedValue = sliderId == 2
      ? displayedMicrophoneValue
      : displayedSliderValue;
  if (slider == nullptr || normalized == displayedValue || !HcdLvglAdapter::lock(50)) {
    return;
  }
  displayedValue = normalized;
  lv_slider_set_value(slider, normalized, LV_ANIM_OFF);
  HcdLvglAdapter::unlock();
}

void showFirmwareUpdate() {
  if (board == nullptr || firmwareOverlay == nullptr || !HcdLvglAdapter::lock(-1)) {
    return;
  }
  lv_label_set_text(overlayMessage, "FIRMWARE UPDATE");
  lv_label_set_text(
      overlayHelp,
      "Installing the update...\nDo not unplug the Control Deck.\nThe screen will restart automatically.");
  lv_obj_remove_flag(firmwareOverlay, LV_OBJ_FLAG_HIDDEN);
  lv_obj_move_foreground(firmwareOverlay);
  lv_obj_invalidate(firmwareOverlay);
  lv_refr_now(lv_display_get_default());
  HcdLvglAdapter::unlock();
  delay(900);
}

void showDisplaySync() {
  if (board == nullptr || firmwareOverlay == nullptr || !HcdLvglAdapter::lock(-1)) {
    return;
  }
  lv_label_set_text(overlayMessage, "DISPLAY UPDATE");
  lv_label_set_text(
      overlayHelp,
      "Applying your new layout...\nThe Control Deck remains connected.");
  lv_obj_remove_flag(firmwareOverlay, LV_OBJ_FLAG_HIDDEN);
  lv_obj_move_foreground(firmwareOverlay);
  lv_obj_invalidate(firmwareOverlay);
  lv_refr_now(lv_display_get_default());
  HcdLvglAdapter::unlock();
}

void finishDisplaySync() {
  if (firmwareOverlay == nullptr || !HcdLvglAdapter::lock(-1)) {
    return;
  }
  lv_obj_add_flag(firmwareOverlay, LV_OBJ_FLAG_HIDDEN);
  lv_obj_t* activeScreen = lv_screen_active();
  if (activeScreen != nullptr) {
    lv_obj_invalidate(activeScreen);
    lv_refr_now(lv_display_get_default());
  }
  HcdLvglAdapter::unlock();
}

void beginFirmwareWrite() {
  if (board == nullptr) {
    return;
  }
  // Flash writes can momentarily starve the RGB DMA. Physically turn off the
  // expander-controlled backlight so no corrupted frames reach the user.
  Backlight* backlight = board->getBacklight();
  if (backlight != nullptr) {
    backlight->off();
  }
  IO_Expander* ioExpander = board->getIO_Expander();
  if (ioExpander != nullptr && ioExpander->getBase() != nullptr) {
    ioExpander->getBase()->digitalWrite(2, 0);
  }
  delay(30);
  HcdLvglAdapter::shutdown();
}

void prepareForRestart() {
  if (board == nullptr) {
    return;
  }
  HcdLvglAdapter::shutdown();
  Backlight* backlight = board->getBacklight();
  if (backlight != nullptr) {
    backlight->off();
  }
  LCD* lcd = board->getLCD();
  if (lcd != nullptr) {
    lcd->del();
  }
  IO_Expander* ioExpander = board->getIO_Expander();
  if (ioExpander != nullptr && ioExpander->getBase() != nullptr) {
    // The ST7262 and its backlight keep their state across ESP.restart().
    // Hold both expander outputs low so the following boot performs a real
    // panel reset, just like a USB power cycle.
    ioExpander->getBase()->digitalWrite(2, 0);
    ioExpander->getBase()->digitalWrite(3, 0);
    delay(80);
  }
  board->del();
  delay(120);
}

bool selectSdCard(bool selected) {
  if (board == nullptr || board->getIO_Expander() == nullptr ||
      board->getIO_Expander()->getBase() == nullptr) {
    return false;
  }
  // EXIO4 is the active-low TF-card chip select on this Waveshare board.
  return board->getIO_Expander()->getBase()->digitalWrite(4, selected ? LOW : HIGH);
}

}  // namespace HcdDisplay
