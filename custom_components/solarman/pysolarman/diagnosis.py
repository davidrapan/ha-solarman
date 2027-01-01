"""Explains why a logger with the experimental options enabled does not answer (read-only, no password)."""
import struct
import asyncio

from enum import StrEnum
from logging import getLogger

from . import Solarman, PROTOCOL
from .umodbus.client.serial import rtu
from .transparency import AT_TIMEOUT, async_read_serial, async_query_uart, async_set_netp, netp_server

_LOGGER = getLogger(__name__)

PROBE_PORT = 8899
PROBE_TIMEOUT = 4.0 # Loggers deliver the status 0500 after about 2 seconds
FACTORY_BAUD_RATE = 115200

class Finding(StrEnum):
    DATA_COLLECTION = "data_collection"
    BAUD_RATE = "baud_rate"

def _request_frame(host_ip: str, serial: int, slave: int) -> bytes:
    return Solarman(host_ip, PROBE_PORT, "tcp", serial, slave, 0).request_frame(rtu.read_holding_registers(slave, 0, 1))

async def _read_v5_frame(reader: asyncio.StreamReader) -> bool:
    header = await reader.readexactly(3)
    if header[:1] != PROTOCOL.START:
        return False
    frame = header + await reader.readexactly(struct.unpack("<H", header[1:])[0] + 10)
    return frame[-1:] == PROTOCOL.END and frame[-2] == Solarman._calculate_checksum(frame[1:-2])

async def _speaks_v5(host_ip: str, serial: int, slave: int) -> bool:
    writer = None
    try:
        async with asyncio.timeout(PROBE_TIMEOUT):
            reader, writer = await asyncio.open_connection(host_ip, PROBE_PORT)
            writer.write(_request_frame(host_ip, serial, slave))
            return await _read_v5_frame(reader)
    except (OSError, asyncio.IncompleteReadError) as e:
        _LOGGER.debug(f"[{host_ip}] Solarman V5 probe: {e!r}")
        return False
    finally:
        if writer:
            writer.transport.abort()

async def async_diagnose(host_ip: str, slave: int = 1, listen: bool = False) -> Finding | None:
    """Requires that the link to the logger is closed. Use `listen` if the logger was told to be a TCP client."""
    serial = await async_read_serial(host_ip, AT_TIMEOUT)
    if listen and serial is not None:
        await async_set_netp(host_ip, netp_server(PROBE_PORT), AT_TIMEOUT)
        await asyncio.sleep(0.4)
    if await _speaks_v5(host_ip, serial or 0, slave):
        return Finding.DATA_COLLECTION
    if serial is not None and await async_query_uart(host_ip, AT_TIMEOUT) == FACTORY_BAUD_RATE:
        return Finding.BAUD_RATE
    return None
