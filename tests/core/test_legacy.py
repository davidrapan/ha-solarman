"""Connections without the experimental options keep working as before."""
import asyncio
import traceback

import pytest

from solarman_core.pysolarman import Solarman
from stick import Stick, rtu_response

@pytest.fixture
async def link(host_ip):
    async with Stick(host_ip) as stick:
        stick.netp = "TCP,Server,8899,0.0.0.0"
        m = Solarman(host_ip, 8899, "modbus_rtu", 0, 1, 1)
        yield stick, m
        await m.close()

def read(m):
    return m.execute(3, 10, count = 3)

async def test_plain_rtu_never_sends_at_commands(link):
    stick, m = link
    assert await read(m) == [10, 11, 12]
    stick.drop()
    await asyncio.sleep(0.5)
    assert await read(m) == [10, 11, 12]
    assert stick.log == []

async def test_plain_rtu_reassembles_fragments(link):
    stick, m = link
    stick.replies = [lambda r: [rtu_response(r)[:4], rtu_response(r)[4:]]]
    assert await read(m) == [10, 11, 12]
    assert stick.requests == 1

async def test_plain_rtu_strips_trailing_bytes(link):
    stick, m = link
    stick.replies = [lambda r: [rtu_response(r) + b"\x00\x00"]]
    assert await read(m) == [10, 11, 12]
    assert stick.requests == 1

async def test_reconnect_is_iterative(link, monkeypatch):
    stick, m = link
    assert await read(m) == [10, 11, 12]
    depth, attempts, original = [], 0, asyncio.open_connection
    async def failing(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        depth.append(len(traceback.extract_stack()))
        if attempts < 5:
            raise ConnectionRefusedError
        return await original(*args, **kwargs)
    monkeypatch.setattr(asyncio, "open_connection", failing)
    stick.drop()
    await asyncio.sleep(1.5)
    assert attempts == 5 and len(set(depth[1:])) == 1
    assert await read(m) == [10, 11, 12]

@pytest.mark.parametrize(("transport", "parser"), [("tcp", "sol"), ("modbus_tcp", "tcp"), ("modbus_rtu", "rtu")])
def test_transport_selects_parser(transport, parser):
    assert Solarman("h", 1, transport, 0, 1, 5)._get_response.__name__ == f"_parse_adu_from_{parser}_response"
