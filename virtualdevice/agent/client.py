"""Authenticated bounded WebSocket transport; control frames are never retried."""
import asyncio
import json
import logging
import random
import socket as network_socket
import ssl
import time

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from virtualdevice.heartbeat import (
    AGENT_HEARTBEAT_ACK_TIMEOUT_CODE,
    DEFAULT_HEARTBEAT_INTERVAL,
    DEFAULT_HEARTBEAT_TIMEOUT,
    MAX_HEARTBEAT_INTERVAL,
    MAX_HEARTBEAT_TIMEOUT,
    MIN_HEARTBEAT_INTERVAL,
    MIN_HEARTBEAT_TIMEOUT,
    MIN_HEARTBEAT_TIMEOUT_MULTIPLE,
)
from .runtime import Agent


logger = logging.getLogger(__name__)


class AgentConnectionRejected(Exception):
    """The panel rejected the desktop Agent's saved connection."""


class _HeartbeatTimeout(TimeoutError):
    def __init__(self, ack_age):
        super().__init__("Coordinator heartbeat timeout")
        self.ack_age = ack_age


def _connection_problem(error):
    # Only report structured fields. Exception text, response bodies, headers and
    # WebSocket close reasons can contain credentials or peer-controlled text.
    if isinstance(error, InvalidStatus):
        status = error.response.status_code
        return f"http_status={status}", f"Sunucu bağlantıyı açamadı (HTTP {status})."
    if isinstance(error, _HeartbeatTimeout):
        return f"heartbeat_timeout ack_age_s={error.ack_age:.1f}", "Sunucudan heartbeat yanıtı alınamadı."
    if isinstance(error, ConnectionClosed):
        received = error.rcvd.code if error.rcvd else None
        sent = error.sent.code if error.sent else None
        if error.sent and sent == 1011 and not error.rcvd_then_sent and error.sent.reason == "keepalive ping timeout":
            return "websocket_keepalive_timeout", "WebSocket canlılık denetimi zaman aşımına uğradı."
        return f"websocket_closed received_close_code={received} sent_close_code={sent}", "Sunucu bağlantısı kesildi."
    if isinstance(error, network_socket.gaierror):
        return f"dns_lookup_failed errno={error.errno}", "Sunucu adresi DNS ile çözülemedi."
    if isinstance(error, ssl.SSLError):
        return "tls_error", "Sunucuyla güvenli bağlantı kurulamadı."
    if isinstance(error, TimeoutError):
        return "connection_timeout", "Sunucuya bağlanma zaman aşımına uğradı."
    if isinstance(error, OSError):
        return f"network_error errno={error.errno}", "Sunucuya ağ üzerinden ulaşılamadı."
    return f"unexpected_error type={type(error).__name__}", "Agent bağlantısında beklenmeyen hata oluştu."


class AgentClient:
    def __init__(self, agent, heartbeat_interval=DEFAULT_HEARTBEAT_INTERVAL,
                 heartbeat_timeout=DEFAULT_HEARTBEAT_TIMEOUT, *, stop_on_rejection=False):
        self.agent = agent
        self._heartbeat_fallback = (heartbeat_interval, heartbeat_timeout)
        self.heartbeat_interval = heartbeat_interval
        self.heartbeat_timeout = heartbeat_timeout
        self.last_ack = 0.0
        self.stop_on_rejection = stop_on_rejection
        self.reconnect_status = None

    def _apply_heartbeat(self, settings):
        if not isinstance(settings, dict):
            return False
        interval = settings.get("interval_seconds")
        timeout = settings.get("timeout_seconds")
        if not (
            type(interval) is int and MIN_HEARTBEAT_INTERVAL <= interval <= MAX_HEARTBEAT_INTERVAL
            and type(timeout) is int and MIN_HEARTBEAT_TIMEOUT <= timeout <= MAX_HEARTBEAT_TIMEOUT
            and timeout >= MIN_HEARTBEAT_TIMEOUT_MULTIPLE * interval
        ) or (interval, timeout) == (self.heartbeat_interval, self.heartbeat_timeout):
            return False
        self.heartbeat_interval, self.heartbeat_timeout = interval, timeout
        return True

    async def run(self, stop_event=None):
        stop_event = stop_event or asyncio.Event()
        delay = 0.5
        try:
            await self.agent.start()
            while not stop_event.is_set():
                problem = None
                rejected = False
                try:
                    async with connect(self.agent.config.websocket_url,
                        additional_headers={"Authorization": "Bearer " + self.agent.config.token},
                        max_size=8 * 1024 * 1024, max_queue=16, open_timeout=10,
                        close_timeout=2, ping_interval=10, ping_timeout=20) as socket:
                        await socket.send(json.dumps({**self.agent.hello(), "heartbeat_settings_supported": True}))
                        welcome = json.loads(await asyncio.wait_for(socket.recv(), 10))
                        if not isinstance(welcome, dict) or welcome.get("type") != "welcome" or not isinstance(welcome.get("connection_id"), str) or not 1 <= len(welcome["connection_id"]) <= 128:
                            raise ValueError("Invalid Agent welcome")
                        self.heartbeat_interval, self.heartbeat_timeout = self._heartbeat_fallback
                        self._apply_heartbeat(welcome.get("heartbeat"))
                        self.agent.connected(welcome["connection_id"])
                        snapshot = self.agent.state_snapshot()
                        self.last_ack = time.monotonic()
                        # Send directly: bounded event capacity must not drop a
                        # history larger than the queue or handshake transitions.
                        for frame in snapshot:
                            await socket.send(json.dumps(frame))
                        await self._replay(socket, welcome.get("resume", {}))
                        delay = 0.5
                        self.reconnect_status = None
                        logger.info("Agent connected (heartbeat_interval_s=%g, heartbeat_timeout_s=%g)",
                                    self.heartbeat_interval, self.heartbeat_timeout)
                        await self._session(socket, stop_event)
                        if not stop_event.is_set():
                            rejected = socket.close_code == 4401
                            if self.agent.congested.is_set():
                                problem = ("send_queue_full", "Agent gönderim kuyruğu doldu.")
                            else:
                                problem = (f"websocket_closed close_code={socket.close_code}", "Sunucu bağlantısı kesildi.")
                except (AgentConnectionRejected, asyncio.CancelledError):
                    raise
                except Exception as error:
                    problem = _connection_problem(error)
                    rejected = (
                        isinstance(error, InvalidStatus) and error.response.status_code in {401, 403}
                        or isinstance(error, ConnectionClosed) and error.rcvd and error.rcvd.code == 4401
                    )
                finally:
                    self.agent.disconnected()
                if not stop_event.is_set():
                    retry_in = delay + random.uniform(0, delay * 0.25)
                    if problem is not None:
                        detail, text = problem
                        if rejected and self.stop_on_rejection:
                            logger.warning("Agent connection rejected (%s)", detail)
                            raise AgentConnectionRejected(text)
                        self.reconnect_status = text + " Yeniden deneniyor…"
                        logger.warning("Agent connection unavailable (%s), retry_in_s=%.1f", detail, retry_in)
                    try:
                        await asyncio.wait_for(stop_event.wait(), retry_in)
                    except TimeoutError:
                        pass
                    delay = min(30, delay * 2)
        finally:
            await self.agent.stop()

    async def _replay(self, socket, resume):
        if not isinstance(resume, dict):
            raise ValueError("Invalid replay cursor")
        for device in self.agent.devices.values():
            cursor = resume.get(device.id, {})
            if not isinstance(cursor, dict):
                raise ValueError("Invalid replay cursor")
            after = cursor.get("after", 0)
            if type(after) is not int or after < 0:
                raise ValueError("Invalid replay sequence")
            records, gap = device.buffer.replay(cursor.get("stream_id"), after)
            if gap:
                await socket.send(json.dumps({"type": "gap", "device_id": device.id,
                    "stream_id": device.buffer.stream_id, "oldest_seq": device.buffer.oldest_seq,
                    "latest_seq": device.buffer.last_seq}))
            for record in records:
                await socket.send(json.dumps({"type": "serial", "record": record, "replayed": True}))

    async def _session(self, socket, stop):
        heartbeat_changed = asyncio.Event()

        async def send():
            while True:
                message = await self.agent.events.get()
                await socket.send(json.dumps(message))

        async def receive():
            async for raw in socket:
                message = json.loads(raw)
                if not isinstance(message, dict):
                    raise ValueError("Invalid Agent frame")
                if message.get("type") == "heartbeat_ack":
                    self.last_ack = time.monotonic()
                    if self._apply_heartbeat(message.get("heartbeat")):
                        heartbeat_changed.set()
                else:
                    ack = await self.agent.handle(message)
                    self.agent.publish(ack)

        async def heartbeat():
            last_sent = time.monotonic()
            while True:
                next_send = last_sent + self.heartbeat_interval
                wait = next_send - time.monotonic()
                if wait > 0:
                    try:
                        await asyncio.wait_for(heartbeat_changed.wait(), wait)
                    except TimeoutError:
                        pass
                    else:
                        heartbeat_changed.clear()
                        continue
                last_sent = time.monotonic()
                ack_age = last_sent - self.last_ack
                if ack_age > self.heartbeat_timeout:
                    raise _HeartbeatTimeout(ack_age)
                self.agent.publish({"type": "heartbeat"})

        tasks = [asyncio.create_task(send()), asyncio.create_task(receive()), asyncio.create_task(heartbeat()),
                 asyncio.create_task(stop.wait()), asyncio.create_task(self.agent.congested.wait()),
                 asyncio.create_task(socket.wait_closed())]
        close_code = 1000
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            # Invalidate immediately, before close handshake or task cancellation.
            self.agent.disconnected()
            for task in done:
                task.result()
        except _HeartbeatTimeout:
            close_code = AGENT_HEARTBEAT_ACK_TIMEOUT_CODE
            raise
        finally:
            self.agent.disconnected()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await socket.close(code=1013 if self.agent.congested.is_set() else close_code)


async def run_agent(config, stop_event=None):
    await AgentClient(Agent(config)).run(stop_event)
