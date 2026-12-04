/* VirtualDevice ESP32 example. These waveform values are synthetic readings.
 * Replace the timed calculation in loop() with a real sensor driver.
 * Board: classic ESP32 Dev Module, Arduino core for ESP32.
 * Flash profile: application-only image at 0x10000, matching bootloader and
 * partition table must already be present on the board.
 */
#include <Arduino.h>
#include <math.h>

#ifndef LED_BUILTIN
#define LED_BUILTIN 2
#endif

String command;
bool commandOverflow = false;
bool ledOn = false;
unsigned long lastSample = 0;

void handleCommand(String text) {
  text.trim();
  if (text == "ping") Serial.println("pong");
  else if (text == "help") Serial.println("Commands: ping, status, led on, led off, help");
  else if (text == "status") {
    Serial.printf("ESP32 ready | uptime_ms=%lu | led=%s\n", millis(), ledOn ? "on" : "off");
  } else if (text == "led on" || text == "led off") {
    ledOn = text == "led on";
    digitalWrite(LED_BUILTIN, ledOn ? HIGH : LOW);
    Serial.printf("LED %s\n", ledOn ? "on" : "off");
  } else Serial.println("Unknown command. Type help.");
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, LOW);
  Serial.println("VirtualDevice ESP32 firmware 1.0.0 booted");
  Serial.println("Synthetic telemetry; replace with your sensor measurements.");
}

void loop() {
  while (Serial.available()) {
    char c = static_cast<char>(Serial.read());
    if (c == '\n') {
      if (commandOverflow) Serial.println("Command too long; entire line discarded");
      else handleCommand(command);
      command = ""; commandOverflow = false;
    }
    else if (c != '\r' && !commandOverflow) {
      if (command.length() < 256) command += c;
      else { command = ""; commandOverflow = true; }
    }
  }
  if (millis() - lastSample >= 1000) {
    lastSample = millis();
    float phase = static_cast<float>(millis()) / 10000.0f;
    Serial.printf("{\"temperature\":%.2f,\"humidity\":%.2f,\"uptime\":%lu}\n",
                  23.0f + sinf(phase), 48.0f + 3.0f * cosf(phase), millis() / 1000);
  }
}
