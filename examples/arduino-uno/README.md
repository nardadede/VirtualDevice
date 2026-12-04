# Arduino Uno R3 seri iletişim örneği

[Hazır uygulama dosyası](uno_lab.ino.hex) ve [Arduino kaynağı](uno_lab/uno_lab.ino), ATmega328P kullanan klasik Uno R3 içindir. USB ile bağlanan kart, 115200 baud hızında her saniye `{"uptime_ms":1000,"led":0}` biçiminde çalışma süresini ve D13 üzerindeki yerleşik LED’in durumunu bildirir.

Terminalde satır sonunu LF veya CRLF seçin. `ping` komutuna `pong` yanıtı gelir. `status` o anki değerleri verir. `led on` ve `led off`, kart üzerindeki LED’i sürer. [Arduino Uno R3 kart kılavuzu](https://docs.arduino.cc/hardware/uno-rev3)

## Arduino IDE veya CLI ile derleme

Arduino IDE’de **Arduino AVR Boards** paketini kurun, kart olarak **Arduino Uno** seçin ve **Sketch → Export Compiled Binary** komutunu çalıştırın. VirtualDevice’e yükleyeceğiniz dosyanın adı `uno_lab.ino.hex` olur. `with_bootloader` adını içeren ikinci çıktı uygulamayla birlikte bootloader bölgesini de kapsar.

Depodaki dosyayı yeniden üretmek için proje kökünde Arduino CLI 1.5.1 ile şu komutları çalıştırın.

```powershell
arduino-cli core update-index
arduino-cli core install arduino:avr@1.8.6
arduino-cli compile --fqbn arduino:avr:uno --output-dir .local/firmware/uno-r3 examples/arduino-uno/uno_lab
```

`.local/firmware/uno-r3/uno_lab.ino.hex` yüklemeye hazır Intel HEX metnidir. Uygulama 2.706 bayt, dışa aktarılan dosya 7.635 bayttır. Hazır dosyanın SHA-256 değeri `953d32d78778f6f92852daf2b01b1f11d33f47b8046264bb86f20c61f8674df9` olarak doğrulandı.

## VirtualDevice ile kullanma

Gerçek Agent’ı `--auto-boards` seçeneğiyle başlatın. Uno’yu elle tanıtmak için Agent bilgisayarında `python -m serial.tools.list_ports -v` ile `SER=` değerini bulun ve Agent komutuna `--board uno-r3=SERİ_NUMARASI` ekleyin. Programlama profili Arduino USB kimliği ve benzersiz seri numarası bildiren Uno R3 kartları içindir. USB köprüsü bu bilgileri sunmayan klonlar uyumlu seri terminal ve telemetri uygulamalarıyla kullanılabilir.

Güncellemeden önce kartta geçerli bir uygulama ve [Arduino AVR Boards 1.8.6 ile verilen stok Optiboot](https://github.com/arduino/ArduinoCore-avr/blob/1.8.6/bootloaders/optiboot/optiboot_atmega328.hex) bulunmalıdır. Agent yedek almadan önce bootloader'ın 512 baytını karttan okuyup denetler. Uno R4, Nano ve Mega ayrı programlama profilleri gerektirir.

**Kartlar** sayfasında **Arduino Uno R3** kartını seçip **Kontrolü al** düğmesine basın. **Yazılım** sekmesinde `uno_lab.ino.hex` dosyasını seçip **Karta yükle** düğmesine basın. Agent, USB seri numarasıyla kaydedilen kartta ATmega328P imzasını ve Arduino AVR Boards 1.8.6 ile gelen 512 baytlık Optiboot sürümünü kontrol eder. Metin dosyası için yükleme sınırı 128 KiB’dir. İçerdiği veriler çözüldüğünde uygulama adres aralığı `0x0000–0x7DFF` içinde kalmalıdır. Böylece 32.256 bayt uygulamaya, sondaki 512 bayt ise kartın mevcut bootloader’ına ayrılır.

Örneğin derleme ve dosya doğrulaması bilgisayarda yapıldı. Gerçek kartta açılış, seri haberleşme ve geri yükleme için [donanım kabul adımları](../../docs/HARDWARE-VALIDATION.md) uygulanabilir.
