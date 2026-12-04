"""One bounded external programmer lifecycle, including late-launch cancellation."""
import asyncio
import os
import subprocess
import sys


async def run_programmer(adapter, arguments):
    adapter.programmer_idle = False
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" and getattr(sys, "frozen", False) else {}
    spawn = asyncio.create_task(asyncio.create_subprocess_exec(*arguments, stdout=asyncio.subprocess.PIPE,
                                stderr=asyncio.subprocess.STDOUT, limit=16384, **options))
    try:
        process = await asyncio.shield(spawn)
    except asyncio.CancelledError:
        try:
            process = await spawn
        except Exception:
            adapter.programmer_idle = True
        else:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.communicate()
            adapter.programmer_idle = True
        raise
    except BaseException:
        adapter.programmer_idle = True
        raise
    tail = bytearray()

    async def consume():
        while chunk := await process.stdout.read(4096):
            tail.extend(chunk)
            del tail[:-4096]
        return await process.wait()

    try:
        result = await asyncio.wait_for(consume(), 180)
        if result:
            raise RuntimeError("Programmer failed: " + tail.decode("utf-8", "replace")[-1000:])
        return tail.decode("utf-8", "replace")
    except BaseException:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.communicate()
        raise
    finally:
        adapter.programmer_idle = process.returncode is not None
