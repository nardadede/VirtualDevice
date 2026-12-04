#include <Arduino.h>
#include <string.h>

#if !defined(ARDUINO_AVR_MICRO)
#error "Select Arduino Micro to build this example."
#endif

const char firmwareVersion[] = "1.2.0-led-cycle";
constexpr uint8_t d5Pin = 5;
constexpr unsigned long stepMs = 1000;
uint8_t step = 0;
unsigned long lastStepAt = 0;
char command[32];
size_t used = 0;
bool discardLine = false;

void applyStep() {
  digitalWrite(A0, LOW);
  digitalWrite(d5Pin, LOW);
  if (step == 0) digitalWrite(A0, HIGH);
  else if (step == 2) digitalWrite(d5Pin, HIGH);
}

void reportStatus() {
  Serial.print("{\"firmware\":\"");
  Serial.print(firmwareVersion);
  Serial.print("\",\"uptime_ms\":");
  Serial.print(millis());
  Serial.print(",\"led\":");
  Serial.print(digitalRead(LED_BUILTIN) == HIGH ? 1 : 0);
  Serial.print(",\"led_a0\":");
  Serial.print(digitalRead(A0) == HIGH ? 1 : 0);
  Serial.print(",\"led5\":");
  Serial.print(digitalRead(d5Pin) == HIGH ? 1 : 0);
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
  } else {
    Serial.println("Commands: ping, version, status, led on, led off");
  }
}

void setup() {
  pinMode(A0, OUTPUT);
  pinMode(d5Pin, OUTPUT);
  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, LOW);
  Serial.begin(115200);
  lastStepAt = millis();
  applyStep();
}

void loop() {
  if (millis() - lastStepAt >= stepMs) {
    lastStepAt += stepMs;
    step = (step + 1) % 3;
    applyStep();
    if (Serial) reportStatus();
  }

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
}
