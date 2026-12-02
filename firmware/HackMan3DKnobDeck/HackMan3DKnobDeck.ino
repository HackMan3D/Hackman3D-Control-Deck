/*
 * HackMan3D Knob Deck — ESP32-C3 Super Mini.
 * Encoder: CLK GPIO4, DT GPIO5, SW GPIO6, + 3.3 V, GND common.
 * Connection LED: GPIO20 through a suitable series resistor.
 * White strip MOSFET gate: GPIO21. Never power the strip from the GPIO.
 */

#include <Arduino.h>
#include <string.h>

namespace {

constexpr char PRODUCT_NAME[] = "HackMan3D Knob Deck";
constexpr char MODEL_IDENTIFIER[] = "HCD-KNOB";
constexpr char FIRMWARE_VERSION[] = "0.1.0";
constexpr uint8_t ENCODER_CLK_PIN = 4;
constexpr uint8_t ENCODER_DT_PIN = 5;
constexpr uint8_t ENCODER_SW_PIN = 6;
constexpr uint8_t CONNECTION_LED_PIN = 20;
constexpr uint8_t FEEDBACK_STRIP_PIN = 21;
constexpr unsigned long DEBOUNCE_MS = 25;
constexpr unsigned long HEARTBEAT_TIMEOUT_MS = 3000;

bool pcConnected = false;
bool menuOpen = false;
bool rawSwitchPressed = false;
bool stableSwitchPressed = false;
unsigned long switchChangedAt = 0;
unsigned long lastHeartbeatAt = 0;
unsigned long validationLightUntil = 0;
uint8_t encoderState = 0;
int8_t encoderAccumulator = 0;
char inputLine[80];
uint8_t inputLength = 0;

constexpr int8_t QUADRATURE_TABLE[16] = {
    0, -1, 1, 0, 1, 0, 0, -1,
    -1, 0, 0, 1, 0, 1, -1, 0,
};

void applyLeds() {
  digitalWrite(CONNECTION_LED_PIN, pcConnected ? HIGH : LOW);
  digitalWrite(
      FEEDBACK_STRIP_PIN,
      pcConnected && (menuOpen || millis() < validationLightUntil) ? HIGH : LOW);
}

void sendInfo() {
  Serial.print(F("HCD_INFO|"));
  Serial.print(PRODUCT_NAME);
  Serial.print('|');
  Serial.print(MODEL_IDENTIFIER);
  Serial.print('|');
  Serial.print(FIRMWARE_VERSION);
  Serial.println(F("|9|0"));
}

void handleLine(const char* line) {
  if (strcmp(line, "HCD_PING") == 0) {
    lastHeartbeatAt = millis();
    pcConnected = true;
    applyLeds();
    Serial.println(F("HCD_PONG"));
  } else if (strcmp(line, "HCD_GET_INFO") == 0) {
    sendInfo();
  } else if (strncmp(line, "HCD_KNOB_MENU|", 14) == 0) {
    menuOpen = line[14] == '1';
    applyLeds();
  } else if (strcmp(line, "HCD_KNOB_VALIDATE") == 0) {
    validationLightUntil = millis() + 220;
    applyLeds();
  }
}

void readSerial() {
  while (Serial.available() > 0) {
    const char character = static_cast<char>(Serial.read());
    if (character == '\r') continue;
    if (character == '\n') {
      inputLine[inputLength] = '\0';
      if (inputLength > 0) handleLine(inputLine);
      inputLength = 0;
    } else if (inputLength < sizeof(inputLine) - 1) {
      inputLine[inputLength++] = character;
    } else {
      inputLength = 0;
    }
  }
}

void updateEncoder() {
  const uint8_t current =
      (digitalRead(ENCODER_CLK_PIN) << 1) | digitalRead(ENCODER_DT_PIN);
  encoderState = ((encoderState << 2) | current) & 0x0F;
  encoderAccumulator += QUADRATURE_TABLE[encoderState];
  if (encoderAccumulator >= 4) {
    encoderAccumulator = 0;
    Serial.println(F("HCD_ENCODER|1|RIGHT"));
  } else if (encoderAccumulator <= -4) {
    encoderAccumulator = 0;
    Serial.println(F("HCD_ENCODER|1|LEFT"));
  }
}

void updateSwitch() {
  const unsigned long now = millis();
  const bool pressed = digitalRead(ENCODER_SW_PIN) == LOW;
  if (pressed != rawSwitchPressed) {
    rawSwitchPressed = pressed;
    switchChangedAt = now;
  }
  if (pressed != stableSwitchPressed && now - switchChangedAt >= DEBOUNCE_MS) {
    stableSwitchPressed = pressed;
    Serial.print(F("HCD_POT_BUTTON|1|"));
    Serial.println(pressed ? F("DOWN") : F("UP"));
  }
}

}  // namespace

void setup() {
  pinMode(ENCODER_CLK_PIN, INPUT_PULLUP);
  pinMode(ENCODER_DT_PIN, INPUT_PULLUP);
  pinMode(ENCODER_SW_PIN, INPUT_PULLUP);
  pinMode(CONNECTION_LED_PIN, OUTPUT);
  pinMode(FEEDBACK_STRIP_PIN, OUTPUT);
  encoderState =
      (digitalRead(ENCODER_CLK_PIN) << 1) | digitalRead(ENCODER_DT_PIN);
  rawSwitchPressed = digitalRead(ENCODER_SW_PIN) == LOW;
  stableSwitchPressed = rawSwitchPressed;
  switchChangedAt = millis();
  applyLeds();
  Serial.begin(115200);
  Serial.print(F("HCD_READY|"));
  Serial.println(FIRMWARE_VERSION);
}

void loop() {
  readSerial();
  updateEncoder();
  updateSwitch();
  if (!menuOpen && validationLightUntil != 0 && millis() >= validationLightUntil) {
    validationLightUntil = 0;
    applyLeds();
  }
  if (pcConnected && millis() - lastHeartbeatAt > HEARTBEAT_TIMEOUT_MS) {
    pcConnected = false;
    menuOpen = false;
    applyLeds();
  }
}
