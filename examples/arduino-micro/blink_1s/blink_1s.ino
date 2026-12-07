#include <Arduino.h>
#include <string.h>

#if !defined(ARDUINO_AVR_MICRO)
#error "Select Arduino Micro to build this example."
#endif

constexpr unsigned long intervalMs = 1000;
constexpr uint8_t makeyRedLedPin = 9;
bool blinking = true;
bool ledOn = true;
unsigned long lastToggle = 0;
char command[16];
size_t used = 0;
bool discardLine = false;

void setLed(bool on) {
  ledOn = on;
  digitalWrite(LED_BUILTIN, on ? HIGH : LOW);
  digitalWrite(makeyRedLedPin, on ? HIGH : LOW);
}

void handleCommand() {
  command[used] = '\0';
  if (strcmp(command, "ping") == 0) {
    Serial.println("pong");
  } else if (strcmp(command, "led on") == 0 || strcmp(command, "led off") == 0) {
    blinking = false;
    setLed(strcmp(command, "led on") == 0);
  } else if (strcmp(command, "blink") == 0) {
    blinking = true;
    setLed(true);
    lastToggle = millis();
  }
}

void setup() {
  pinMode(LED_BUILTIN, OUTPUT);
  pinMode(makeyRedLedPin, OUTPUT);
  setLed(true);
  lastToggle = millis();
  Serial.begin(115200);
}

void loop() {
  const unsigned long now = millis();
  if (blinking && now - lastToggle >= intervalMs) {
    lastToggle = now;
    setLed(!ledOn);
  }

  while (Serial.available()) {
    const int c = Serial.read();
    if (c < 0) break;
    if (c == '\n' || c == '\r') {
      if (!discardLine && used) handleCommand();
      used = 0;
      discardLine = false;
    } else if (!discardLine) {
      if (used == sizeof(command) - 1) discardLine = true;
      else command[used++] = static_cast<char>(c);
    }
  }
}
