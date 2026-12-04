/* Classic ESP32: real ADC1 input on GPIO34, JSON telemetry at 115200 baud.
 * Wire a 3.3 V resistive sensor divider as described in ../README.md.
 * No synthetic readings or conversion to uncalibrated physical units.
 */
#include <Arduino.h>

constexpr uint8_t SENSOR_PIN = 34;
constexpr uint8_t STATUS_LED_PIN = 2;
String command;
bool overflow = false;
bool ledOn = false;
unsigned long lastSample = 0;

void handleCommand(String text) {
  text.trim();
  if (text == "ping") Serial.println("pong");
  else if (text == "help") Serial.println("Commands: ping, status, led on, led off, help");
  else if (text == "status") Serial.printf("VirtualDevice ADC firmware 1.0.0 | GPIO34 | uptime_ms=%lu\n", millis());
  else if (text == "led on" || text == "led off") {
    ledOn = text == "led on";
    digitalWrite(STATUS_LED_PIN, ledOn ? HIGH : LOW);
    Serial.printf("LED %s\n", ledOn ? "on" : "off");
  } else Serial.println("Unknown command. Type help.");
}

void setup() {
  Serial.begin(115200);
  pinMode(STATUS_LED_PIN, OUTPUT);
  digitalWrite(STATUS_LED_PIN, LOW);
  analogReadResolution(12);
  analogSetPinAttenuation(SENSOR_PIN, ADC_11db);
  command.reserve(256);
  Serial.println("VirtualDevice ADC firmware 1.0.0 booted; real GPIO34 measurements");
}

void loop() {
  while (Serial.available()) {
    const char c = static_cast<char>(Serial.read());
    if (c == '\n') {
      if (overflow) Serial.println("Command too long; entire line discarded");
      else handleCommand(command);
      command = "";
      overflow = false;
    } else if (c != '\r' && !overflow) {
      if (command.length() < 256) command += c;
      else { command = ""; overflow = true; }
    }
  }
  if (millis() - lastSample >= 500) {
    lastSample = millis();
    uint32_t raw = 0, millivolts = 0;
    for (uint8_t i = 0; i < 16; ++i) {
      raw += analogRead(SENSOR_PIN);
      millivolts += analogReadMilliVolts(SENSOR_PIN);
    }
    Serial.printf("{\"adc_raw\":%lu,\"millivolts\":%lu,\"uptime_s\":%lu}\n",
                  static_cast<unsigned long>(raw / 16), static_cast<unsigned long>(millivolts / 16), millis() / 1000);
  }
}
