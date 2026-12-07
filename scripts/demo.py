#!/usr/bin/env python3
"""Start a loopback-only coordinator and two simulated device hosts."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen
import webbrowser


ROOT = Path(__file__).resolve().parents[1]


def load_config(directory: Path) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "demo-config.json"
    if path.exists():
        value = json.loads(path.read_text(encoding="utf-8"))
        if set(value.get("agent_keys", {})) != {"lab-alpha", "lab-beta"}:
            raise ValueError(f"Invalid demo configuration: {path}")
        return value
    value = {
        "admin_email": "admin@virtualdevice.local",
        "admin_password": secrets.token_urlsafe(32),
        "agent_keys": {name: secrets.token_urlsafe(32) for name in ("lab-alpha", "lab-beta")},
    }
    # Exclusive creation keeps an existing configuration intact.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
    return value


def server_environment(directory: Path, port: int) -> dict[str, str]:
    config = load_config(directory)
    return {
        **os.environ,
        "PYTHONUNBUFFERED": "1",
        "VD_DATABASE": str(directory / "demo.sqlite3"),
        "VD_AGENT_KEYS": json.dumps(config["agent_keys"]),
        "VD_DEMO": "true",
        "VD_SECURE_COOKIES": "false",
        "VD_ALLOWED_ORIGINS": f"http://127.0.0.1:{port},http://localhost:{port}",
        "VD_ADMIN_EMAIL": config["admin_email"],
        "VD_ADMIN_PASSWORD": config["admin_password"],
        "VD_FRONTEND_DIR": str(ROOT / "frontend" / "dist"),
    }


@contextmanager
def instance_lock(directory: Path):
    """Hold an OS lock, automatically released even if the supervisor crashes."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "demo.lock").open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("A demo is already using this state directory.") from exc
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def supervise(directory: Path, port: int, open_browser: bool) -> int:
    if not (ROOT / "frontend" / "dist" / "index.html").is_file():
        raise RuntimeError("Frontend build missing. Run scripts/setup.ps1 (Windows) or scripts/setup.sh (Linux).")
    # Do not attach to or terminate an unrelated service already on this port.
    with socket.socket() as check:
        check.bind(("127.0.0.1", port))
    environment = server_environment(directory, port)
    config = load_config(directory)
    log_dir = directory / "logs"
    log_dir.mkdir(exist_ok=True)
    children: list[subprocess.Popen] = []
    streams = []
    stopping = False

    def stop_signal(_signum, _frame):
        nonlocal stopping
        stopping = True

    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, stop_signal)

    def spawn(name: str, args: list[str], env: dict[str, str]):
        log = (log_dir / f"{name}.log").open("w", encoding="utf-8")
        streams.append(log)
        child = subprocess.Popen([sys.executable, *args], cwd=ROOT, env=env,
                                 stdout=log, stderr=subprocess.STDOUT)
        children.append(child)
        return child

    try:
        server = spawn("server", [
            "-m", "uvicorn", "virtualdevice.server.app:app", "--host", "127.0.0.1",
            "--port", str(port), "--workers", "1", "--ws-max-size", "8388608",
        ], environment)
        url = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline and not stopping:
            if server.poll() is not None:
                raise RuntimeError(f"Coordinator stopped. See {log_dir / 'server.log'}")
            try:
                with urlopen(url + "/api/health", timeout=0.5) as response:
                    if response.status == 200:
                        break
            except (URLError, TimeoutError):
                time.sleep(0.15)
        else:
            if not stopping:
                raise RuntimeError("Coordinator did not become ready within 25 seconds.")
        if stopping:
            return 0
        for agent_id, name in (("lab-alpha", "Workstation A"), ("lab-beta", "Workstation B")):
            spawn(agent_id, [
                "-m", "virtualdevice.agent", "--server", f"ws://127.0.0.1:{port}",
                "--id", agent_id, "--name", name, "--token-env", "VD_AGENT_TOKEN",
                "--simulate", "--state-dir", str(directory / agent_id),
            ], {**environment, "VD_AGENT_TOKEN": config["agent_keys"][agent_id]})
        print(f"\nVirtualDevice is running at {url}", flush=True)
        print("Choose the operator or viewer demo on the login screen. All four boards are simulated.", flush=True)
        print(f"Logs: {log_dir}\nPress Ctrl+C to stop all three processes.\n", flush=True)
        if open_browser:
            webbrowser.open(url)
        while not stopping:
            for child in children:
                if child.poll() is not None:
                    raise RuntimeError(f"A component exited ({child.returncode}). Inspect logs in {log_dir}.")
            time.sleep(0.3)
        return 0
    finally:
        # These are only the child processes created by this supervisor.
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)
        for stream in streams:
            stream.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--state-dir", type=Path, default=ROOT / ".local")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    try:
        with instance_lock(args.state_dir.resolve()):
            return supervise(args.state_dir.resolve(), args.port, not args.no_browser)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"VirtualDevice: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
