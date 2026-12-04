# Firmware bütünlüğü ve geri alma

VirtualDevice, klasik ESP32, STM32 NUCLEO-F446RE, Arduino Uno R3, Uno R4 Minima ve Arduino Micro için **bilgisayar destekli geri alma** uygular. Agent yüklemeden önce önceki uygulamayı yerel diske yedekler. Programlanan baytları flash'tan geri okuyup denetler. Geri yükleme gerektiğinde eski yedeğin tamamını tekrar doğrular. Fiziksel kabul deneyleri bekleniyor.

### Arduino Micro

Agent kayıtlı USB yuvasında Micro’nun uygulama portundan stok Caterina yükleyicisine geçer. ATmega32U4 imzasını, yükleyicinin yanıtını ve uygulama sınırını kontrol eder. Yedek `0x0000–0x6FFF` aralığındaki 28.672 baytı kapsar. Doğrulama hatasında aynı USB oturumu sürüyorsa otomatik geri yüklemeyi dener. USB bağlantısı kesilirse aynı fiziksel kartın aynı yuvaya takıldığını operatör doğruladıktan sonra panelden yedeği geri yükleyebilir. [Micro demosu ve kurtarma adımları](../examples/arduino-micro/README.md)

### Arduino Uno R4 Minima

Agent, Arduino UNO R4 Boards paketindeki desteklenen stok DFU yükleyicisini denetler ve kayıtlı mikrodenetleyicinin 32 haneli USB seri numarasını her işlemde eşleştirir. DFU moduna geçerken seri port geçici olarak kaybolur. Yedek `0x4000–0x3FFFF` arasındaki 245.760 bayttır. Önceki uygulamanın doğrulaması ve yedeğin diske yazılması tamamlandıktan sonra Agent yeni uygulamayı yazar. Eski sürüm geri yüklendiğinde tüm alanın SHA-256 değeri yeniden karşılaştırılır. Fiziksel kabul için açılış sonrasında `version` yanıtını da kontrol edin. [Minima demosu](../examples/arduino-uno-r4-minima/README.md)

Agent, Arduino'nun dağıttığı iki Minima bootloader imajının özetini tanır. Kartta farklı bir yükleyici varsa yazma başlamadan işlem durur. Arduino IDE'de kart paketini güncellemek karttaki bootloader'ı değiştirmez. [Arduino'nun 1.0.0 imajı](https://github.com/arduino/ArduinoCore-renesas/blob/1.0.0/bootloaders/SANTIAGO/dfu_minima.hex) · [1.6.0 imajı](https://github.com/arduino/ArduinoCore-renesas/blob/1.6.0/bootloaders/UNO_R4/dfu_minima.hex)

Kesinti sonrası **Yedeği geri yükle** ile elle geri yükleme yaparken önce programlayıcının durduğunu doğrulayın. Kartın **RESET** düğmesine art arda iki kez basarak yarım kalan aktarımın kart belleğindeki tamponunu temizleyin. Kart yeniden görününce ekranda bu işlemi onaylayıp aynı iş için geri yüklemeyi başlatın. Kartın USB seri numarası ve yedeğin özeti yeniden kontrol edilir.

### Arduino Uno R3

Agent, Arduino IDE'den dışa aktarılan ATmega328P uygulama dosyasını (`.ino.hex`) kabul eder. Aktarım özeti dosyanın Intel HEX metnine aittir. Agent satır sağlama toplamlarını ve adresleri denetler. Kaydı bulunmayan adresleri `0xFF` ile doldurur ve flash'tan geri okuduğu baytları bu uygulama imajıyla karşılaştırır.

Yedek `0x0000–0x7DFF` aralığındaki 32.256 baytı kapsar. 512 baytlık stok Optiboot, EEPROM ve sigorta ayarları bu alanın dışındadır. Kartla yazma ve geri alma yalnızca kayıtlı USB köprüsü ve desteklenen bootloader üzerinden yapılır. ATmega328P imzası işlemci modelini bildirir. Soketli Uno'da mikrodenetleyici değiştirilirse USB seri numarası aynı kalır. Yarım kalan işi özgün mikrodenetleyiciyle tamamlayın. [Uno örneği](../examples/arduino-uno/README.md)

### STM32 NUCLEO-F446RE

Bu profil, ST-LINK/V2-1 üzerinden bağlanan ve 512 KiB dahili flash'ının tamamını tek bir uygulamaya ayıran NUCLEO-F446RE içindir. Kendi bootloader'ı, ayrılmış kalıcı verisi veya çift uygulama düzeni olan kart için uygun değildir. İlk kurulumda kartta geçerli bir önceki uygulama bulunmalıdır. [Örnek firmware ve kurulum](../examples/stm32/README.md).

Operatör `0x08000000` için derlenmiş ham uygulamayı `*.nucleo-f446re.bin` adıyla seçer. Dosya adı hedefi beyan eder. Agent boyutu, başlangıç yığın adresini ve reset vektörünü denetler. OpenOCD oturumunda ST-LINK seri numarası, fiziksel çip kimliği, flash kapasitesi ve koruma ayarları kontrol edilir. Geri alma aynı prob ve aynı mikrodenetleyicinin benzersiz kimliğiyle eşleşen tam flash yedeğini kullanır. İlk açılış sağlığını doğrulamak için `status` yanıtını ayrıca gözlemleyin.

## Klasik ESP32'de normal yükleme

1. Sunucu yüklenen dosyanın SHA-256 özetini çıkarır; Agent bütün dosyayı yeniden doğrular ve uygulama imajını denetler.
2. Agent fiziksel portu kilitler, kart kimliğini, çip revizyonunu ve gerçek partition tablosunu okur. İmajın istediği çip revizyonuyla eşleşmeyen veya revizyon kanıtı alınamayan hedef yazmadan reddedilir. Yalnızca yapılandırılmış adresin tam karşılığı olan, imajın sığdığı desteklenen uygulama bölümüne izin verir.
3. Mevcut uygulama bölümünün **tamamını** okur; eski uygulamanın geçerli olduğunu denetler. Baytları, SHA-256 özetini, kart/bölüm ve iş kimliğini yerel kalıcı yedekte tutar. Yedek kalıcı hale gelmeden yeni imaja yazma başlamaz.
4. Yeni imajı uygulama bölümüne yazar. Programlayıcı uygulamayı henüz başlatmaz. Flash'taki yeni imaj baytlarını geri okuyup beklenen SHA-256 ile karşılaştırır.
5. Karşılaştırma geçerse kartın yeniden başlamasına izin verir. İşi `succeeded`, bütünlüğü `verified` olarak bildirir. Bu, uygulamanın işlevsel sağlık testi değildir; açılış/seri çıktı ayrıca gözlenir.

## Kesinti ve hata davranışı

| Olay | Davranış |
| --- | --- |
| Tarayıcı veya Agent–sunucu ağ bağlantısı kopar | Yerel programlama ve doğrulama devam eder. Sonuç günlüğe yazılır ve tekrar bağlantıda uzlaştırılır. Başarılı güncelleme sırf ağ koptu diye geri alınmaz. |
| Yazma veya yeni imajın geri okuma kontrolü başarısız | Programlayıcının durduğu doğrulanınca aynı kart/bölümün eski yedeği otomatik geri yüklenir. Bölümün tamamı yeniden okunup yedek SHA-256 ile karşılaştırılır. |
| Otomatik geri alma başarılı | Güncelleme `failed` kalır; `rollback_status=succeeded` ve arayüzde **Previous firmware restored** görünür. |
| Geri alma sırasında USB/güç kaybı veya yazma/okuma hatası | Yedek korunur, iş `unknown` ve cihaz `recovering` olur. Yeni komut, reset ve firmware yükleme engellenir. |
| Agent işlem ortasında kapanır/öldürülür | Kalıcı günlük ve port işaretçisi kurtarma kilidini korur. Yeni Agent kendiliğinden yazmaya başlamaz; eski programlayıcı alt işlemi hâlâ çalışıyor olabilir. |
| Yedek bozulur/kaybolur, farklı kart veya bölüm tablosu gelir | Geri yükleme yazma başlamadan reddedilir; belirsiz iş ve kilit korunur. |

## Kurtarma kilidinden geri yükleme

USB seri numarasıyla kaydedilen kartı aynı Agent'a başka bir COM portunda yeniden bağlayabilirsiniz. Eski porta takılan farklı bir kart, bekleyen iş sonuçlanıncaya kadar o portta işlem başlatamaz. Kurtarma isteği özgün karta, yedeğe ve işe bağlı kalır. Önceki sürümden kalan sabit `--flash-port` işi varsa seri numarasıyla tanımlamaya geçmeden önce özgün port, ayarlar ve Agent state diziniyle o işi tamamlayın.

Kartı özgün Agent bilgisayarına yeniden bağlayın. Agent'ı **aynı state diziniyle** başlatın. Agent bilgisayarında önceki esptool/programlayıcının artık çalışmadığını ve donanımın boşta olduğunu doğrulayın. Ardından operatör hesabıyla **Kartlar** sayfasında ilgili kartı seçip **Yazılım** sekmesini açın.

Yedeği olan belirsiz işte **Yedeği geri yükle** görünür. Donanımın boşta olduğunu belirten kutuyu işaretleyin ve düğmeye basın. Her deneme yeni, güncel işe bağlı onay gerektirir. Sunucu rolü, oturumu, Agent bağlantısını ve kilitli iş kimliğini tekrar denetler. Agent kart/bölüm kimliğini ve yedeği tekrar doğrular; eski bölümü yazar ve tümünü geri okur. İstek kabul edildi diye başarı gösterilmez; gerçek işlem sonucu beklenir.

Yedek bilgisi olan iş **Kurtarma kilidini kaldır** düğmesiyle temizlenemez. Bu eski çözümleme yolu yalnızca geri yüklenebilir yedek kanıtı bulunmayan eski işler içindir ve önceki firmware'in geri geldiğini kanıtlamaz. Günlük veya yedek kaybını kilit dosyasını silerek aşmaya çalışmayın; özgün state verisini koruyun.

Yedekler Agent state dizinindeki `firmware-backups/` altında tutulur. Bölüm başına üst sınır 4 MiB, toplam yedek kotası 64 MiB'dir. Yer gerektiğinde eski tamamlanmış işlerin yedekleri kaldırılabilir; devam eden veya belirsiz işlerin yedekleri korunur. Korunan yedekler kotayı doldurursa yeni programlama yazmadan reddedilir. İş geçmişindeki eski yedek özeti süresiz yedek saklama taahhüdü değildir; geri yükleme yalnızca mevcut kilitli belirsiz iş için sunulur.

API: `POST /api/devices/{id}/firmware/{job_id}/rollback`, gövde `{"confirm_hardware_idle":true}`. Fiziksel Minima kartında RESET işlemini yapan operatör ayrıca `"confirm_minima_reset":true` alanını gönderir. `202`, işlemin kabul edildiğini bildirir; nihai sonucu iş geçmişinden/WebSocket'ten izleyin. Ayrıntılar [protokol sözleşmesinde](PROTOCOL.md).

## Arayüzdeki alanlar

- **Aşama** işlemin hazırlık, yedekleme, yazma, doğrulama, geri yükleme veya kurtarma adımını gösterir.
- **Bellek bayt doğrulaması** yeni yazılımın flash'tan geri okuma sonucunu gösterir. Simülatörde bu alan **Simülatör bayt doğrulaması** olarak görünür. `verified` uygulamanın açılış sağlığını belirtmez; geri alınmış güncellemenin `failed` bütünlük durumu korunabilir.
- Geri yükleme mesajından yedeğin hazır olup olmadığını, işlemin ilerleyişini ve sonucunu izleyebilirsiniz.
- **Yedek SHA-256** eski uygulama bölümünün tam yedeğine ait özettir. Yüklenen dosyanın özeti ayrıca gösterilir.

Eski Agent kayıtlarında bu alanlar yoksa doğrulama yapılmış gibi gösterilmez.

## Desteklenen ESP32 profili ve sınırlar

Klasik ESP32, okunabilir/şifresiz flash, `0x8000` adresinde geçerli partition tablosu ve yapılandırılmış uygulama adresi gerekir. Bölüm sınırları ve sektör hizası doğrulanır; imaj bölüm dışına taşamaz. Eski bölümde geçerli uygulama bulunması gerekir. Bu akış boş karta ilk bootloader/partition kurulumu yapmaz.

Desteklenen düzen: factory uygulaması veya factory bulunmayan `ota_0` uygulaması. `otadata` varsa tamamen silinmiş olmalıdır; `ota_0` düzeninde bu alan zorunludur. Aktif/özel OTA seçim kayıtları, şifreli veya desteklenmeyen bölümler reddedilir. Bootloader, partition tablosu, OTA seçim verisi ve diğer veri bölümleri değiştirilmez. Uygulama sürümünün kendi NVS/veri değişiklikleri bu uygulama-bölümü yedeğine dahil değildir.

**Önerilen ilk kurulum, örneklerdeki `partitions.csv` ile factory ve otadata bulunmayan düzendir.** Arduino'nun stok yüklemesi boş olmayan `boot_app0.bin` OTA seçimi yazar. Ayrıca silinmiş `otadata`, ilk `ota_0` açılışında bootloader tarafından yeniden doldurulabilir; silinmiş-OTA kabulü kalıcı ilk kurulum yöntemi değildir. [Örneklerin güncel derleme/kurulum yolu](../examples/esp32/README.md), [Espressif bootloader seçim ve ilk kayıt mantığı](https://github.com/espressif/esp-idf/blob/v5.5.4/components/bootloader_support/src/bootloader_utility.c).

Bu mekanizma elektrik yokken çalışamaz ve yazma ortasında kartın sürekli açılabilir kalacağını garanti etmez. Geri dönüş için Agent, geçerli yerel yedek ve erişilebilir aynı kart gerekir. Bootloader seviyesinde güç kesintisine dayanıklı A/B OTA ve yeni uygulamanın kendi sağlık onayı ayrı bir mimaridir; mevcut Arduino örneklerine bu özellik eklenmiş gibi sunulmaz. [Espressif OTA rollback açıklaması](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-reference/system/ota.html).

Flash okuma/yazma ve reset davranışı için [esptool temel komutları](https://docs.espressif.com/projects/esptool/en/latest/esp32/esptool/basic-commands.html) ve [reset seçenekleri](https://docs.espressif.com/projects/esptool/en/latest/esp32/esptool/advanced-options.html) esas alınır. Doğrulanmış yazma/geri yükleme tamamlanmadan uygulamayı başlatmamak için işlemler reset kontrolüyle yürütülür.

## Donanımsız gösterim ve test

Demo ESP32'de `examples/firmware/sensor-demo.bin` yükleyin; `status` sürüm `2.0.0` göstermelidir. Ardından `examples/firmware/rollback-demo.bin` yükleyin. Bu **yalnızca simülatöre ait** dosya yazma/geri alma hatası üretir ve cihazı kurtarma kilidinde tutar. Boşta onayıyla **Yedeği geri yükle** çalıştırıldıktan sonra yeni güncelleme başarısız, geri alma başarılı görünmeli; kontrol yeniden alınıp gönderilen `status` tekrar `2.0.0` göstermelidir.

Simülatör dosya biçimi `VD-SIM\n` ve JSON'dur. Test alanları: `simulate_failure` için `write`, `verify` veya `rollback`; aşama başına 0–1000 ms ek gecikme için `simulate_delay_ms`. Gerçek seri Agent bu dosyaları firmware olarak reddeder.

Otomatik senaryolar [entegrasyon testlerinde](../tests/integration/test_firmware_transactions.py); fiziksel kabul adımları [donanım planında](HARDWARE-VALIDATION.md), çalıştırılmış testlerin sonuçları [doğrulama raporundadır](VERIFICATION.md).
