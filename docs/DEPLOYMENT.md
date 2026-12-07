# Kurulum ve dağıtım

## Yerel demo

`scripts/demo.py` yalnızca `127.0.0.1` üzerinde dinler. Ayrı rastgele Agent anahtarlarını `.local/demo-config.json` dosyasına kaydeder. Anahtarlar komut satırına/loglara yazılmaz. `.local/` paylaşılmamalıdır.

İlk kurulum veya güncelleme: Windows’ta `powershell -ExecutionPolicy Bypass -File scripts/setup.ps1`; Linux’ta `bash scripts/setup.sh`. Python 3.11+, Node 22.13+ gerekir. Sadece venv/derleme klasörünün mevcut olması güncel olduğu anlamına gelmez.

## HTTPS sunucu

Docker Engine, Compose, sunucuya yönelen alan adı ve 80/443 erişimi gerekir. Bu adımlar harici dağıtım yapar; yerel başlatıcı bunları otomatik çalıştırmaz.

1. `.env.example` dosyasını `.env` olarak kopyalayın.
2. `VD_DOMAIN` değerini belirleyin. Var olan tek çalışma alanını taşırken `VD_ADMIN_EMAIL` değerini eski yönetici hesabıyla eşleştirin. Yeni şirketler yönetici hesaplarını siteden açar. Eski çalışma alanına elle bağlanacak Agent’lar için `VD_AGENT_KEYS` alanında her Agent’a ayrı anahtar verilebilir. Anahtarı aşağıdaki komutla üretebilirsiniz.

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

3. Depo kökünde `docker compose up --build -d`.
4. Siteyi açıp **Şirket oluştur** ile bir çalışma alanı açın veya şirket kodunuzu girin. Demo bu dağıtımda kapalıdır.

Caddy HTTPS ve WebSocket bağlantılarını iletir. `database` biriminde mevcut çalışma alanının veritabanı, şirket dizini ve şirket başına ayrı SQLite dosyası saklanır. Backend portuna güvenilir proxy erişir. Sunucuyu **tek worker** çalıştırın. Sunucu ve Agent saatlerini NTP ile eşitleyin.

## Kullanıcı yönetimi

Ana sayfadaki **Şirket oluştur** formu yeni bir çalışma alanı ve ilk yönetici hesabını açar. Her şirketin kendi çalışma alanı adresi, üye listesi, kartları ve Agent bağlantıları vardır. Eski panelden gelen hesap ve kayıtlar **Mevcut çalışma alanı** üzerinden erişilebilir.

Yönetici **Bilgisayarlar → Ekip üyeleri** üzerinden ad, e-posta ve rol girerek üye ekler. Panelin verdiği tek kullanımlık daveti üyeye iletir. Davet 24 saat içinde açılır ve üye parolasını kendisi belirler. Daveti bekleyen üye için yönetici yeni bağlantı üretebilir. Yönetici rollerini sonradan değiştirebilir. Rol değişince ilgili üyenin mevcut oturumları sona erer.

Yeni üyelere kart erişimi başlangıçta kapalıdır. Yönetici **Bilgisayarlar → Kart erişimi** üzerinden **İzleme** veya **Kontrol** izni verir. Kontrol için Operatör rolü gerekir. İzleyiciler yetkili oldukları kartları ve raporları görebilir, sürmekte olan deneye gözlem ekleyebilir. Yerel demoda hazır hesaplar kullanılır.

Sunucuda CLI ile mevcut çalışma alanını yönetmek için ilgili SQLite dosyası seçilebilir.

```bash
export VD_DATABASE='.local/server.sqlite3'
export VD_NEW_PASSWORD='uzun-benzersiz-parola'
.venv/bin/python -m virtualdevice.server.users create \
  --email viewer@example.com --name "Device Viewer" --role viewer \
  --password-env VD_NEW_PASSWORD
.venv/bin/python -m virtualdevice.server.users list
.venv/bin/python -m virtualdevice.server.users disable --email viewer@example.com
```

Docker’da `docker compose exec server python -m virtualdevice.server.users ...` kullanın; `--password-env` verilmezse CLI gizli parola girişi ister. Başlangıç ortam değişkeni değişince mevcut kullanıcının parolası otomatik değişmez. Hesap kapatma aktif oturumları iptal eder.

## Gerçek Agent

### Windows kurulum dosyası ve panelden eşleştirme

1. **Bilgisayarlar → Bilgisayar bağla → Windows için Agent’ı indir** yoluyla kurulum dosyasını kartın takılı olduğu bilgisayara indirin.
2. Kurulumu açın. Agent penceresinde panelin HTTPS adresini ve bilgisayar adını girin. Operatör hesabıyla açtığınız **Bilgisayar bağla** bölümünde bir bağlantı kodu oluşturun. Beş dakika içinde kodu Agent’a yapıştırıp **Eşleştir ve bağlan** düğmesine basın.
3. Bilgisayar panelde çevrimiçi göründüğünde USB kartını takın. Agent desteklenen kart profillerini otomatik tanır. Agent sonraki açılışta kayıtlı bağlantıyla yeniden bağlanır. Kartı panelden kullanırken Agent uygulamasını açık tutun.

Kurulum paketi Windows 10 ve üzeri x64 sistemler içindir. Kaynak koddan kurulumda paketi `uv` ve Inno Setup 6.7.3 yüklü bir Windows bilgisayarda `powershell -ExecutionPolicy Bypass -File scripts/build-agent-windows.ps1` ile üretin. Betik doğrulanmış Python 3.14.10 çalışma zamanını ve sabitlenmiş paketleme bağımlılıklarını ayrı bir derleme ortamında kullanır. Panelin indireceği paket `dist/windows/VirtualDevice-Agent-Setup.exe` konumunda oluşur. Docker Compose bu klasörü sunucuya salt okunur bağlar. Başka bir kurulumda sunucudaki dosyanın yolunu `VD_AGENT_INSTALLER` ile belirleyebilirsiniz. Yerel denemede Agent ve panel aynı bilgisayardaysa çalışma alanının `http://127.0.0.1` ile başlayan adresini kullanabilirsiniz.

Kurulan uygulamanın `THIRD-PARTY-NOTICES.txt` dosyası Windows paketindeki bileşenleri, kurulumla gelen lisans metinlerini ve libusb kaynak arşivlerini listeler. Windows paketi Arduino kartlarının programlanmasını ve genel seri bağlantıyı destekler. ESP32 programlama için aşağıdaki komut satırı kurulumunu kullanın.

Yönetici **Bilgisayarlar** ekranından bir eşleştirmeyi kaldırabilir. İşlem açık Agent bağlantısını keser ve kayıtlı anahtarı iptal eder. Sonuçlanmamış yazılım işlemi veya kurtarma kilidi varsa normal kaldırma bekler.

Bir Agent anahtarının ele geçirildiğinden şüpheleniyorsanız **Acil iptal** işlemi anahtarı beklemeden iptal eder. Başlamış yazılım işlemi Agent tarafında sürebilir. Sunucu sonucu belirsiz işi ve kurtarma bilgilerini korur. Kartın ve yerel yedeğin durumu doğrulanana kadar aynı kartı tekrar programlamayın. Bilgisayarı yeniden bağlamak için yeni bir kodla eşleştirin. Sunucuya `VD_AGENT_KEYS` ile tanımlanan Agent anahtarları sunucu yapılandırmasından yönetilir.

Sunucu, çevrimdışı kayıtlar dahil Agent başına 128 ve çalışma alanı başına toplam 1024 kart saklar. Sınırı aşacak yeni kart içeren bir envanter bildirimi gelirse sunucu bildirimi reddeder ve Agent bağlantısını kapatır. Agent daha önce kaydedilmiş kartları yeniden bildirebilir. Kart, işlem geçmişi ve kurtarma kayıtları korunur.

**Bağlantı sihirbazı** bilgisayardan haber gelmediğinde, kart görülmediğinde ve seri port açılamadığında farklı adımlar gösterir. Güncel Agent, işletim sisteminin bildirdiği port meşgul veya erişim engeli durumlarını iletir. **PING testi** kart yazılımının yanıt verip vermediğini ayrıca kontrol eder.

### Bağlantı ayarları ve sunum tüneli

Yönetici **Bilgisayarlar → Bağlantı ayarları** ekranında Agent heartbeat aralığını ve çevrimdışı zaman aşımını değiştirebilir. Varsayılan değerler 10 ve 30 saniyedir. Aralık 5–30, zaman aşımı 30–180 saniye ve aralığın en az üç katı olabilir. Ayarlar veritabanında saklanır. Güncel Agent ayarı bir sonraki heartbeat yanıtında veya yeniden bağlandığında alır. Önceki Agent sürümleri 10 saniyelik gönderim aralığını kullanmaya devam eder.

Parola korumalı yerel panelde yönetici aynı ekrandan 5–120 dakikalık **Geçici Agent tüneli** başlatabilir. İlk kullanımda sunucunun çalıştığı bilgisayara `cloudflared` kurun. Sunucu aracı sistem `PATH` değişkeninde, Windows’ta `.local/sunum-tools/cloudflared.exe` konumunda veya `VD_CLOUDFLARED` ile belirtilen dosyada arar. Kurulumdan sonra tüneli panelden başlatabilirsiniz. [Cloudflare indirme sayfası](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/).

Windows’ta depo kökünden `powershell -ExecutionPolicy Bypass -File scripts/start-panel.ps1` ile `http://127.0.0.1:8010` adresinde paneli açın. Yeni kurulumda **Şirket oluştur** üzerinden yönetici e-postasını ve parolasını seçin. Sonraki girişlerde çalışma alanı adresini veya şirket kodunu kullanabilirsiniz.

**Geçici Agent tüneli** bölümünde **Web panelini de paylaş** seçiliyse **Tüneli başlat** aynı HTTPS çalışma alanı adresini hem panel hem Agent için açar. **Bağlantı kodu oluştur** ile aldığınız kodu ve **Agent adresi**ni kartın takılı olduğu bilgisayardaki Windows Agent’a girin. Uzaktaki üyeye tünel açıldıktan sonra **Ekip üyeleri** ekranında üretilen davet bağlantısını gönderin. Yönetici ilgili karta **İzleme** yetkisi verince kart izleyicinin **Kartlar** ekranına gelir. Tüneli sunucunun yerel yönetici panelinden başlatıp durdurabilirsiniz.

**Süreyi uzat** ile kalan süreyi toplam 120 dakikaya kadar çıkarabilirsiniz. Uzatmada adres ve bağlantılar korunur. Tünel kapandığında o adresteki Agent ve tarayıcı bağlantıları kesilir. Yeni bir tünelde Agent’ı yeni adres ve yeni kodla eşleştirin.

**İşlem geçmişi → Bağlantılar** kartın algılanmasını, kaybolmasını ve seri port durumundaki değişiklikleri kaydeder. Kart, bilgisayar, olay anındaki port ve saat kayıtta görünür. Bilgisayarın bağlantısı kesildiğinde ayrı bir bilgisayar olayı yazılır. Kart olayları kullanıcının kart erişimine göre gösterilir.

### Komut satırından Agent

Cihazın bağlı olduğu bilgisayarda Python, uygun USB/seri sürücüsü ve seri erişim izni gerekir. Agent dışarı yönlü WSS kullanır; gelen port açılmaz. Yalnızca Python kısmının kurulumu:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip install --no-deps -e .
export VD_AGENT_TOKEN='bu-agenta-ait-anahtar'
.venv/bin/python -m virtualdevice.agent --server wss://devices.example.com \
  --id workstation-01 --name "Workstation 01" --token-env VD_AGENT_TOKEN \
  --state-dir .local/workstation-01 --ports /dev/ttyUSB0
```

Arduino Micro, Uno R3 ve Uno R4 Minima’yı USB kimliğinden tanımak için Agent’ı `--auto-boards` seçeneğiyle başlatın. Klasik ESP32 ve NUCLEO-F446RE için kart başına bir kez `--board PROFİL=USB_SERİ_NUMARASI` verin. Örnek komut seçenekleri ve dosya biçimleri [çoklu kart kurulumunda](../README.md#aynı-agent-ile-kart-değiştirme) bulunur. R4 Minima için [kart paketi, USB sürücüsü ve örnek uygulamayı](../examples/arduino-uno-r4-minima/README.md) kurun. Agent normal seri oturumunda 115200 baud kullanabilir. DFU işlemleri PyUSB ve libusb üzerinden yürür. Uno R3 için Agent, kartın seri bağlantısı üzerinden stok Optiboot ile doğrudan haberleşir. Nucleo'nun ST-LINK USB arayüzüne erişim izni ve kart betiklerini içeren OpenOCD 0.12 gerekir. Agent önce kendi işleminin PATH'ine bakar. Alternatif olarak işletim sisteminize uygun OpenOCD paketini betikleri ve kütüphaneleriyle birlikte Agent'ın sanal ortamındaki `opt/openocd` klasörüne yerleştirin. Çalıştırılabilir dosya paketin `bin` klasöründe olmalıdır.

Arduino Micro’yu elle kaydetmek için kartın takılı olduğu bilgisayarda `python -m virtualdevice.agent.diagnose` çalıştırın. Verdiği `--board micro=location:…` seçeneğini Agent komutuna ekleyin. Bu profil Micro’nun uygulama ve yükleyici portlarını aynı fiziksel USB yuvasından takip eder. [Arduino Micro kurulumu](../examples/arduino-micro/README.md)

Tek portlu klasik ESP32 kurulumlarında eski `--flash-port /dev/ttyUSB0 --flash-offset 0x10000` seçeneği de kullanılabilir. Seri numarasıyla tanımlama ve bu sabit port yöntemi ayrı Agent yapılandırmalarıdır. `--ports` keşfi belirtilen yollara sınırlar. Kartın değişen COM numarasıyla da bulunmasını istiyorsanız eski COM numarasına sabitlemeyin. Linux kararlı `/dev/serial/by-id/...` yolları da kullanılabilir.

Her Agent’ın ID, anahtar ve state dizini ayrı olmalıdır. Aynı kimlikte eşzamanlı ikinci bağlantı reddedilir. `deploy/virtualdevice-agent.service` örneğini sisteminize göre uyarlayın: servis kullanıcısı, seri erişim grubu, `/opt/virtualdevice` ve yazılabilir `/var/lib/virtualdevice-agent` gerekir. `/etc/virtualdevice/agent.env` sadece servis hesabı/root tarafından okunabilir olmalı:

```dotenv
VD_SERVER=wss://devices.example.com
VD_AGENT_ID=workstation-01
VD_AGENT_TOKEN=YOUR_RANDOM_KEY
```

Agent'lar aynı fiziksel port için state dizininden bağımsız bir işletim sistemi kilidi paylaşır. Linux'ta `/run/lock/virtualdevice`, Windows'ta `%PROGRAMDATA%\VirtualDevice\serial-locks` kullanılır. Agent hesabının bu ortak dizine yazabilmesi gerekir; erişim hatası durumunda port açılmaz. Aynı portu kullanan Agent'ları aynı servis hesabıyla çalıştırın. Başka hesap/gruplar gerekiyorsa ortak dizinin izinlerini bilinçli ayarlayın.

Linux servis kurulumunda `deploy/virtualdevice-tmpfiles.conf` dosyasını `/etc/tmpfiles.d/virtualdevice.conf` olarak kurup `sudo systemd-tmpfiles --create /etc/tmpfiles.d/virtualdevice.conf` çalıştırın. Örnekteki `virtualdevice` kullanıcısını ve `dialout` grubunu önceden oluşturun/sisteminize uyarlayın. Birden fazla servis aynı kilit dizinini kullanmalıdır; ayrı özel dizin vermeyin. `PrivateTmp=true` bu `/run/lock` dizinini ayırmaz. Bu uygulama kilidi üçüncü taraf seri terminal/programlayıcıların katıldığı evrensel bir protokol değildir; diğer yerel programları kapalı tutun.

Programlama sırasında süreç ölürse ortak port işaretçisi de korunur. Böylece farklı bir state diziniyle başlatmak belirsiz programlamanın kilidini atlatmaz. Normal kurtarma tam iş kimliğiyle yapılır; ortak işaretçi dosyasını gelişigüzel silmeyin.

Linux'ta USB çıkarılmışken fiziksel port kimliği doğrulanamaz; bu durumda elle kurtarma reddedilir. Önce aynı kartı yeniden bağlayıp portun tekrar görünmesini sağlayın, ardından programlayıcının durduğunu doğrulayarak kurtarın.

## Kesinti ve kurtarma

- Tarayıcı kopunca Agent seri okumayı sürdürür; eldeki kayıtlar sıra numarasıyla alınır. Taşan tampon/Agent restart görünür kayıp üretir.
- Agent ağ bağlantısı kesilince kontrol iptal edilir. Komutlar yeniden gönderilmez.
- Başlamış flash ağdan bağımsız sürer; bölüm yedeği ve iş aşamaları yerel diskte tutulur. Yazılan içerik geri okunup doğrulanır; hata halinde eski bölüm geri yüklenip doğrulanır. Sonuç tekrar bağlantıda bildirilir.
- Sonuç bilinmiyorsa kart kurtarma kilidinde kalır. Normal çözüm Agent’ın yeniden bağlanmasıdır.
- Agent programlama sırasında zorla öldürüldüyse esptool alt işlemi hayatta kalmış olabilir. Yeni Agent sonucu `unknown` tutar ve portu açmaz. Agent bilgisayarında hiçbir programlayıcı/esptool işlemi çalışmadığını ve kartın boşta olduğunu doğrulamadan kurtarma onayı vermeyin. Bu zorunlu karantina normal ağ kopmasından farklıdır.
- Yedeği olan belirsiz işte **Yedeği geri yükle** kullanılır. Aynı kart yeniden bağlı, programlayıcı durmuş ve donanım boşta olmalıdır. Onay yalnızca güncel işe aittir; başarısız denemede tekrar doğrulamak gerekir. Geri yükleme de flash'tan okunarak kontrol edilir. Başarılı geri alma, istenen güncellemeyi başarılı yapmaz; güncelleme `failed` olarak kalır.
- Yedek bilgisi olan işin kilidi **Kurtarma kilidini kaldır** düğmesiyle temizlenemez. Agent state dizinini değiştirmek/kaybetmek kurtarma verisini geri getirmez; özgün dizin/yedek geri bulunmalıdır. Yedek kanıtı olmayan eski işlerde açık boşta çözümlemesi kullanılabilir; bu eski firmware'in geri yüklendiği veya önceki programlamanın başarılı olduğu anlamına gelmez.

Agent state dizinindeki firmware yedeklerini ve günlüğü birlikte koruyun; belirsiz bir iş varken silmeyin veya başka state diziniyle çalıştırmayın. Yedek yerel uygulama baytlarını içerir ve Agent hesabıyla sınırlı tutulmalıdır. Desteklenen ESP32 bölümleri, yedek doğrulaması ve USB/güç sınırı [firmware kurtarma kılavuzundadır](FIRMWARE-RECOVERY.md).

Normal servis kapanışı etkin işlemin bitmesini bekler. Her programlayıcı çağrısının zaman aşımı 180 saniyedir; yedek, kimlik kontrolleri, yazma, okuma ve olası geri alma ayrı çağrılar kullanır. `systemd` örneğindeki `TimeoutStopSec=3300` bu toplam için kapanış payıdır; normal işlem süresi tahmini veya işletim sistemi/disk beklemelerini de kapsayan kesin süre garantisi değildir. Zorla kapatma halinde sonraki açılış kurtarma kilidiyle başlar. Bu servis yapılandırması henüz Linux üzerinde çalıştırılmadı.

Yedekleme için sunucuyu durdurun veya SQLite backup API’sini kullanın. Aktif SQLite dosyasını WAL dosyalarını dikkate almadan kopyalamak tutarlı yedek garantisi vermez. Başlatıcı geçmişi silmez.

## Referanslar

[FastAPI WebSockets](https://fastapi.tiangolo.com/advanced/websockets/), [PySerial API](https://pyserial.readthedocs.io/en/latest/pyserial_api.html), [esptool komutları](https://docs.espressif.com/projects/esptool/en/latest/esp32/esptool/basic-commands.html).
