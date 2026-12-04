"""Caterina wire emulator and two USB sockets shared by protocol and system tests."""
from types import SimpleNamespace

import pytest


LOCATION = "1-3.2"
SIZE = 28672
PAGE = 128
OLD = b"\x01\xc0\xff\xff\x00\x00" + bytes([0x41]) * (SIZE - 6)
NEW = OLD[:6] + bytes([0x19]) * (SIZE - 6)


def port(path, pid, location):
    return SimpleNamespace(device=path, vid=0x2341, pid=pid, location=location, serial_number=None,
                           description="Arduino Micro")


class Board:
    def __init__(self):
        self.app = port("COM3", 0x8037, LOCATION + ":x.0")
        self.boot = port("COM8", 0x0037, LOCATION)
        self.other = port("COM5", 0x0037, "1-4")
        self.ports = [self.app, self.other]
        self.flash = bytearray(OLD + b"\x72" * 4096)
        self.programs = []
        self.opens = []
        self.signature = b"\x87\x95\x1e"
        self.fuse = 0xd8
        self.corrupt = False
        self.disconnect = False

    def wire(self, **kwargs):
        return Wire(self, **kwargs)


class Wire:
    def __init__(self, board, port, baudrate, **_):
        self.board = board
        self.port = port
        self.baudrate = baudrate
        self.addr = 0
        self.reply = b""
        self.is_open = False
        self._dtr = False

    def open(self):
        self.is_open = True
        self.board.opens.append(self.port)

    def close(self):
        self.is_open = False

    @property
    def dtr(self):
        return self._dtr

    @dtr.setter
    def dtr(self, value):
        if self.is_open and self.port == "COM3" and self.baudrate == 1200 and self._dtr and not value:
            self.board.ports = [self.board.other, self.board.boot]
        self._dtr = value

    def write(self, packet):
        assert self.is_open and self.port == "COM8"
        op, board = packet[:1], self.board
        if op == b"S":
            self.reply = b"CATERIN"
        elif op == b"s":
            self.reply = board.signature
        elif op == b"N":
            self.reply = bytes([board.fuse])
        elif op == b"b":
            self.reply = b"Y\x00\x80"
        elif op == b"A":
            self.addr = 2 * int.from_bytes(packet[1:], "big")
            self.reply = b"\r"
        elif op in (b"g", b"B"):
            count = int.from_bytes(packet[1:3], "big")
            assert packet[3:4] == b"F" and self.addr + count <= SIZE
            if op == b"g":
                self.reply = bytes(board.flash[self.addr:self.addr + count])
            else:
                assert count == PAGE and self.addr % PAGE == 0 and len(packet) == PAGE + 4
                board.programs.append(self.addr)
                board.flash[self.addr:self.addr+PAGE] = packet[4:]
                if self.addr == PAGE and board.corrupt:
                    board.flash[self.addr] ^= 1
                    board.corrupt = False
                if self.addr == PAGE and board.disconnect:
                    raise OSError("USB unplugged")
                self.reply = b"\r"
            self.addr += count
        elif op == b"E":
            board.ports = [board.app, board.other]
            self.reply = b"\r"
        else:
            pytest.fail(f"unexpected AVR109 command {op!r}")
        return len(packet)

    def read(self, count):
        result, self.reply = self.reply[:count], self.reply[count:]
        return result
