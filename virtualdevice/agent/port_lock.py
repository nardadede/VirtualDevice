"""Cooperating Agents share port ownership independently of their state folders.

Lock files are never deleted: replacing a live lock inode would break exclusion.
An interrupted programmer leaves a durable marker even after the kernel lock dies.
"""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

from .firmware import durable_write, sync_directory
from .state_lock import StateDirectoryLock


class PortInUse(ValueError):
    """A different Agent holds the exclusive port or board lock."""


class PortRecoveryRequired(ValueError):
    """A durable programming marker still protects the port."""


def port_identity(port, require_present=False):
    if re.fullmatch(r"dfu://[0-9A-F]{32}", port):
        return port  # Native USB DFU has no serial device node. USB ownership also fences the original COM.
    if sys.platform == "win32":
        match = re.fullmatch(r"(?:\\\\\.\\)?COM0*(\d+)", port, re.IGNORECASE)
        if match:
            return "com:" + str(int(match[1]))
    path = Path(port).resolve()
    try:
        info = path.stat()
        if stat.S_ISCHR(info.st_mode):
            return "device:" + str(info.st_rdev)
    except OSError as error:
        if require_present:
            raise ValueError("Serial device identity is unavailable; reconnect the original device before firmware recovery") from error
    return os.path.normcase(str(path))


def read_marker(path):
    try:
        if path.stat().st_size > 16384:
            raise ValueError("Oversized programming marker")
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("Invalid programming marker")
        return value
    except FileNotFoundError:
        return None
    except (UnicodeError, ValueError) as error:
        raise ValueError("Port programming marker is damaged; manual inspection is required") from error


def write_marker(path, value):
    durable_write(path, json.dumps(value).encode())


def remove_marker(path):
    path.unlink()
    sync_directory(path.parent)


class PortLock:
    def __init__(self, port, require_present=False, *, usb_key=None, bound_board=False, flash_capable=False):
        # A common machine namespace is intentional; per-Agent state and TMPDIR
        # would let a second Agent bypass ownership. Permission errors fail closed.
        root = (Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "VirtualDevice"
                if os.name == "nt" else Path("/run/lock") / "virtualdevice")
        identity = port_identity(port, require_present=require_present)
        self.directory = root / "serial-locks" / hashlib.sha256(identity.encode()).hexdigest()
        try:
            self.lock = StateDirectoryLock(self.directory)
        except ValueError as error:
            raise PortInUse("Serial port is already in use by another Agent") from error
        self.marker = self.directory / "programming.json"
        self.usb_lock = self.usb_marker = None
        self.bound_board = bound_board
        if usb_key is not None:
            usb_digest = hashlib.sha256(json.dumps(usb_key).encode()).hexdigest()
            usb_directory = root / "usb-locks" / usb_digest
            self.usb_marker = usb_directory / "programming.json"
            # Serial-only bridges can share a serial number. They own their
            # physical port and honor the USB quarantine without claiming a probe.
            if bound_board or flash_capable:
                try:
                    self.usb_lock = StateDirectoryLock(usb_directory)
                except ValueError as error:
                    self.lock.close()
                    raise PortInUse("USB board is already in use by another Agent") from error
                except BaseException:
                    self.lock.close()
                    raise

    def require_idle(self):
        if self.marker.exists() or (self.usb_marker is not None and self.usb_marker.exists()):
            raise PortRecoveryRequired("Serial port firmware outcome is unknown; recover its original job after confirming hardware idle")

    def begin_programming(self, job_id):
        self.require_idle()
        record = {"job_id": job_id}
        if self.usb_marker is not None:
            if self.usb_lock is None:
                raise ValueError("Programming requires a configured board profile")
            record["usb"] = self.usb_marker.parent.name
            # Persist the list first: a crash before both records exist cannot
            # precede an actual flash write. Cleanup removes this index last.
            write_marker(self.usb_marker, {**record, "ports": [self.directory.name]})
        write_marker(self.marker, record)

    def end_programming(self, job_id):
        self._reconcile(job_id, complete=True)

    def require_job(self, job_id):
        self._reconcile(job_id, complete=False)

    def _reconcile(self, job_id, *, complete):
        port_record = read_marker(self.marker)
        index = read_marker(self.usb_marker) if self.usb_marker is not None else None
        old_record = {"job_id": job_id}
        if port_record is None and index is None:
            if complete:
                return  # Already cleaned after a durably recorded completion.
            raise ValueError("Firmware recovery must match the exact port programming job")
        if index is None:
            # Pre-profile releases persisted only a port marker. They must be
            # recovered on that port. A USB-linked port marker needs its index.
            if port_record != old_record or self.bound_board:
                raise ValueError("Firmware recovery must match the original port and USB programming job")
            if complete:
                remove_marker(self.marker)
            return
        if self.usb_lock is None or index.get("job_id") != job_id:
            raise ValueError("Firmware recovery must match the original USB programming job and profile")
        expected = {**old_record, "usb": self.usb_marker.parent.name}
        if index == old_record and self.bound_board and port_record is None:
            # Earlier bound jobs have only a USB marker, without a recorded COM.
            ports = []
        else:
            ports = index.get("ports")
            if (index.get("usb") != expected["usb"] or not isinstance(ports, list) or not ports
                    or len(ports) > 128 or any(not isinstance(p, str) or not re.fullmatch("[0-9a-f]{64}", p)
                                               for p in ports) or len(ports) != len(set(ports))):
                raise ValueError("Invalid USB programming marker or port identity")

        # A restore may itself lose power at its new address. Record each port
        # it uses and keep the original one protected until verified completion.
        port_ids = list(ports)
        if self.directory.name not in port_ids:
            if port_record is not None or (not complete and len(port_ids) >= 128):
                raise ValueError("Recovery port belongs to another programming job or the port limit was reached")
            port_ids.append(self.directory.name)
        with ExitStack() as held:
            markers = []
            for port_id in port_ids:
                directory = self.directory.parent / port_id
                if directory != self.directory:
                    held.callback(StateDirectoryLock(directory).close)
                path = directory / "programming.json"
                value = read_marker(path)
                if value is not None and value != expected:
                    raise ValueError("Recovery must match every saved port's job and USB identity")
                markers.append((path, value is not None))
            # Validate all evidence before clearing or creating any marker. A
            # retry can finish a partially cleaned transaction from its index.
            if complete:
                for path, exists in markers:
                    if exists:
                        remove_marker(path)
                remove_marker(self.usb_marker)
            else:
                if port_ids != ports:
                    write_marker(self.usb_marker, {**expected, "ports": port_ids})
                for path, exists in markers:
                    if not exists:
                        write_marker(path, expected)

    def close(self):
        if self.usb_lock is not None:
            self.usb_lock.close()
        self.lock.close()
