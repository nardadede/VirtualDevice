# Firmware rollback incelemesi — 19 Ekim 2026

İnceleme kapsamı: Agent'ın kalıcı yedek/yazma/geri okuma/geri alma akışı, sunucunun iş ve yetki geçişleri, arayüzün durum ve onay davranışı. Tasarım [spesifikasyonda](superpowers/specs/2026-10-19-firmware-rollback-design.md), çalıştırılmış nihai kontroller [doğrulama raporundadır](VERIFICATION.md).

## Doğrulanan ve giderilen bulgular

1. **Eski journal uyumluluğu:** geçmişte başarılı işlerin yeni alanlara varsayılan `integrity=pending` ile geçirilmesi, yeni sunucunun hello mesajını reddetmesine yol açtı. Gerçek Chromium testinde tekrarlandı. Legacy kökeni kalıcı tutuluyor; eski kayıtlar bu dört alan olmadan iletiliyor ve doğrulama yapılmış gibi gösterilmiyor. Aynı test geçmişi silinmeden yeniden bağlanıp geri alma tamamlandı.
2. **Eksik raporla kilit açılması:** yedeği olan unknown işe yalnızca `integrity=failed` eklenmiş terminal rapor, eski kontrolü aşıp kilidi kaldırıyordu. Bağımsız inceleme gerçek Coordinator nesnesiyle tekrarladı. Terminal geçişi için eksiksiz metadata ve eşleşen, null olmayan yedek hash'i zorunlu kılındı.
3. **İki aşamalı durum düşürme:** eksik bir rapor yedeği `none/unavailable` yapıp ardından eski biçimli terminal raporla kilidi açabiliyordu. Dört anahtarı bulunan ama hash'i null olan varyant da bağımsız yeniden incelemede yakalandı. Tek `complete_backup_evidence` koşulu hem yedek durumunun düşürülmesini hem terminal geçişini koruyor. Orijinal tekrarların normal rapor ve hello yollarında **6/6'sı kilidi korudu**; ilgili seçilmiş 43 regresyon/kontrol testi geçti. Seçilmeyen 43 test bu dar kontrolün başarısına sayılmadı; tüm sunucu paketi ayrıca çalıştırıldı.
4. **Geç bağlantı/ACK mesajları:** geçersizleşmiş Agent WebSocket'i terminal sonucu değiştiremiyor; kayıp/olumsuz ACK devam eden veya tamamlanmış sonucu ezmiyor. Eksik metadata mevcut yedek kimliğini silemiyor.
5. **Kalıcı dosya ve kapanış aralıkları:** dosya/manifest yazımına ek yeni dizin girişleri için POSIX fsync eklendi. Dosya, dizin ve journal hatalarında yazma başlamadığı test edildi. Tamamlanmış journal kaydı ile port marker temizliği arasındaki süreç kesintisi, yalnızca eşleşen tamamlanmış işe bağlı olarak uzlaştırılıyor. Seri yeniden açılmasındaki iptal kilidi sızdırmıyor; zaten kalıcı başarıdan sonraki açıklama kaydı hatası sahte unknown üretmiyor.
6. **Arayüz metinleri:** karantinadaki bağlı Agent için yanıltıcı yeniden bağlanma yönlendirmesi kaldırıldı. Yükleme kabulü nötr bilgi olarak gösteriliyor; sonuç beklenirken veya geri alma başarısızken tamamlanmış güncelleme izlenimi verilmiyor.

## Bağımsız kapsam sonucu

Agent incelemesinde yedek kimliği, bölüm/OTA sınırları, yazmadan önce kalıcılık, kota, süreç iptali ve marker davranışı değerlendirildi; **105 Agent testi** bağımsız olarak da geçti. Arayüzde yetki, güncel işe bağlı onay, gecikmiş yanıtlar ve kilit davranışı incelendi. Yukarıdaki sunucu P1 bulguları özgün tekrarlarla tekrar doğrulandı ve kapandı. Bu inceleme kapsamında açık doğrulanmış bulgu kalmadı; bu ifade tüm olası hataların yokluğu garantisi değildir.

Gerçek ESP32, USB/güç kesintisi ve Linux servis deneyi yapılmadı. Simülatör, zararsız programlayıcı alt süreçleri, gerçek HTTP/WebSocket süreçleri ve Chromium kullanıldı. Flash baytlarının doğrulanması uygulama açılış sağlığı veya güç kesintisine dayanıklı A/B OTA kanıtı olarak sunulmadı.
