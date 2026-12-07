#include <Arduino.h>
#include <string.h>

#if !defined(ARDUINO_AVR_MICRO)
#error "Select Arduino Micro to build this example."
#endif

constexpr uint8_t makeyRedLedPin = 9;
char command[8];
size_t used = 0;
bool discardLine = false;

void setLed(bool on) {
  digitalWrite(LED_BUILTIN, on ? HIGH : LOW);
  digitalWrite(makeyRedLedPin, on ? HIGH : LOW);
}

void setup() {
  pinMode(LED_BUILTIN, OUTPUT);
  pinMode(makeyRedLedPin, OUTPUT);
  setLed(false);
  Serial.begin(115200);
}

void loop() {
  while (Serial.available()) {
    const int c = Serial.read();
    if (c < 0) break;
    if (c == '\r' || c == '\n') {
      if (used && !discardLine) {
        command[used] = '\0';
        if (strcmp(command, "led on") == 0) {
          setLed(true);
          Serial.println("LED ON");
        } else if (strcmp(command, "led off") == 0) {
          setLed(false);
          Serial.println("LED OFF");
        }
      }
      used = 0;
      discardLine = false;
    } else if (!discardLine) {
      if (c == 0 || used == sizeof(command) - 1) discardLine = true;
      else command[used++] = static_cast<char>(c);
    }
  }
}
