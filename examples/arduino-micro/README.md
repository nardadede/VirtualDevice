# Arduino Micro ile bağlantı ve yükleme

Bu örnek, ATmega32U4 işlemcili **Arduino Micro** ve kartın stok Caterina yükleyicisi içindir. [Hazır 1.1.0 uygulamasını](micro_lab-1.1.0.micro.ino.hex) kullanabilir veya [Arduino kaynağını](micro_lab/micro_lab.ino) düzenleyebilirsiniz. [Arduino Micro kart kılavuzu](https://docs.arduino.cc/hardware/micro/)

## Kartı panele bağlama

1. Micro’yu veri taşıyan bir USB kablosuyla Agent’ın çalışacağı bilgisayara takın. Arduino IDE’de açık bir seri monitör varsa kapatın.
2. [Gerçek Agent’ı](../../README.md#aynı-agent-ile-kart-değiştirme) `--auto-boards` seçeneğiyle başlatın. Micro, yükleme sırasında farklı bir COM numarası alabilir. Kayıt kartın takılı olduğu USB yuvasını izler. Agent’ın port listesini tek bir COM ile sınırlamayın. USB bağlantısını incelemek veya kartı elle tanıtmak için Windows’ta proje klasöründe aşağıdaki tanı komutunu çalıştırın. Elle tanıtmak için çıktıda görünen `--board micro=location:…` seçeneğini kullanın.

   ```powershell
   .\.venv\Scripts\python.exe -m virtualdevice.agent.diagnose
   ```

3. Panelde **Kartlar → Arduino Micro → Kontrolü al → Yazılım** yolunu açın. Hazır `micro_lab-1.1.0.micro.ino.hex` dosyasını seçip **Karta yükle** düğmesine basın. Yükleme için kartta çalışan bir USB seri uygulaması ve yedeklenebilen geçerli bir önceki uygulama bulunmalıdır. Boş kartın ilk kurulumunda örneği Arduino IDE ile yükleyebilirsiniz.
4. Kart tekrar çevrimiçi olduğunda **Kart bağlantı sihirbazı** üzerinden **Ping gönder** düğmesine basın. Bu örnek `pong` yanıtı verir. Terminalde `version` komutu `1.1.0` döndürür. `led on` ve `led off` D13’ü, `led5 on` ve `led5 off` D5’i kontrol eder. D5 ilk `led5` komutuyla çıkış olur. `status` komutu çalışma süresini ve iki pinin durumunu `led` ve `led5` alanlarında verir. Örnek bu değerleri saniyede bir de gönderir.

## Kendi yazılımınızı derleme

Arduino IDE’de **Arduino AVR Boards → Arduino Micro** kartını seçin ve **Sketch → Export Compiled Binary** komutunu çalıştırın. Dışa aktarılan uygulama dosyası `micro_lab.ino.hex` olur. Dosyayı yüklemeden önce adını `.micro.ino.hex` ile bitecek şekilde değiştirin. Kart seçimi derleme sırasında yapılır. VirtualDevice biçimi, adresleri ve sağlama toplamlarını denetler. `with_bootloader` içeren çıktı yüklemeye uygun değildir.

Depodaki örneği proje kökünde şu komutlarla derleyebilirsiniz.

```powershell
arduino-cli core install arduino:avr@1.8.6
arduino-cli compile --fqbn arduino:avr:micro --output-dir .local/firmware/micro examples/arduino-micro/micro_lab
Copy-Item .local/firmware/micro/micro_lab.ino.hex .local/firmware/micro/micro_lab-1.1.0.micro.ino.hex
```

## Eski yazılımı geri alma

Agent, yazmadan önce 28.672 baytlık uygulama alanını bilgisayara yedekler. Yüklemenin ardından baytları karttan geri okur. Doğrulama başarısız olur ve aynı yükleme bağlantısı sürerse eski uygulamayı geri yüklemeyi dener.

USB bağlantısı koparsa kartın yanındaki kişi **aynı fiziksel Micro’yu aynı USB yuvasına** takmalıdır. Aynı modelde başka bir Micro o yuvaya takılırsa yazılım ikisini ayırt edemez. Programlama durduğunda panelde **Yazılım → Yedeği geri yükle** adımlarını izleyin. Uygulama portu dönmezse stok yükleyiciyi açmak için RESET’e bir kez basıp kurtarmayı başlatın. Sonucu panelden ve eski uygulamanın seri yanıtından kontrol edin. [Kurtarma kılavuzu](../../docs/FIRMWARE-RECOVERY.md)
