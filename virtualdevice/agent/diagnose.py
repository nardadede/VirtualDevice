"""Read-only USB and coordinator checks on the computer connected to the board."""
import argparse
from collections import Counter
import http.client
import json
import re
from urllib.parse import urlsplit

from . import minima_dfu
from .adapters import discover_ports, usb_serial_number
from .micro_usb import MICRO_USB, MICRO_BOOT_USB, micro_location
from .runtime import PROFILE_USB_IDS


def show_usb(emit=print, *, cli_hints=True):
    emit("Bu bilgisayardaki seri bağlantılar")
    try:
        ports = discover_ports()
    except OSError:
        ports = []
        emit("Seri portlar listelenemedi. İşletim sisteminin aygıt listesini ve izinleri kontrol edin.")
    try:
        bootloaders = minima_dfu.dfu_device_uids()
    except (OSError, ValueError):
        bootloaders = []
        emit("Minima DFU taraması yapılamadı. USB sürücüsünü ve erişim izinlerini kontrol edin.")

    serials = [usb_serial_number(p) for p in ports] + bootloaders
    occurrences = Counter(value.casefold() for value in serials if value)
    locations = Counter(micro_location(p) for p in ports)
    for port in ports:
        serial = usb_serial_number(port)
        product = (port.vid, port.pid)
        label = port.description or "Seri port"
        profile = None
        if product in MICRO_USB:
            label = "Arduino Micro (Caterina yükleme modu)" if product in MICRO_BOOT_USB else "Arduino Micro (uygulama modu)"
        elif product in PROFILE_USB_IDS["uno-r4-minima"]:
            label = "Arduino Uno R4 Minima (uygulama modu)"
            if serial and re.fullmatch("[0-9A-F]{32}", serial):
                profile = "uno-r4-minima"
        elif product in PROFILE_USB_IDS["uno-r3"]:
            label = "Uno R3 profiliyle eşleşen Arduino USB kimliği"
            if serial and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", serial):
                profile = "uno-r3"
        elif product in PROFILE_USB_IDS["nucleo-f446re"]:
            label = "ST-LINK bağlantısı (NUCLEO-F446RE profili için kart üzerindeki modeli kontrol edin)"
        identity = f" | USB {port.vid:04X}:{port.pid:04X}" if None not in product else ""
        emit(f"  {port.device} | {label}{identity}" + (f" | Seri no {serial}" if serial else ""))
        if product in MICRO_USB:
            location = micro_location(port)
            if location and locations[location] == 1:
                emit(f"    USB yuvası {location}." + (f" Agent komutuna ekleyin: --board micro=location:{location}" if cli_hints else ""))
            else:
                emit("    Fiziksel USB yuvası kesin olarak ayırt edilemedi. Kartı doğrudan bilgisayara takıp yeniden bakın.")
            if product in MICRO_BOOT_USB:
                emit("    Seri terminal testi için kartın uygulama moduna dönmesini bekleyin.")
        elif serial and occurrences[serial.casefold()] > 1:
            emit("    Bu seri numarası birden fazla aygıtta görünüyor. Kartı tek başına takıp yeniden bakın.")
        elif profile and cli_hints:
            emit(f"    Kartı paylaşırken Agent komutuna ekleyin: --board {profile}={serial}")
        elif not profile and product in PROFILE_USB_IDS["uno-r4-minima"]:
            emit("    R4 profili için 32 haneli USB seri numarası gerekir. USB kimliğini kontrol edin.")
    for uid in bootloaders:
        identity = "Seri no " + uid if uid else "seri numarası okunamadı"
        emit(f"  Arduino Uno R4 Minima | DFU yükleme modu | USB {minima_dfu.VID:04X}:{minima_dfu.BOOTLOADER:04X} | {identity}")
    if bootloaders:
        emit("  DFU modunda seri terminal kullanılamaz. Terminal testi için kartın uygulama moduna dönmesini bekleyin.")
    if not ports and not bootloaders:
        emit("Listelenen bir aygıt yok. Kartın USB veri kablosunu ve sürücüsünü kontrol edip taramayı yenileyin.")
    return bool(ports or bootloaders)


def check_server(address):
    try:
        url = urlsplit(address)
        port = url.port
        if (url.scheme not in {"http", "https", "ws", "wss"} or not url.hostname or url.username is not None
                or url.password is not None or url.query or url.fragment or not address.isprintable()
                or any(c.isspace() for c in address)):
            raise ValueError
    except ValueError:
        print("Sunucu adresi geçersiz. Kullanıcı adı, parola ve sorgu içermeyen http(s) veya ws(s) adresini girin.")
        return False

    connection_type = http.client.HTTPSConnection if url.scheme in {"https", "wss"} else http.client.HTTPConnection
    connection = connection_type(url.hostname, port, timeout=3)
    try:
        connection.request("GET", url.path.rstrip("/") + "/api/health", headers={"Accept": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            print(f"Sunucudan HTTP {response.status} alındı. VirtualDevice sunucu adresini kontrol edin.")
            return False
        body = response.read(4097)
    except (OSError, ValueError, http.client.HTTPException):
        print("Sunucuya erişilemedi. Adresi, ağ bağlantısını ve HTTPS kullanıyorsanız sertifikayı kontrol edin.")
        return False
    finally:
        connection.close()
    try:
        data = json.loads(body) if len(body) <= 4096 else None
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict) or data.get("status") != "ok" or not isinstance(data.get("version"), str):
        print("VirtualDevice sağlık yanıtı alınamadı. Adresin doğru sunucuya ait olduğunu kontrol edin.")
        return False
    print("Bu bilgisayardan VirtualDevice sunucusuna erişildi. Agent oturumunu web sihirbazından kontrol edin.")
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description="Kartın takılı olduğu bilgisayarda USB ve sunucu bağlantısını kontrol eder.")
    parser.add_argument("--server", metavar="ADRES", help="VirtualDevice sunucu adresi (isteğe bağlı)")
    args = parser.parse_args(argv)
    found = show_usb()
    reachable = True
    if args.server is not None:
        print("\nSunucu bağlantısı")
        reachable = check_server(args.server)
    if found and reachable:
        print("Web sihirbazında kartın bağlı olduğu bilgisayarı seçin. Agent çalışmıyorsa o bilgisayarda başlatın.")
    return 0 if found and reachable else 1


if __name__ == "__main__":
    raise SystemExit(main())
