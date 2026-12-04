# Arduino UNO R4 Minima ile VirtualDevice demosu

[Hazır uygulama](minima_lab.uno-r4-minima.bin) ve [Arduino kaynağı](minima_lab/minima_lab.ino), **UNO R4 Minima** üzerindeki Renesas RA4M1 için derlenmiştir. Ek sensör gerekmez. Uygulama, yerleşik D13 LED’ini sürer ve USB üzerinden her saniye sürümü, çalışma süresini ve LED durumunu bildirir.

## İlk kurulum ve seri terminal

1. Kartı bir USB-C veri kablosuyla bilgisayara bağlayın. Arduino IDE’nin Boards Manager bölümünden **Arduino UNO R4 Boards** paketinin **1.6.0** sürümünü kurun.
2. Arduino IDE’nin seri monitörünü kapatın ve [gerçek Agent’ı](../../README.md#aynı-agent-ile-kart-değiştirme) `--auto-boards` seçeneğiyle başlatın. Kartı elle tanıtmak için Agent bilgisayarında `python -m virtualdevice.agent.diagnose` çalıştırıp çıktıda görünen `--board uno-r4-minima=...` seçeneğini kullanın. Web arayüzündeki **Kart bağlantı sihirbazı** üzerinden bilgisayarı ve kartın seri portunu kontrol edebilirsiniz.
3. VirtualDevice’te **Kartlar** sayfasından **Arduino Uno R4 Minima** kartını seçin ve **Kontrolü al** düğmesine basın. Kartta standart USB seri bağlantısıyla çalışan geçerli bir Arduino uygulaması varsa **Yazılım** sekmesinden hazır demo dosyasını yükleyebilirsiniz. Agent önce mevcut uygulamayı yedekler. İlk uygulamasını Arduino IDE ile kuracağınız bir demo kartında **Arduino UNO R4 Minima** hedefini seçip `minima_lab/minima_lab.ino` dosyasını yükleyin. IDE ile yükleme kartın mevcut uygulamasının üzerine yazar.
4. Seri terminalde **LF** veya **CRLF** satır sonuyla `version` gönderin. Örnek 115200 baud kullanır. Minima’nın yerleşik USB seri bağlantısı, port açıldığında DTR sinyalinin etkin olmasını bekler. [Arduino kart kılavuzu](https://docs.arduino.cc/hardware/uno-r4-minima/) · [Çekirdeğin USB seri uygulaması](https://github.com/arduino/ArduinoCore-renesas/blob/1.6.0/cores/arduino/usb/SerialUSB.cpp)

| Komut | Beklenen yanıt veya davranış |
| --- | --- |
| `ping` | `pong` |
| `version` | `1.0.0` |
| `status` | Örneğin `{"firmware":"1.0.0","uptime_ms":5000,"led":0}` |
| `led on` | Kart üzerindeki L LED’i yanar, seri çıktıda `"led":1` görünür. |
| `led off` | LED söner, seri çıktıda `"led":0` görünür. |

Terminalde görülen `uptime_ms` ve `led` alanları **Ölçümler** sekmesinde sayısal değer olarak izlenebilir. Güncellemeden sonra çalışan sürümü doğrulamak için `version` gönderin.

## Güncelleme ve geri yükleme

Bir sürüm değişikliği göstermek için aşağıdaki adımlarla örneğin `1.0.1` sürümünü derleyin ve **Yazılım** sekmesinden yükleyin. İş tamamlandığında terminale dönün. `version` yanıtı yeni sürümü göstermelidir.

Agent yazmadan önce mevcut uygulama alanını bilgisayara yedekler. Yazma veya geri okuma doğrulaması başarısız olursa bu yedeği otomatik olarak geri yüklemeyi dener. İşin sonucu belirsiz kaldığında ve kullanılabilir bir yedek bulunduğunda **Yedeği geri yükle** düğmesi görünür. Programlama işleminin durduğunu doğrulayın. Kartın RESET düğmesine art arda iki kez basıp kartın yeniden görünmesini bekleyin. Ardından ekranda bu fiziksel sıfırlamayı onaylayarak yedeği geri yükleyin. Başarılı bir güncellemeden sonra eski sürüme dönmek için sakladığınız eski `.uno-r4-minima.bin` dosyasını yeni bir güncelleme olarak yükleyin. [Kurtarma akışı](../../docs/FIRMWARE-RECOVERY.md)

Windows’ta seri terminal COM portunu, firmware yükleme ise aynı kartın ayrı DFU arayüzünü kullanır. Terminal çalıştığı hâlde DFU arayüzü açılamıyorsa Arduino’nun kart paketiyle gelen sürücüyü kontrol edin. Arduino’nun INF dosyası çalışma modunda `2341:0069` aygıtının `MI_02` arayüzünü, bootloader modunda ise `2341:0369` aygıtını WinUSB’ye bağlar. [Arduino sürücü tanımı](https://github.com/arduino/ArduinoCore-renesas/blob/1.6.0/drivers/renesas.inf) · [Arduino DFU sorun giderme](https://support.arduino.cc/hc/en-us/articles/11011849739804-dfu-util-errors-when-uploading-exit-status-74)

## Firmware dosyasını üretme

Hazır `minima_lab.uno-r4-minima.bin` dosyası 39.808 bayttır. SHA-256 değeri `7186c813570525b12a21cdff940268454189f3189f3885ac8b232064bdfa9443` olarak ölçüldü. Kendi sürümünüz için kaynak dosyadaki `firmwareVersion` değerini değiştirin. IDE’de **Sketch → Export Compiled Binary** ile Minima için üretilen uygulama `.bin` dosyasını dışa aktarın ve VirtualDevice için adını `.uno-r4-minima.bin` ile bitirin.

Aynı dosyayı komut satırında üretmek için proje kökünden Arduino CLI 1.5.1 ile çalıştırın.

```powershell
arduino-cli core update-index
arduino-cli core install arduino:renesas_uno@1.6.0
arduino-cli compile --fqbn arduino:renesas_uno:minima --output-dir .local/firmware/uno-r4-minima examples/arduino-uno-r4-minima/minima_lab
Copy-Item -LiteralPath .local/firmware/uno-r4-minima/minima_lab.ino.bin -Destination .local/firmware/uno-r4-minima/minima_lab.uno-r4-minima.bin
```

Minima’nın stok bellek düzeninde uygulama `0x4000` adresinde başlar ve 240 KiB alana sığmalıdır. Dosya adı derleme hedefini belirtir. R3 ve R4 WiFi için ayrı kart hedefleri kullanılır. [Arduino’nun Minima bellek yerleşimi](https://github.com/arduino/ArduinoCore-renesas/blob/1.6.0/variants/MINIMA/memory_regions.ld)

Örnek çapraz derlendi. Komut, LED durum çıktısı ve telemetri zamanlaması bilgisayarda benzetilmiş seri bağlantıyla sınandı. Kart üzerindeki USB bağlantısı, LED, yazma ve geri yükleme için fiziksel kabul testi bekleniyor. [Donanım kabul adımları](../../docs/HARDWARE-VALIDATION.md)
