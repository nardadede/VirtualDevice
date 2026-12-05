from collections import deque
from datetime import datetime, timezone
import json
import math
import uuid


def timestamp():
    return datetime.now(timezone.utc).isoformat()


class LineParser:
    """Discard oversized line tails instead of growing memory without bound."""

    def __init__(self, max_line=4096):
        self.max_line = max_line
        self.pending = bytearray()
        self.truncated = False

    def feed(self, data):
        lines = []
        for byte in data:
            if byte == 10:
                lines.append((self.pending.rstrip(b"\r").decode("utf-8", errors="replace"), self.truncated))
                self.pending.clear()
                self.truncated = False
            elif len(self.pending) < self.max_line:
                self.pending.append(byte)
            else:
                self.truncated = True
        return lines


class SerialBuffer:
    def __init__(self, device_id, capacity=2000):
        self.device_id = device_id
        self.stream_id = str(uuid.uuid4())
        self.records = deque(maxlen=capacity)
        self.last_seq = 0

    @staticmethod
    def telemetry(text):
        try:
            value = json.loads(text)
        except (ValueError, RecursionError):
            return {}
        if not isinstance(value, dict):
            return {}
        result = {}
        for key, number in list(value.items())[:32]:
            if not isinstance(key, str) or len(key) > 64 or type(number) not in (int, float):
                continue
            try:
                if math.isfinite(number):
                    result[key] = number
            except OverflowError:
                pass
        return result

    def append(self, direction, text):
        self.last_seq += 1
        record = {"device_id": self.device_id, "stream_id": self.stream_id, "seq": self.last_seq,
                  "timestamp": timestamp(), "direction": direction, "text": text[:4096]}
        telemetry = self.telemetry(record["text"]) if direction == "rx" else {}
        if telemetry:
            record["telemetry"] = telemetry
        self.records.append(record)
        return record

    @property
    def oldest_seq(self):
        return self.records[0]["seq"] if self.records else self.last_seq + 1

    def replay(self, stream_id, after):
        mismatch = stream_id != self.stream_id
        gap = mismatch or after < self.oldest_seq - 1 or after > self.last_seq
        return [r for r in self.records if mismatch or r["seq"] > after], gap
