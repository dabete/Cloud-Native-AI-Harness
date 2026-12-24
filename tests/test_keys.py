import pytest

import harness.keys as keys
from harness.python_project import SandboxError

SECRET = "sk-Test+Secret/1234=="


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(keys, "KEYS", tmp_path)
    return tmp_path


def test_a_saved_key_is_listed_without_its_value(store):
    assert keys.list_keys() == {}
    keys.save_key("WEATHER_KEY", SECRET, ["API.weather.com"])
    assert keys.list_keys() == {"WEATHER_KEY": ["api.weather.com"]}
    assert keys.find_key("WEATHER_KEY") == (SECRET, ["api.weather.com"])


def test_saving_again_replaces(store):
    keys.save_key("B_KEY", SECRET, ["b.com"])
    keys.save_key("A_KEY", SECRET, ["a.com"])
    keys.save_key("B_KEY", "another-value", ["b.com", "c.com"])
    assert list(keys.list_keys().items()) == [("A_KEY", ["a.com"]), ("B_KEY", ["b.com", "c.com"])]
    assert keys.find_key("B_KEY")[0] == "another-value"


def test_removed_key_is_gone(store):
    keys.save_key("A_KEY", SECRET, ["a.com"])
    keys.remove_key("A_KEY")
    assert keys.list_keys() == {} and SECRET not in "".join(p.read_text() for p in store.iterdir())
    for act in (keys.remove_key, keys.find_key):
        with pytest.raises(SandboxError, match="no saved key"):
            act("A_KEY")


def test_interrupted_save_keeps_the_old_keys(store, monkeypatch):
    keys.save_key("A_KEY", SECRET, ["a.com"])

    def crash(*args):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(keys.os, "replace", crash)
        with pytest.raises(KeyboardInterrupt):
            keys.save_key("B_KEY", SECRET, ["b.com"])
    assert keys.list_keys() == {"A_KEY": ["a.com"]}


def refused(store, name="GOOD_KEY", value=SECRET, websites=("x.com",)):
    with pytest.raises(SandboxError) as error:
        keys.save_key(name, value, list(websites))
    assert value not in str(error.value) and keys.list_keys() == {}


@pytest.mark.parametrize("name", ["", "weather", "1KEY", "A-B", "A_KEY\n", "PATH", "HTTPS_PROXY", "PYTHONPATH"])
def test_bad_names_are_refused(store, name):
    refused(store, name=name)


@pytest.mark.parametrize("value", ["short", "x" * 4001, "has a space", "tab\tinside", "caf\u00e9-secret",
                                   "ends-in-a-line\n"])
def test_bad_values_are_refused(store, value):
    refused(store, value=value)


@pytest.mark.parametrize("websites", [[], ["*.x.com"], ["1.2.3.4"], ["https://x.com"], ["x.com/a"], ["x.com:443"],
                                      ["a b.com"], ["x.com\ny.com"], ["x.com\n"], ["localhost"], ["good.com", ""]])
def test_bad_websites_are_refused(store, websites):
    refused(store, websites=websites)


def test_hide_replaces_every_form():
    text = "a ab+/cd==12 b ab%2B%2Fcd%3D%3D12 c ab%2B/cd%3D%3D12 d ab+/cd==1"
    assert keys.hide(text, "A_KEY", "ab+/cd==12") == (
        "a [A_KEY hidden] b [A_KEY hidden] c [A_KEY hidden] d ab+/cd==1")
