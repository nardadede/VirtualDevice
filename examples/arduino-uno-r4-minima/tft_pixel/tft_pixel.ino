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

void drawPicture() {
  const char *rows[] = {
    ".....###.....", "....#####....", "....#...#....",
    "....#...#....", "....#...#....", "....#...#....",
    "....#...#....", "..###...###..", ".#.........#.",
    ".#.........#.", "..###...###..", ".....###....."
  };
  int width = controller == 0x9341 ? 240 : 320;
  int height = controller == 0x9341 ? 320 : 480;
  int scale = width / 16;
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
  const int captionWidth = sizeof(caption) / sizeof(caption[0]) * 6 - 1;
  const int textScale = (width - 16) / captionWidth;
  const int textLeft = (width - captionWidth * textScale) / 2;
  const int top = (height - 12 * scale - 13 * textScale) / 2;
  const int textTop = top + 12 * scale + 4 * textScale;
  range(0x2A, 0, width - 1);
  range(0x2B, 0, height - 1);
  command(0x2C);
  for (int y = 0; y < height; ++y) {
    int py = y - top;
    for (int x = 0; x < width; ++x) {
      int px = x - (width - 13 * scale) / 2;
      bool ink = px >= 0 && px < 13 * scale && py >= 0 && py < 12 * scale
                 && rows[py / scale][px / scale] == '#';
      if (y >= textTop && y < textTop + 9 * textScale &&
          x >= textLeft && x < textLeft + captionWidth * textScale) {
        int column = (x - textLeft) / textScale;
        int bit = column % 6;
        ink = bit < 5 && bitRead(caption[column / 6][(y - textTop) / textScale], 4 - bit);
      }
      uint8_t shade = ink ? 255 : 0;
      writeByte(shade);
      writeByte(shade);
    }
  }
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
  else if (line == "version") Serial.println("1.1.3");
  else if (line == "ping") Serial.println("pong");
}
