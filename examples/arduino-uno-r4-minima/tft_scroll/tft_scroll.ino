// UNO-format 8-bit shield. DB0..DB7 follow the shield header order.
const uint8_t bus[] = {8, 9, 2, 3, 4, 5, 6, 7};
const uint8_t rd = A0, wr = A1, rs = A2, cs = A3, rst = A4;
uint16_t controller;

void busMode(uint8_t mode) {
  for (uint8_t pin : bus) pinMode(pin, mode);
}

void writeByte(uint8_t value) {
  for (int i = 0; i < 8; ++i) digitalWrite(bus[i], bitRead(value, i));
  digitalWrite(wr, LOW);
  digitalWrite(wr, HIGH);
}

void command(uint8_t value) {
  digitalWrite(rs, LOW);
  writeByte(value);
  digitalWrite(rs, HIGH);
}

uint8_t readByte() {
  digitalWrite(rd, LOW);
  delayMicroseconds(2);
  uint8_t value = 0;
  for (int i = 0; i < 8; ++i) bitWrite(value, i, digitalRead(bus[i]));
  digitalWrite(rd, HIGH);
  return value;
}

uint16_t readController() {
  command(0xD3);
  busMode(INPUT);
  readByte();
  readByte();
  uint16_t id = uint16_t(readByte()) << 8;
  id |= readByte();
  busMode(OUTPUT);
  return id;
}

void range(uint8_t cmd, uint16_t start, uint16_t end) {
  command(cmd);
  writeByte(start >> 8);
  writeByte(start);
  writeByte(end >> 8);
  writeByte(end);
}

  // Five-bit rows for the lowercase caption "yağız özcabı".
  static const uint8_t caption[][9] = {
    {0,0,17,17,17,15,1,17,14}, // y
    {0,0,14,1,15,17,15,0,0},   // a
    {10,4,15,17,17,15,1,17,14}, // ğ
    {0,0,12,4,4,4,14,0,0},     // ı
    {0,0,31,2,4,8,31,0,0},     // z
    {},
    {10,0,14,17,17,17,14,0,0}, // ö
    {0,0,31,2,4,8,31,0,0},
    {0,0,14,17,16,17,14,0,0},  // c
    {0,0,14,1,15,17,15,0,0},
    {16,16,30,17,17,17,30,0,0}, // b
    {0,0,12,4,4,4,14,0,0}
  };
int width, height, scrollX, smallScale;
unsigned long lastFrame;

void block(int left, int top, int right, int bottom, uint8_t shade) {
  left = max(0, left);
  right = min(width - 1, right);
  if (left > right) return;
  range(0x2A, left, right);
  range(0x2B, top, bottom);
  command(0x2C);
  for (uint8_t pin : bus) digitalWrite(pin, shade ? HIGH : LOW);
  long byteCount = 2L * (right - left + 1) * (bottom - top + 1);
  while (byteCount-- > 0) {
    digitalWrite(wr, LOW);
    digitalWrite(wr, HIGH);
  }
}

bool pixelAt(int x, int phase, int row, int letters, int scale) {
  if (phase < 0) return false;
  int period = (6 * letters + 5) * scale;
  int position = (x - phase + period) % period;
  if (position >= (6 * letters - 1) * scale) return false;
  int col = position / scale;
  return col % 6 < 5 && bitRead(caption[col / 6][row], 4 - col % 6);
}

// Paint contiguous spans whose color changed since the previous frame.
void paintText(int left, int previous, int top, int count, int scale) {
  for (int row = 0; row < 9; ++row) {
    int x = 0;
    while (x < width) {
      bool ink = pixelAt(x, left, row, count, scale);
      if (ink == pixelAt(x, previous, row, count, scale)) {
        ++x;
        continue;
      }
      int begin = x++;
      while (x < width && pixelAt(x, left, row, count, scale) == ink &&
             pixelAt(x, previous, row, count, scale) != ink) ++x;
      block(begin, top + row * scale, x - 1, top + (row + 1) * scale - 1, ink);
    }
  }
}

void drawPicture() {
  width = controller == 0x9341 ? 240 : 320;
  height = controller == 0x9341 ? 320 : 480;
  block(0, 0, width - 1, height - 1, 0);
  smallScale = (width - 16) / 71;
  scrollX = 0;
  paintText(scrollX, -1, (height - 9 * smallScale) / 2, 12, smallScale);
  lastFrame = millis();
}

void animate() {
  unsigned long elapsed = millis() - lastFrame;
  if ((controller != 0x9341 && controller != 0x9486) || elapsed < 25) return;
  unsigned long frames = elapsed / 25;
  lastFrame += frames * 25;
  int previous = scrollX;
  scrollX = (scrollX + frames * 5) % (77 * smallScale);
  digitalWrite(cs, LOW);
  paintText(scrollX, previous, (height - 9 * smallScale) / 2, 12, smallScale);
  digitalWrite(cs, HIGH);
}
bool startDisplay() {
  digitalWrite(cs, LOW);
  controller = readController();
  if (controller == 0x9341 || controller == 0x9486) {
    command(0x01);
    delay(150);
    command(0x11);
    delay(150);
    command(0x3A);
    writeByte(0x55);
    command(0x36);
    writeByte(0x48);
    command(0x29);
    delay(30);
    drawPicture();
  }
  digitalWrite(cs, HIGH);
  return controller == 0x9341 || controller == 0x9486;
}

void setup() {
  Serial.begin(115200);
  for (uint8_t pin : {rd, wr, rs, cs, rst}) {
    pinMode(pin, OUTPUT);
    digitalWrite(pin, HIGH);
  }
  busMode(OUTPUT);
  digitalWrite(rst, LOW);
  delay(20);
  digitalWrite(rst, HIGH);
  delay(150);
  for (int attempt = 0; attempt < 10; ++attempt) {
    if (startDisplay()) break;
    delay(250);
  }
}

void loop() {
  animate();
  if (!Serial.available()) return;
  String line = Serial.readStringUntil('\n');
  line.trim();
  if (line == "id") {
    Serial.print("LCD ID: 0x");
    Serial.println(controller, HEX);
    const uint8_t registers[] = {0x00, 0x04, 0xBF, 0xD3};
    for (uint8_t reg : registers) {
      uint8_t bytes[6];
      digitalWrite(cs, LOW);
      command(reg);
      busMode(INPUT);
      for (uint8_t &value : bytes) value = readByte();
      digitalWrite(cs, HIGH);
      busMode(OUTPUT);
      Serial.print("reg 0x");
      Serial.print(reg, HEX);
      for (uint8_t value : bytes) {
        Serial.print(value < 16 ? " 0" : " ");
        Serial.print(value, HEX);
      }
      Serial.println();
    }
  } else if (line == "ciz") Serial.println(startDisplay() ? "Cizim gonderildi" : "LCD ID okunamadi");
  else if (line == "version") Serial.println("1.2.2");
  else if (line == "ping") Serial.println("pong");
}
