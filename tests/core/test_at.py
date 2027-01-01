import asyncio
import logging

import pytest

from solarman_core.pysolarman.transparency import async_set_netp, async_query_uart, async_read_serial
from stick import Stick, SERIAL

NETP = "TCP,Server,8899,0.0.0.0"

async def test_set_netp_runs_handshake_in_order(host_ip):
    async with Stick(host_ip) as stick:
        assert await async_set_netp(host_ip, NETP) == (True, "+ok")
        await asyncio.sleep(0.05)
        assert [m for _, m in stick.log] == ["WIFIKIT-214028-READ", "+ok", f"AT+NETP={NETP}", "AT+Q"]
        assert stick.netp == NETP
        assert not stick.at_mode

@pytest.mark.parametrize("reply", [b"+ERR=-4\r\n", b"garbage", b""])
async def test_rejected_netp_is_reported_as_warning_and_leaves_at_mode(host_ip, caplog, reply):
    async with Stick(host_ip) as stick:
        stick.netp_reply = reply
        ok, answer = await async_set_netp(host_ip, NETP, 0.1)
        await asyncio.sleep(0.05)
        assert not ok and answer == reply.decode().strip()
        assert [r for r in caplog.records if r.levelno == logging.WARNING]
        assert not stick.at_mode

async def test_silent_logger_gets_two_discovery_attempts_then_quit(host_ip):
    async with Stick(host_ip) as stick:
        stick.discovery = False
        assert (await async_set_netp(host_ip, NETP, 0.1))[0] is False
        await asyncio.sleep(0.05)
        assert [m for _, m in stick.log] == ["WIFIKIT-214028-READ"] * 2 + ["AT+Q"]

async def test_sessions_of_one_logger_do_not_interleave(host_ip):
    async with Stick(host_ip) as stick:
        await asyncio.gather(*(async_set_netp(host_ip, NETP) for _ in range(3)))
        await asyncio.sleep(0.05)
        assert [m for _, m in stick.log] == ["WIFIKIT-214028-READ", "+ok", f"AT+NETP={NETP}", "AT+Q"] * 3

async def test_datagrams_from_other_hosts_are_ignored(host_ip, foreign_ip):
    async with Stick(host_ip) as stick:
        stick.discovery = False
        loop = asyncio.get_running_loop()
        foreign, _ = await loop.create_datagram_endpoint(asyncio.DatagramProtocol, local_addr = (foreign_ip, 0))
        original = stick.datagram_received
        def spoof(data, addr):
            foreign.sendto(f"{host_ip},AABBCCDDEEFF,1".encode(), addr)
            original(data, addr)
        stick.datagram_received = spoof
        assert await async_read_serial(host_ip, 0.1) is None
        foreign.close()

async def test_reads_serial_and_uart(host_ip):
    async with Stick(host_ip) as stick:
        stick.uart = "+ok=115200,8,1,NONE,NFC"
        assert await async_read_serial(host_ip) == SERIAL
        assert await async_query_uart(host_ip) == 115200
        stick.uart = "+ERR=-1"
        assert await async_query_uart(host_ip) is None

async def test_late_duplicate_of_discovery_reply_is_not_an_answer_to_the_command(host_ip):
    async with Stick(host_ip) as stick:
        original = stick.datagram_received
        def duplicate(data, addr):
            if data.startswith(b"AT+NETP"):
                stick.udp.sendto(f"{host_ip},AABBCCDDEEFF,{SERIAL}".encode(), addr)
            original(data, addr)
        stick.datagram_received = duplicate
        assert await async_set_netp(host_ip, NETP) == (True, "+ok")
