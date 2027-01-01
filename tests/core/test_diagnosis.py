import asyncio

import pytest

from solarman_core.pysolarman import diagnosis
from solarman_core.pysolarman.diagnosis import PROBE_TIMEOUT, Finding, async_diagnose
from stick import Stick, SERIAL

@pytest.fixture(autouse = True)
def fast(monkeypatch):
    monkeypatch.setattr(diagnosis, "PROBE_TIMEOUT", 0.5)

def test_probe_timeout_outlasts_delayed_0500():
    assert PROBE_TIMEOUT >= 3.5

@pytest.mark.parametrize("discovery", [True, False])
async def test_detects_data_collection_from_0500_reply(host_ip, discovery, monkeypatch):
    monkeypatch.setattr(diagnosis, "AT_TIMEOUT", 0.1)
    seen = []
    async with Stick(host_ip, mode = "cmd") as stick:
        stick.discovery = discovery
        original = diagnosis._request_frame
        monkeypatch.setattr(diagnosis, "_request_frame", lambda host, serial, slave: seen.append(serial) or original(host, serial, slave))
        assert await async_diagnose(host_ip) is Finding.DATA_COLLECTION
        assert seen == [SERIAL if discovery else 0]

async def test_detects_factory_baud_rate(host_ip):
    async with Stick(host_ip) as stick:
        stick.uart = "+ok=115200,8,1,NONE,NFC"
        assert await async_diagnose(host_ip) is Finding.BAUD_RATE

@pytest.mark.parametrize("uart", ["+ERR=-1", "+ok=9600,8,1,NONE,NFC"])
async def test_stays_silent_without_evidence(host_ip, uart):
    async with Stick(host_ip) as stick:
        stick.uart = uart
        assert await async_diagnose(host_ip) is None

async def test_offline_logger_yields_nothing(host_ip, monkeypatch):
    monkeypatch.setattr(diagnosis, "AT_TIMEOUT", 0.05)
    assert await async_diagnose(host_ip) is None

async def test_client_mode_logger_is_switched_to_listen_for_probe(host_ip):
    async with Stick(host_ip, mode = "cmd") as stick:
        await async_diagnose(host_ip, listen = True)
        assert len(stick.sent("AT+NETP=TCP,Server,8899,0.0.0.0")) == 1
