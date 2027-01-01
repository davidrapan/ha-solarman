"""Needs `pytest-homeassistant-custom-component`, the whole folder is skipped without it."""
import os
import sys
import types
import socket

from pathlib import Path
from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

import pytest_socket

from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

ROOT = Path(__file__).parents[2]

sys.path.insert(0, str(ROOT))
sys.path.append(str(ROOT / "tests" / "core"))

import custom_components.solarman.pysolarman as core

# The simulated stick is shared with the core tests, which load the package under this alias
if "solarman_core" not in sys.modules:
    alias = types.ModuleType("solarman_core")
    alias.__path__ = [str(ROOT / "custom_components" / "solarman")]
    sys.modules["solarman_core"] = alias

_connect = socket.socket.connect

@pytest.fixture(autouse = True)
def environment(hass, enable_custom_integrations, monkeypatch):
    hass.config.config_dir = str(ROOT)
    hass.config.components |= {"network", "dhcp"}
    hass.config.internal_url = "http://192.0.2.1:8123"
    monkeypatch.setattr(core, "LINK_BACKOFF", (0.01,))
    monkeypatch.setattr(core, "AT_TIMEOUT", 0.3)
    async def nothing(*_):
        return
        yield
    async def discover(*_):
        return nothing()
    with patch("custom_components.solarman.discover", discover), patch("custom_components.solarman.config_flow.discover", discover):
        yield

@pytest.fixture
def network_enabled(environment, monkeypatch):
    pytest_socket.enable_socket()
    monkeypatch.setattr(socket.socket, "connect", _connect)

@pytest.fixture
def host_ip():
    return f"127.{1 + (os.getpid() >> 8) % 250}.{os.getpid() % 256}.2"

@pytest.fixture
def issues(hass):
    return lambda: {i.translation_key: i for i in ir.async_get(hass).issues.values() if i.domain == "solarman"}

@pytest.fixture
def make_entry(hass):
    def _make(host, title = "Inverter", transport = "modbus_rtu", lookup_file = "megarevo_r-3h.yaml", **experimental):
        options = {"host": host, "transport": transport, "lookup_file": lookup_file}
        if experimental:
            options["experimental_options"] = experimental
        entry = MockConfigEntry(domain = "solarman", title = title, options = options, version = 2, minor_version = 0)
        entry.add_to_hass(hass)
        return entry
    return _make
