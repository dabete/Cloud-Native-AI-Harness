from dataclasses import replace

import pytest

from harness.ai_settings import (GROQ_BASE_URL, GROQ_MODEL, AISettings, SettingsError, bring_in, choose, from_env,
                                 record_test, save, saved, view)

EMPTY = dict.fromkeys(("address", "key", "model", "message_tokens", "env_hash", "env_problem", "tested"))
GROQ = {"GROQ_API_KEY": "groq-secret-1"}
OLLAMA = AISettings("http://host.docker.internal:11434/v1", "", "qwen", 8_000)
A = AISettings("https://a.example/v1", "secret-of-a", "m")


def test_groq_key_alone_is_enough():
    assert from_env(GROQ) == AISettings("https://api.groq.com/openai/v1", "groq-secret-1", "openai/gpt-oss-20b", 6000)


def test_groq_key_is_never_sent_to_another_address():
    env = {**GROQ, "AI_BASE_URL": "http://localhost:11434/v1", "AI_MODEL": "some-model"}
    assert from_env(env) == AISettings("http://localhost:11434/v1", "", "some-model", 6000)


@pytest.mark.parametrize("env, missing", [
    ({"AI_MODEL": "some-model"}, "AI_API_KEY"),
    ({"AI_BASE_URL": "http://localhost:11434/v1"}, "AI_MODEL"),
])
def test_missing_settings_are_named(env, missing):
    with pytest.raises(SettingsError, match=missing):
        from_env(env)


def test_empty_values_count_as_missing():
    # Docker Compose passes unset variables as empty strings
    empty = {"AI_BASE_URL": "", "AI_API_KEY": "", "AI_MODEL": "", "AI_MESSAGE_TOKENS": ""}
    assert from_env(empty) is None
    assert from_env({**empty, **GROQ}) == from_env(GROQ)


def test_message_size_in_env():
    assert from_env({**GROQ, "AI_MESSAGE_TOKENS": "9000"}).message_tokens == 9000
    for bad in ("many", "3999", "1000001"):
        with pytest.raises(SettingsError, match="AI_MESSAGE_TOKENS"):
            from_env({**GROQ, "AI_MESSAGE_TOKENS": bad})


def test_address_in_env_with_a_password_is_refused():  # the page would show it
    with pytest.raises(SettingsError, match="AI_BASE_URL"):
        from_env({"AI_BASE_URL": "https://me:pw@a.example/v1", "AI_MODEL": "m"})


def test_latest_change_wins():
    row = dict(EMPTY)
    bring_in(row, GROQ)
    assert saved(row).key == "groq-secret-1"
    save(row, OLLAMA)
    bring_in(row, GROQ)  # a restart, with .env as before
    assert saved(row) == OLLAMA
    bring_in(row, {"GROQ_API_KEY": "groq-secret-2"})  # .env was edited
    assert saved(row) == AISettings(GROQ_BASE_URL, "groq-secret-2", GROQ_MODEL, 6000)  # all four, never mixed


def test_env_without_ai_settings_changes_nothing():
    row = dict(EMPTY)
    bring_in(row, GROQ)
    save(row, OLLAMA)
    bring_in(row, {})  # the lines were removed
    assert saved(row) == OLLAMA
    bring_in(row, GROQ)  # and put back, which is an edit
    assert saved(row).address == GROQ_BASE_URL


def test_incomplete_env_is_reported_and_changes_nothing():
    row = dict(EMPTY)
    save(row, OLLAMA)
    bring_in(row, {"AI_BASE_URL": "http://other/v1"})
    assert saved(row) == OLLAMA and "AI_MODEL" in view(row)["problem"]
    save(row, OLLAMA)
    assert view(row)["problem"] is None


def test_saved_key_stays_only_with_its_address():
    row = dict(EMPTY)
    save(row, A)
    assert choose(row, "https://a.example/v1/", "", False, "m2", 6000) == replace(A, model="m2")
    with pytest.raises(SettingsError, match="key"):
        choose(row, "https://b.example/v1", "", False, "m", 6000)
    assert choose(row, "https://b.example/v1", "", True, "m", 6000).key == ""
    assert choose(row, "https://a.example/v1", "", True, "m", 6000).key == ""
    with pytest.raises(SettingsError, match="key"):
        choose(dict(EMPTY), "https://a.example/v1", "", False, "m", 6000)


@pytest.mark.parametrize("change", [
    {"address": "a.example/v1"}, {"address": "ftp://a.example"}, {"address": "https://me:pw@a.example/v1"},
    {"address": "https://a.example/v1?key=x"}, {"address": "https://a.example/#x"}, {"address": "https://"},
    {"address": "https://[a.example/v1"}, {"address": "https://a.example:port/v1"}, {"address": "https://a b.example"},
    {"address": "http://192.168.1.300:11434/v1"}, {"address": "https://<your-resource>.example.com/v1"},
    {"address": "http://a|b/v1"}, {"address": "http://a%b/v1"}, {"address": "http://[::1/v1"},
    {"key": "two words"}, {"key": "schlüssel"}, {"key": "x" * 4001}, {"key": "typed-secret", "no_key": True},
    {"model": " "}, {"model": "m" * 201}, {"message_tokens": 3999}, {"message_tokens": 1_000_001}])
def test_bad_settings_are_refused_without_repeating_them(change):
    typed = {"address": "https://a.example/v1", "key": "typed-secret", "no_key": False, "model": "m",
             "message_tokens": 6000, **change}
    with pytest.raises(SettingsError) as refused:
        choose(dict(EMPTY), **typed)
    assert "typed-secret" not in str(refused.value) and "pw" not in str(refused.value)


@pytest.mark.parametrize("address", ["http://192.168.1.30:11434/v1", "http://[::1]:11434/v1", "http://fake_ai:9000/v1",
                                     "https://my-resource.example.com/openai/v1"])
def test_usual_addresses_are_accepted(address):
    assert choose(dict(EMPTY), address, "", True, "m", 6000).address == address


def test_view_never_holds_the_key():
    row = dict(EMPTY)
    assert view(row)["set_up"] is False
    save(row, A)
    assert view(row) == {"set_up": True, "address": "https://a.example/v1", "model": "m", "message_tokens": 6000,
                         "has_key": True, "tested": None, "problem": None}
    assert "secret-of-a" not in repr(saved(row))


def test_test_result_belongs_to_what_was_tested():
    row = dict(EMPTY)
    record_test(row, A, {"works": True, "text": "Works"})  # tested first, saved afterwards
    save(row, A)
    tested = view(row)["tested"]
    assert (tested["works"], tested["text"]) == (True, "Works") and tested["at"] and "hash" not in tested
    save(row, replace(A, message_tokens=9000))
    assert view(row)["tested"] == tested  # the size is not part of the test
    save(row, replace(A, key="another-secret"))
    assert view(row)["tested"] is None
