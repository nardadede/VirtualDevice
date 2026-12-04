# ESP32 örnekleri

Hedef: **klasik ESP32 Dev Module**, FQBN `esp32:esp32:esp32`, Arduino ESP32 core **3.3.12**. ESP32-C3/S3 pinleri veya imajları bu profile ait değildir.

- `sensor_lab`: sentetik sıcaklık/nem dalgaları; gerçek sensör ölçümü değildir.
- `analog_sensor`: GPIO34 ADC1 girişinden gerçek ham ADC ve milivolt okumaları; ayrı sensör kütüphanesi gerektirmez. Ölçümler JSON olarak 500 ms arayla gönderilir. Fiziksel ölçümün doğruluğu/kablolama henüz kart üzerinde sınanmadı.

## Basit gerçek sensör düzeneği

3.3 V ile çalışan bir LDR gerilim bölücü: **3V3 → LDR → ölçüm düğümü → 10 kΩ → GND**. Ölçüm düğümünü **GPIO34**'e bağlayın. Ortak toprak kullanın. GPIO34'e 5 V uygulamayın. Giriş boşta bırakılırsa değerler anlamlı sensör verisi değildir.

Işık değiştikçe `adc_raw` ve `millivolts` değişmelidir; bu veriyi kalibrasyon olmadan lux veya sıcaklık olarak adlandırmayın. Klasik ESP32'de 11 dB zayıflatma için belirtilen ölçüm aralığı yaklaşık 150–3100 mV olduğundan uç değerlerde doygunluk olabilir. Alternatif olarak bir 10 kΩ potansiyometrenin orta ucunu GPIO34'e, dış uçlarını 3V3/GND'ye bağlayarak ADC iletişimini gösterebilirsiniz. [Espressif ADC belgesi](https://docs.espressif.com/projects/arduino-esp32/en/latest/api/adc.html).

`ping`, `status`, `led on`, `led off`, `help` komutları LF ile sonlanır. LED komutları GPIO2 kullanır; kartın dahili LED'i farklı bir pindeyse kaynakta uyarlayın. 256 karakteri aşan komutun tamamı atılır.

## Derleme

[Arduino CLI](https://docs.arduino.cc/arduino-cli/installation) **1.5.1** kurulduktan sonra:

```bash
arduino-cli core update-index --additional-urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli core install esp32:esp32@3.3.12 --additional-urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli compile --fqbn esp32:esp32:esp32 --output-dir .local/firmware-factory/analog_sensor examples/esp32/analog_sensor
arduino-cli compile --fqbn esp32:esp32:esp32 --output-dir .local/firmware-factory/sensor_lab examples/esp32/sensor_lab
```

Her örneğin yanındaki **`partitions.csv` dosyasını koruyun**. Arduino derleyicisi sketch klasöründeki bu dosyayı otomatik seçer; güncel örnekler 4 MB flash üzerinde `0x10000` adresinde 2 MiB `factory` uygulaması kullanır ve `otadata` tanımlamaz. Arduino yükleyicisinin `boot_app0.bin` yazdığı `0xe000–0x10000` aralığı hiçbir bölüme atanmaz. [Arduino özel bölüm tablosu](https://docs.espressif.com/projects/arduino-esp32/en/latest/tutorials/partition_table.html), [ESP-IDF factory açılışı](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-guides/partition-tables.html).

İlk bootloader/partition kurulumunu **bu sketch ve CSV birlikteyken** kartın Arduino araçlarıyla USB üzerinden yapın. Mevcut bir kartın bölüm düzenini değiştirmek eski uygulama/veri düzenini etkiler; önce kartın içeriğini ve gerekli yedeği belirleyin. Bu denetimde hiçbir fiziksel karta ilk kurulum veya silme uygulanmadı. VirtualDevice'e sonraki güncellemelerde yalnızca **`*.ino.bin` uygulama imajını** yükleyin; `*.merged.bin`, bootloader veya partition dosyasını yüklemeyin. `--flash-offset 0x10000` gerçek tabloda bu adres doğrulandığında kullanılır. Derleme bir fiziksel flash/boot testinin yerine geçmez.

Geri alma desteği için kartta okunabilir, geçerli bir önceki uygulama bulunmalıdır. Agent gerçek çip revizyonunu, imaj gereksinimlerini, partition tablosunu ve uygulamanın bölüme sığdığını kontrol eder. **İlk kurulum için yukarıdaki factory düzenini kullanın.** Arduino 3.3.12'nin stok app0/app1 yüklemesi `boot_app0.bin` ile boş olmayan OTA seçimi oluşturur; bu, mevcut sıkı geri alma profilinde reddedilir. Yalnızca `otadata` silip bir kez açmak kalıcı çözüm değildir; bootloader yeniden seçim kaydı oluşturabilir. Runtime'daki silinmiş `ota_0` kabulü yalnızca o anda gözlenen durum için geçerlidir. Aktif OTA seçimi, şifreli bölümler ve okunamayan/bozuk eski uygulama yazma başlamadan reddedilir. [Kurtarma akışı ve sınırlar](../../docs/FIRMWARE-RECOVERY.md).

11 Ekim 2026'daki önceki varsayılan tablo derlemesinin [tarihsel kanıtı](../../artifacts/firmware-build.json) korunur. **19 Ekim'de iki örnek factory profiliyle yeniden derlendi.** Gerçek merged çıktısındaki partition tablosu ve uygulama baytları üretim hazırlık kontrolünden geçti; `boot_app0.bin` boş olmadığı halde factory düzeninde seçime katılmadığı doğrulandı. Bu kontrol gerçek flash yerine dosya baytları ve benzetilmiş revizyon 3.1 bilgisi kullanır. Güncel SHA-256 ve kontrol kanıtı [donanım hazırlık kaydındadır](../../artifacts/hardware-readiness.json). Fiziksel karta yazma, açılış ve sensör ölçümü henüz doğrulanmadı.
