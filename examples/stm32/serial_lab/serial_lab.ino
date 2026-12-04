#include <Arduino.h>
#include <string.h>

#if !defined(ARDUINO_NUCLEO_F446RE)
#error "Select the STMicroelectronics Nucleo F446RE board to build this example."
#endif

char command[32];
size_t commandLength = 0;
bool discardLine = false;
bool ledOn = false;
uint32_t lastSample = 0;

void reportStatus() {
  Serial.print("{\"uptime_ms\":");
  Serial.print(millis());
  Serial.print(",\"led\":");
  Serial.print(ledOn ? 1 : 0);
  Serial.println("}");
}

void handleCommand() {
  command[commandLength] = '\0';
  if (strcmp(command, "ping") == 0) {
    Serial.println("pong");
  } else if (strcmp(command, "status") == 0) {
    reportStatus();
  } else if (strcmp(command, "led on") == 0 || strcmp(command, "led off") == 0) {
    ledOn = strcmp(command, "led on") == 0;
    digitalWrite(LED_BUILTIN, ledOn ? HIGH : LOW);
    reportStatus();
  } else {
    Serial.println("Commands: ping, status, led on, led off");
  }
}

void setup() {
  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, LOW);
  Serial.begin(115200);  // USART2 on PA2/PA3 reaches the on-board ST-LINK VCP.
  Serial.println("VirtualDevice NUCLEO-F446RE ready");
}

void loop() {
  while (Serial.available()) {
    const int c = Serial.read();
    if (c == '\n') {
      if (discardLine) Serial.println("Invalid command line");
      else if (commandLength) handleCommand();
      commandLength = 0;
      discardLine = false;
    } else if (c != '\r' && !discardLine) {
      if (c < 32 || c > 126 || commandLength == sizeof(command) - 1) discardLine = true;
      else command[commandLength++] = static_cast<char>(c);
    }
  }
  const uint32_t now = millis();
  if (now - lastSample >= 1000) {
    lastSample = now;
    reportStatus();
  }
}
