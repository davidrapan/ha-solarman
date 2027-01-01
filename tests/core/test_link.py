import time
import asyncio
import contextlib

import pytest

import solarman_core.pysolarman as core
from solarman_core.pysolarman import Solarman
from solarman_core.pysolarman.transparency import ExperimentalConfig
from solarman_core.pysolarman.umodbus.client.serial.redundancy_check import get_crc
from stick import Stick, rtu_response

@pytest.fixture(params = ["server", "client"])
def mode(request):
    return request.param

@pytest.fixture
def connect(host_ip, free_port):
    @contextlib.asynccontextmanager
    async def _connect(mode, timeout = 1, **kwargs):
        m = Solarman(host_ip, 8899, "modbus_rtu", 0, 1, timeout, experimental = ExperimentalConfig(mode, free_port, "127.0.0.1"), **kwargs)
        try:
            yield m
        finally:
            await m.close(final = True)
    return _connect

def read(m, address = 10, count = 3):
    return m.execute(3, address, count = count)

def can_bind(port):
    import socket
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
            s.listen()
            return True
        except OSError:
            return False

async def test_first_connection_succeeds_although_logger_is_on_udp(host_ip, connect, mode):
    async with Stick(host_ip) as stick, connect(mode) as m:
        assert await read(m) == [10, 11, 12]
        assert m.connected
        assert stick.connect_errors == 0  # client mode: listener was up before AT+NETP
        assert len(stick.sent("AT+NETP")) == 1

async def test_established_link_survives_udp_flip(host_ip, connect, mode):
    async with Stick(host_ip, flip = 0.7) as stick, connect(mode) as m:
        await read(m)
        await asyncio.sleep(0.8)
        assert stick.netp.startswith("UDP")
        assert await read(m, 20, 2) == [20, 21]
        assert len(stick.sent("AT+NETP")) == 1

async def test_idle_disconnect_after_flip_is_healed_within_one_request(host_ip, connect, mode, caplog):
    async with Stick(host_ip, flip = 0.7) as stick, connect(mode) as m:
        await read(m)
        await asyncio.sleep(0.8)
        assert stick.netp.startswith("UDP")
        stick.drop()
        await asyncio.sleep(0.05)
        assert await read(m) == [10, 11, 12]
        assert len(stick.sent("AT+NETP")) == 2
        assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]

async def test_mute_link_is_recovered_within_budget(host_ip, connect, mode):
    async with Stick(host_ip) as stick, connect(mode) as m:
        await read(m)
        stick.mute = True
        asyncio.get_running_loop().call_later(0.5, setattr, stick, "mute", False)
        assert await read(m) == [10, 11, 12]
        assert len(stick.sent("AT+NETP")) == 2

async def test_offline_logger_backs_off_without_recursion_or_flood(host_ip, connect, mode, monkeypatch):
    monkeypatch.setattr(core, "LINK_BACKOFF", (0.1, 0.2, 0.5, 1))
    monkeypatch.setattr(core, "AT_TIMEOUT", 0.05)
    monkeypatch.setattr(core, "ACCEPT_TIMEOUT", 0.1)
    async with Stick(host_ip) as stick, connect(mode, 0.4) as m:
        stick.tcp.close()
        stick.discovery = False
        end = time.monotonic() + 4
        while time.monotonic() < end:
            with pytest.raises((TimeoutError, ConnectionError)):
                await read(m)
        sessions = stick.sent("AT+Q")
        gaps = [b - a for a, b in zip(sessions, sessions[1:])]
        assert 4 <= len(sessions) <= 8
        assert gaps[-1] > gaps[0] * 2

def test_backoff_sequence_follows_specification():
    assert core.LINK_BACKOFF[:3] == (1, 2, 5) and max(core.LINK_BACKOFF) == 30

@pytest.mark.parametrize("reply", [
    lambda r: [rtu_response(r)[:4], rtu_response(r)[4:]],
    lambda r: [rtu_response(r)[:1], rtu_response(r)[1:]],
    lambda r: [rtu_response(r) + b"\x00\x00\xff"],
])
async def test_fragments_and_trailing_bytes_are_handled(host_ip, connect, reply):
    async with Stick(host_ip) as stick, connect("server") as m:
        stick.replies = [reply]
        assert await read(m) == [10, 11, 12]
        assert await read(m, 20) == [20, 21, 22]
        assert len(stick.sent("AT+NETP")) == 1

def _sealed(body):
    return [body + get_crc(body)]

@pytest.mark.parametrize("reply", [
    lambda r: _sealed(b"\x02" + rtu_response(r)[1:-2]),
    lambda r: _sealed(b"\x01\x04" + rtu_response(r)[2:-2]),
    lambda r: _sealed(b"\x01\x03\xfa" + rtu_response(r)[3:-2]),
    lambda r: [rtu_response(r)[:-1] + bytes([rtu_response(r)[-1] ^ 0xFF])],
], ids = ["slave", "function", "length", "crc"])
async def test_invalid_frames_are_discarded_and_link_recovered(host_ip, connect, reply):
    async with Stick(host_ip) as stick, connect("server") as m:
        stick.replies = [reply]
        assert await read(m) == [10, 11, 12]
        assert len(stick.sent("AT+NETP")) == 2

async def test_modbus_exception_is_not_a_link_failure(host_ip, connect):
    async with Stick(host_ip) as stick, connect("server") as m:
        stick.replies = [lambda r: _sealed(b"\x01\x83\x02")] * 2
        with pytest.raises(Exception) as e:
            await read(m)
        assert type(e.value).__name__ == "IllegalDataAddressError"
        assert len(stick.sent("AT+NETP")) == 1

async def test_write_register(host_ip, connect):
    async with Stick(host_ip), connect("server") as m:
        assert await m.execute(6, 5, data = 7) == 7

async def test_cancelled_request_leaves_no_stale_link(host_ip, connect):
    async with Stick(host_ip) as stick, connect("server") as m:
        await read(m)
        stick.mute = True
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(read(m), 0.2)
        assert not m.connected
        stick.mute = False
        assert await read(m) == [10, 11, 12]

async def test_listener_rejects_foreign_peer(host_ip, foreign_ip, connect, free_port, caplog):
    async with Stick(host_ip), connect("client") as m:
        await read(m)
        reader, writer = await asyncio.open_connection("127.0.0.1", free_port, local_addr = (foreign_ip, 0))
        with contextlib.suppress(ConnectionResetError):
            assert await asyncio.wait_for(reader.read(1), 1) == b""
        writer.close()
        assert foreign_ip in caplog.text
        assert await read(m) == [10, 11, 12]

async def test_new_logger_connection_replaces_old_one(host_ip, connect):
    async with Stick(host_ip) as stick, connect("client") as m:
        await read(m)
        old = m._writer
        stick._spawn(stick._dial())
        await asyncio.sleep(0.1)
        assert m._writer is not old and old.transport.is_closing()
        assert await read(m) == [10, 11, 12]
        assert len(stick.sent("AT+NETP")) == 1

async def test_close_frees_port_and_allows_restart(host_ip, connect, free_port):
    async with Stick(host_ip), connect("client") as m:
        await read(m)
        assert not can_bind(free_port)
        await m.close()
        assert can_bind(free_port)
        assert await read(m) == [10, 11, 12]

async def test_final_close_prevents_listener_from_coming_back(host_ip, connect, free_port):
    async with Stick(host_ip), connect("client") as m:
        await read(m)
        await m.close(final = True)
        with pytest.raises(ConnectionError):
            await read(m)
        assert can_bind(free_port)

async def test_occupied_listener_port_is_an_error(host_ip, connect, free_port, monkeypatch):
    monkeypatch.setattr(core, "LINK_BACKOFF", (0.01,))
    busy = await asyncio.start_server(lambda r, w: None, "0.0.0.0", free_port)
    async with Stick(host_ip), connect("client") as m:
        with pytest.raises((ConnectionError, TimeoutError)):
            await read(m)
    busy.close()
