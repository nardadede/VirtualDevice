# Doğrulama raporu

## 25 Kasım 2026 — Arduino Micro

Arduino CLI 1.5.1 ve Arduino AVR Boards 1.8.6 ile `arduino:avr:micro` hedefi için derlenen [örnek uygulama](../examples/arduino-micro/micro_lab.micro.ino.hex) 4.952 bayt flash ve 338 bayt RAM kullanıyor. Depodaki HEX dosyası ile derleyici çıktısının SHA-256 değeri `217481d02d372bd3414fac4b8e771bbd08e526214237b264356d01feb5a02737`.

[Uçtan uca test](../tests/integration/test_micro_firmware.py) örneği HTTP ile gönderip gerçek Agent üzerinden Caterina emülatörüne yazdı. Hatalı yazma aynı bağlantıda geri alındı. Ayrı bir denemede USB kesintisinden sonra operatör onayıyla eski uygulamanın 28.672 baytının tamamı geri geldi. Test her iki durumda da yükleyici alanının korunduğunu kontrol etti. Windows tanılaması sırasında takılı seri kart bulunmadı. Fiziksel USB geçişi, LED ve gerçek kartta kurtarma deneyi bekliyor.

## 24 Kasım 2026 — Arduino Uno R4 Minima

Proje genelinde 408 Python testi, 82 arayüz testi ve 9 tarayıcı testi geçti. Arayüzün üretim derlemesi ve Python paketinin derlemesi tamamlandı.

- Arduino CLI 1.5.1 ve Arduino UNO R4 Boards 1.6.0 ile iki ayrı derlemede aynı [39.808 baytlık uygulama](../examples/arduino-uno-r4-minima/minima_lab.uno-r4-minima.bin) üretildi. Dosyanın SHA-256 değeri `7186c813570525b12a21cdff940268454189f3189f3885ac8b232064bdfa9443`. Sunucu ve Agent bu imajın boyutunu ve başlangıç vektörlerini doğruladı.
- [Uçtan uca test](../tests/integration/test_minima_firmware.py), aynı dosyayı HTTP ile yükledi. USB aktarımında bir blok bozuk yazıldığında Agent hatayı geri okumada tespit etti ve önceki uygulama alanının 245.760 baytını yedekten geri yükledi. Testte USB donanımı benzetildi. [Agent kurtarma testleri](../tests/agent/test_minima.py) DFU modunda kalan kartla yeniden başlayan Agent'ı da kapsar.
- Windows'ta paketlenmiş libusb arka ucu çalıştırıldı. Ne seri port ne de Minima'nın normal veya DFU modundaki USB kimliği görüldü. Fiziksel kart üzerindeki LED, USB mod geçişi, yazma ve kurtarma deneyleri bekliyor.

## 24 Kasım 2026 — Arduino Uno R3

- Arduino CLI 1.5.1 ve Arduino AVR Boards 1.8.6 ile iki ayrı derleme aynı [Uno uygulamasını](../examples/arduino-uno/uno_lab.ino.hex) üretti. Intel HEX dosyası 7.635 bayt ve uygulama 2.706 bayttır. Agent dosyayı 32.256 baytlık uygulama alanı için çözüp reset vektörünü doğruladı. Dosyadaki kayıtların karşılığı ayrıca ELF'ten elde edilen baytlarla karşılaştırıldı.
- Üç kartlı entegrasyon deneyinde hatalı Intel HEX reddedildi. Sağlam dosya, USB seri bağlantısını taklit eden bir Optiboot hedefinde gerçek Agent protokolüyle yazıldı ve geri okundu. Kasıtlı yazma hatasından sonra önceki 32.256 baytın tamamı geri geldi. Bootloader'ın 512 baytı değişmedi. [Entegrasyon deneyi](../tests/integration/test_multi_board_firmware.py) ve [Uno protokol testleri](../tests/agent/test_uno.py)
- Python paketinin tam koşusunda 369 test geçti. Son eklenen bootloader zaman aşımı regresyonunu da içeren ayrı koşuda 31 Uno, Intel HEX ve çoklu kart testi geçti. Arayüzde 80 test, Chromium'da 9 senaryo, TypeScript, lint ve üretim derlemesi geçti. Wheel'deki 25 Python modülü çalışma dizinindeki kaynaklarla aynıydı.
- Seri port envanterinde fiziksel kart bulunmadı. Gerçek Uno üzerinde açılış, USB ile yazma ve geri alma [donanım kabul adımlarını](HARDWARE-VALIDATION.md) bekliyor.

## 24 Kasım 2026 — klasik ESP32 ve STM32 NUCLEO-F446RE

- Windows'ta Python test paketinde **339 test geçti**. Çoklu kart entegrasyonunda bir Agent'a iki USB hedefi tanıtıldı. HTTP üzerinden yüklemede diğer çip ailesi için derlenmiş imaj reddedildi. Hatalı STM32 yazımından sonra 512 KiB yedekle bayt bayt aynı içerik geri getirildi. Ayrı testte USB kesintisi, başka kartın önceki portu alması, özgün kartın yeni portta görünmesi ve yalnızca doğru fiziksel kimlikle kurtarma sınandı. Bu deneyler seri port ve SWD donanımını yazılımda canlandırır. [Çoklu kart entegrasyon testleri](../tests/integration/test_multi_board_firmware.py)
- Arayüzde 79 test, TypeScript, lint ve üretim derlemesi geçti. Firmware seçimi kart profili değiştiğinde temizleniyor. Genel demo için dokuz Chromium senaryosu çalıştırıldı. Python kaynak dağıtımı ve wheel derlendi, wheel'deki 23 Python modülü kaynaklarıyla karşılaştırıldı.
- NUCLEO-F446RE örneği iki ayrı derlemede aynı 17.272 baytlık uygulamayı üretti. Yayımlanan dosya STM32 imaj denetiminden geçti. OpenOCD 0.12 kart betiğinin yüklenmesi ve programlayıcının bulunması donanıma bağlanmadan kontrol edildi. [Derleme ve SHA-256](../examples/stm32/README.md)
- Seri port envanteri boştu. Fiziksel flash, ilk açılış, iki kartla port değişimi ve güç kesintisinde kurtarma için [donanım kabul deneyi](HARDWARE-VALIDATION.md) bekleniyor.

## 23 Ekim 2026 — genel kullanım metinleri

`adae92b` sonrasında arayüzün laboratuvarla sınırlı görünmesine yol açan başlıklar, giriş ve yardım metinleri genel cihaz erişimi diline çevrildi: **Device console**, **Devices**, **Open demo**. Demo bilgisayarlarının görünen adları **Workstation A/B** oldu. Mevcut demo yapılandırması ve geçmişiyle uyum için kalıcı Agent kimlikleri korundu. README, paket açıklaması ve dağıtım örnekleri aynı kapsamla güncellendi; seri erişim ve desteklenen ESP32 firmware işlemleri arasındaki ayrım korunuyor.

- Frontend: **77 test geçti**, 6 dosya; ESLint ve TypeScript/Vite üretim derlemesi geçti.
- Chromium: **9 test geçti**, 41,8 s; başarısız veya atlanan test yok. Giriş ve uygulama yüzeyleri 1440, 1024, 768, 390 ve 320 px genişliklerde denetlendi; test edilen axe kurallarında ihlal ve belge düzeyinde yatay taşma bulunmadı.
- Ölçüm betiğinin mevcut **4 testi geçti**; değişen Python betiklerinde Ruff ve diff kontrolü geçti.
- 40 güncel görüntü `artifacts/browser/general-device-console/` altında saklandı. Masaüstü cihaz ekranı ve masaüstü/320 px giriş ekranı gözle incelendi. Yerel demo güncel `index-BqlCIog2.js` çıktısıyla çalıştırıldı ve açık tarayıcıda yeni başlıklar doğrulandı.

Değişiklik metin, ikon ve örnek adlarıyla sınırlıdır. Bu doğrulama fiziksel kart kabul testi değildir; önceki donanım sınırları geçerlidir.

## 23 Ekim 2026 — arayüz ve kullanım düzeni

Arayüz `ae4b444` üzerine yenilendi. Geniş sabit yan menü yerine üst gezinme, kompakt cihaz listesi, okunabilir terminal, sade giriş ekranı ve kısa işlem açıklamaları kullanılıyor. Haricî Google Fonts isteği kaldırıldı; sistem yazı tipleriyle çevrimdışı görünüm korunuyor. Küçük ekranlarda metni küçültmek yerine yerleşim değişiyor.

- Simülasyon açıklaması karma donanım/simülasyon envanteri için cihaz bazında ifade edildi. Bağlantı veya cihaz çevrimdışıyken kontrol alanı hazır olduğunu söylemiyor; programlama ve kurtarma kilitleri önceliğini koruyor.
- Telemetri grafiği `ResizeObserver` ile gerçek içerik genişliğini kullanıyor. Mobilde 6 px'e düşen eksen metni regresyonla gösterildi; 12 px çizim metni tüm kontrol edilen genişliklerde okunabilir kaldı.
- Firmware geçmişi önce son beş işi gösteriyor. “Show older jobs” önceki işleri açıyor, “Show fewer” listeyi kısaltıyor. Toplam sayı, bütünlük/geri alma kanıtları ve kayıtlar korunuyor. Yedi işli regresyon eski davranışta başarısız, yeni davranışta başarılı oldu.

| Güncel kontrol | Sonuç |
| --- | --- |
| Frontend birim/bileşen paketi | **77 geçti**, 6 dosya; başarısız/atlanan yok |
| ESLint ve TypeScript/Vite üretim derlemesi | Geçti |
| Gerçek Chromium kabul paketi | **9 geçti**, 44,1 s; başarısız/atlanan/kararsız test yok |
| Ekran genişlikleri | **1440, 1024, 768, 390 ve 320 px**; giriş, terminal, telemetri, firmware, Agent, etkinlik ve kurulum ekranları |
| Erişilebilirlik | 1440/390/320 px ana ekranlarda test edilen WCAG 2 A/AA ve 2.1 AA axe kurallarında ihlal yok |
| Yerleşim ve klavye | Belge düzeyinde yatay taşma yok; sekme ok/Home/End tuşları, cihaz seçimi ve cihazlar arasında komut taslağı ayrımı geçti |
| Mevcut güvenlik davranışları | İzleyici/operatör ayrımı, ikinci oturum, lease yenileme, bağlantı kesilince komut engeli, tekrar bağlanma, firmware yükleme ve başarısız rollback sonrası açık kurtarma geçti |
| Bağımsız kod incelemesi ve diff kontrolü | Açık doğrulanmış regresyon yok; diff kontrolü geçti |

40 ekran görüntüsü üretildi; temsilî masaüstü, telefon, ara genişlik, giriş, telemetri, Agent, kurulum ve kurtarma görünümleri gözle incelendi. Görüntüler `artifacts/browser/ui-redesign/` altında; tekrar çalıştırılabilir senaryolar `qa/tests/lab.spec.ts`, son rapor `qa/playwright-report/index.html` ve `qa/test-results/results.json` içindedir. Üretim çıktıları `index-n91ADFhO.js` ve `index-CsCeV9sh.css`.

Bu tur arayüz odaklıdır. Sunucu/Agent üretim kodu değiştirilmedi; tam Python ve fiziksel donanım kabul testleri yeniden çalıştırılmış sayılmaz. Chromium testleri ayrı yerel koordinatör ve iki simüle Agent kullanır. Önceki donanım doğrulama sınırları aşağıdaki raporlarda geçerlidir.

## 19 Ekim 2026 — kart uyumluluğu ve ilk kurulum denetimi

`d1cd0d9` sonrasında kullanıcının kart takıldığında çalışabilirlik sorusu üzerine donanım yolu resmî Espressif belgeleri ve kurulu esptool **5.5.0** / Arduino ESP32 core **3.3.12** kaynaklarıyla karşılaştırıldı. Tercih edilen fiziksel kabul hedefi **ESP32-DevKitC-32E / WROOM-32E / 4 MB**; bu seçim fiziksel test sonucu değildir. [Kart tablosu ve bağlantı hazırlığı](HARDWARE-VALIDATION.md).

İki somut sorun kapatıldı:

- **Çip revizyonu:** geçerli checksum içeren fakat farklı silikon revizyonu gerektiren uygulama kabul ediliyordu. esptool uygulama adresindeki bu uyumsuzluğu yalnızca uyarabiliyor. Probe artık gerçek major/full revizyonu bildirir; eksik/bozuk bilgi veya uyumsuz imaj, flash okuma/yedek/yazma öncesinde reddedilir. Eski yedeklerin kimlik biçimi korunur. İlk üç regresyon eski kodda başarısız oldu; yeni kodda geçti. Bağımsız incelemeci esptool ile **13.824 sınır birleşiminde** aynı kabul/ret sonucunu doğruladı.
- **Arduino ilk kurulumu:** stok yükleme `0xe000` adresine boş olmayan `boot_app0.bin` yazar; bu, mevcut silinmiş-OTA koşulunu karşılamaz. Her sketch'e 4 MB flash için `factory` `partitions.csv` eklendi. `0xe000–0x10000` aralığı boş bırakılır; uygulama `0x10000`, boyutu 2 MiB, `otadata` yoktur. Stok OTA seçimini çalışma sırasında değiştiren veya silen bir yol eklenmedi. Silinmiş `ota_0` bootloader tarafından yeniden doldurulabildiğinden ilk kurulum talimatları factory profiline düzeltildi.

Son kaynak üzerinde **295 Python testi geçti, 133,41 s; başarısız/atlanan yok**. Agent alt paketi **131 geçti**. Ruff, diff ve Markdown bağlantı kontrolleri geçti. Python sdist/wheel build başarılı; wheel içindeki 21 Python modülü güncel kaynakla bayt düzeyinde eşleşiyor. Frontend/sunucu üretim kodu değişmedi; önceki 67 frontend ve 5 Chromium sonucu aşağıdaki önceki kontrol noktasına aittir, bu tur tekrar çalıştırılmış sayılmaz.

İki örnek **Arduino CLI 1.5.1 / ESP32 core 3.3.12 / `esp32:esp32:esp32`** ile yeniden derlendi. Uygulama dosyaları 281376 ve 277536 bayt; `*.ino.bin` hash'leri önceki derlemeyle aynı, bölüm tabloları yeni factory profilidir. Gerçek `merged.bin` içindeki tablo ve uygulama baytları üretim `prepare_update` yolundan geçirildi; revizyon bilgisi benzetilmiş 3.1, flash okumaları gerçek derleme dosyasından sağlandı. Boş olmayan `boot_app0` baytları varken yalnızca factory seçildi; her iki tam 2 MiB bölüm yedeği imaj doğrulayıcısından geçti. Üretim firmware dosyaları `.local/firmware-factory/` altında; ayrıntılı hash/koşul kaydı [hardware-readiness.json](../artifacts/hardware-readiness.json).

**Donanım kanıtı hâlâ yok:** salt seri envanterinde sıfır port; hiçbir fiziksel port açılmadı, kart resetlenmedi veya yazılmadı. USB/sürücü, fiziksel flash/boot/rollback, güç kesintisi ve önceki rapordaki Linux/iki-bilgisayar sınırları devam eder. İncelemeciler revizyon düzeltmesi ve factory kurulum yolunda açık doğrulanmış bulgu bırakmadı; bu, tak-çalıştır garantisi değildir.

## 19 Ekim 2026 — son PDF karşılaştırması

Bu bölüm `1ec6689` sonrası son denetimin güncel sonucudur. Aşağıdaki firmware ve 11 Ekim bölümleri önceki kontrol noktalarını korur. PDF'nin üç sayfası yeniden çıkarıldı, renderları görsel olarak incelendi ve altı bölümün tamamı [33 maddelik karşılaştırmaya](PDF-COMPLIANCE.md) bağlandı. Her maddeye doğrudan kod/test izi eklendi: **18 yazılım doğrulandı, 12 kısmi, 2 eksik fiziksel kabul, 1 isteğe bağlı**. Kısmi maddeler ve fiziksel kabul eksikleri tamamlanmış sayılmaz.

İki üretim hatası önce başarısız regresyonla gösterildi, sonra düzeltildi:

- Sunucu cihaz kilidini bekleyen isteğin güncel rolünü yeniden okumuyordu. Beklerken izleyiciye düşürülen operatörün kontrol/komut/reset/yükleme işlemi artık reddediliyor; iptal edilmiş ve süresi bitmiş oturumlar da aynı sınırda sınanıyor.
- Arayüzde gecikmiş Agent-listesi sorgusu yeni bağlantı veya daha yeni sorgunun kullanılabilirlik durumunu ezebiliyordu. Bağlantı nesli ve sorgu sırası koruması, eski yanıtın kurtarma uygunluğunu değiştirmesini engelliyor.

| Son kod üzerinde kontrol | Sonuç | Kanıtın sınırı |
| --- | --- | --- |
| Tam Python paketi | **271 geçti**, 130,84 s | Başarısız veya atlanan test yok; mevcut Starlette/httpx uyarısı sürüyor |
| Agent / sunucu bileşenleri | **107 / 140 geçti** | Heartbeat, sequence/replay, oturum/lease ve firmware bütünlük/rollback yolları dahil; tam paketle örtüşür |
| Frontend | **67 geçti**, 6 dosya; lint ve TypeScript/Vite build geçti | Güncel üretim dosyası `index-DISZ6mBF.js` |
| Gerçek Chromium kabul paketi | **5 geçti**, 34,5 s | Ayrı sunucu ve iki simüle Agent; terminal, telemetri, roller, lease, yeniden bağlanma, firmware ve başarısız geri almadan sonra açık tekrar |
| Masaüstü/mobil UI | Geçti | 1440/390 px güncel görüntüler gözle incelendi; test edilen axe kurallarında bulgu ve belge düzeyinde yatay taşma yok |
| Ruff / diff / yerel Markdown bağlantıları | Geçti | Kod biçimi ve doküman bağlantıları |
| Python sdist/wheel | Geçti | Standart izole build; wheel içindeki 21 Python kaynak dosyası güncel kaynakla bayt düzeyinde eşleşiyor |
| Compose / Linux betikleri | Yapılandırma ve sözdizimi geçti | Compose yalnızca çözümlendi; Bash yardım yolu ve Windows'ta işlem yapmadan ret denendi. Linux çalışması değildir |
| Önceki gerçek ESP32 çıktıları | İki uygulama ve iki tam bölüm yedeği kabul edildi | Kaynak/imaj hash'leri önceki kayıtla eşleşiyor; bu tur yeniden derleme ve fiziksel port erişimi yok |

Yeni Agent testleri gerçek loopback WebSocket üzerinde transport ping/pong sürerken uygulama heartbeat ACK'lerini keser: Agent kontrolü iptal eder ve seri kilitte bekleyen eski komut çalışmaz. Frontend testleri 10 saniyelik ping, 35 saniyelik sessizlik eşiğinin 40 saniyedeki kontrolü, pong ile canlılık, tekrar bağlantıda sequence cursor ve 4401/1008 kimlik doğrulama kapanışını kapsar. Oturum testleri rol düşürme/iptal/süre sonu ile dört işlem türünün 12 birleşimini sınar. Mevcut kalıcı yedek, SHA-256 geri okuma, otomatik geri alma, belirsiz işlem kilidi ve açık kurtarma testleri tam pakette yeniden geçti.

Ayrı bir incelemeci kod farklarını, regresyonları ve PDF'nin 33 maddelik kapsamını kontrol etti; 32 odaklı Python ve 19 frontend hook testini ayrıca çalıştırdı. Bu inceleme kapsamında atlanmış zorunlu PDF maddesi veya açık doğrulanmış düzeltme hatası bulunmadı. Bu, bütün olası hataların bulunmuş olduğu iddiası değildir.

Yeni [yük deneyi](../artifacts/final-audit-load.json), gerçek izole koordinatör ve sentetik protokol kaynağıyla 50/250/1000 kayıt/s hızlarını beşer saniye çalıştırdı: 250/1250/5000 kaydın tamamı iki izleyiciye ulaştı, gözlenen kayıp/tekrar sıfır. 1000 kayıt/s profilinde izleyici varış yaşları p95 **3,917 / 3,555 ms**. [Düşük hızlı demo ölçümü](../artifacts/final-audit-measurement.json): 10,007 s, 13 kayıt, 1,299 kayıt/s, p95 2,173 ms; kesinti uygulanmadı. Düşük hızlı ölçüm son sunucu yeniden başlatmasından önce alındı; yeni yetki düzeltmesinin kanıtı olarak kullanılmaz. Bu sonlu loopback sonuçları fiziksel UART, Wi-Fi veya maksimum kapasite değildir. PDF hash'i, kaynak/imaj kontrolü ve ortam sınırları [kanıt kaydındadır](../artifacts/final-audit-evidence.json).

Güncel ekran görüntüleri `artifacts/browser/final-audit-desktop.png`, `final-audit-mobile.png` ve `final-audit-recovery-*.png` altında tutulur. Yerel demo son kaynak ve frontend build'iyle yeniden başlatıldı; sağlık, doğru JS dosyası, izleyici girişi ve iki çevrimiçi Agent/dört simüle cihaz HTTP üzerinden kontrol edildi.

**Kalan kabul sınırları:** fiziksel ESP32/sensör/USB/güç kesintisi ve rollback, iki fiziksel bilgisayar, Linux/ARM/systemd ve native `tc netem`. Windows seri envanteri boştu; fiziksel port açılmadı. Kullanılabilir native Linux dağıtımı ve Docker Linux engine yoktu. Docker çalıştırma, harici Caddy/alan adı, hosted CI ve uzun süreli kapasite de doğrulanmış değildir. Mevcut [donanım kabul adımları](HARDWARE-VALIDATION.md) ve [ağ deney aracı](NETWORK-EXPERIMENTS.md) bu eksik kanıtları üretmek için hazırdır.

## 19 Ekim 2026 — firmware bütünlüğü ve geri alma

Yeni istek doğrultusunda klasik ESP32 uygulama bölümüne kalıcı yedek, flash'tan SHA-256 geri okuma ve doğrulanmış geri yükleme eklendi. Ağ kopması yerel işi durdurmaz; Agent/USB/güç belirsizliğinde yedek ve kilit korunur. Fiziksel kartta kabul deneyi yapılmadı. [İşleyiş ve desteklenen bölüm düzenleri](FIRMWARE-RECOVERY.md), [bağımsız inceleme ve giderilen bulgular](firmware-rollback-review.md).

| Kontrol | Sonuç | Kapsam |
| --- | --- | --- |
| Tam Python paketi: `python -m pytest -q` | **257 geçti**, 125,47 saniye | Son kodun tüm Agent/sunucu/araç/gerçek süreç/ağ/TLS testleri; başarısız veya atlanan test yok. Mevcut Starlette/httpx kullanımdan kaldırma uyarısı sürüyor. |
| Agent test paketi | **105 geçti** | Kalıcı yedek, disk/manifest/journal hataları, bölüm/OTA/kimlik sınırları, gerçek zararsız programlayıcı alt süreci, iptal, yeniden başlatma, eski kayıt uyumluluğu ve port marker uzlaştırması |
| Sunucu test paketi | **128 geçti** | Yetki/oturum, eski bağlantı/ACK, eksik ve null metadata, yeniden bağlanma ve geri alma kilidi |
| Frontend test paketi | **60 geçti**, 6 dosya | Durum metinleri, eski kayıtlar, güncel işe bağlı onay, gecikmiş yanıtlar ve kilit davranışı; lint ve TypeScript/Vite build geçti |
| Chromium tam kabul paketi | **5 geçti**, 32,9 saniye | Gerçek sunucu ve iki simülatör Agent; geri alma başarısızlığı, mobil kurtarma, açık tekrar ve önceki sürümün seri çıktısı dahil |
| Kurtarma ekranı | Geçti | 1440/390 px ekran görüntüleri incelendi; test edilen WCAG 2 A/AA ve 2.1 AA kurallarında axe bulgusu ve belge düzeyinde yatay taşma yok |
| Python dağıtım paketi | Geçti | Standart izole `python -m build`: sdist ve wheel; yeni firmware/programmer/probe modülleri dahil |
| Gerçek Arduino çıktılarının yeni ayrıştırıcıyla kontrolü | **İki uygulama ve tam bölüm boyuna doldurulmuş iki yedek kabul edildi** | Önceden derlenmiş iki örneğin gerçek partition tablosu, uygulama adresi/boyutu ve imaj kontrolü; fiziksel port açılmadı |

Üretim frontend dosyası `index-D7q0Op36.js`. Paket build'inin ilk `--no-isolation` denemesinde venv içinde setuptools bulunmadı; standart izole build gerekli build bağımlılıklarını ayrı ortama kurarak başarılı oldu. Bu bağımlılık eksikliği uygulama test hatası değildir. Yerel Markdown bağlantıları, Ruff ve diff biçimi de kontrol edildi.

Beş yeni gerçek süreç entegrasyonu şunları doğrular: geri okuma hatasından sonra önceki sürüme otomatik dönüş; koordinatör kapalıyken Agent'ın yerelde bitirip sonucu uzlaştırması; Agent öldürülüp yeniden başlayınca yedeğin korunması ve açık geri alma; otomatik geri alma hatasından sonra tekrar; farklı state diziniyle bilinen yedek kilidinin temizlenememesi ve özgün state geri geldiğinde kurtarma. Bu testlerde gerçek HTTP/WebSocket ve ayrı işletim sistemi süreçleri, **simüle flash** kullanılır. Her geri alma sonrasında yeni seri `status` yanıtı eski sürümü doğrular.

Eski tarayıcı test geçmişi korunarak journal geçişi denendi. Kaydedilmiş eski başarılar doğrulanmış gibi gösterilmiyor; yeni backup hash ve doğrulama durumları ayrı gösteriliyor. Güncel kurtarma ekranları `artifacts/browser/firmware-recovery-desktop.png` ve `firmware-recovery-mobile.png`; ayrıştırıcı kanıtı [firmware-recovery-parser.json](../artifacts/firmware-recovery-parser.json). 11 Ekim derlemesi bu turda tekrar yapılmadı; mevcut gerçek çıktılar yeni doğrulayıcıyla yeniden denetlendi.

**Doğrulanmayanlar:** fiziksel ESP32 flash/geri alma/boot sağlığı, gerçek USB/güç kesintisi, Linux systemd/fsync davranışı, Linux/ARM dağıtımı ve bootloader A/B OTA. POSIX dizin-fsync dalları hata enjeksiyonuyla sınandı; Windows testi Linux üzerinde çalıştırılmış kabul sayılmadı. Servis kapanış süresi yeni çok aşamalı işleme uygun artırıldı ancak Linux servisi başlatılmadı. Önceki rapordaki diğer fiziksel/harici kabul sınırları da sürüyor.

## 11 Ekim 2026 — önceki PDF denetimi

Tarih: **11 Ekim 2026**, Windows 11, Python 3.13.0, Node.js 22.17.0. PDF ile karşılaştırma ve ilk teslim `b87c50f` sonrası düzeltmelerin güncel sonuçlarıdır. Önceki 88 Python / 16 arayüz testi bu raporla güncellenmiştir; eski inceleme dosyalarındaki sayılar kendi ara kontrol noktalarına aittir.

**Yazılım kontrolleri geçti. Fiziksel ESP32, iki bilgisayar ve Linux ağ deneyleri tamamlanmış değildir.** PDF'nin 33 ayrı gereksinimi, uygulama karşılığı ve kalan doğrulamalar [PDF-COMPLIANCE.md](PDF-COMPLIANCE.md) tablosundadır.

## Çalıştırılan kontroller

| Kontrol | Sonuç | Kapsam |
| --- | --- | --- |
| `python -m pytest -q` | **118 geçti**, 58.15 saniye | Agent, sunucu, ölçüm/yük aracı, gerçek süreç/ağ ve TLS; başarısız veya atlanmış test yok |
| `python -m ruff check virtualdevice scripts tests` | Geçti | Python statik kontrolü |
| `frontend: npm test` | **42 geçti**, 5 dosya | Gecikmiş HTTP/ACK yarışları, mikrosaniyeli firmware sıralaması, izinler, telemetri, kurtarma ve React etkileşimleri |
| `frontend: npm run lint` | Geçti | ESLint |
| `frontend: npm run build` | Geçti | TypeScript ve Vite üretim derlemesi; `index-rSZ7FQ81.js` |
| `qa: npm test` | **4 geçti**, 26.2 saniye | Chromium, gerçek sunucu ve iki ayrı simülatör Agent süreci |
| Erişilebilirlik / yerleşim | Geçti | 1440 ve 390 px; axe WCAG 2 A/AA ve 2.1 AA etiketlerinde sıfır bulgu, belge düzeyinde yatay taşma yok |
| `python -m build` | Geçti | Kaynak dağıtımı ve Python wheel; yeni port kilidi modülü dahil |
| Özel test CA'sıyla HTTPS/WSS | Geçti | Gerçek Uvicorn + Agent + tarayıcı protokol istemcisi; güvenilmeyen CA reddi, Secure cookie, giriş, seri veri, kontrol ve çıkış |
| Yerel protokol yük deneyi | Geçti | 50/250/1000 kayıt/s, profil başına 5 saniye, 128 bayt/kayıt, iki eşzamanlı izleyici |
| Linux deney başlatıcısı | Sözdizimi geçti; **Linux çalışması doğrulanmadı** | Git Bash `bash -n`, yardım, gömülü Python ve Windows'ta işlem yapmadan ret |
| CI yapılandırması | YAML ve gömülü dışa aktarma Python sözdizimi geçti | GitHub'da çalıştırılmadı; Linux/Python, arayüz, tarayıcı, firmware ve ağ deneyi işleri tanımlı |
| ESP32 örnekleri | **İkisi de derlendi ve imaj doğrulaması geçti** | Arduino CLI 1.5.1, ESP32 core 3.3.12, klasik ESP32; fiziksel karta yazılmadı |

Python testleri bir upstream `StarletteDeprecationWarning` üretiyor: Starlette TestClient'ın httpx kullanımı ileride kaldırılacak. Tarayıcıdaki `NO_COLOR`/`FORCE_COLOR` uyarısı konsol renk ayarına ilişkin. Bunlar test hatası değildir.

İlk teslimde `docker compose config --quiet` örnek değerlerle geçti. Bu takipte Compose dosyası değişmedi. Docker Desktop Linux engine erişilemiyor; Compose çözümlemesi, çalışan konteyner kanıtı sayılmadı.

## Gerçek süreç ve ağ sınırları

Entegrasyon testleri ayrı Uvicorn ve Agent süreçleri başlatır; HTTP ve WebSocket sınırlarını gerçekten geçer. Testler tek Windows bilgisayarda loopback üzerinden çalışır. İki fiziksel bilgisayar deneyi değildir.

- İki Agent / dört simüle cihaz, canlı seri veri ve sayısal telemetri.
- İzleyici yazma reddi; iki operatör ve aynı hesabın iki giriş oturumu arasında tek kontrolcü kuralı.
- Kontrol devri, lease yenileme, eski epoch/istek/ACK reddi ve çıkışla oturum iptali.
- Agent ağ bağlantısı ve sunucu restart sırasında yerel okuma/tamponlama, replay ve deduplikasyon.
- Bozuk HTTP/WS girdileri, aşırı büyük dosya ve sayısal taşma reddi.
- Simüle firmware boyunca kilit, Agent'ın öldürülmesi, kalıcı unknown/karantina ve iş kimliğine bağlı kurtarma.
- Farklı state dizinlerindeki süreçlerin aynı port kilidinde çakışması; programlama boyunca kilidin korunması.
- Eksik journal'ın ortak port işaretçisini atlayamaması; POSIX cihaz kimliği yokken kurtarmanın reddi ve tekrar görünürken uzlaştırma.
- Programlayıcı süreç açılışındaki iptal yarışı ve dolan çıktı borusunun kapanışta kilitlenmemesi; zararsız gerçek alt süreçlerle doğrulandı.

TLS testi kendi test CA'sını geçici dizinde oluşturur ve yalnızca ilgili alt süreçlere tanıtır. İşletim sisteminin güven deposunu değiştirmez. Üretim yapılandırmasındaki gerçek parola girişi ve şifreli bağlantı doğrulandı; dış alan adı/Caddy kurulumu ayrıca bekliyor.

Tarayıcı testleri komut, log indirme/duraklatma, telemetri grafiği/aralığı, firmware yükleme/reset, filtreleme, gezinme, oturum çatışması, izleyici izinleri, 10 saniyelik lease yenilemesi ve gerçek WebSocket kapanışını kapsar. Mock API kullanılmaz. Mobil cihaz listesi kendi içinde yatay kaydırılır. Güncel ekran görüntüleri gözle incelendi: `artifacts/browser/desktop.png`, `mobile.png`, `operator-desktop.png`. Playwright raporu `qa/playwright-report/index.html`; bu üretilmiş dosyalar Git dışında tutulur.

## Bağımsız incelemeler

Bulgu, yeniden üretim ve düzeltme kanıtları: [sunucu](server-audit-followup.md), [Agent](agent-audit-followup.md), [arayüz](frontend-audit-followup.md), [bağımsız son inceleme](pdf-audit-independent-review.md). Son incelemenin eksik-journal işaretçisi, kayıp POSIX port kimliği ve mikrosaniyeli firmware sıralaması bulguları da düzeltildi; özgün yeniden üretimler tekrar çalıştırıldı. Bu inceleme kapsamında açık doğrulanmış bulgu kalmadı. Bu ifade, bütün olası hataların yokluğu iddiası değildir.

## Gerçek firmware derlemesi

Arduino CLI **1.5.1**, Espressif Arduino core **3.3.12**, hedef `esp32:esp32:esp32` ile iki kaynak gerçekten derlendi. CLI ve toolchain proje içindeki `tmp/` ve `.local/arduino/` dizinlerine kuruldu; donanıma erişilmedi.

| Örnek | Uygulama `.bin` boyutu | Agent'ın üretim imaj doğrulayıcısı |
| --- | --- | --- |
| `analog_sensor` — gerçek GPIO34 ADC okuması | 281376 bayt | Kabul etti |
| `sensor_lab` — sentetik sıcaklık/nem | 277536 bayt | Kabul etti |

Her örneğin gerçek derleme çıktısındaki bootloader ve merged imajı aynı doğrulayıcı tarafından reddedildi. Üretilen partition dosyasında app0 adresi `0x10000`, alanı 1310720 bayt olarak okundu; bu, fiziksel kartta önceden yüklü partition tablosunun aynı olduğunu kanıtlamaz. Kaynak/imaj SHA-256 değerleri, CLI sürümü, dosya yolları ve doğrulama sonuçları [firmware-build.json](../artifacts/firmware-build.json) içindedir. Derlenmiş dosyalar `.local/firmware/` altında; derleme günlükleri `tmp/firmware-analog-build.log` ve `tmp/firmware-sensor-build.log` içindedir. **Fiziksel flash/boot ve sensör doğruluğu denenmedi.**

## Ölçüm ve yük kanıtı

`python scripts/measure.py --demo --duration 10 --output artifacts/measurement-demo.json`

11 Ekim 2026 **02:34:11** Türkiye saati, aynı makinedeki simüle ESP32: 10.015 saniyede 13 benzersiz kayıt; **1.298 kayıt/s**, **52.921 veri baytı/s**. Varış anındaki kayıt yaşı p50 **1.251 ms**, p95 **2.039 ms**. Bu örnekte kesinti uygulanmadı; gözlenen sequence eksiği, tekrar ve saat kayması yok. Browser replay ile Agent tampon replay'i ayrı alanlarda tutuluyor; erişilememe aralıkları bağlantı algılama süresini de içeriyor.

`python scripts/benchmark.py --rates 50,250,1000 --seconds 5 --viewers 2 --payload-bytes 128 --output artifacts/load-benchmark.json`

11 Ekim 2026 **02:20:53** Türkiye saati; gerçek ayrı koordinatör süreci, sıkıştırmasız loopback WebSocket ve sentetik protokol kaynağı:

| Hedef kayıt/s | Gönderilen | Her izleyiciye ulaşan | Her izleyicide kayıp / tekrar |
| --- | --- | --- | --- |
| 50 | 250 | 250 | 0 / 0 |
| 250 | 1250 | 1250 | 0 / 0 |
| 1000 | 5000 | 5000 | 0 / 0 |

En yüksek bu sonlu profilde ikinci izleyicinin varış yaşı p95 değeri **2.456 ms**. Bu kaynak seri sürücüsünü ve fiziksel UART'ı kullanmaz. Sonuçlar **maksimum kapasite, fiziksel seri hız, gerçek kart veya Wi-Fi performansı değildir**. Farklı bilgisayarlardaki varış yaşı için senkron saat gerekir. Yerel sonuç JSON'ları `artifacts/` altındadır.

## Çalıştırılmayan kabul kontrolleri

- Fiziksel ESP32 USB keşfi, gerçek seri iletişim, GPIO34 sensör ölçümü, DTR/RTS reseti, firmware yazma ve yeniden açılma; mevcut bootloader/partition tablosunun flash adresiyle eşleşmesi.
- PDF'nin istediği erken iki bilgisayar + gerçek kart prototipi ve final donanım demosu. Simülasyon bu tarihsel/fiziksel adımların yerine sayılmadı.
- İki fiziksel Linux bilgisayar, Raspberry Pi/Jetson, seri izin/sürücüler ve USB/güç kesintileri.
- Native Linux `tc netem` gecikme/kayıp/outage profilleri. [Deney aracı ve yorumlama kılavuzu](NETWORK-EXPERIMENTS.md) hazır, Windows sözdizimi kontrolü Linux deney sonucu değildir.
- Docker imajını Linux engine üzerinde oluşturup çalıştırma; dış alan adı/Caddy dağıtımı; GitHub üzerinde CI çalışması.
- Uzun süreli kapasite ve manuel ekran okuyucu denetimi.

Bu maddeler PASS sayılmaz. Gerçek donanım prosedürü [HARDWARE-VALIDATION.md](HARDWARE-VALIDATION.md), ESP32 kaynakları/bağlantıları [örnek kılavuzunda](../examples/esp32/README.md), kurulum [DEPLOYMENT.md](DEPLOYMENT.md) içindedir. Sanal COM, ROS 2 ve ek kart programlayıcıları PDF'nin isteğe bağlı sonraki aşamaları olarak kapsam dışında kaldı.
