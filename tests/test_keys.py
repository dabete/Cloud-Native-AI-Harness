import time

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


H = "[A_KEY hidden]"


@pytest.mark.parametrize("text, hidden", [
    ("a ab+/cd==12 b", f"a {H} b"),
    ("ab%2B%2Fcd%3D%3D12 ab%2b/cd%3d%3d12", f"{H} {H}"),  # in a web address, either letter case
    (r'{"key": "ab+\/cd==12"}', f'{{"key": "{H}"}}'),  # JSON as PHP writes it
    (r"ab\u002b/cd\u003d\u003d12", H),
    ("ab+/cd==12ab+/cd==12", H),
    (r"100%25 of C:\new\cd==12 ab+/cd=", r"100%25 of C:\new\cd==12 ab+/cd="),  # pieces under 8 characters stay
])
def test_hide_finds_a_key_however_it_is_written(text, hidden):
    assert keys.hide(text, "A_KEY", "ab+/cd==12") == hidden


@pytest.mark.parametrize("value, text", [(r'ab"cd\ef12', r'"ab\"cd\\ef12"'), ("ab%41cd%2Fef", '"ab%41cd%2Fef"')])
def test_hide_finds_a_key_that_has_such_signs_itself(value, text):
    assert keys.hide(text, "A_KEY", value) == f'"{H}"'


def test_hide_finds_a_key_shortened_by_pytest():
    value = "sk-this-is-not-a-real-key-0123456789"
    assert keys.hide(f"E  assert '{value[:13]}...{value[-13:]}' == 'x'", "A_KEY", value) == (
        f"E  assert '{H}...{H}' == 'x'")


def test_hiding_in_the_longest_output_is_quick():
    started = time.monotonic()
    keys.hide("some normal output, 100% \\ fine\n" * 660_000, "A_KEY", "k3y+" * 1000)  # 20 MB: all that Docker keeps
    assert time.monotonic() - started < 60
