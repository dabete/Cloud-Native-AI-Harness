"""The parts of compose.yaml that keep keys safe. A mistake there would otherwise go unnoticed."""
from pathlib import Path

import pytest
import yaml


@pytest.fixture
def compose():
    return yaml.safe_load((Path(__file__).parent.parent / "compose.yaml").read_text(encoding="utf-8"))


def mounted(service):
    return [str(volume).split(":")[0] for volume in service.get("volumes", [])]


def test_only_the_sandbox_service_can_read_the_keys(compose):
    assert [name for name, service in compose["services"].items() if "keys" in mounted(service)] == ["sandbox"]


def test_key_door_opens_only_listed_websites(compose):
    key_door = compose["services"]["key-door"]
    assert key_door["environment"]["ALLOWED_WEBSITES"] == "/allowed/websites"
    assert key_door["volumes"] == ["key-websites:/allowed:ro"]


def test_key_door_is_the_only_way_out_for_a_command_with_a_key(compose):
    on_keyed = [name for name, service in compose["services"].items() if "keyed" in service.get("networks", [])]
    assert on_keyed == ["key-door"]
    keyed = compose["networks"]["keyed"]
    assert keyed["internal"] and keyed["name"] == "harness_keyed"
    assert keyed["driver_opts"] == {"com.docker.network.bridge.gateway_mode_ipv4": "isolated"}
