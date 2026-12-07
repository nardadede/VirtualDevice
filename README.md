# VirtualDevice

**Remote serial access, telemetry and firmware management.**

Farklı bilgisayarlara bağlı seri cihazları aynı web ekranında izleyebilir ve tek operatörle komut gönderebilirsiniz. Klasik ESP32, STM32 NUCLEO-F446RE, Arduino Uno R3, Uno R4 Minima ve Arduino Micro için firmware yükleme, flash'tan geri okuma ve bilgisayardaki yedekten geri alma yolları bulunur.

FastAPI + SQLite sunucu, Python/PySerial Agent ve React/TypeScript arayüz. Harici bulut hesabı gerektirmez. Çalıştırılmış testlerin kapsamı [doğrulama raporunda](docs/VERIFICATION.md) yer alır.

PDF'nin **33 maddelik karşılaştırması**, tamamlanan düzeltmeler ve fiziksel kabul bekleyenler: [PDF-COMPLIANCE.md](docs/PDF-COMPLIANCE.md).

## Hemen çalıştırma

**Windows:** `start-demo.cmd` dosyasına çift tıklayın. İlk kullanımda bağımlılıklar kurulur ve arayüz derlenir. Python **3.11+**, Node.js **22.13+** ve ilk kurulum için internet gerekir.

**Linux:** `bash scripts/start-demo.sh`

**http://127.0.0.1:8000** açıldığında komut göndermek için **Demoyu aç**, kartları izlemek ve deneylere gözlem notu eklemek için **İzleyici olarak aç** seçeneğini kullanın. İki bağımsız Agent işlemi dört sanal kart üretir. Arayüz bu bilgisayardaki sunucuya HTTP/WebSocket üzerinden bağlanır.

1. **Kartlar** sayfasında bir ESP32 seçin ve **Kontrolü al** düğmesine basın.
2. **Terminal** sekmesinde `ping`, `status` ve `led on` komutlarını **Gönder** düğmesiyle sırayla gönderin.
3. **Ölçümler** sekmesinden grafiği açın.
4. **Yazılım** sekmesinde `examples/firmware/sensor-demo.bin` dosyasını seçip **Karta yükle** düğmesine basın. Bu dosyayı yalnızca simülatör kabul eder.

Bu adımları raporlamak için ilk komuttan önce kartın **Deney** sekmesinde **Deneyi başlat** düğmesine basın. Sunucu, başka sekmeye geçseniz de o kartın komutlarını, seri çıktısını ve yazılım yükleme sonuçlarını kaydeder. Arkadaşınız aynı kartın **Deney** sekmesinden gördüklerini kendi hesabıyla ekleyebilir. **Deneyi bitir** ve ardından **Raporu indir** ile kaydı tek bir metin dosyası olarak alabilirsiniz. Tamamlanan deneylere aynı karttan tekrar erişebilirsiniz.

Kapatmak için başlatıcı terminalinde **Ctrl+C**. Başka port: `.venv\Scripts\python.exe scripts\demo.py --port 8765`.

## İşlevler

- Çok bilgisayarlı seri port keşfi, çevrimiçi/kullanım/çevrimdışı durumları.
- Eşzamanlı izleyiciler; **giriş oturumuna özel** tek operatör kilidi ve 30 saniyelik yenilenen kontrol süresi.
- Canlı terminal, komut sonlandırıcısı, duraklatma, temizleme ve log indirme.
- Seri JSON içindeki sayısal alanlar için grafik ve güncel değerler.
- Kullanıcı girişi, operatör/izleyici rolleri ve oturum iptali.
- Şirkete özel çalışma alanları, yönetici davetleri ve kart bazında erişim.
- Klasik ESP32, NUCLEO-F446RE, Uno R3, Uno R4 Minima ve Arduino Micro uygulamaları için kalıcı yedek, SHA-256 geri okuma ve kurtarma kilidi.
- Eski oturum/bağlantı komutlarının reddi; komutları otomatik tekrar etmeme.
- Heartbeat, yeniden bağlantı, sınırlı seri tamponu, kayıt kurtarma ve kayıp bildirimi.
- Bilgisayar ve kart bağlantı geçmişi, hata durumları ve mobil arayüz.
- Docker + Caddy HTTPS dağıtımı, kullanıcı CLI’ı, ağ ölçüm aracı ve testler.

### Kart ölçümleri

Kart programı seri porttan satır başına bir JSON nesnesi gönderdiğinde içindeki sayısal alanlar **Ölçümler** sekmesinde görünür. Sıcaklık ölçen programlarda `temperature_c` (°C), bağıl nem için `humidity_pct` (%), ivme için `accel_x_g`, `accel_y_g` ve `accel_z_g` (g) alanlarını kullanabilirsiniz. Mevcut `temperature` ve `humidity` alanları da tanınır. Kendi ölçüm alanlarınızı da sayısal olarak gönderebilirsiniz.

Bir ölçümün görünmesi için kartın programı o değeri göndermelidir. Kullanılabilir sensörleri kartın donanımı belirler. Sanal demo sıcaklık ve nem üretir.

[Makey Oz+ sensör örneği](examples/makey-oz-plus/README.md) kartın üzerindeki sensörün sıcaklığını ve üç eksendeki ivmeyi gönderir.

## Gerçek cihaz ve iki bilgisayar

Sunumda bir arkadaş kartı Agent ile bağlayabilir, diğerleri aynı kartı tarayıcıdan izleyebilir. Windows’ta `scripts/start-panel.ps1` ile paneli açın. İlk kullanımda **Şirket oluştur** ile yönetici hesabınızı açın. Yönetici **Bilgisayarlar → Ekip üyeleri** bölümünden davet bağlantısı oluşturabilir. İki ayrı ağdan kısa süreli demo için **Bilgisayarlar → Bağlantı ayarları** ekranında **Web panelini de paylaş** seçeneğiyle tüneli başlatın. Yeni kurulumda tünel için `cloudflared` ayrıca kurulur. [Sunum tüneli ve ekip hesapları](docs/DEPLOYMENT.md#bağlantı-ayarları-ve-sunum-tüneli).

**Kartlar → Kart bağlantı sihirbazı** ile kartın takılı olduğu bilgisayarı ve kartı seçin. Sihirbaz Agent’ın sunucuya bağlı olup olmadığını ve bildirdiği seri portu gösterir. Karttaki program `ping` komutuna `pong` yanıtı veriyorsa operatör **Kontrolü al → Ping gönder** ile seri iletişimi deneyebilir. Yanıt gelmezse kartın kullandığı komutu, seri hızı ve portu kontrol edin. Simülasyonda test, seçtiğiniz sanal kartla yapılır.

Bilgisayar listede görünmüyorsa **Bilgisayarım listede yok** seçeneğini kullanın. Kartın takılı olduğu bilgisayarda **USB aygıtlarını göster** düğmesi eşleştirmeden önce de çalışır. Kartı taktıktan sonra **Taramayı yenile** ile görülen COM portunu kontrol edin. Ağ veya eşleştirme hatalarını Agent penceresindeki **Günlüğü aç** düğmesiyle inceleyebilirsiniz. Komut satırından kurulumda aynı USB kontrolünü proje klasöründe şu komutla çalıştırabilirsiniz:

```powershell
.\.venv\Scripts\python.exe -m virtualdevice.agent.diagnose
```

Araç yerel seri portları listeler. Tanıdığı kartlarda Agent’a eklenecek profil seçeneğini gösterir. Aynı bilgisayardan sunucu erişimini de denemek için komuta `--server` ile çalışma alanınızın adresini verin. Yeni şirketler Agent’ı panelde üretilen bağlantı koduyla eşleştirir. Aşağıdaki elle anahtar tanımlama örneği **Mevcut çalışma alanı** içindir.

1. [Dağıtım kılavuzuyla](docs/DEPLOYMENT.md) HTTPS sunucusunu başlatın; demo kapalı kalsın.
2. Her Agent için farklı ID ve anahtar belirleyin.
3. Cihazın bağlı olduğu bilgisayarda Agent’ı çalıştırın:

```bash
export VD_AGENT_TOKEN='bu-agenta-ait-anahtar'
.venv/bin/python -m virtualdevice.agent \
  --server wss://devices.example.com --id workstation-01 --name "Workstation 01" \
  --token-env VD_AGENT_TOKEN --state-dir .local/workstation-01 \
  --ports /dev/ttyUSB0 --flash-port /dev/ttyUSB0 --flash-offset 0x10000
```

Windows’ta `export` yerine `$env:VD_AGENT_TOKEN='...'`, Python yolu olarak `.venv\Scripts\python.exe`, port olarak örneğin `COM3` kullanın.

İlk fiziksel hedef olarak **ESP32-DevKitC-32E (WROOM-32E, 4 MB)** seçildi; bu seçim donanımda test edilmişlik anlamına gelmez. [Kart uyumluluk tablosu ve ilk bağlantı adımları](docs/HARDWARE-VALIDATION.md) sürücü, ilk firmware ve Agent ayarlarını açıklar. Demo başlatıcısı yalnızca simülatör çalıştırır; gerçek kart takmak demoyu kendiliğinden donanım moduna geçirmez.

### Aynı Agent ile kart değiştirme

Agent komutuna `--auto-boards` eklediğinizde USB kimliği tanınan **Arduino Micro (Makey Oz+ dahil), Uno R3 ve Uno R4 Minima** kartları takıldıkça programlama profilleriyle görünür. Kart değiştirirken Agent’ı yeniden başlatmanız gerekmez. Micro’nun kaydı USB yuvasını, Uno R3 ve R4 Minima kayıtları USB seri numarasını izler.

Klasik ESP32 ve NUCLEO-F446RE için, kartın modelini doğrulayıp USB seri numarasını bir kez `--board` ile eşleştirin. Seri numaralarını kartın takılı olduğu bilgisayarda `python -m serial.tools.list_ports -v` ile bulun. Aşağıdaki örnekteki numaraları kendi kartlarınızın `SER=` değerleriyle değiştirin. `--board` ve `--auto-boards` birlikte kullanılabilir.

```text
--board esp32=ESP_USB_1234 --board nucleo-f446re=0670FF515153807567125137 --board uno-r3=UNO_USB_1234 --board uno-r4-minima=0123456789ABCDEF0123456789ABCDEF
```

Arduino Micro’yu elle kaydetmek için tanı aracının gösterdiği `--board micro=location:…` seçeneğini kullanın. Tanımlanmamış kartlar uygun seri arayüz ve kart yazılımıyla terminal ve telemetri kullanabilir. Benzersiz seri numarası sunmayan klasik ESP32 kartı için ayrı bir tek portlu `--flash-port` kurulumu kullanılabilir.

| Hedef | Web arayüzüne verilecek dosya | Kurulum |
| --- | --- | --- |
| Klasik ESP32 | Desteklenen uygulama bölümüne sığan ESP32 uygulama `.bin` dosyası | [ESP32 ilk kurulumu ve bölüm düzeni](examples/esp32/README.md) |
| Arduino Uno R3 (ATmega328P) | Arduino IDE'de **Export Compiled Binary** ile üretilen uygulama `.ino.hex` dosyası | [Uno R3 örneği ve kurulum](examples/arduino-uno/README.md). Benzersiz USB seri numarası ve desteklenen stok Optiboot gerekir. Agent uygulama için ayrılmış 32.256 baytı kullanır. |
| Arduino Uno R4 Minima (RA4M1) | `0x4000` için derlenmiş, en çok 240 KiB boyutunda `*.uno-r4-minima.bin` | [Hazır demo, sürücü ve kurulum](examples/arduino-uno-r4-minima/README.md). Mikrodenetleyicinin 32 haneli USB seri numarasıyla kaydedilir. |
| Arduino Micro (ATmega32U4) | Arduino Micro için derlenmiş `*.micro.ino.hex` uygulaması | [Hazır yazılım ve Micro kurulumu](examples/arduino-micro/README.md). Stok Caterina ve kayıtlı USB yuvası kullanılır. |
| STM32 NUCLEO-F446RE | `0x08000000` için derlenen, en çok 512 KiB boyutunda `*.nucleo-f446re.bin` | [STM32 örneği ve derleme](examples/stm32/README.md). Kart üzerindeki ST-LINK/V2-1 ve kart betikleriyle OpenOCD 0.12 gerekir. Agent, OpenOCD'yi PATH'te veya kendi sanal ortamındaki `opt/openocd/bin` klasöründe bulur. Profil dahili flash'ın tamamını tek uygulamaya ayırır. |

Her profilde kart ve eski uygulama yazmadan önce kontrol edilir. ESP32'de bölüm tablosunun belirttiği uygulama bölümü, NUCLEO-F446RE'de 512 KiB dahili flash, Uno R3'te 32.256 bayt, Uno R4 Minima'da 240 KiB ve Micro'da 28.672 bayt uygulama alanı yedeklenir. Agent yeni imajı flash'tan geri okuyup SHA-256 ile karşılaştırır. Hata halinde doğrulanmış yedeği geri yüklemeyi dener. Ağ kopsa da başlamış yerel işlem devam eder. USB, güç veya Agent kesintisinden sonra gerekirse **Yedeği geri yükle** ile kurtarma yapılır. [Firmware kurtarma kılavuzu](docs/FIRMWARE-RECOVERY.md).

[Donanım kabul prosedürü](docs/HARDWARE-VALIDATION.md), fiziksel kart, iki bilgisayar, reset ve firmware sonucunu ayrı ayrı doğrular. Fiziksel kart olmadan bunlar geçmiş sayılmaz.

[ESP32 örneklerinde](examples/esp32/README.md) sentetik gösterime ek olarak gerçek GPIO34 analog sensör/LDR okuyucusu, kablolama ve sabit core sürümüyle derleme komutları bulunur.

İzole yerel yük deneyi: `.venv\Scripts\python.exe scripts/benchmark.py`. İki izleyiciyle gönderilen/teslim edilen/kayıp kayıtları ölçer; fiziksel UART kapasitesi iddia etmez. Linux'ta gerçek `tc netem` deneyi: [ağ deneyleri kılavuzu](docs/NETWORK-EXPERIMENTS.md).

## Geliştirme ve test

```powershell
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m ruff check virtualdevice scripts tests
cd frontend
npm run lint
npm test
npm run build
```

Tarayıcı testleri (önce Python kurulumu ve frontend derlemesi):

```bash
cd qa
npm ci
npx playwright install chromium
npm test
```

Vite geliştirme: sunucuyu 8000 portunda başlatın; `frontend` içinde `npm run dev`. Sunucuda `VD_ALLOWED_ORIGINS` listesine `http://127.0.0.1:5173` ekleyin.

Sürümler `uv.lock`, Python requirements kilitleri ve npm package-lock dosyalarıyla sabitlenmiştir. Güncelleme sonrası testler yeniden çalıştırılmalıdır.

| Yol | İşlev |
| --- | --- |
| `virtualdevice/server/` | Yetkilendirme, kullanıcılar, koordinasyon, API, SQLite |
| `virtualdevice/agent/` | Seri sürücüsü, simülatör, yeniden bağlantı, firmware |
| `frontend/` | React konsolu |
| `tests/`, `qa/` | Python ve Chromium kabul testleri |
| `scripts/demo.py` | Yerel sunucu ve iki Agent başlatıcısı |
| `scripts/measure.py` | Kayıt hızı, mesaj yaşı ve yeniden bağlantı ölçümü |
| `deploy/`, `compose.yaml` | HTTPS ve Linux servis yapılandırması |
| `examples/` | Simülatör imajı, ESP32 Arduino kaynağı |
| `docs/PROTOCOL.md` | API ve iletişim sözleşmesi |

## Çalışma sınırları

Demo bilgileri `.local/` altında tutulur; Git’e eklenmez. Seri geçmişi sunucu ve Agent’ta cihaz başına **2000 kayıt**, arayüzde son **1000 kayıt** ile sınırlıdır. Agent kapanınca RAM’deki seri tamponu kaybolur. Firmware günlüğü diskte korunur.

**Tek sunucu işlemi/worker** kullanın; çok worker’lı koordinasyon desteklenmez. Donanımın reset devresi, sürücüsü ve flash yerleşimi karta bağlıdır. Ağ kesintisinde başlamış programlama devam edebilir; belirsiz sonuç kurtarma kilidiyle gösterilir.

Sanal COM, ROS 2 ve ek programlama araçları önerideki isteğe bağlı sonraki aşamalardır.
