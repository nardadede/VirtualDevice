"""Read-only classic ESP32 identity/security probe, invoked only by a real update."""
import json
import sys

from esptool.targets.esp32 import ESP32ROM


def main(port):
    chip = ESP32ROM(port, 115200)
    try:
        chip.connect(mode="default-reset", attempts=3)
        if chip.read_reg(chip.CHIP_DETECT_MAGIC_REG_ADDR) != chip.MAGIC_VALUE:
            raise ValueError("Configured profile requires classic ESP32")
        if chip.get_secure_boot_enabled() or chip.get_flash_encryption_enabled():
            raise ValueError("Secure Boot and flash encryption are unsupported by this backup profile")
        mac = chip.read_mac()
        if not mac or len(mac) != 6:
            raise ValueError("ESP32 identity could not be read")
        print("VD-PROBE:" + json.dumps({"chip": "esp32", "mac": bytes(mac).hex(),
              "revision_major": chip.get_major_chip_version(), "revision": chip.get_chip_revision()}), flush=True)
    finally:
        chip._port.close()


if __name__ == "__main__":
    main(sys.argv[1])
