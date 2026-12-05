import asyncio
import base64
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
import errno
import hashlib
import json
import re
import time
from types import SimpleNamespace

from serial import SerialException

from virtualdevice.minima_image import MINIMA_BOARD, MINIMA_OFFSET, MINIMA_SIZE, is_minima_image
from virtualdevice.micro_image import MICRO_BOARD, decode_micro_hex, is_micro_hex
from virtualdevice.uno_image import HEX_LIMIT, UNO_BOARD, decode_sketch_hex, is_sketch_hex

from . import minima_dfu
from .adapters import MINIMA_RUNTIME_USB, SerialAdapter, SimulatorAdapter, discover_ports, serial_worker, usb_serial_number
from .buffer import LineParser, SerialBuffer
from .config import BOARD_SERIAL, MINIMA_UID
from .journal import FlashJournal
from .port_lock import PortInUse, PortRecoveryRequired, port_identity
from .firmware import BackupStore, VerificationError, wire_job
from .minima import MinimaAdapter
from .micro import MicroAdapter
from .micro_usb import MICRO_USB, MICRO_BOOT_USB, micro_location
from .stm32 import FLASH_BASE as STM32_FLASH_BASE, STM32Adapter
from .uno import UnoAdapter


MAX_FIRMWARE = 4 * 1024 * 1024
PROFILE_USB_IDS = {
    "nucleo-f446re": {(0x0483, 0x374B), (0x0483, 0x3752)},
    "uno-r3": {(0x2341, 0x0043), (0x2A03, 0x0043), (0x2341, 0x0243), (0x2341, 0x006A)},
    "uno-r4-minima": {MINIMA_RUNTIME_USB},
}
AUTO_SERIAL_PROFILES = {
    **{product: ("uno-r3", BOARD_SERIAL) for product in PROFILE_USB_IDS["uno-r3"]},
    MINIMA_RUNTIME_USB: ("uno-r4-minima", MINIMA_UID),
}


def _usb_board_key(usb_key):
    vid, pid, serial = usb_key
    return f"usb/{vid:04x}/{pid:04x}/{serial}"


def _serial_failure(error):
    if isinstance(error, PortRecoveryRequired):
        return "recovery_required"
    if isinstance(error, PortInUse):
        return "port_busy"
    winerror = getattr(error, "winerror", None)
    if isinstance(error, SerialException) and str(error).startswith("could not open port "):
        # pySerial on Windows embeds WinError's repr and discards its numeric attribute.
        match = re.search(r"\b(?:PermissionError|OSError)\(\d+, .+, None, (\d+)\)$", str(error))
        if match:
            winerror = int(match[1])
    if winerror in (32, 33):  # ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION
        return "port_busy"
    code = getattr(error, "errno", None)
    if winerror == 5 or code in (errno.EACCES, errno.EPERM):
        return "access_denied"
    if code == errno.EBUSY or (code == errno.EAGAIN and str(error).startswith(f"[Errno {errno.EAGAIN}] Could not exclusively lock port ")):
        return "port_busy"
    return "serial_error"


@dataclass
class Device:
    id: str
    name: str
    port: str
    board: str
    adapter: object
    buffer: SerialBuffer
    simulated: bool
    baudrate: int
    flash_offset: int | None
    parser: LineParser = field(default_factory=LineParser)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    epoch: int = 0
    active: bool = False
    expires_at_ms: int = 0
    lease_deadline: float = 0.0
    flashing: bool = False
    present: bool = True
    quarantined: bool = False
    serial_failure: str | None = None

    @property
    def bootloader_only(self):
        return ((isinstance(self.adapter, MinimaAdapter) and self.adapter.dfu_only)
                or (isinstance(self.adapter, MicroAdapter) and self.adapter.bootloader_only))

    def serial_state(self):
        if self.flashing:
            return "programming"
        if self.quarantined:
            return "recovery_required"
        if not self.present:
            return "not_present"
        if self.bootloader_only:
            return "bootloader"
        if self.adapter.online:
            return "ready"
        return self.serial_failure or "opening"

    def descriptor(self):
        port = "caterina://" + self.port if isinstance(self.adapter, MicroAdapter) and self.adapter.bootloader_only else self.port
        return {"id": self.id, "name": self.name, "port": port, "board": self.board,
                "online": self.present and self.adapter.online and not self.quarantined, "simulated": self.simulated, "baudrate": self.baudrate,
                "flash_supported": self.flash_offset is not None, "flash_offset": self.flash_offset,
                "stream_id": self.buffer.stream_id, "last_seq": self.buffer.last_seq,
                "serial_state": self.serial_state()}


class Agent:
    def __init__(self, config):
        self.config = config
        self.devices = {}
        self.connection_id = None
        self.journal = FlashJournal(config.state_dir, config.agent_id)
        self.backups = BackupStore(config.state_dir, self.journal)
        self.quarantine = {job["device_id"] for job in self.journal.jobs.values() if job["status"] == "unknown"}
        self.events = asyncio.Queue(maxsize=config.queue_capacity)
        self.congested = asyncio.Event()
        self.requests = OrderedDict()
        self.flash_tasks = set()
        self.readers = {}
        self.running = False
        self.discovery_task = None
        if config.simulate:
            for key, board, offset in (("sim-esp32", "ESP32", config.flash_offset), ("sim-monitor", "Generic Serial", None)):
                device_id = config.agent_id + ":" + key
                self.devices[device_id] = Device(device_id, config.name + " " + board, key, board,
                    SimulatorAdapter(config.name + " " + board, offset is not None,
                                     config.state_dir / (key + ".firmware")),
                    SerialBuffer(device_id, config.buffer_capacity), True, config.baudrate, offset)
                if device_id in self.quarantine:
                    self.devices[device_id].quarantined = True
                    self.devices[device_id].adapter.online = False

    def inventory(self):
        return [device.descriptor() for device in self.devices.values()]

    def hello(self):
        return {"type": "hello", "protocol": 1, "name": self.config.name, "simulated": self.config.simulate,
                "devices": self.inventory(), "jobs": [wire_job(job) for job in self.journal.jobs.values()]}

    def state_snapshot(self):
        # Synchronous capture follows welcome; transitions during hello/welcome
        # were disconnected and must be reconstructed from authoritative state.
        frames = [{"type": "devices", "devices": self.inventory()}]
        frames.extend({"type": "flash_status", **wire_job(job)}
            for job in self.journal.jobs.values())
        return frames

    def connected(self, connection_id):
        self.disconnected()
        self.connection_id = connection_id
        self.requests.clear()
        self.congested.clear()
        while not self.events.empty():
            self.events.get_nowait()

    def disconnected(self):
        self.connection_id = None
        for device in self.devices.values():
            device.active = False
            device.expires_at_ms = 0
            device.lease_deadline = 0.0

    def publish(self, frame):
        if self.connection_id is not None:
            try:
                self.events.put_nowait(frame)
            except asyncio.QueueFull:
                # Network is closed and all serial records recover from bounded replay.
                self.congested.set()

    def record(self, device, direction, text):
        record = device.buffer.append(direction, text)
        self.publish({"type": "serial", "record": record})
        return record

    async def start(self):
        self.running = True
        if not self.config.simulate:
            await self.discover()
            self.discovery_task = asyncio.create_task(self._discovery_loop())
        for device in self.devices.values():
            self._start_reader(device)

    def _start_reader(self, device):
        if device.id not in self.readers:
            self.readers[device.id] = asyncio.create_task(self._read_loop(device))

    async def stop(self):
        self.running = False
        self.disconnected()
        if self.discovery_task:
            self.discovery_task.cancel()
        # A local firmware operation must reach its journalled terminal state.
        if self.flash_tasks:
            await asyncio.gather(*list(self.flash_tasks), return_exceptions=True)
        tasks = list(self.readers.values()) + ([self.discovery_task] if self.discovery_task else [])
        await asyncio.gather(*tasks, return_exceptions=True)
        for device in self.devices.values():
            async with device.lock:
                await device.adapter.close()
        self.journal.close()

    def _device_id(self, key):
        return self.config.agent_id + ":" + hashlib.sha256(key.encode()).hexdigest()[:16]

    def _identified_ports(self, ports):
        serial_counts = Counter(usb_serial_number(p) for p in ports)
        locations = Counter(micro_location(p) for p in ports)
        found = {}
        for port in ports[:128]:
            vid, pid = getattr(port, "vid", None), getattr(port, "pid", None)
            product = (vid, pid)
            serial = usb_serial_number(port)
            usb_key = (vid, pid, serial) if serial and vid is not None and pid is not None else None
            unique_serial = usb_key is not None and serial_counts[serial] == 1
            binding = self.config.board_profiles.get(serial) if unique_serial else None
            profile = binding
            if self.config.auto_boards and unique_serial and binding is None:
                automatic = AUTO_SERIAL_PROFILES.get(product)
                if automatic:
                    candidate, serial_format = automatic
                    if serial_format.fullmatch(serial):
                        profile = candidate
            if profile == "micro":
                profile = None  # Micro bindings always refer to topology, even if some USB serial resembles one.
            if profile in PROFILE_USB_IDS and product not in PROFILE_USB_IDS[profile]:
                profile = None
            if product == MINIMA_RUNTIME_USB and profile != "uno-r4-minima":
                profile = None
            key = port.device
            if product in MICRO_USB:
                location = micro_location(port)
                usb_key = ("micro", "location", location) if location else None
                binding = self.config.board_profiles.get(f"location:{location}")
                key = f"micro/{location}"
                auto = binding is None and self.config.auto_boards
                if auto and product in MICRO_BOOT_USB:
                    # A topology-only loader may belong to an unrelated Micro. Follow
                    # transitions and recoveries for sockets already used by this Agent.
                    device_id = self._device_id(key)
                    auto = device_id in self.devices or device_id in self.quarantine
                enabled = binding == "micro" or auto
                profile = "micro" if location and locations[location] == 1 and enabled else None
                if product in MICRO_BOOT_USB and not profile:
                    continue  # Caterina would interpret terminal bytes as programming instructions.
                if not profile:
                    key = f"serial/{port.device}/{vid:04x}/{pid:04x}/{location or ''}"
            elif profile:
                key = _usb_board_key(usb_key)
            elif product == MINIMA_RUNTIME_USB:
                # A different board reusing a legacy ESP32 COM must not inherit its writer.
                key = f"serial/{port.device}/{vid:04x}/{pid:04x}/{serial or ''}"
            elif (self.config.board_profiles or self.config.auto_boards) and usb_key:
                key = f"serial/{port.device}/{vid:04x}/{pid:04x}/{serial}"
            found[self._device_id(key)] = (port, profile, usb_key)
        return found

    def _add_serial_device(self, device_id, port, profile, usb_key):
        baud = self.config.baudrate
        usb_product = (getattr(port, "vid", None), getattr(port, "pid", None))
        if profile == "nucleo-f446re":
            board, offset = "STM32 NUCLEO-F446RE", STM32_FLASH_BASE
            adapter = STM32Adapter(port.device, baud, port.serial_number)
        elif profile == "uno-r3":
            board, offset = UNO_BOARD, 0
            adapter = UnoAdapter(port.device, baud)
        elif profile == "uno-r4-minima":
            board, offset = MINIMA_BOARD, MINIMA_OFFSET
            adapter = MinimaAdapter(port.device, baud, usb_key[2])
        elif profile == "micro":
            board, offset = MICRO_BOARD, 0
            adapter = MicroAdapter(port.device, baud, usb_key[2])
        else:
            legacy_port = self.config.flash_port
            legacy = (legacy_port and usb_product != MINIMA_RUNTIME_USB and usb_product not in MICRO_USB
                      and port_identity(port.device) == port_identity(legacy_port))
            offset = self.config.flash_offset if profile == "esp32" or legacy else None
            board = "ESP32" if offset is not None else "Generic Serial"
            adapter = SerialAdapter(port.device, baud, offset)
            if usb_product in MICRO_USB:
                adapter.observe_dtr = True  # Native USB sketches expose Serial traffic when DTR is asserted.
        adapter.usb_key = usb_key
        adapter.usb_product = usb_product
        adapter.bound_board = bool(profile)
        device = Device(device_id, port.description or port.device, port.device, board, adapter,
                        SerialBuffer(device_id, self.config.buffer_capacity), False, baud, offset)
        device.quarantined = device_id in self.quarantine
        self.devices[device_id] = device
        self._start_reader(device)

    async def discover(self):
        ports = await asyncio.to_thread(discover_ports, self.config.ports)
        minima = {uid for uid, profile in self.config.board_profiles.items() if profile == "uno-r4-minima"}
        present_serials = {usb_serial_number(port) for port in ports}
        missing = minima - present_serials
        if missing or self.config.auto_boards:
            # The bootloader has no COM port but keeps the sketch's hardware UID.
            # A runtime port seen in the same scan always wins.
            try:
                bootloaders = await serial_worker(minima_dfu.dfu_serials)
            except (OSError, ValueError):
                bootloaders = set()
            if self.config.auto_boards:
                # A COM filter must not import unrelated DFU boards, but an already
                # seen board or interrupted job still needs its bootloader route.
                registered = self.devices.keys() | self.quarantine
                missing.update(uid for uid in bootloaders - present_serials if not self.config.ports
                               or self._device_id(_usb_board_key((*MINIMA_RUNTIME_USB, uid))) in registered)
            ports = list(ports) + [SimpleNamespace(device="dfu://" + uid, description="UNO R4 Minima (DFU)",
                vid=MINIMA_RUNTIME_USB[0], pid=MINIMA_RUNTIME_USB[1], serial_number=uid)
                for uid in sorted(missing & bootloaders)]
        found = self._identified_ports(ports)

        # A board can move to a new port while another board takes its old one.
        # Revoke old control and close stale handles before opening replacements.
        for device in self.devices.values():
            match = found.get(device.id)
            if (match and device.port == match[0].device and device.adapter.usb_key == match[2]
                    and device.adapter.usb_product == (getattr(match[0], "vid", None), getattr(match[0], "pid", None))):
                continue
            if device.present:
                device.active = False
                device.parser = LineParser()
                device.serial_failure = None
                self.record(device, "system", "Serial device disconnected")
            device.present = False
            if not device.flashing and not device.lock.locked():
                async with device.lock:
                    await device.adapter.close()

        excess = len(self.devices.keys() | found.keys()) - 128
        if excess > 0:
            idle = [d for d in self.devices.values() if d.id not in found and not d.flashing
                    and not d.quarantined and not d.lock.locked() and not d.adapter.online]
            for old in idle[:excess]:
                reader = self.readers.pop(old.id, None)
                if reader:
                    reader.cancel()
                    await asyncio.gather(reader, return_exceptions=True)
                del self.devices[old.id]

        for device_id, (port, profile, usb_key) in found.items():
            if device_id not in self.devices:
                if len(self.devices) < 128:
                    self._add_serial_device(device_id, port, profile, usb_key)
                continue
            device = self.devices[device_id]
            product = (getattr(port, "vid", None), getattr(port, "pid", None))
            if device.port != port.device or device.adapter.usb_key != usb_key or device.adapter.usb_product != product:
                if device.flashing or device.lock.locked() or device.adapter.online:
                    continue
                await device.adapter.close()
                device.port = device.adapter.port = port.device
                device.adapter.usb_key = usb_key
                device.adapter.usb_product = product
                device.name = port.description or port.device
            device.present = True
        self.publish({"type": "devices", "devices": self.inventory()})

    async def _discovery_loop(self):
        while self.running:
            await asyncio.sleep(3)
            try:
                await self.discover()
            except OSError:
                self.publish({"type": "devices", "devices": self.inventory()})

    async def _read_loop(self, device):
        retry_at = 0.0
        reconciled_dfu_job = None
        while self.running:
            if not device.flashing and not device.quarantined and not device.lock.locked():
                async with device.lock:
                    try:
                        if not device.present:
                            if device.adapter.online:
                                await device.adapter.close()
                                self.record(device, "system", "Serial device disconnected")
                                self.publish({"type": "devices", "devices": self.inventory()})
                        elif not device.adapter.online:
                            if time.monotonic() >= retry_at:
                                boot_only = device.bootloader_only
                                completed = [job for job in self.journal.jobs.values()
                                             if job["device_id"] == device.id and job["status"] in ("failed", "succeeded")
                                             and job["phase"] == "completed" and not job["legacy"]]
                                if completed:
                                    # A crash can follow the durable terminal
                                    # commit but precede marker deletion. That
                                    # commit proves the programmer was reaped;
                                    # reconcile only its exact marker, never an
                                    # unknown job or a different process's job.
                                    job_id = completed[-1]["job_id"]
                                    if boot_only and job_id != reconciled_dfu_job:
                                        await serial_worker(device.adapter.recover_programming, job_id)
                                        reconciled_dfu_job = job_id
                                    elif not boot_only:
                                        device.adapter.recover_programming(job_id)
                                if boot_only:
                                    retry_at = time.monotonic() + 3
                                else:
                                    await device.adapter.open()
                                    device.serial_failure = None
                                    self.record(device, "system", "Serial port opened")
                                    self.publish({"type": "devices", "devices": self.inventory()})
                        else:
                            data = await device.adapter.read()
                            for text, truncated in device.parser.feed(data):
                                self.record(device, "rx", text)
                                if truncated:
                                    self.record(device, "system", "Serial line truncated at 4096 bytes; tail discarded")
                    except (OSError, ValueError) as error:
                        device.active = False
                        device.parser = LineParser()
                        device.serial_failure = _serial_failure(error)
                        await device.adapter.close()
                        retry_at = time.monotonic() + 3
                        self.record(device, "system", "Serial unavailable: " + str(error)[:500])
                        self.publish({"type": "devices", "devices": self.inventory()})
            await asyncio.sleep(0.025)

    def _fence(self, request, device):
        now = int(time.time() * 1000)
        deadline = request.get("expires_at_ms")
        epoch = request.get("epoch")
        if not self.connection_id or request.get("connection_id") != self.connection_id:
            raise ValueError("Stale or disconnected Agent connection")
        if type(epoch) is not int or epoch != device.epoch or not device.active or device.expires_at_ms <= now or device.lease_deadline <= time.monotonic():
            raise ValueError("Control lease is stale or expired")
        if type(deadline) is not int or deadline <= now:
            raise ValueError("Command deadline has expired")
        if device.flashing:
            raise ValueError("Firmware operation is active")
        if device.quarantined:
            raise ValueError("Firmware outcome is unknown; explicit hardware-idle recovery is required")
        if not device.present or not device.adapter.online:
            raise ValueError("Serial device is offline")

    async def handle(self, request):
        command_id = request.get("command_id")
        ack = {"type": "ack", "command_id": command_id, "ok": False, "message": "Invalid request"}
        if not isinstance(command_id, str) or not 1 <= len(command_id) <= 128:
            return ack
        if not self.connection_id or request.get("connection_id") != self.connection_id:
            ack["message"] = "Stale or disconnected Agent connection"
            return ack
        fingerprint = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).digest()
        cached = self.requests.get(command_id)
        if cached:
            return cached[1] if cached[0] == fingerprint else {**ack, "message": "Request id reused with different content"}
        try:
            device = self.devices.get(request.get("device_id"))
            if device is None:
                raise ValueError("Unknown device")
            kind = request.get("type")
            if kind == "control":
                message = self._control(request, device)
                ack.update(ok=True, message=message or "Control updated")
            elif kind == "rollback":
                self._rollback_fence(request, device)
                job = self.journal.jobs[request["job_id"]]
                self.backups.load(job["job_id"], device.id, job["backup_sha256"])
                await device.lock.acquire()
                try:
                    self._rollback_fence(request, device, acquired=True)
                    device.adapter.acquire_recovery(job["job_id"])
                    self.journal.put(job["job_id"], device.id, "running", 0, "Explicit previous-firmware restoration starting",
                                     phase="rolling_back", rollback_status="running")
                    device.epoch, device.active = request["epoch"], False
                    device.expires_at_ms, device.lease_deadline = 0, 0.0
                    device.flashing = True
                    task = asyncio.create_task(self._flash(device, job["job_id"], None, recovery=True))
                    self.flash_tasks.add(task)
                    task.add_done_callback(self.flash_tasks.discard)
                except BaseException:
                    device.lock.release()
                    raise
                ack.update(ok=True, message="Previous firmware restoration started")
            elif kind in ("command", "reset", "flash"):
                self._fence(request, device)
                if kind == "flash":
                    data = self._firmware(request, device)
                    await device.lock.acquire()
                    try:
                        self._fence(request, device)
                        job_id = request["job_id"]
                        if job_id in self.journal.jobs:
                            raise ValueError("Firmware job id already exists; do not retry")
                        self.journal.put(job_id, device.id, "running", 0, "Verified image; starting programming")
                        device.flashing = True
                        task = asyncio.create_task(self._flash(device, job_id, data))
                        self.flash_tasks.add(task)
                        task.add_done_callback(self.flash_tasks.discard)
                    except BaseException:
                        device.lock.release()
                        raise
                    ack.update(ok=True, message="Firmware started")
                else:
                    async with device.lock:
                        self._fence(request, device)
                        if kind == "reset":
                            await device.adapter.reset()
                            self.record(device, "system", "Reset pulse applied" if not device.simulated else "Simulated reset")
                        else:
                            text = request.get("text")
                            ending = {"none": "", "lf": "\n", "crlf": "\r\n"}.get(request.get("line_ending"))
                            if not isinstance(text, str) or not text or len(text.encode()) > 4096 or ending is None:
                                raise ValueError("Command must be nonempty, at most 4096 bytes, with a valid line ending")
                            data = (text + ending).encode()
                            written = await device.adapter.write(data)
                            if written != len(data):
                                raise OSError("Partial serial write; execution uncertain, do not retry")
                            record = self.record(device, "tx", text)
                            if request.get("trace_serial") is True:
                                ack["serial_write"] = {"stream_id": record["stream_id"], "seq": record["seq"]}
                    ack.update(ok=True, message="Serial write completed" if kind == "command" else "Reset applied")
            else:
                raise ValueError("Unsupported request type")
        except (ValueError, OSError, KeyError, TypeError, UnicodeError) as error:
            ack["message"] = str(error)[:1000]
        self.requests[command_id] = (fingerprint, ack)
        if len(self.requests) > 2048:
            self.requests.popitem(last=False)
        return ack

    def _control(self, request, device):
        epoch, active, expiry = request.get("epoch"), request.get("active"), request.get("expires_at_ms")
        now = int(time.time() * 1000)
        if type(epoch) is not int or epoch < 1 or type(active) is not bool or type(expiry) is not int:
            raise ValueError("Malformed control lease")
        if epoch < device.epoch or (not active and epoch <= device.epoch):
            raise ValueError("Stale control epoch")
        if request.get("verify_idle") and (device.flashing or device.lock.locked()):
            raise ValueError("Cannot resolve firmware while a local operation is active")
        recovery_job = None
        missing_recovery = False
        if request.get("verify_idle"):
            if active:
                raise ValueError("Recovery requires an inactive control frame")
            job_id = request.get("job_id")
            if not isinstance(job_id, str) or not 1 <= len(job_id) <= 128:
                raise ValueError("Recovery requires a bounded firmware job id")
            jobs = self.journal.jobs
            recovery_job = jobs.get(job_id)
            if recovery_job and (recovery_job["device_id"] != device.id or recovery_job["status"] != "unknown"):
                raise ValueError("Recovery must match the exact unknown local firmware job and device")
            if recovery_job and recovery_job.get("backup_sha256") and recovery_job.get("rollback_status") in ("ready", "running", "failed"):
                raise ValueError("A restorable firmware backup requires explicit rollback; its lock cannot be cleared")
            if not recovery_job and (device.quarantined or any(job["device_id"] == device.id and job["status"] == "unknown" for job in jobs.values())):
                raise ValueError("A missing job id cannot resolve existing local firmware quarantine")
            missing_recovery = recovery_job is None
            # A request might never have reached this Agent before disconnection.
            # Without local uncertainty, acknowledge only idle state; invent no
            # programming result and never clear an unrelated quarantine.
        if active:
            if device.flashing or device.quarantined or not device.present or not device.adapter.online:
                raise ValueError("Device is unavailable")
            if expiry <= now:
                raise ValueError("Control lease expired")
            if epoch == device.epoch and (not device.active or device.expires_at_ms <= now or device.lease_deadline <= time.monotonic()):
                raise ValueError("Expired or revoked epoch cannot be reactivated")
        if recovery_job or missing_recovery:
            # The shared physical-port marker survives even if another Agent is
            # started with a different state directory after a forced shutdown.
            # Reconcile it before ACK even when that directory has no journal.
            # A different marker job or a live port owner must reject recovery.
            device.adapter.recover_programming(request["job_id"])
        device.epoch, device.active = epoch, active
        device.expires_at_ms = min(expiry, now + 30000) if active else 0
        device.lease_deadline = time.monotonic() + (device.expires_at_ms - now) / 1000 if active else 0.0
        if recovery_job:
            job = self.journal.put(recovery_job["job_id"], device.id, "failed", recovery_job["progress"],
                "Manual recovery: operator confirmed external programmer stopped and hardware idle; prior programming outcome remains unverified")
            device.quarantined = any(j["device_id"] == device.id and j["status"] == "unknown" for j in self.journal.jobs.values())
            if not device.quarantined:
                self.quarantine.discard(device.id)
            self.publish({"type": "flash_status", **wire_job(job)})
            self.publish({"type": "devices", "devices": self.inventory()})
        if missing_recovery:
            return "Local operations are idle; no journal record for this firmware job; prior programming outcome is unverified"

    def _firmware(self, request, device):
        if device.flash_offset is None:
            raise ValueError("Device has no configured firmware profile")
        for key in ("job_id", "filename", "sha256", "content_b64"):
            if not isinstance(request.get(key), str):
                raise ValueError("Malformed firmware request")
        name = request["filename"].lower()
        if not 1 <= len(request["job_id"]) <= 128 or not 1 <= len(name) <= 255:
            raise ValueError("Invalid job id or firmware filename")
        uno = device.board == UNO_BOARD and not device.simulated
        micro = device.board == MICRO_BOARD and not device.simulated
        minima = device.board == MINIMA_BOARD and not device.simulated
        if uno and not is_sketch_hex(name):
            raise ValueError("Select the Arduino Uno sketch .hex without a bootloader")
        if micro and not is_micro_hex(name):
            raise ValueError("Select an Arduino Micro application with the .micro.ino.hex suffix")
        if not (uno or micro) and not name.endswith(".bin"):
            raise ValueError("Invalid .bin filename")
        if device.board == "STM32 NUCLEO-F446RE" and not name.endswith(".nucleo-f446re.bin"):
            raise ValueError("Select an application built for this board with the .nucleo-f446re.bin suffix")
        if minima and not is_minima_image(name):
            raise ValueError("Select a Minima sketch with the .uno-r4-minima.bin suffix")
        limit = HEX_LIMIT if uno or micro else MAX_FIRMWARE
        if minima:
            limit = MINIMA_SIZE
        if len(request["content_b64"]) > ((limit + 2) // 3) * 4:
            raise ValueError("Firmware exceeds the device upload limit")
        try:
            data = base64.b64decode(request["content_b64"], validate=True)
        except ValueError as error:
            raise ValueError("Invalid firmware base64") from error
        if not 0 < len(data) <= limit:
            raise ValueError("Firmware must be nonempty and within the device upload limit")
        if hashlib.sha256(data).hexdigest() != request["sha256"]:
            raise ValueError("Firmware SHA-256 mismatch")
        if uno:
            data = decode_sketch_hex(data)
        if micro:
            data = decode_micro_hex(data)
        device.adapter.validate_firmware(data)
        return data

    def _rollback_fence(self, request, device, acquired=False):
        if not device.present:
            raise ValueError("Reconnect the original board before requesting rollback")
        if request.get("connection_id") != self.connection_id or not self.connection_id:
            raise ValueError("Stale Agent connection")
        if (type(request.get("epoch")) is not int or request["epoch"] <= device.epoch
                or type(request.get("expires_at_ms")) is not int or request["expires_at_ms"] <= int(time.time() * 1000)
                or request.get("confirm_hardware_idle") is not True):
            raise ValueError("Rollback requires a fresh epoch, unexpired deadline and hardware-idle attestation")
        if device.flashing or (device.lock.locked() and not acquired):
            raise ValueError("Local operation is active")
        job_id = request.get("job_id")
        if not isinstance(job_id, str) or not 1 <= len(job_id) <= 128:
            raise ValueError("Invalid rollback job")
        job = self.journal.jobs.get(job_id)
        if (not job or job["device_id"] != device.id or job["status"] != "unknown"
                or not job["backup_sha256"] or job["rollback_status"] not in ("ready", "failed")):
            raise ValueError("Rollback must match an exact unknown job with a durable backup")
        if isinstance(device.adapter, MinimaAdapter) and request.get("confirm_minima_reset") is not True:
            raise ValueError("Minima rollback requires confirmation of a physical RESET of the original board")
        if device.board == MICRO_BOARD and not device.simulated and request.get("confirm_micro_same_board") is not True:
            raise ValueError("Confirm that the original Arduino Micro is connected to the same physical USB socket")

    def _job_state(self, device, job_id, status, progress, message, **metadata):
        job = self.journal.put(job_id, device.id, status, progress, message, **metadata)
        self.publish({"type": "flash_status", **wire_job(job)})
        return job

    async def _restore(self, device, job_id):
        job = self.journal.jobs[job_id]
        identity, backup = self.backups.load(job_id, device.id, job["backup_sha256"])
        if not device.adapter.programmer_idle:
            raise ValueError("External programmer termination is unverified")
        actual = await device.adapter.prepare_update()
        if actual != identity:
            raise ValueError("Backup chip or partition identity does not match connected hardware")
        device.adapter.validate_firmware(backup.rstrip(b"\xff") if device.simulated else backup)
        self._job_state(device, job_id, "running", 70, "Restoring previous application bytes",
                        phase="rolling_back", rollback_status="running")
        await device.adapter.write_application(identity, backup, restoring=True)
        restored = await device.adapter.read_application(identity)
        if len(restored) != len(backup) or hashlib.sha256(restored).hexdigest() != job["backup_sha256"]:
            raise VerificationError("Restored application SHA-256 mismatch")
        self._job_state(device, job_id, "running", 90, "Previous application SHA-256 verified; resetting",
                        phase="rolling_back", rollback_status="running")
        await device.adapter.boot_verified()

    async def _flash(self, device, job_id, data, recovery=False):
        status, message, writing = "failed", "Programming failed", recovery
        metadata = {key: self.journal.jobs[job_id][key] for key in ("phase", "integrity", "rollback_status", "backup_sha256")}
        try:
            if not recovery:
                device.adapter.begin_programming(job_id)
            await device.adapter.close(release_port=False)
            if recovery:
                if isinstance(device.adapter, MinimaAdapter):
                    await device.adapter.confirm_physical_reset()
                if isinstance(device.adapter, MicroAdapter):
                    await device.adapter.confirm_same_board()
                await self._restore(device, job_id)
                metadata.update(phase="completed", rollback_status="succeeded")
                message = "Previous application bytes restored and SHA-256 verified; requested update failed; boot health unverified"
            else:
                identity = await device.adapter.prepare_update(data)
                self._job_state(device, job_id, "running", 10, "Reading previous application partition", phase="backing_up")
                backup = await device.adapter.read_application(identity)
                device.adapter.validate_firmware(backup.rstrip(b"\xff") if device.simulated else backup)
                digest = self.backups.save(job_id, device.id, identity, backup)
                metadata.update(backup_sha256=digest, rollback_status="ready", phase="writing")
                self._job_state(device, job_id, "running", 35, "Durable backup verified; writing application", **metadata)
                self.backups.load(job_id, device.id, digest)
                if await device.adapter.prepare_update() != identity:
                    raise ValueError("Chip or partition identity changed before programming")
                writing = True
                await device.adapter.write_application(identity, data)
                metadata["phase"] = "verifying"
                self._job_state(device, job_id, "running", 65, "Reading back new application bytes", **metadata)
                written = await device.adapter.read_application(identity, len(data))
                if len(written) != len(data) or hashlib.sha256(written).digest() != hashlib.sha256(data).digest():
                    raise VerificationError("New application read-back SHA-256 mismatch")
                metadata["integrity"] = "verified"
                self._job_state(device, job_id, "running", 90, "New application SHA-256 verified; resetting", **metadata)
                await device.adapter.boot_verified()
                status, message = "succeeded", "Application bytes verified by SHA-256; boot health unverified"
                metadata["phase"] = "completed"
        except asyncio.CancelledError:
            status, message = "unknown", "Firmware operation interrupted; explicit hardware-idle rollback is required"
            metadata.update(phase="recovery_required", rollback_status="ready" if metadata["backup_sha256"] else "unavailable")
        except Exception as error:
            message = "Programming failed: " + str(error)[:500]
            if isinstance(error, VerificationError):
                metadata["integrity"] = "failed"
            if writing and not recovery and metadata["backup_sha256"] and device.adapter.programmer_idle:
                try:
                    await self._restore(device, job_id)
                    metadata.update(phase="completed", rollback_status="succeeded")
                    message += "; previous application bytes restored and SHA-256 verified; boot health unverified"
                except BaseException as restore_error:
                    status = "unknown"
                    metadata.update(phase="recovery_required", rollback_status="failed")
                    message += "; restoration incomplete: " + str(restore_error)[:300]
            elif writing or not device.adapter.programmer_idle:
                status = "unknown"
                metadata.update(phase="recovery_required", rollback_status="failed" if metadata["backup_sha256"] else "unavailable")
            else:
                metadata.update(phase="completed", rollback_status="unavailable")
                if isinstance(device.adapter, (MinimaAdapter, MicroAdapter)):
                    try:
                        await device.adapter.leave_preparation()
                    except Exception as boot_error:
                        message += "; could not exit bootloader: " + str(boot_error)[:200]
        finally:
            terminal_job = None
            try:
                # Commit outcome before clearing the marker; an I/O failure must
                # preserve the shared quarantine rather than publish success.
                terminal_job = self.journal.put(job_id, device.id, status, 100 if status != "unknown" else 0, message, **metadata)
                if status != "unknown" and device.adapter.programmer_idle:
                    device.adapter.end_programming(job_id)
                else:
                    status = "unknown"
            except Exception as error:
                status = "unknown"
                metadata.update(phase="recovery_required", rollback_status="failed" if metadata["backup_sha256"] else "unavailable")
                message += "; durable completion unavailable: " + str(error)[:200]
            device.quarantined = status == "unknown"
            if device.quarantined:
                self.quarantine.add(device.id)
                if isinstance(device.adapter, MicroAdapter) and device.adapter.programmer_idle:
                    try:
                        await device.adapter.close(release_port=False)
                    except OSError as error:
                        message += "; bootloader port close failed: " + str(error)[:200]
            else:
                self.quarantine.discard(device.id)
                try:
                    await device.adapter.open()
                    device.serial_failure = None
                except (Exception, asyncio.CancelledError) as error:
                    device.serial_failure = _serial_failure(error)
                    message += "; serial reopen failed: " + str(error)[:200]
            try:
                self._job_state(device, job_id, status, 100 if status != "unknown" else 0, message, **metadata)
            except Exception:
                if status != "unknown" and terminal_job and terminal_job["status"] == status:
                    # Only the optional reopen note failed; the terminal
                    # transaction was already durable before marker removal.
                    self.publish({"type": "flash_status", **wire_job(terminal_job)})
                else:
                    device.quarantined = True
                    self.quarantine.add(device.id)
                    metadata["phase"] = "recovery_required"
                    self.publish(dict(type="flash_status", job_id=job_id, device_id=device.id, status="unknown",
                                      progress=0, message=message, **metadata))
            device.flashing = False
            device.lock.release()
            self.publish({"type": "devices", "devices": self.inventory()})
