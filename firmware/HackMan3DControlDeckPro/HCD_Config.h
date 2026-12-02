#pragma once

#include <Arduino.h>

namespace HcdConfig {

constexpr char PRODUCT_NAME[] = "HackMan3D Control Deck Pro";
constexpr char MODEL_IDENTIFIER[] = "HCD-PRO";
constexpr char FIRMWARE_VERSION[] = "1.4.8";

constexpr uint16_t DISPLAY_WIDTH = 800;
constexpr uint16_t DISPLAY_HEIGHT = 480;
constexpr uint8_t KEY_COUNT = 28;
constexpr uint8_t POTENTIOMETER_COUNT = 0;
// Icons are transferred at their final on-screen size.  Keeping the source
// bitmap native avoids the visibly pixelated 64 -> 84 px enlargement that was
// previously performed by LVGL.
constexpr uint8_t ICON_WIDTH = 84;
constexpr uint8_t ICON_HEIGHT = 84;
// LVGL RGB565A8 stores the complete RGB565 plane followed by one A8 plane.
// Keeping the alpha channel prevents the icon canvas from appearing as a
// darker square when the key colour or light/dark theme changes.
constexpr size_t ICON_DATA_SIZE = ICON_WIDTH * ICON_HEIGHT * 3;
// GPIO6 drives only the gate of the external MOSFET. The LED bar uses the
// board's existing 5 V and GND supply and must never be powered from this pin.
constexpr uint8_t FEEDBACK_LED_GATE_PIN = 6;
constexpr uint16_t FEEDBACK_LED_PWM_FREQUENCY = 5000;
constexpr uint8_t FEEDBACK_LED_PWM_RESOLUTION = 8;

constexpr unsigned long HEARTBEAT_TIMEOUT_MS = 3200;
constexpr unsigned long DISPLAY_SYNC_TIMEOUT_MS = 180000;
constexpr size_t LINE_LENGTH = 512;
constexpr unsigned long SLIDER_REFRESH_INTERVAL_MS = 32;
constexpr unsigned long SLIDER_SEND_INTERVAL_MS = 100;
constexpr unsigned long KEY_EVENT_SEND_INTERVAL_MS = 4;

// The feedback bar flashes once for every whole percentage point crossed by
// either fader. Small changes stay readable while a quick swipe produces a
// compact, rapid shimmer without ever blocking USB or LVGL.
constexpr uint8_t SLIDER_LED_MAX_PENDING_PULSES = 18;
constexpr unsigned long SLIDER_LED_SLOW_ON_MS = 42;
constexpr unsigned long SLIDER_LED_SLOW_OFF_MS = 55;
constexpr unsigned long SLIDER_LED_MEDIUM_ON_MS = 24;
constexpr unsigned long SLIDER_LED_MEDIUM_OFF_MS = 26;
constexpr unsigned long SLIDER_LED_FAST_ON_MS = 10;
constexpr unsigned long SLIDER_LED_FAST_OFF_MS = 10;

}  // namespace HcdConfig
