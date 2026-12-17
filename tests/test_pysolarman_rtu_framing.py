from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
from pathlib import Path
from unittest.mock import AsyncMock

# Ensure repository root is importable and stub Home Assistant / voluptuous
# dependencies so pysolarman can be tested standalone without HA installed.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _ensure_package_stub(name: str, path: Path) -> None:
    if name not in sys.modules:
        mod = types.ModuleType(name)
        mod.__path__ = [str(path)]
        sys.modules[name] = mod


def _install_ha_stubs() -> None:
    _ensure_package_stub("custom_components", _REPO_ROOT / "custom_components")
    _ensure_package_stub("custom_components.solarman", _REPO_ROOT / "custom_components" / "solarman")

    if importlib.util.find_spec("voluptuous") is None and "voluptuous" not in sys.modules:
        vol = types.ModuleType("voluptuous")
        vol.Invalid = type("Invalid", (Exception,), {})
        sys.modules["voluptuous"] = vol

    for mod_name in ("aiofiles", "yaml"):
        if importlib.util.find_spec(mod_name) is None and mod_name not in sys.modules:
            sys.modules[mod_name] = types.ModuleType(mod_name)

    if importlib.util.find_spec("aiohttp") is None and "aiohttp" not in sys.modules:
        aiohttp = types.ModuleType("aiohttp")
        aiohttp.BasicAuth = lambda *args, **kwargs: None
        aiohttp.FormData = dict
        aiohttp.ClientSession = object
        aiohttp.ClientError = type("ClientError", (Exception,), {})
        aiohttp.ContentTypeError = type("ContentTypeError", (Exception,), {})
        sys.modules["aiohttp"] = aiohttp

    if importlib.util.find_spec("homeassistant") is None and "homeassistant" not in sys.modules:
        ha = types.ModuleType("homeassistant")
        ha_util = types.ModuleType("homeassistant.util")
        ha_util.slugify = lambda value, separator="_": str(value).lower().replace(" ", separator)
        ha_helpers = types.ModuleType("homeassistant.helpers")
        ha_dev_reg = types.ModuleType("homeassistant.helpers.device_registry")
        ha_dev_reg.CONNECTION_NETWORK_MAC = "mac"
        ha_dev_reg.DeviceInfo = dict
        ha_dev_reg.format_mac = lambda mac: mac

        sys.modules["homeassistant"] = ha
        sys.modules["homeassistant.util"] = ha_util
        sys.modules["homeassistant.helpers"] = ha_helpers
        sys.modules["homeassistant.helpers.device_registry"] = ha_dev_reg


_install_ha_stubs()

from custom_components.solarman.pysolarman import Solarman
from custom_components.solarman.pysolarman.umodbus.client.serial import rtu
from custom_components.solarman.pysolarman.umodbus.client.serial.redundancy_check import (
    get_crc,
)


async def _run_keeper_with_chunks(chunks: list[bytes], *, expect_frame: bool = True) -> tuple[bytes | None, AsyncMock]:
    solarman = Solarman("127.0.0.1", 8899, "modbus_rtu", 0, 1, 5)
    reader = asyncio.StreamReader()
    solarman._reader = reader
    open_conn_mock = AsyncMock()
    solarman._open_connection = open_conn_mock
    if expect_frame:
        solarman._data_event.set()

    async def _feed() -> None:
        for chunk in chunks:
            reader.feed_data(chunk)
            await asyncio.sleep(0)
        reader.feed_eof()

    keeper_task = asyncio.create_task(solarman._keeper_loop())
    feeder_task = asyncio.create_task(_feed())
    await asyncio.gather(keeper_task, feeder_task)

    # Allow scheduled _open_connection task (if any) to run
    await asyncio.sleep(0)

    queued = solarman._data_queue.get_nowait() if not solarman._data_queue.empty() else None
    return queued, open_conn_mock


def test_fragmented_read_holding_registers_0x03() -> None:
    req = rtu.read_holding_registers(slave_id=1, starting_address=0, quantity=2)
    body = b"\x01\x03\x04\x00\x0a\x00\x14"
    expected_frame = body + get_crc(body)
    chunks = [bytes([b]) for b in expected_frame]

    queued, open_conn_mock = asyncio.run(_run_keeper_with_chunks(chunks))

    assert queued == expected_frame
    assert rtu.parse_response_adu(queued, req) == [10, 20]
    open_conn_mock.assert_awaited_once()


def test_fragmented_modbus_exception_0x83() -> None:
    body = b"\x01\x83\x02"
    expected_frame = body + get_crc(body)
    assert len(expected_frame) == 5
    chunks = [bytes([b]) for b in expected_frame]

    queued, open_conn_mock = asyncio.run(_run_keeper_with_chunks(chunks))

    assert queued == expected_frame
    open_conn_mock.assert_awaited_once()


def test_fragmented_write_single_register_0x06() -> None:
    req = rtu.write_single_register(slave_id=1, address=0x0010, value=0x00FF)
    body = b"\x01\x06\x00\x10\x00\xff"
    expected_frame = body + get_crc(body)
    assert len(expected_frame) == 8
    chunks = [bytes([b]) for b in expected_frame]

    queued, open_conn_mock = asyncio.run(_run_keeper_with_chunks(chunks))

    assert queued == expected_frame
    assert rtu.parse_response_adu(queued, req) == 0x00FF
    open_conn_mock.assert_awaited_once()


def test_incomplete_read_error_on_eof_exits_cleanly() -> None:
    # Truncated 0x03 response (missing payload + CRC) followed by EOF
    chunks = [b"\x01\x03", b"\x04\x00"]

    queued, open_conn_mock = asyncio.run(_run_keeper_with_chunks(chunks))

    assert queued is None
    open_conn_mock.assert_awaited_once()
