"""Loads the integration's core modules without Home Assistant.

`custom_components/solarman/__init__.py` needs Home Assistant, so the folder is mounted under the
alias `solarman_core` and only the two helpers which `common.py` imports are stubbed when missing.
"""
import os
import sys
import types
import socket
import importlib.util

from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2] / "custom_components" / "solarman"

def _module(name: str, **attributes):
    sys.modules[name] = module = types.ModuleType(name)
    module.__dict__.update(attributes)
    return module

if importlib.util.find_spec("homeassistant") is None:
    _module("homeassistant", __path__ = [])
    _module("homeassistant.util", slugify = lambda value, separator = "_": str(value).lower().replace(" ", separator))
    _module("homeassistant.helpers", __path__ = [])
    _module("homeassistant.helpers.device_registry", CONNECTION_NETWORK_MAC = "mac", DeviceInfo = dict, format_mac = str)

_module("solarman_core", __path__ = [str(ROOT)])
sys.path.insert(0, str(Path(__file__).parent))

@pytest.fixture
def host_ip():
    """Loopback address unique to the process, so that test files can run side by side."""
    return f"127.{1 + (os.getpid() >> 8) % 250}.{os.getpid() % 256}.2"

@pytest.fixture
def foreign_ip(host_ip):
    return host_ip[:-1] + "3"

@pytest.fixture
def free_port():
    with socket.socket() as s:
        s.bind(("0.0.0.0", 0))
        return s.getsockname()[1]
