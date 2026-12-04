import hashlib
from types import SimpleNamespace

import pytest


UID = "0C00123456789ABC0123456789ABCDEF"
APP = 0x4000
CAP = 0x40000 - APP


class Device:
    def __init__(self, pid, serial=UID):
        self.idVendor, self.idProduct, self.serial_number = 0x2341, pid, serial
        self.bus, self.address = 1, 7
        self.state = 2 if pid == 0x0369 else 0
        self.flash = bytearray((i % 251 for i in range(0x40000)))
        self.staged = bytearray()
        self.transfers = []
        self.corrupt = False
        self.fail_after = None
        self.detached = None
        self.extras = bytes.fromhex("092107e80340000101")
        self.code_descriptor = "@CodeFlash /0x00000000/8*2Ka,120*2Kg"

    def get_active_configuration(self):
        boot = self.idProduct == 0x0369
        return [SimpleNamespace(bInterfaceClass=254, bInterfaceSubClass=1, bInterfaceProtocol=2 if boot else 1,
                bAlternateSetting=a, bInterfaceNumber=0 if boot else 2, iInterface=4+a,
                extra_descriptors=self.extras if a == int(boot) else b"") for a in range(2 if boot else 1)]

    def ctrl_transfer(self, kind, request, value, index, data, timeout):
        self.transfers.append((kind, request, value, index))
        assert index == (0 if self.idProduct == 0x0369 else 2) and timeout > 0
        if (kind, request) == (0x81, 10):
            return b"\x00"
        if (kind, request) == (0xa1, 5):
            return bytes([self.state])
        if (kind, request) == (0x21, 0):
            if self.detached:
                self.detached()
            return 0
        if (kind, request) == (0xa1, 2):
            assert self.state in (2, 9) and data == 64
            self.state = 9
            return self.flash[value*64:(value+1)*64]
        if (kind, request) == (0x21, 6):
            assert self.state in (2, 5, 9)
            self.state = 2
            return 0
        if (kind, request) == (0x21, 1):
            assert self.state in (2, 5) and len(data) == 64
            assert APP <= APP + value*64 < len(self.flash)
            if value == self.fail_after:
                raise OSError("device disappeared")
            block = bytearray(data)
            if self.corrupt:
                block[0] ^= 1
            self.staged.extend(block)
            if len(self.staged) == 2048:
                end = APP + (value + 1) * 64
                assert end - 2048 >= APP
                self.flash[end - 2048:end] = self.staged
                self.staged.clear()
            self.state = 3
            return 64
        if (kind, request) == (0xa1, 3):
            self.state = {3: 4, 4: 5}.get(self.state, self.state)
            return bytes((0, 0, 0, 0, self.state, 0))
        raise AssertionError("Unexpected USB operation")


@pytest.fixture
def lab(monkeypatch):
    from virtualdevice.agent import minima_dfu as m
    board = Device(0x0369)
    runtime = Device(0x0069)
    runtime.extras = bytes.fromhex("09210de80300100101")
    devices = [runtime]
    runtime.detached = lambda: devices.__setitem__(slice(None), [board])
    monkeypatch.setattr(m, "_generations", {})
    monkeypatch.setattr(m, "_devices", lambda pid: [d for d in devices if d.idProduct == pid])
    monkeypatch.setattr(m.usb.util, "claim_interface", lambda dev, ifnum: None)
    monkeypatch.setattr(m.usb.util, "release_interface", lambda dev, ifnum: None)
    monkeypatch.setattr(m.usb.util, "dispose_resources", lambda dev: None)
    monkeypatch.setattr(m.usb.util, "get_string", lambda dev, idx: dev.code_descriptor)
    monkeypatch.setattr(m, "BOOT_HASHES", {hashlib.sha256(board.flash[:APP]).hexdigest()})
    m.probe(UID)  # managed runtime -> DFU transition also clears the loader staging buffer
    board.transfers.clear()
    return m, board, devices


def test_stock_absolute_upload_and_relative_download_share_one_verified_handle(lab):
    m, board, _ = lab
    boot_bytes = bytes(board.flash[:APP])
    identity = m.probe(UID)
    assert identity["size"] == CAP and identity["offset"] == APP
    assert identity["usb_serial"] == UID
    assert m.read(UID, 137) == bytes(board.flash[APP:APP+137])
    new = bytes(range(17)) * 47
    m.write(UID, new)
    assert board.flash[APP:APP+2048] == new.ljust(2048,b"\xff")
    assert board.flash[:APP] == boot_bytes
    assert [v for k, r, v, i in board.transfers if (k, r) == (0x21, 1)] == list(range(32))
    assert board.state == 2
    m.boot(UID)
    assert board.transfers[-1][:2] == (0x21, 0)


@pytest.mark.parametrize("fault", ["different-boot", "wrong-layout", "wrong-size", "duplicate", "different-uid",
                                    "upload-relative", "interrupted"])
def test_minima_refuses_ambiguous_or_unproven_target_before_writing(lab, fault):
    m, board, devices = lab
    if fault == "different-boot":
        board.flash[501] ^= 1
    elif fault == "wrong-layout":
        board.code_descriptor = "@DataFlash /0x08000000/8*1Kg"
    elif fault == "wrong-size":
        board.extras = bytes.fromhex("092107e80300010101")
    elif fault == "duplicate":
        devices.append(Device(0x0369))
    elif fault == "different-uid":
        board.serial_number = "1" * 32
    elif fault == "upload-relative":
        # Unknown loader returns app vectors at block zero.
        board.flash[:APP] = board.flash[APP:2*APP]
    else:
        board.state = 5
    with pytest.raises((ValueError, OSError)):
        m.write(UID, b"x"*128)
    assert not any(k == 0x21 and r == 1 for k,r,_,_ in board.transfers)


def test_selected_runtime_detaches_to_the_same_uid_only(lab):
    m, board, devices = lab
    runtime = Device(0x0069)
    runtime.extras = bytes.fromhex("09210de80300100101")
    other = Device(0x0369, "1"*32)
    devices[:] = [runtime, other]
    runtime.detached = lambda: devices.__setitem__(slice(None), [board, other])
    assert m.probe(UID)["usb_serial"] == UID
    assert not other.transfers and m.dfu_serials() == {UID,"1"*32}
    assert any((k,r) == (0x21,0) for k,r,_,_ in runtime.transfers)


@pytest.mark.parametrize("readiness", ["delayed", "unreadable", "duplicate"])
def test_dfu_transition_waits_for_a_unique_readable_uid(lab, monkeypatch, readiness):
    m, board, devices = lab
    runtime = Device(m.RUNTIME)
    runtime.extras = bytes.fromhex("09210de80300100101")
    devices[:] = [runtime]
    board.serial_number = None
    runtime.detached = lambda: devices.__setitem__(slice(None), [board])
    now = [0.0]
    monkeypatch.setattr(m, "monotonic", lambda: now[0])

    def advance(seconds):
        now[0] += seconds
        if now[0] >= 0.7 and readiness != "unreadable":
            board.serial_number = UID
            if readiness == "duplicate" and len(devices) == 1:
                devices.append(Device(m.BOOTLOADER, UID))

    monkeypatch.setattr(m, "sleep", advance)
    if readiness == "delayed":
        assert m.probe(UID)["usb_serial"] == UID
    else:
        with pytest.raises((ValueError, TimeoutError), match="serial"):
            m.probe(UID)
        assert not board.transfers
    assert 0.7 <= now[0] <= 9


def test_download_error_never_retries_or_manifests_and_corruption_fails_verification(lab):
    m, board, _ = lab
    board.fail_after = 3
    with pytest.raises(OSError):
        m.write(UID, b"a"*211)
    blocks = [v for k,r,v,_ in board.transfers if (k,r) == (0x21,1)]
    assert blocks == [0,1,2,3]
    board.state, board.fail_after, board.corrupt = 2, None, True
    with pytest.raises(ValueError, match="RESET"):
        m.write(UID, b"b"*300)
    # Host-only reconnect can reset the DFU class and give it a new address
    # while external board power keeps the loader's partial page buffer intact.
    board.address += 1
    assert len(board.staged) == 3 * 64
    with pytest.raises(ValueError, match="RESET"):
        m.write(UID, b"b"*300)
    assert [v for k,r,v,_ in board.transfers if (k,r) == (0x21,1)] == blocks
    board.staged.clear()  # physical reset confirmed by the operator
    m.confirm_physical_reset(UID)
    with pytest.raises(ValueError, match="read-back"):
        m.write(UID, b"b"*300)
    board.corrupt = False  # completed previous transfer is safe to roll back
    m.write(UID, b"a"*211)


def test_boot_only_agent_restart_requires_a_fresh_instance_before_programming(lab):
    m, board, _ = lab
    m._generations.clear()
    with pytest.raises(ValueError, match="RESET"):
        m.probe(UID)
    assert not any(k == 0x21 and r == 1 for k,r,_,_ in board.transfers)
    board.address += 1
    with pytest.raises(ValueError, match="RESET"):
        m.write(UID, b"fresh"*50)
    m.confirm_physical_reset(UID)
    assert not any(k == 0x21 and r in (0, 1) for k,r,_,_ in board.transfers)
    m.write(UID, b"fresh"*50)
    assert board.flash[APP:APP+250] == b"fresh"*50


@pytest.mark.parametrize("fault", ["duplicate", "unavailable", "unknown-hash", "no-address",
                                   "no-bus", "download", "upload", "wrong-uid"])
def test_physical_reset_confirmation_requires_exact_single_idle_stock_loader(lab, fault):
    m, board, devices = lab
    m._generations.clear()
    if fault == "duplicate":
        devices.append(Device(0x0369))
    elif fault == "unavailable":
        devices.clear()
    elif fault == "unknown-hash":
        board.flash[145] ^= 1
    elif fault == "no-address":
        board.address = None
    elif fault == "no-bus":
        board.bus = None
    elif fault == "download":
        board.state = 5
    elif fault == "upload":
        board.state = 9
    else:
        board.serial_number = "3" * 32
    with pytest.raises(ValueError):
        m.confirm_physical_reset(UID)
    with pytest.raises(ValueError):
        m.write(UID, b"pending")
    assert not any(k == 0x21 and r in (0, 1) for k,r,_,_ in board.transfers)
    if fault in ("download", "upload"):
        assert not any(k == 0x21 for k,r,_,_ in board.transfers)


def test_confirm_on_runtime_leaves_board_for_normal_controlled_detach(lab):
    m, board, devices = lab
    runtime = Device(0x0069)
    runtime.extras = bytes.fromhex("09210de80300100101")
    devices[:] = [runtime]
    m.confirm_physical_reset(UID)
    assert not runtime.transfers
    devices[:] = [board]  # runtime disappeared without our controlled DETACH
    with pytest.raises(ValueError, match="RESET"):
        m.probe(UID)
    devices[:] = [runtime]
    runtime.detached = lambda: devices.__setitem__(slice(None), [board])
    assert m.probe(UID)["usb_serial"] == UID


def test_explicit_trust_ends_when_host_address_changes_or_device_boots(lab):
    m, board, _ = lab
    m.confirm_physical_reset(UID)
    board.address += 1
    with pytest.raises(ValueError, match="RESET"):
        m.probe(UID)
    m.confirm_physical_reset(UID)
    m.boot(UID)
    with pytest.raises(ValueError, match="RESET"):
        m.write(UID, b"unconfirmed")


@pytest.mark.parametrize("pid", [0x0369, 0x0069])
def test_unreadable_minima_identity_cannot_be_excluded_as_a_duplicate(lab, pid):
    m, board, devices = lab

    class Anonymous:
        idProduct = pid

        @property
        def serial_number(self):
            raise m.usb.core.USBError("Access denied")

    devices.append(Anonymous())
    assert m.dfu_serials() == {UID}  # passive discovery tolerates inaccessible devices
    with pytest.raises(ValueError, match="serial"):
        m.write(UID, b"ambiguous")
    assert not board.transfers


def test_many_small_transfers_cannot_outlive_the_usb_session_deadline(lab, monkeypatch):
    m, board, _ = lab
    now = [0.0]
    monkeypatch.setattr(m, "monotonic", lambda: now[0])
    dfu = m._DFU(board, 0)
    now[0] = 600
    before = list(board.transfers)
    with pytest.raises(TimeoutError):
        dfu.upload(APP, 64)
    assert board.transfers == before
