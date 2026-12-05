import argparse
import asyncio
import logging
import os
from pathlib import Path

from .client import run_agent
from .config import AgentConfig


def parser():
    cli = argparse.ArgumentParser(description="VirtualDevice serial Agent (real hardware or explicitly labelled simulator)")
    cli.add_argument("--server", required=True)
    cli.add_argument("--id", required=True, dest="agent_id")
    cli.add_argument("--name", required=True)
    cli.add_argument("--token-env", default="VD_AGENT_TOKEN", help="Environment variable holding this Agent's secret")
    cli.add_argument("--simulate", action="store_true")
    cli.add_argument("--state-dir", type=Path, required=True)
    cli.add_argument("--ports", default="", help="Comma-separated serial port allowlist")
    cli.add_argument("--baudrate", type=int, default=115200)
    cli.add_argument("--flash-port", help="Only this explicitly configured ESP32 port permits programming/reset")
    cli.add_argument("--board", dest="boards", action="append", default=[], metavar="PROFILE=IDENTITY",
                     help="Bind esp32, nucleo-f446re, uno-r3 or uno-r4-minima by serial, or micro by location:USB_LOCATION")
    cli.add_argument("--auto-boards", action="store_true",
                     help="Detect Arduino Micro, Uno R3 and Uno R4 Minima programming profiles from USB")
    cli.add_argument("--flash-offset", type=lambda value: int(value, 0), default=0x10000)
    cli.add_argument("--allow-insecure", action="store_true", help="Explicit non-loopback plaintext development override")
    return cli


def main():
    cli = parser()
    args = cli.parse_args()
    try:
        config = AgentConfig(server=args.server, agent_id=args.agent_id, name=args.name,
            token=os.environ.get(args.token_env, ""), simulate=args.simulate, state_dir=args.state_dir,
            ports=tuple(p.strip() for p in args.ports.split(",") if p.strip()), baudrate=args.baudrate,
            flash_port=args.flash_port, flash_offset=args.flash_offset, allow_insecure=args.allow_insecure,
            boards=tuple(args.boards), auto_boards=args.auto_boards)
    except ValueError as error:
        cli.error(str(error))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        asyncio.run(run_agent(config))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
