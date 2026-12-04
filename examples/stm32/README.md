# STM32 NUCLEO-F446RE seri iletişim örneği

[Hazır uygulama dosyası](serial_lab.nucleo-f446re.bin) ve [Arduino kaynağı](serial_lab/serial_lab.ino) birlikte verilir. Uygulama, kartın ST-LINK USB bağlantısındaki sanal COM portunu 115200 baud ile kullanır. Kart her saniye `{"uptime_ms":1000,"led":0}` biçiminde çalışma süresini ve yeşil LD2 LED’inin komutla ayarlanan durumunu gönderir. Ek sensör veya kablo gerekmez. Seri terminalde LF veya CRLF ile `ping` gönderildiğinde yanıt `pong` olur. `status` anlık değerleri verir. `led on` ve `led off` kart üzerindeki LD2’yi sürer.

NUCLEO-F446RE’nin varsayılan bağlantısında USART2, PA2/PA3 üzerinden ST-LINK sanal COM portuna çıkar. Firmware yükleme ve geri yükleme için Agent aynı kartın ST-LINK/SWD programlayıcısını kullanır. [ST kart kılavuzu](https://www.st.com/resource/en/user_manual/dm00105823-stm32-nucleo64-boards-mb1136-stmicroelectronics.pdf)

## Derleme

Aşağıdaki PowerShell komutlarını depo kökünde Arduino CLI 1.5.1 ile çalıştırın. Komutlar bir karta yazmadan STM32duino 2.8.1 ile uygulama dosyasını üretir.

```powershell
$stm32Index = 'https://raw.githubusercontent.com/stm32duino/BoardManagerFiles/main/package_stmicroelectronics_index.json'
arduino-cli core update-index --additional-urls $stm32Index
arduino-cli core install STMicroelectronics:stm32@2.8.1 --additional-urls $stm32Index
arduino-cli compile --fqbn STMicroelectronics:stm32:Nucleo_64:pnum=NUCLEO_F446RE --output-dir .local/firmware/nucleo-f446re examples/stm32/serial_lab
Copy-Item -LiteralPath .local/firmware/nucleo-f446re/serial_lab.ino.bin -Destination .local/firmware/nucleo-f446re/serial_lab.nucleo-f446re.bin
```

Depodaki hazır dosya 17.272 bayttır. SHA-256 değeri `a756bcabb2cffa810426eb5ad20222f691f5d67fa2c6e18d5248ebf6e890edfc` olan bu dosya, Agent’ın imaj doğrulamasından geçmiştir. Kartta açılış, seri haberleşme ve geri yükleme için fiziksel kabul testi beklenmektedir.

## VirtualDevice ile kullanma

**Kartlar** sayfasında **STM32 NUCLEO-F446RE** kartını seçip **Kontrolü al** düğmesine basın. **Yazılım** sekmesinde `serial_lab.nucleo-f446re.bin` dosyasını seçip **Karta yükle** düğmesine basın. Profil, tek uygulamaya ayrılmış 512 KiB dahili flash için derlenmiş, vektör tablosu `0x08000000` adresinde başlayan ham ARM ikili dosyasını kullanır. `.nucleo-f446re.bin` uzantısı yükleyenin hedef kart beyanıdır. Ham ikili dosyalar kesin kart kimliği taşımadığından dosyanın bu modele ait derlemeden gelmesi gerekir. Ayrı bir flash bootloader’ı veya veri bölgeleri kullanan kartlar bu profilin kapsamı dışındadır.

İlk kurulumda karta ST-LINK üzerinden yerel olarak geçerli bir uygulama yükleyin. VirtualDevice, sonraki güncellemede önceki içeriği okuyup doğrulayarak geri yükleme yedeği alır. [Donanım kabul adımları](../../docs/HARDWARE-VALIDATION.md)
