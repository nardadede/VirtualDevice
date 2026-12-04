# Makey Oz+ sensör örneği

Makey Oz+ için hazırlanan bu örnek Arduino Micro hedefinde derlenir. Panelde Makey’in COM kartını seçip **Yazılım** sekmesinden [1.2.0 Makey HEX dosyasını](makey_sensor-1.2.0.micro.ino.hex) yükleyin. Kart programı saniyede bir ölçüm gönderir. Terminalde `status` ile de güncel ölçümü isteyebilirsiniz.

| Seri veri alanı | Ölçüm |
| --- | --- |
| `temperature_c` | Kart üzerindeki LSM6DS3 sensörünün sıcaklığı, °C |
| `accel_x_g`, `accel_y_g`, `accel_z_g` | Üç eksendeki ivme, g |
| `uptime_ms`, `led`, `led5` | Çalışma süresi ve D13/D5 LED durumları |

Örnek D8’i Makey’in sensör seçimi için kullanır. Sensör kimliği doğrulanamadığında, ölçüm hazır olmadığında veya I²C okuması başarısız olduğunda ilgili alan gönderilmez. Sıcaklık değeri kart üzerindeki sensörden gelir ve kartın kendi ısısından etkilenebilir. [Makey sensör bağlantısı](https://gist.github.com/gmzbs/d225942674177c300bcaf667fdf87f0e) · [ST LSM6DS3 ölçüm dönüşümleri](https://community.st.com/ysqtg83639/attachments/ysqtg83639/mems-sensors-forum/21052/2/AN4650.PDF)

Arduino IDE’de [makey_sensor.ino](makey_sensor/makey_sensor.ino) dosyasını açın ve **Arduino AVR Boards → Arduino Micro** seçin. Bu örnek, `Wire.setWireTimeout()` destekleyen Arduino AVR Boards 1.8.6 ile derlendi.
