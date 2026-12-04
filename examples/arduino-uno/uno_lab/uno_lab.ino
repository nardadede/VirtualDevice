#include <Arduino.h>
#include <string.h>

#if !defined(ARDUINO_AVR_UNO) || !defined(__AVR_ATmega328P__)
#error "Select Arduino Uno (ATmega328P) to build this example."
#endif

char command[16];
uint8_t used = 0;
bool discardLine = false;
unsigned long lastSample = 0;

void reportStatus() {
  Serial.print(F("{\"uptime_ms\":"));
  Serial.print(millis());
  Serial.print(F(",\"led\":"));
  Serial.print(digitalRead(LED_BUILTIN) == HIGH ? 1 : 0);
  Serial.println('}');
}

void handleCommand() {
  command[used] = '\0';
  if (strcmp(command, "ping") == 0) {
    Serial.println(F("pong"));
  } else if (strcmp(command, "status") == 0) {
    reportStatus();
  } else if (strcmp(command, "led on") == 0 || strcmp(command, "led off") == 0) {
    digitalWrite(LED_BUILTIN, strcmp(command, "led on") == 0 ? HIGH : LOW);
    reportStatus();
  } else {
    Serial.println(F("Commands: ping, status, led on, led off"));
  }
}

void setup() {
  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, LOW);
  Serial.begin(115200);
  Serial.println(F("VirtualDevice Uno R3 ready"));
}

void loop() {
  while (Serial.available()) {
    int c = Serial.read();
    if (c == '\n') {
      if (discardLine) Serial.println(F("Invalid command line"));
      else if (used) handleCommand();
      used = 0;
      discardLine = false;
    } else if (c != '\r' && !discardLine) {
      if (c < 32 || c > 126 || used == sizeof(command) - 1) discardLine = true;
      else command[used++] = static_cast<char>(c);
    }
  }
  unsigned long now = millis();
  if (now - lastSample >= 1000) {
    lastSample = now;
    reportStatus();
  }
}
