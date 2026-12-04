# Gerçek donanım kabul planı

Bu bir kabul prosedürüdür. Fiziksel kart ve iki bilgisayarda yapılmadıkça PASS değildir. Simülatör USB/bootloader/flash doğrulamasının yerini tutmaz.

## Kart seçimi ve mevcut destek

**Önerilen ilk fiziksel hedef: Espressif ESP32-DevKitC-32E (DevKitC V4, ESP32-WROOM-32E, 4 MB flash).** Resmî kartta USB-UART, BOOT/EN ve örneğimizin kullandığı GPIO34 bulunur. Bu seçim resmî donanım özellikleriyle mevcut klasik ESP32 profilinin eşleşmesine dayanır; fiziksel uyumluluk sertifikası değildir. [Espressif kart kılavuzu ve parça numaraları](https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32/esp32-devkitc/user_guide.html).

| Kart ailesi | Mevcut proje kapsamı | Sınır |
| --- | --- | --- |
| ESP32-DevKitC-32E / WROOM-32E, 4 MB | Seri izleme, komut, JSON sensör verisi; koşulları sağlanınca uygulama flash ve bilgisayar destekli geri alma | Birincil fiziksel kabul hedefi; henüz karta yazma/geri alma denenmedi |
| Klasik ESP32-WROOM-32/32D/32E kullanan diğer DevKit kartları | Aynı çip ailesi için aday | Satıcıdaki “ESP32” adı yeterli değil; USB-UART, otomatik reset devresi, flash boyutu ve bölüm düzeni kontrol edilmeli. Klonlar birlikte doğrulanmış sayılmaz |
| ESP32-S2/S3/C2/C3/C6/H2 ve diğer ESP aileleri | Uygun seri arayüz varsa yalnızca koşullu seri kullanım | Bu sürümde firmware/reset/rollback profili yok; klasik ESP32 imajı yüklenmez |
| STM32 NUCLEO-F446RE ve kart üzerindeki ST-LINK/V2-1 | VCP seri erişimi, SWD üzerinden reset, tek uygulama yükleme, 512 KiB önceki flash içeriğini geri yükleme | Donanım kabulü bekliyor. [Kurulum ve örnek firmware](../examples/stm32/README.md) |
| Arduino Uno R3, ATmega328P, kayıtlı Arduino USB köprüsü ve stok Optiboot | Seri terminal, komut, telemetri, reset, Intel HEX uygulama yükleme ve tam uygulama yedeğine dönüş | Fiziksel kabul bekliyor. [Uno R3 örneği](../examples/arduino-uno/README.md) |
| Arduino Uno R4 Minima (RA4M1), desteklenen stok DFU yükleyicisi | Native USB seri terminal ve LED komutları, 240 KiB uygulama yedeği, DFU üzerinden güncelleme ve kurtarma | Fiziksel kabul bekliyor. [Minima demosu](../examples/arduino-uno-r4-minima/README.md) |
| Arduino Micro (ATmega32U4), stok Caterina | Native USB seri terminal, reset, uygulama yükleme ve 28 KiB uygulama yedeğine dönüş | Emülatörde sınandı. Fiziksel kabul bekliyor. [Micro demosu](../examples/arduino-micro/README.md) |
| Diğer Arduino ve STM32 Nucleo modelleri | Uygun kart firmware'i, seri bağlantı ve baud ile genel seri izleme/komut adayı | Her model için programlama desteği ayrı değerlendirilir |
| Raspberry Pi Pico/Pico W ve diğer native USB CDC kartlar | Otomatik destek sözü verilmez | Firmware'in USB CDC/DTR davranışı ayrıca sınanmalı; UF2/SWD programlama ve geri alma yok |

Genel seri arayüzün bulunması kart uygulamasını uyumlu yapmaz. Terminal satırları ve sayısal JSON telemetriyi gösterebilir; sensörü kendiliğinden tanımaz. Native USB CDC firmware'leri DTR bağlantı sinyalini bekleyebilir; genel seri sürücüsü gözlemde DTR/RTS'yi kapalı tutar. Kayıtlı Uno R4 Minima profili normal seri oturumunda DTR'yi etkinleştirir. Bu nedenle bütün USB-serial kartlar “tak-çalıştır” olarak listelenmez. İlgili resmî arayüz belgeleri: [Arduino Uno R3](https://docs.arduino.cc/hardware/uno-rev3/), [STM32 Nucleo VCP örneği](https://www.st.com/resource/en/user_manual/dm00387966.pdf), [Pico USB stdio](https://www.raspberrypi.com/documentation/pico-sdk/runtime.html).

Örnekte `led on/off` GPIO2'yi sürer; kartın 5 V güç LED'i bu komutla kontrol edilmez. GPIO2'ye bağlı LED bulunmayan kartta gözle yanıp sönme beklenmez. İlk iletişim kabulünde `ping`/`status` yanıtı ve ADC çıktısını esas alın.

## İki kartla kabul deneyi

Arduino Micro’yu deneye eklediğinizde tanı aracından USB yuvası kaydını alın. Hazır Micro örneğini yüklerken uygulamanın ve yükleyicinin COM numaralarını kaydedin. Uygulama açıldığında sihirbazda `pong`, terminalde `version` yanıtını ve LED’in fiziksel durumunu kontrol edin. Bir kurtarma deneyi yaparsanız özgün Micro’nun aynı yuvada olduğunu yerinde doğrulayın. Yedek geri yüklendikten sonra önceki uygulamanın seri yanıtını kaydedin.

Elinizdeki Uno R4 Minima ile [hazır demoyu](../examples/arduino-uno-r4-minima/README.md) kullanın. İlk olarak USB kimliğini ve ekrandaki kart modelini kaydedin. Terminalde `version` yanıtını ve `led on` / `led off` komutlarının kart üzerindeki L LED'ini değiştirdiğini gözleyin. Yeni sürümü yükledikten sonra yedek ve geri okuma sonucunu, ardından kartın bildirdiği sürümü kaydedin. Belirsiz bir işi kurtarma deneyi yapılırsa eski sürümün geri geldiğini tekrar `version` ile doğrulayın.

Minima'nın seri oturumu `--ports` listesine uyar. Kurtarma modunda COM portu bulunmadığı için Agent, kayıtlı Minima'yı DFU üzerinden mikrodenetleyicinin USB seri numarasıyla arar. Geri yükleme için aynı kartın belirsiz işi ve doğrulanmış yedeği gerekir.

Uno R3'ü deneye dahil etmek için `--board uno-r3=USB_SERI_NUMARASI` ile kaydedin. Uno için derlenen örnekte `ping`, `led on` ve `led off` komutlarını ve LED durumunu gözleyin. Uygulama HEX dosyasını yükleyin. Tam yedekten geri yüklemede eski uygulamanın doğrulama özetini ve seri cevabını kaydedin.

1. USB envanterinden klasik ESP32 köprüsünün ve NUCLEO-F446RE ST-LINK/V2-1'in seri numaralarını alın. İki `--board` seçeneğiyle gerçek Agent'ı başlatın. [Kurulum](../README.md#aynı-agent-ile-kart-değiştirme)
2. İki kartı bağlayın. Ayrı cihaz kimliklerini, seçilen profil ve portları kaydedin. İkisinde de kontrolü alıp `ping` gönderin. ESP32 analog örneğinde `adc_raw`, STM32 örneğinde `uptime_ms` alanını izleyin.
3. Bir kartı çıkarıp diğeriyle aynı portu sırayla kullanın. Kartı farklı bir portta da deneyin. Eski kontrol oturumu geçersiz kalmalı, profil ve işlem geçmişi doğru karta ait olmalı. ESP32 uygulamasını STM32 için, STM32 örneğini de ESP32 için seçtiğinizde yazma başlamadan hata görmelisiniz.
4. Her kart için geçerli önceki uygulama üzerinde kendi güncellemesini deneyin. Kimlik, imaj ve yedek özeti, geri okuma sonucu ve yeniden açılıştaki seri çıktıyı kaydedin. Kurtarma denemesinde eski sürümün baytlarını ve çalışmasını ayrı ayrı doğrulayın. NUCLEO-F446RE deneyi dahili flash'ı tek uygulamaya ayrılmış bir kart gerektirir.

## Klasik ESP32'yi bağlamadan önce

1. **Doğru çalıştırma modu:** `scripts/demo.py` yalnızca iki simülatör Agent başlatır. Gerçek kart takılınca demo kendiliğinden donanım moduna geçmez. Sunucuya kayıtlı ayrı Agent kimliği/anahtarı ve `--simulate` içermeyen Agent gerekir; [kurulum adımlarını](DEPLOYMENT.md) kullanın.
2. **USB ve sürücü:** veri taşıyan USB kablosu kullanın; Windows Aygıt Yöneticisi'nde doğru COM portunu doğrulayın. Sürücü otomatik kurulmazsa kartın köprü çipine uygun üretici sürücüsünü kullanın. CP210x için [Silicon Labs VCP](https://www.silabs.com/software-and-tools/usb-to-uart-bridge-vcp-drivers); diğer çiplerde kendi üreticisi. [Espressif bağlantı kılavuzu](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/get-started/establish-serial-connection.html).
3. **Tek port sahibi:** Arduino Serial Monitor, IDE upload ve diğer terminalleri kapatın. Gerçek Agent'ta yalnızca hedef portu `--ports COMx --flash-port COMx --baudrate 115200` ile seçin; `COMx` yerine görülen port yazılır. Kart çıkarılıp takıldığında port numarası aynı kalmayabilir. `--baudrate` seri veri hızını ayarlar; mevcut esptool yazma/okuma yolu ayrı olarak 460800 kullanır.
4. **Başlangıç firmware'i:** örneği yanındaki `partitions.csv` ile birlikte derleyin; bu 4 MB kartta `factory` profili kurar. Arduino'nun stok app0/app1 düzeni bu geri alma yolu için başlangıç önerisi değildir. Önce kartın mevcut içeriğini/yedek ihtiyacını belirleyin, ardından Arduino araçlarıyla yerel USB kurulumu ve seri `status` kabulü yapılır. Boş karta ilk bootloader/partition kurulumu VirtualDevice'in görevi değildir. Arduino hedefi klasik `esp32:esp32:esp32`; sonraki uygulama dosyası `*.ino.bin`, doğrulanacak adres `0x10000`.
5. **Geri alma önkoşulları:** okunabilir geçerli eski uygulama, yeterli yedek disk alanı, şifresiz flash ve desteklenen factory/başlangıç ota_0 düzeni gerekir. Secure Boot, flash encryption veya aktif OTA seçimi varsa mevcut profil işlemi reddeder; bu engelleri aşmak için eFuse veya flash silme işlemi uygulanmaz. [Ayrıntılı kapsam](FIRMWARE-RECOVERY.md).
6. **Reset ve kabul:** önce seri yanıtı, sonra reset, başarılı yükleme, ağ kesintisi ve kontrollü geri alma adımlarını aşağıdaki tabloyla kaydedin. DTR/RTS ile otomatik reset kartın devresine bağlıdır; bazı üçüncü taraf kartlarda özellikle Windows'ta güvenilir olmayabilir. [Espressif reset devresi açıklaması](https://docs.espressif.com/projects/esptool/en/latest/esp32/advanced-topics/boot-mode-selection.html).

Salt envanter kontrolü (portu açmaz): `.venv\Scripts\python.exe -m serial.tools.list_ports -v`. Bu denetimde **hiç port bulunmadı**; fiziksel reset/flash/rollback deneyi yapılamadı. Resmî esptool belgeleri de kablo, besleme, sürücü ve portun başka uygulamada açık olması gibi çalışma koşullarını ayrı ele alır; yazılım testleri bunları ortadan kaldırmaz. [Sorun giderme](https://docs.espressif.com/projects/esptool/en/latest/esp32/troubleshooting.html).

## Düzenek

Merkezi sunucu/tarayıcı ve ayrı Agent bilgisayarı; klasik ESP32, veri USB kablosu, uygun sürücü, 115200 baud, doğrulanmış uygulama adresi/partition tablosu, uygun DTR/RTS reset devresi, eşitlenmiş saatler ve HTTPS/WSS bağlantısı.

`examples/esp32/sensor_lab/sensor_lab.ino` sıcaklık/nem için **sentetik dalga biçimleri** üretir. Gerçek sensör gösteriminde `examples/esp32/analog_sensor/analog_sensor.ino` ve GPIO34 ADC/LDR düzeneğini kullanın. Her ikisi klasik ESP32 Dev Module içindir; sabit core/CLI sürümü, derleme ve bağlantı ayrıntıları [ESP32 örnek kılavuzundadır](../examples/esp32/README.md). Gerçek deneyde kart modeli, sensör/kablolama ve ölçüm koşulları ayrıca raporlanmalıdır.

İlk kez IDE üzerinden USB ile doğru bootloader/partition tablosunu kurun. Uygulama `.bin` dosyasını dışa aktarın, flash çıktısındaki adresi `--flash-offset` ile eşleştirin. Birleştirilmiş imajı uygulama profiline yüklemeyin.

| Deney | Beklenen gözlem | Kanıt |
| --- | --- | --- |
| USB tak/çıkar | Doğru port ve offline/online | Kart/OS/sürücü bilgisi ve log |
| İki izleyici | Aynı stream/sequence | İki tarayıcı kaydı |
| İki operatör | Tek sahip; diğerine 409 | HTTP ve Agent yazım kaydı |
| Kontrol devri | Eski epoch reddi | İstek/epoch ve fiziksel yanıt |
| Reset | Yeni boot çıktısı | Önce/sonra seri kaydı |
| Gerçek sensör | Işık/giriş değiştikçe ADC ve mV değerleri değişir | Kablolama, fiziksel koşul ve tarayıcı telemetri kaydı |
| Firmware | Önceki bölüm yedeği, yeni imajın flash'tan SHA-256 doğrulaması, ardından yeni sürüm | Bin/yedek SHA, bölüm adresi/boyutu, kart kimliği, job ID, boot çıktısı |
| Flash sırasında ağ kes | Yerel işlem sürer, kilit korunur | İki tarafın günlükleri |
| Agent prosesini kes | Belirsiz/kesilmiş işlem görünür | Kalıcı günlük ve fiziksel durum |
| USB/güç kes | Hata, korunan yedek ve kurtarma kilidi; aynı kart geri geldiğinde doğrulanmış geri alma | esptool kaydı, backup SHA, eski uygulamanın yeni seri çıktısı |
| Yeni imaj doğrulama hatası | Otomatik bölüm geri yüklemesi; güncelleme failed, rollback succeeded | Geri yüklenen tüm bölümün SHA-256 karşılaştırması ve önceki sürüm çıktısı |
| Kurtarmada yanlış kart/bölüm | Yazmadan ret, kilit ve yedek korunur | Kart kimliği/bölüm uyuşmazlığı kaydı |
| Bozuk/kayıp yedek | Yazmadan ret; normal çözümlemeyle kilit atlanamaz | Yedek kontrol hatası, unknown iş durumu |
| Tampon taşması | Eksik kayıt bildirimi | Seq aralığı/gap |
| İkinci yerel Agent | Farklı state dizininden de aynı portu açamaz | İki Agent'ın logları; seri izleme ve programlama boyunca |

Programlayıcı/esptool alt işlemi hâlâ çalışırken kurtarma onayı vermeyin. Linux'ta kart çıkarılmışken fiziksel port kimliği doğrulanamadığı için kurtarma reddedilir; aynı kartı yeniden bağladıktan ve programlayıcının durduğunu doğruladıktan sonra tam job ID ile uzlaştırın.

Geri okuma doğrulaması bayt bütünlüğünü kanıtlar; yeni uygulamanın sağlıklı açıldığını kanıtlamaz. Her başarılı yazma/geri yükleme sonrasında seri `status` yanıtı ve gerçek sensör davranışını ayrıca kaydedin. Güç yokken geri alma çalışamaz; bu sürüm bilgisayar destekli kurtarma kullanır ve bootloader A/B OTA geçişi uygulamaz. [Ayrıntılı prosedür](FIRMWARE-RECOVERY.md).

## Ağ ölçümü

Araç yalnızca gözlem yapar; komut/flash göndermez:

```bash
export VD_MEASURE_PASSWORD='izleyici-parolasi'
.venv/bin/python scripts/measure.py --url https://devices.example.com \
  --email viewer@example.com --device 'workstation-01:DEVICE_ID' \
  --duration 60 --output artifacts/baseline.json
```

Donanımdan önce ağ akışını izole namespaces üzerinde denemek için `sudo bash scripts/netem-lab.sh --smoke` ve [ağ deneyi kılavuzunu](NETWORK-EXPERIMENTS.md) kullanın. Bu araç gerçek Agent yazılımını simülasyon modunda çalıştırır; aşağıdaki iki bilgisayarlı fiziksel deneyin yerine geçmez.

Linux’ta fiziksel düzenek için yalnızca deneye ayrılmış ağ arayüzünde mevcut ayarları kaydederek netem kullanılabilir. Uzak yönetim bağlantınızı taşıyan arayüzde uygulamayın. `<test-interface>` yer tutucusunu değiştirin:

```bash
tc qdisc show dev <test-interface>
sudo tc qdisc add dev <test-interface> root netem delay 100ms 20ms loss 1%
# Ayrı terminalde aynı ölçümü kaydedin.
sudo tc qdisc del dev <test-interface> root
```

Mevcut root qdisc varsa bu örnek uygun değildir; ayrı namespace/veth deney düzeneği kurun. Önceki ağ ayarlarının geri geldiğini doğrulayın. Geliştirme sırasında bu komutlar otomatik çalıştırılmadı.

Koşullar: başlangıç, 50/100/250 ms gecikme, %1/%5 kayıp, 3/10/30 saniye kopma. Her koşulu üç kez çalıştırın; firmware sürümü, seri baud/hız ve örnek sayısını kaydedin.

`arrival_age_ms`, Agent tarafından zamanlanan mesajın istemciye geliş yaşıdır; ağ, kuyruk ve replay süresini içerir. Saat eşitlemesi gerektirir; saf tek yönlü ağ gecikmesi değildir. Kayıt/saniye ve byte/saniye gözlenen yükü gösterir; azami kapasiteyi kanıtlamaz. Kapasite testi için kartın numaralı çıktı hızını artırıp gönderilen/alınan/kayıp sayılarını karşılaştırın.
