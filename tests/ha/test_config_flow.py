from unittest.mock import patch

import pytest

from homeassistant.data_entry_flow import InvalidData

from custom_components.solarman.config_flow import remove_defaults

def user_input(host = "192.0.2.10", transport = "modbus_rtu", **experimental):
    return {"host": host, "port": 8899, "transport": transport, "lookup_file": "megarevo_r-3h.yaml", "additional_options": {},
        "experimental_options": {"auto_netp": True, "netp_mode": "client", "listen_port": 10000, "local_ip": ""} | experimental}

async def create(hass, data):
    flow = await hass.config_entries.flow.async_init("solarman", context = {"source": "user"})
    with patch("custom_components.solarman.async_setup_entry", return_value = True):
        return await hass.config_entries.flow.async_configure(flow["flow_id"], {"name": "New"} | data)

async def change(hass, entry, data):
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    return await hass.config_entries.options.async_configure(flow["flow_id"], data)

async def test_defaults_are_off_and_not_stored(hass):
    data = user_input()
    del data["experimental_options"]
    result = await create(hass, data | {"experimental_options": {}})
    assert result["type"] == "create_entry"
    assert result["options"] == {"host": "192.0.2.10", "transport": "modbus_rtu", "lookup_file": "megarevo_r-3h.yaml"}

async def test_only_changed_experimental_options_are_stored(hass):
    result = await create(hass, user_input(local_ip = "192.0.2.5"))
    assert result["options"]["experimental_options"] == {"auto_netp": True, "netp_mode": "client", "local_ip": "192.0.2.5"}

def test_remove_defaults_drops_empty_section():
    assert remove_defaults({"experimental_options": {"auto_netp": False, "netp_mode": "server", "listen_port": 10000, "local_ip": ""}}) == {}

@pytest.mark.parametrize("local_ip", ["nonsense", "192.0.2", "::1", "0.0.0.0", "127.0.0.1"])
async def test_invalid_local_ip_is_refused(hass, local_ip):
    assert (await create(hass, user_input(local_ip = local_ip)))["errors"] == {"base": "invalid_local_ip"}

async def test_listen_port_of_other_entry_is_refused(hass, make_entry):
    make_entry("192.0.2.11", title = "Other", auto_netp = True, netp_mode = "client")
    assert (await create(hass, user_input()))["errors"] == {"base": "listen_port_in_use"}
    assert (await create(hass, user_input(listen_port = 10001)))["type"] == "create_entry"

@pytest.mark.parametrize("other", [
    {"auto_netp": False, "netp_mode": "client"},
    {"auto_netp": True, "netp_mode": "server"},
    {"auto_netp": True, "netp_mode": "client", "transport": "tcp"},
])
async def test_port_is_free_when_other_entry_does_not_listen(hass, make_entry, other):
    make_entry("192.0.2.11", title = "Other", **other)
    assert (await create(hass, user_input()))["type"] == "create_entry"

async def test_port_is_not_checked_when_not_listening(hass, make_entry):
    make_entry("192.0.2.11", title = "Other", auto_netp = True, netp_mode = "client")
    assert (await create(hass, user_input(netp_mode = "server")))["type"] == "create_entry"

async def test_options_flow_ignores_own_port_but_not_others(hass, make_entry):
    entry = make_entry("192.0.2.10", auto_netp = True, netp_mode = "client")
    assert (await change(hass, entry, user_input()))["type"] == "create_entry"
    make_entry("192.0.2.11", title = "Other", auto_netp = True, netp_mode = "client", listen_port = 10001)
    assert (await change(hass, entry, user_input(listen_port = 10001)))["errors"] == {"base": "listen_port_in_use"}

def offered_modes(form):
    section = next(v for k, v in form["data_schema"].schema.items() if k == "experimental_options")
    return next(v for k, v in section.schema.schema.items() if k == "netp_mode").config["options"]

@pytest.mark.parametrize(("url", "modes"), [(None, ["server"]), ("http://192.0.2.1:8123", ["server", "client"])])
async def test_listening_mode_is_offered_only_with_configured_url(hass, make_entry, url, modes):
    hass.config.internal_url = url
    assert offered_modes(await hass.config_entries.flow.async_init("solarman", context = {"source": "user"})) == modes
    assert offered_modes(await hass.config_entries.options.async_init(make_entry("192.0.2.10").entry_id)) == modes

async def test_listening_mode_is_refused_without_configured_url(hass):
    hass.config.internal_url = None
    with pytest.raises(InvalidData):
        await create(hass, user_input())
    assert (await create(hass, user_input(netp_mode = "server")))["type"] == "create_entry"
