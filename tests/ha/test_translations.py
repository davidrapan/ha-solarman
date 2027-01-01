import json

from pathlib import Path

import pytest

TRANSLATIONS = Path(__file__).parents[2] / "custom_components" / "solarman" / "translations"

def load(language):
    return json.loads((TRANSLATIONS / f"{language}.json").read_text("utf-8"))

def keys(value, path = ""):
    return {k for n, v in value.items() for k in keys(v, f"{path}/{n}")} if isinstance(value, dict) else {path}

@pytest.mark.parametrize("section", ["config", "options", "selector", "issues"])
def test_german_covers_english(section):
    assert keys(load("de")[section]) == keys(load("en")[section])

@pytest.mark.parametrize("language", ["en", "de"])
def test_experimental_options_are_marked(language):
    t = load(language)
    for step in (t["config"]["step"]["user"], t["options"]["step"]["init"]):
        s = step["sections"]["experimental_options"]
        assert "Experimental" in s["name"]
        assert set(s["data"]) == set(s["data_description"]) == {"auto_netp", "netp_mode", "listen_port", "local_ip"}
        assert all("(Experimental)" in v for v in s["data"].values())
        assert "LSW5BLE_32_0432_1.02-D1" in s["description"] + s["data_description"]["auto_netp"]
    assert set(t["issues"]) == {"data_collection", "baud_rate", "local_ip_subnet"}
