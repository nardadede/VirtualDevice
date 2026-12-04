"""USB identities of genuine Arduino Micro runtime and Caterina bootloader ports."""
import hashlib
import re


MICRO_RUNTIME_USB = frozenset({(0x2341, 0x8037), (0x2A03, 0x8037), (0x2341, 0x8237)})
MICRO_BOOT_USB = frozenset({(0x2341, 0x0037), (0x2A03, 0x0037), (0x2341, 0x0237)})
MICRO_USB = MICRO_RUNTIME_USB | MICRO_BOOT_USB
USB_LOCATION = re.compile(r"(?:[0-9]+-[0-9]+(?:\.[0-9]+)*|win-[a-f0-9]{24})")


def micro_location(port):
    """pySerial appends interface numbers on Windows and Linux composite devices."""
    if hasattr(port, "micro_socket"):
        return port.micro_socket
    location = getattr(port, "location", None) or ""
    base = location.split(":", 1)[0]
    return base if len(base) <= 100 and USB_LOCATION.fullmatch(base) else None


def windows_socket_key(path):
    # pySerial's Windows location omits the host controller, so several sockets may all be "1-3".
    path = re.sub(r"#USBMI\([0-9A-F]+\)$", "", path.upper())
    if not re.fullmatch(r".+#USBROOT\([0-9A-F]+\)(?:#USB\([0-9A-F]+\))+", path):
        return None
    return "win-" + hashlib.sha256(path.encode("utf-8")).hexdigest()[:24]


def windows_micro_sockets():
    """Map current (COM, VID, PID) to its full Windows PnP location without opening any port."""
    import ctypes
    from serial.tools import list_ports_windows as win

    # DIGCF_ALLCLASSES | DIGCF_PRESENT with the USB enumerator also finds composite CDC interfaces.
    devices = win.SetupDiGetClassDevs(None, "USB", None, 4 | win.DIGCF_PRESENT)
    if devices == ctypes.c_void_p(-1).value:
        return {}
    result = {}
    try:
        info = win.SP_DEVINFO_DATA()
        info.cbSize = ctypes.sizeof(info)
        node = ctypes.byref(info)
        index = 0
        while win.SetupDiEnumDeviceInfo(devices, index, node):
            index += 1
            instance = ctypes.create_unicode_buffer(512)
            if not win.SetupDiGetDeviceInstanceId(devices, node, instance, len(instance), None):
                continue
            match = re.match(r"USB\\VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", instance.value, re.I)
            if not match:
                continue
            product = tuple(int(value, 16) for value in match.groups())
            if product not in MICRO_USB:
                continue
            key = win.SetupDiOpenDevRegKey(devices, node, win.DICS_FLAG_GLOBAL, 0, win.DIREG_DEV, win.KEY_READ)
            if key in (None, ctypes.c_void_p(-1).value):
                continue
            name = ctypes.create_unicode_buffer(64)
            size = win.ULONG(ctypes.sizeof(name))
            try:
                if win.RegQueryValueEx(key, "PortName", None, None, ctypes.byref(name), ctypes.byref(size)):
                    continue
            finally:
                win.RegCloseKey(key)
            paths = ctypes.create_unicode_buffer(4096)
            if not win.SetupDiGetDeviceRegistryProperty(devices, node, win.SPDRP_LOCATION_PATHS, None,
                                                       ctypes.byref(paths), ctypes.sizeof(paths), None):
                continue
            identity = (name.value.upper(), *product)
            result[identity] = windows_socket_key(paths.value) if identity not in result else None
    finally:
        win.SetupDiDestroyDeviceInfoList(devices)
    return result
