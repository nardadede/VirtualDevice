#include <Arduino.h>
#include <Wire.h>
#include <string.h>

#if !defined(ARDUINO_AVR_MICRO)
#error "Select Arduino Micro to build the Makey Oz+ example."
#endif

const char firmwareVersion[] = "1.2.0-makey";
constexpr uint8_t secondLedPin = 5;
constexpr uint8_t gyroSelectPin = 8;
constexpr uint8_t sensorAddress = 0x6A;
constexpr uint8_t whoAmI = 0x0F;
constexpr uint8_t sensorId = 0x69;
constexpr uint8_t accelControl = 0x10;
constexpr uint8_t busControl = 0x12;
constexpr uint8_t sensorStatus = 0x1E;
constexpr uint8_t temperatureStart = 0x20;
constexpr uint8_t accelStart = 0x28;
constexpr uint8_t accelReady = 0x01;
constexpr uint8_t temperatureReady = 0x04;
constexpr float accelGPerCount = 0.000061f;

char command[32];
size_t used = 0;
bool discardLine = false;
bool sensorConfigured = false;
unsigned long lastSample = 0;

bool readSensor(uint8_t firstRegister, uint8_t* bytes, uint8_t count) {
  Wire.beginTransmission(sensorAddress);
  Wire.write(firstRegister);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(sensorAddress, count) != count) return false;
  for (uint8_t index = 0; index < count; ++index) {
    bytes[index] = Wire.read();
  }
  return true;
}

bool writeSensor(uint8_t reg, uint8_t value) {
  Wire.beginTransmission(sensorAddress);
  Wire.write(reg);
  Wire.write(value);
  return Wire.endTransmission() == 0;
}

bool configureSensor() {
  uint8_t value;
  if (!readSensor(whoAmI, &value, 1) || value != sensorId) return false;
  // Restore the IMU register defaults even after a USB firmware update.
  if (!writeSensor(busControl, 0x01)) return false;
  delay(10);
  if (!readSensor(busControl, &value, 1) || (value & 0x01) != 0) return false;
  // Block data update, I2C address auto increment, 104 Hz and ±2 g.
  return writeSensor(busControl, 0x44) && writeSensor(accelControl, 0x40);
}

int16_t signedReading(const uint8_t* bytes) {
  return static_cast<int16_t>(static_cast<uint16_t>(bytes[1]) << 8 | bytes[0]);
}

void reportSensor() {
  if (!sensorConfigured) {
    sensorConfigured = configureSensor();
    return;
  }

  uint8_t status;
  uint8_t bytes[6];
  if (!readSensor(sensorStatus, &status, 1)) {
    sensorConfigured = false;
    return;
  }
  if (status & temperatureReady) {
    if (!readSensor(temperatureStart, bytes, 2)) {
      sensorConfigured = false;
      return;
    }
    Serial.print(F(",\"temperature_c\":"));
    Serial.print(25.0f + signedReading(bytes) / 16.0f, 2);
  }
  if (status & accelReady) {
    if (!readSensor(accelStart, bytes, 6)) {
      sensorConfigured = false;
      return;
    }
    Serial.print(F(",\"accel_x_g\":"));
    Serial.print(signedReading(bytes) * accelGPerCount, 3);
    Serial.print(F(",\"accel_y_g\":"));
    Serial.print(signedReading(bytes + 2) * accelGPerCount, 3);
    Serial.print(F(",\"accel_z_g\":"));
    Serial.print(signedReading(bytes + 4) * accelGPerCount, 3);
  }
}

void reportStatus() {
  Serial.print(F("{\"firmware\":\""));
  Serial.print(firmwareVersion);
  Serial.print(F("\",\"uptime_ms\":"));
  Serial.print(millis());
  Serial.print(F(",\"led\":"));
  Serial.print(digitalRead(LED_BUILTIN) == HIGH ? 1 : 0);
  Serial.print(F(",\"led5\":"));
  Serial.print(digitalRead(secondLedPin) == HIGH ? 1 : 0);
  reportSensor();
  Serial.println(F("}"));
}

void handleCommand() {
  command[used] = '\0';
  if (strcmp(command, "ping") == 0) {
    Serial.println(F("pong"));
  } else if (strcmp(command, "version") == 0) {
    Serial.println(firmwareVersion);
  } else if (strcmp(command, "status") == 0) {
    reportStatus();
  } else if (strcmp(command, "led on") == 0 || strcmp(command, "led off") == 0) {
    digitalWrite(LED_BUILTIN, strcmp(command, "led on") == 0 ? HIGH : LOW);
    reportStatus();
  } else if (strcmp(command, "led5 on") == 0 || strcmp(command, "led5 off") == 0) {
    digitalWrite(secondLedPin, strcmp(command, "led5 on") == 0 ? HIGH : LOW);
    pinMode(secondLedPin, OUTPUT);
    reportStatus();
  } else {
    Serial.println(F("Commands: ping, version, status, led on, led off, led5 on, led5 off"));
  }
}

void setup() {
  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, LOW);
  // Use the board-specific sensor selection from the Makey Oz+ firmware.
  pinMode(gyroSelectPin, OUTPUT);
  digitalWrite(gyroSelectPin, LOW);
  Wire.begin();
  Wire.setWireTimeout(25000, true);
  sensorConfigured = configureSensor();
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
      if (discardLine) Serial.println(F("Invalid command line"));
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
