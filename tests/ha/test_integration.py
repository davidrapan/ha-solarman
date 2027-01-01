"""Complete integration inside of Home Assistant against the simulated stick."""
import asyncio
import logging
import socket

from unittest.mock import patch

import pytest

from homeassistant.config_entries import ConfigEntryState

import custom_components.solarman.pysolarman as core
import custom_components.solarman.pysolarman.diagnosis as diagnosis
from custom_components.solarman import provider
from custom_components.solarman.device import Device
from custom_components.solarman.provider import ConfigurationProvider
from stick import Stick

@pytest.fixture
def free_port(network_enabled):
    with socket.socket() as s:
        s.bind(("0.0.0.0", 0))
        return s.getsockname()[1]

@pytest.fixture(autouse = True)
def local_ip():
    with patch.object(provider.network, "async_get_source_ip", return_value = "127.0.0.1") as mock, \
         patch.object(provider.network, "async_get_adapters", return_value = [{"ipv4": [{"address": "127.0.0.1", "network_prefix": 8}]}]):
        yield mock

@pytest.fixture
def impatient(monkeypatch):
    """Shortens the time until the logger is considered dead."""
    monkeypatch.setattr(provider, "TIMINGS_INTERVAL", 0.15)
    monkeypatch.setattr(diagnosis, "PROBE_TIMEOUT", 0.5)

def can_bind(port):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
            s.listen()
            return True
        except OSError:
            return False

@pytest.mark.parametrize("mode", ["server", "client"])
async def test_setup_reload_and_unload(hass, host_ip, free_port, make_entry, issues, mode, caplog):
    async with Stick(host_ip, flip = 0.7) as stick:
        entry = make_entry(host_ip, auto_netp = True, netp_mode = mode, listen_port = free_port)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert len([s for s in hass.states.async_all("sensor") if s.state not in ("unavailable", "unknown")]) > 40
        assert "experimental" in caplog.text.lower()
        await asyncio.sleep(0.8)
        assert stick.netp.startswith("UDP")
        assert await hass.config_entries.async_reload(entry.entry_id)
        assert entry.state is ConfigEntryState.LOADED
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert can_bind(free_port)
        assert not issues()

async def test_profile_limits_block_size(hass, host_ip, network_enabled, make_entry):
    async with Stick(host_ip) as stick:
        sizes = []
        from stick import rtu_response
        class Recorder(list):
            def __bool__(self): return True
            def pop(self, _): return lambda r: sizes.append(int.from_bytes(r[4:6], "big")) or [rtu_response(r)]
        stick.replies = Recorder()
        entry = make_entry(host_ip, auto_netp = True)
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert sizes and max(sizes) <= 50
        await hass.config_entries.async_unload(entry.entry_id)

@pytest.mark.parametrize("mode", ["server", "client"])
@pytest.mark.parametrize("lookup_file", ["megarevo_r-3h.yaml", "Auto"])
async def test_data_collection_creates_issue_which_success_removes(hass, host_ip, free_port, make_entry, issues, impatient, mode, lookup_file, caplog):
    entry = make_entry(host_ip, lookup_file = lookup_file, auto_netp = True, netp_mode = mode, listen_port = free_port)
    async with Stick(host_ip, mode = "cmd") as stick:
        assert not await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY
        assert can_bind(free_port)
        assert set(issues()) == {"data_collection"}
        assert issues()["data_collection"].translation_placeholders["url"] == f"http://{host_ip}/config_hide.html"
        assert "Data collection" in caplog.text
        if lookup_file == "Auto":
            return # Autodetection is for Deye only
        stick.mode = "throughput"
        await hass.config_entries.async_reload(entry.entry_id)
        assert entry.state is ConfigEntryState.LOADED
        assert not issues()
        await hass.config_entries.async_unload(entry.entry_id)

async def test_factory_baud_rate_creates_issue_and_entry_removal_deletes_it(hass, host_ip, network_enabled, make_entry, issues, impatient):
    async with Stick(host_ip) as stick:
        stick.mute, stick.uart = True, "+ok=115200,8,1,NONE,NFC"
        entry = make_entry(host_ip, auto_netp = True)
        assert not await hass.config_entries.async_setup(entry.entry_id)
        assert set(issues()) == {"baud_rate"}
        await hass.config_entries.async_remove(entry.entry_id)
        assert not issues()

async def test_address_of_other_subnet_is_reported(hass, host_ip, free_port, make_entry, issues, impatient, local_ip, monkeypatch, caplog):
    monkeypatch.setattr(core, "ACCEPT_TIMEOUT", 0.1)
    local_ip.return_value = "172.17.0.2"
    with patch.object(provider.network, "async_get_adapters", return_value = [{"ipv4": [{"address": "172.17.0.2", "network_prefix": 16}]}]):
        async with Stick(host_ip) as stick:
            stick.netp_reply = b"+ok" # Acknowledged without any attempt to connect
            entry = make_entry(host_ip, auto_netp = True, netp_mode = "client", listen_port = free_port)
            assert not await hass.config_entries.async_setup(entry.entry_id)
    assert set(issues()) == {"local_ip_subnet"}
    assert [r for r in caplog.records if r.levelno == logging.WARNING and "172.17.0.2" in r.getMessage()]

async def test_configured_local_ip_is_used_without_detection(hass, host_ip, free_port, make_entry, local_ip):
    async with Stick(host_ip) as stick:
        entry = make_entry(host_ip, auto_netp = True, netp_mode = "client", listen_port = free_port, local_ip = "127.0.0.1")
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert stick.sent(f"AT+NETP=TCP,Client,{free_port},127.0.0.1")
        local_ip.assert_not_called()
        await hass.config_entries.async_unload(entry.entry_id)

@pytest.mark.parametrize("options", [{}, {"auto_netp": False, "netp_mode": "client"}])
async def test_disabled_options_change_nothing(hass, host_ip, network_enabled, make_entry, issues, options, caplog):
    async with Stick(host_ip) as stick:
        stick.netp = "TCP,Server,8899,0.0.0.0"
        entry = make_entry(host_ip, **options)
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert stick.log == []
        assert "experimental" not in "".join(r.getMessage().lower() for r in caplog.records if r.levelno >= logging.WARNING)
        await hass.config_entries.async_unload(entry.entry_id)

async def test_old_finding_is_not_reported_again_after_recovery(hass, host_ip, network_enabled, make_entry, issues, impatient):
    async with Stick(host_ip) as stick:
        entry = make_entry(host_ip, auto_netp = True)
        assert await hass.config_entries.async_setup(entry.entry_id)
        coordinator = entry.runtime_data
        stick.mute, stick.uart = True, "+ok=115200,8,1,NONE,NFC"
        coordinator.device.state.value = 0 # Second failure in a row
        await coordinator.async_refresh()
        assert set(issues()) == {"baud_rate"}
        stick.mute, stick.uart = False, "+ok=9600,8,1,NONE,NFC"
        await coordinator.async_refresh()
        assert not issues()
        stick.mute = True
        coordinator.device.state.value = 0
        await coordinator.async_refresh()
        assert not issues()
        await hass.config_entries.async_unload(entry.entry_id)

async def test_failed_device_setup_frees_listening_port(hass, host_ip, free_port, make_entry):
    entry = make_entry(host_ip, auto_netp = True, netp_mode = "client", listen_port = free_port)
    device = Device(ConfigurationProvider(hass, entry))
    async def fail(*_):
        await device.modbus.execute(3, 0, count = 1)
        assert not can_bind(free_port)
        raise TimeoutError
    async with Stick(host_ip):
        with patch.object(provider.ProfileProvider, "init", fail), pytest.raises(TimeoutError):
            await device.setup()
        assert can_bind(free_port)

@pytest.mark.parametrize(("mode", "loaded"), [("server", True), ("client", False)])
async def test_url_removed_later_disables_only_listening_mode(hass, host_ip, free_port, make_entry, mode, loaded):
    hass.config.internal_url = None
    async with Stick(host_ip) as stick:
        entry = make_entry(host_ip, auto_netp = True, netp_mode = mode, listen_port = free_port)
        assert await hass.config_entries.async_setup(entry.entry_id) is loaded
        assert can_bind(free_port)
        if loaded:
            await hass.config_entries.async_unload(entry.entry_id)
        else:
            assert "internal URL" in entry.reason
            assert not stick.log
