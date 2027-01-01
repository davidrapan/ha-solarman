"""Experimental support for LSW-5 loggers in `Transparency` mode (raw Modbus RTU over TCP).

The firmware (verified only on LSW5BLE_32_0432_1.02-D1) resets `AT+NETP` to UDP about 20 seconds after
it was set. Established TCP links survive that, new ones stay silent until `AT+NETP` is applied again.
That is possible without a password using the HiFlying AT protocol on UDP port 48899.
"""
import socket
import asyncio

from logging import getLogger
from dataclasses import dataclass
from weakref import WeakValueDictionary
from contextlib import asynccontextmanager

from ..const import DISCOVERY_PORT, DISCOVERY_MESSAGE, IP_ANY

_LOGGER = getLogger(__name__)

AT_TIMEOUT = 2.0
AT_ATTEMPTS = 2

@dataclass(frozen = True)
class ExperimentalConfig:
    netp_mode: str # Role of the logger: "server" (we connect to it) or "client" (it connects to us)
    listen_port: int
    local_ip: str

def netp_server(port: int):
    return f"TCP,Server,{port},{IP_ANY}"

def netp_client(port: int, local_ip: str):
    return f"TCP,Client,{port},{local_ip}"

async def async_resolve(host: str) -> str:
    return (await asyncio.get_running_loop().getaddrinfo(host, None, family = socket.AF_INET))[0][4][0]

class _AtSession(asyncio.DatagramProtocol):
    def __init__(self, host_ip: str, timeout: float):
        self._host_ip = host_ip
        self._timeout = timeout
        self._replies: asyncio.Queue[str] = asyncio.Queue()

    def connection_made(self, transport):
        self._transport = transport

    def datagram_received(self, data, addr):
        if addr[0] != self._host_ip:
            _LOGGER.debug(f"[{self._host_ip}] AT: Ignoring datagram from {addr[0]}")
            return
        self._replies.put_nowait(data.decode("latin1").strip(" \r\n\0"))

    def error_received(self, e):
        _LOGGER.debug(f"[{self._host_ip}] AT: {e!r}")

    def send(self, message: bytes):
        self._transport.sendto(message, (self._host_ip, DISCOVERY_PORT))

    def _is_discovery(self, reply: str):
        return len(reply.split(',')) == 3 and not reply.startswith('+')

    async def _reply(self, discovery: bool) -> str | None:
        try:
            async with asyncio.timeout(self._timeout):
                # A delayed answer to a repeated discovery message must not be taken for an answer to a command
                while self._is_discovery(reply := await self._replies.get()) != discovery:
                    _LOGGER.debug(f"[{self._host_ip}] AT: Ignoring unexpected reply {reply!r}")
                return reply
        except TimeoutError:
            return None

    async def discover(self) -> str | None:
        for _ in range(AT_ATTEMPTS):
            self.send(DISCOVERY_MESSAGE[0])
            if (reply := await self._reply(True)) is not None:
                return reply
        return None

    async def command(self, command: str) -> str | None:
        # LSW5BLE_32_0432_1.02-D1 accepts "\n" as terminator, other HiFlying firmwares might require "\r"
        self.send(f"{command}\n".encode("ascii"))
        return await self._reply(False)

_LOCKS: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

@asynccontextmanager
async def _at_session(host_ip: str, timeout: float):
    async with _LOCKS.setdefault(host_ip, asyncio.Lock()):
        transport, session = await asyncio.get_running_loop().create_datagram_endpoint(lambda: _AtSession(host_ip, timeout), local_addr = (IP_ANY, 0))
        try:
            yield session
        finally:
            session.send(b"AT+Q\n")
            transport.close()

async def _async_command(host_ip: str, command: str, timeout: float) -> tuple[bool, str]:
    async with _at_session(host_ip, timeout) as session:
        if await session.discover() is None:
            _LOGGER.debug(f"[{host_ip}] {command}: No reply to discovery")
            return False, "<no discovery reply>"
        session.send(b"+ok")
        reply = await session.command(command) or ""
    _LOGGER.debug(f"[{host_ip}] {command}: {reply!r}")
    return reply.startswith("+ok"), reply

async def async_set_netp(host_ip: str, netp_value: str, timeout: float = AT_TIMEOUT) -> tuple[bool, str]:
    """Set network parameters of the logger, returns success and its reply."""
    ok, reply = await _async_command(host_ip, f"AT+NETP={netp_value}", timeout)
    if not ok and not reply.startswith('<'):
        _LOGGER.warning(f"[{host_ip}] Logger did not accept AT+NETP={netp_value}: {reply or 'empty reply'}")
    return ok, reply

async def async_query_uart(host_ip: str, timeout: float = AT_TIMEOUT) -> int | None:
    """Read baud rate of the logger, not every firmware permits that."""
    ok, reply = await _async_command(host_ip, "AT+UART", timeout)
    return int(rate) if ok and (rate := reply.partition('=')[2].split(',')[0].strip()).isdigit() else None

async def async_read_serial(host_ip: str, timeout: float = AT_TIMEOUT) -> int | None:
    async with _at_session(host_ip, timeout) as session:
        reply = await session.discover()
    return int(serial) if reply and (serial := reply.split(',')[2].strip()).isdigit() else None
