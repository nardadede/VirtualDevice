#include <Arduino.h>
#include <string.h>

#if !defined(ARDUINO_AVR_MICRO)
#error "Select Arduino Micro to build this example."
#endif

const char firmwareVersion[] = "1.1.0";
constexpr uint8_t secondLedPin = 5;
char command[32];
size_t used = 0;
bool discardLine = false;
unsigned long lastSample = 0;

void reportStatus() {
  Serial.print("{\"firmware\":\"");
  Serial.print(firmwareVersion);
  Serial.print("\",\"uptime_ms\":");
  Serial.print(millis());
  Serial.print(",\"led\":");
  Serial.print(digitalRead(LED_BUILTIN) == HIGH ? 1 : 0);
  Serial.print(",\"led5\":");
  Serial.print(digitalRead(secondLedPin) == HIGH ? 1 : 0);
  Serial.println("}");
}

void handleCommand() {
  command[used] = '\0';
  if (strcmp(command, "ping") == 0) {
    Serial.println("pong");
  } else if (strcmp(command, "version") == 0) {
    Serial.println(firmwareVersion);
  } else if (strcmp(command, "status") == 0) {
    reportStatus();
  } else if (strcmp(command, "led on") == 0 || strcmp(command, "led off") == 0) {
    digitalWrite(LED_BUILTIN, strcmp(command, "led on") == 0 ? HIGH : LOW);
    reportStatus();
  } else if (strcmp(command, "led5 on") == 0 || strcmp(command, "led5 off") == 0) {
    // Keep D5 as an input until a command explicitly uses it as an output.
    digitalWrite(secondLedPin, strcmp(command, "led5 on") == 0 ? HIGH : LOW);
    pinMode(secondLedPin, OUTPUT);
    reportStatus();
  } else {
    Serial.println("Commands: ping, version, status, led on, led off, led5 on, led5 off");
  }
}

void setup() {
  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, LOW);
  Serial.begin(115200);
}

void loop() {
  if (!Serial) {
    used = 0;
    discardLine = false;
    return;
  }
  while (Serial.available()) {
    const int c = Serial.read();
    if (c < 0) break;
    if (c == '\n') {
      if (discardLine) Serial.println("Invalid command line");
      else if (used) handleCommand();
      used = 0;
      discardLine = false;
    } else if (c != '\r' && !discardLine) {
      if (c < 32 || c > 126 || used == sizeof(command) - 1) discardLine = true;
      else command[used++] = static_cast<char>(c);
    }
  }
  const unsigned long now = millis();
  if (now - lastSample >= 1000) {
    lastSample = now;
    reportStatus();
  }
}
