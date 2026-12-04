"""Kernel lifetime lock; the state directory must have exactly one local owner."""
import os
import time
from pathlib import Path


class StateDirectoryLock:
    def __init__(self, state_dir):
        directory = Path(state_dir)
        directory.mkdir(parents=True, exist_ok=True)
        self.file = (directory / "agent.lock").open("a+b")
        os.set_inheritable(self.file.fileno(), False)
        if self.file.seek(0, os.SEEK_END) == 0:
            self.file.write(b"\0")
            self.file.flush()
        self.file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                # TerminateProcess/wait can precede final kernel handle cleanup
                # by a few milliseconds. Bounded retry handles restart races;
                # a still-live owner remains exclusively locked and is rejected.
                for attempt in range(5):
                    try:
                        self.file.seek(0)
                        msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if attempt == 4:
                            raise
                        time.sleep(0.05)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.file.close()
            self.file = None
            raise ValueError("Agent state directory is already in use by another process") from error

    def close(self):
        if self.file is not None:
            self.file.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
            finally:
                self.file.close()
                self.file = None
