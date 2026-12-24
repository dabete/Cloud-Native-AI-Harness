"""The user's actions on a Coder task, with the fake world from test_coder: database, copy, sandbox and AI."""
import threading
import time
from contextlib import contextmanager, suppress

import pytest

import harness.coder as coder
import harness.coder_actions as actions
from harness.coder_actions import NotNow
from harness.project_copy import AlreadyApproved, Clash
from test_coder import (PASSED, Crash, add_six, answers, ask, asks_for_tools, edit, online, packages,  # noqa: F401
                        tool_call, without_id, world)

QUESTION = {"kind": "question", "call_id": "q", "question": "?"}
PACKAGES = {"kind": "packages", "call_id": "p", "reason": "r", "added": ["six"], "removed": [], "digest": "pytest"}
INTERNET = {"kind": "internet", "id": "one", "call_id": "i", "command": "fetch", "reason": "r", "warning": coder.WARNING,
            "changed": []}
STARTED = {**INTERNET, "allowed": True, "started": True}
CUT_OFF = coder.cut_off(STARTED)
PAUSED = {"kind": "paused", "reason": "You stopped it"}
STATES = [("pending", None), ("running", None), ("waiting", QUESTION), ("waiting", PACKAGES), ("waiting", INTERNET),
          ("waiting", PAUSED),
          ("done", None), ("failed", None), ("approved", None), ("discarded", None)]
ALLOWED = {  # action -> states it is allowed in
    "write": {"waiting", "done", "failed"},
    "stop": {"pending", "running"},
    "carry_on": {("waiting", "paused"), "failed"},
    "allow": {("waiting", "packages")},
    "refuse": {("waiting", "packages")},
    "allow_internet": {("waiting", "internet")},
    "refuse_internet": {("waiting", "internet")},
    "approve_task": {"done", ("waiting", "paused")},
    "discard": {"waiting", "done", "failed"},
}
def approve():
    """Approve the work as it is now, like a user who has just looked at it."""
    return actions.approve_task(1, actions.db.last_save_point(1))


RUN = {
    "write": lambda: actions.write(1, "hello"),
    "stop": lambda: actions.stop(1),
    "carry_on": lambda: actions.carry_on(1),
    "allow": lambda: actions.answer_packages(1, True, digest="pytest"),
    "refuse": lambda: actions.answer_packages(1, False, "no"),
    "allow_internet": lambda: actions.answer_internet(1, True, ask_id="one"),
    "refuse_internet": lambda: actions.answer_internet(1, False, "no"),
    "approve_task": lambda: approve(),
    "discard": lambda: actions.discard(1),
}


def user_fakes(w, monkeypatch):
    """Fakes for approving and discarding. The copy's "git" remembers whether it was approved."""
    w.approved, w.clash, w.removed = False, False, []
    w.ai = {"message_tokens": 6000}
    monkeypatch.setattr(actions.db, "read_ai_settings", lambda: w.ai)

    def approve(project, copies, copy_id, source, base=None, work=None):
        w.maybe_crash()
        if w.approved:
            raise AlreadyApproved("already")
        if w.clash and base is None:
            w.saved_files["user"] = {"app.py": b"user\r\n"}
            w.saved_files["merged"] = {"app.py": b"<<<<<<< refs/harness/user\r\n"}
            raise Clash("clash", ["app.py"], "user", work, "merged")
        w.approved = True
        w.maybe_crash()
        return ["app.py"]

    monkeypatch.setattr(actions.project_copy, "approve", approve)
    monkeypatch.setattr(actions.project_copy, "describe_clash", lambda copies, copy_id, clash: "- app.py: both")
    monkeypatch.setattr(actions.project_copy, "delete_copy", lambda copies, copy_id: w.removed.append("copy"))
    monkeypatch.setattr(actions.sandbox_client, "remove_packages", lambda copy_id: w.removed.append("packages"))
    monkeypatch.setattr(actions, "package_list", lambda copy: w.package_list())
    return w


@pytest.fixture
def user(world, monkeypatch):
    return user_fakes(world([asks_for_tools(edit("1", "a - b", "a + b")), answers("Done")]), monkeypatch)



def put(w, status, ask=None):
    w.status, w.task["ask"] = status, ask


def where(status, ask):
    return {status, (status, ask and ask["kind"])}


@pytest.mark.parametrize("action", RUN)
@pytest.mark.parametrize("status, ask", STATES)
def test_every_action_in_every_state(user, action, status, ask):
    user.finish()
    user.steps.append({"kind": "model_reply", "content": {"role": "assistant", "tool_calls": [
        tool_call(ask["call_id"], actions.TOOL[ask["kind"]], {})]}
        if ask and ask["kind"] != "paused" else {"role": "assistant", "content": "x"},
        "tokens": 1, "save_point": None, "finish_reason": "stop"})
    put(user, status, ask)
    before = (user.status, dict(user.task), len(user.steps))
    if where(status, ask) & ALLOWED[action]:
        RUN[action]()
        assert (user.status, dict(user.task), len(user.steps)) != before
    else:
        with pytest.raises(NotNow):
            RUN[action]()
        assert (user.status, dict(user.task), len(user.steps)) == before


def test_can_lists_exactly_what_is_allowed():
    for status, ask in STATES:
        expected = sorted(name for name, allowed in ALLOWED.items() if where(status, ask) & allowed)
        assert sorted(actions.allowed(status, ask)) == expected, (status, ask)


def test_second_click_is_refused(user):
    user.finish()
    approve()
    with pytest.raises(NotNow):
        approve()
    put(user, "done")
    actions.write(1, "more")
    with pytest.raises(NotNow):
        actions.write(1, "more")


def test_write_after_a_half_done_batch_answers_every_call(user):
    """A task that failed, or was stopped while queued, partway through a batch of tools."""
    user.steps.append({"kind": "model_reply", "content": {"role": "assistant", "tool_calls": [
        tool_call("a", "read_file", {"name": "app.py"}), tool_call("b", "run_command", {"command": "x"})]},
        "tokens": 1, "save_point": None, "finish_reason": "tool_calls"})
    user.steps.append({"kind": "tool_result", "content": {"role": "tool", "tool_call_id": "a", "name": "read_file",
                                                          "content": "ok"}, "tokens": None, "save_point": None})
    put(user, "failed")
    actions.write(1, "carry on differently")
    assert [m.get("tool_call_id") or m["role"] for m in user.messages()] == ["assistant", "a", "b", "user"]
    assert user.messages()[2]["content"] == actions.UNANSWERED


def test_stop_while_queued_pauses_at_once(user):
    put(user, "pending")
    actions.stop(1)
    assert user.status == "waiting" and user.task["ask"] == PAUSED and not user.task["stop"]
    put(user, "running")
    actions.stop(1)
    assert user.status == "running" and user.task["stop"]


def test_words_allowance(user):
    user.ai.update(message_tokens=3000)  # an allowance of 1,200 tokens
    user.finish()
    put(user, "done")
    with pytest.raises(NotNow, match="start a new task"):
        actions.write(1, "x" * 3700)
    actions.write(1, "x" * 3400)

    user.steps.append({"kind": "model_reply", "content": {"role": "assistant", "tool_calls": [ask("q")]},
                       "tokens": 1, "save_point": None, "finish_reason": "tool_calls"})
    put(user, "waiting", QUESTION)
    with pytest.raises(NotNow, match="start a new task"):
        actions.write(1, "y" * 301)
    actions.write(1, "y" * 300)  # a short answer is always taken
    assert user.messages()[-1] == {"role": "tool", "tool_call_id": "q", "name": "ask_user", "content": "y" * 300}


def test_approving_other_work_than_was_shown_is_refused(user):
    user.finish()
    for shown in ("an older save point", None):
        with pytest.raises(NotNow, match="changed since you looked"):
            actions.approve_task(1, shown)
    assert not user.approved and user.status == "done"


def test_approving_a_task_that_saved_nothing(user):
    put(user, "done")
    assert actions.approve_task(1, None)["changed"] == ["app.py"]


def test_allowing_another_package_list_than_was_shown_is_refused(user):
    put(user, "waiting", PACKAGES)
    for shown in ("other", ""):
        with pytest.raises(NotNow, match="changed since you looked"):
            actions.answer_packages(1, True, digest=shown)
    assert user.status == "waiting"


@pytest.mark.parametrize("text", ["", "   ", "x" * 4001])
def test_message_length(user, text):
    put(user, "done")
    with pytest.raises(NotNow, match="1 to 4,000"):
        actions.write(1, text)


def test_allow_refused_if_the_list_changed(user):
    user.steps.append({"kind": "model_reply", "content": {"role": "assistant", "tool_calls": [packages("p")]},
                       "tokens": 1, "save_point": None, "finish_reason": "tool_calls"})
    put(user, "waiting", {**PACKAGES, "digest": "pytest six"})
    with pytest.raises(NotNow, match="since the Coder asked"):
        actions.answer_packages(1, True, digest="pytest six")


def test_refused_packages_tell_the_coder_why(user):
    user.steps.append({"kind": "model_reply", "content": {"role": "assistant", "tool_calls": [packages("p")]},
                       "tokens": 1, "save_point": None, "finish_reason": "tool_calls"})
    put(user, "waiting", PACKAGES)
    actions.answer_packages(1, False, "Too big")
    assert user.messages()[-1]["content"] == "The user did not allow the packages. Their reason: Too big"
    assert user.status == "pending" and user.task["since_step"] == 0  # no new budget


def wants_internet(user, status, ask):
    user.steps.append({"kind": "model_reply", "content": {"role": "assistant", "tool_calls": [online("i")]},
                       "tokens": 1, "save_point": None, "finish_reason": "tool_calls"})
    put(user, status, ask)


def test_allowing_the_internet_keeps_the_budget(user):
    wants_internet(user, "waiting", INTERNET)
    actions.answer_internet(1, True, ask_id="one")
    assert user.status == "pending" and user.task["ask"] == {**INTERNET, "allowed": True}
    assert user.task["since_step"] == 0 and len(user.steps) == 1


def test_refused_internet_tells_the_coder_why(user):
    wants_internet(user, "waiting", INTERNET)
    actions.answer_internet(1, False, "Use the local docs")
    assert user.messages()[-1] == {
        "role": "tool", "tool_call_id": "i", "name": "run_with_internet",
        "content": "The user did not allow this command to use the internet. Their reason: Use the local docs"}
    assert user.status == "pending" and user.task["ask"] is None and user.task["since_step"] == 0


def test_writing_refuses_the_internet(user):
    wants_internet(user, "waiting", INTERNET)
    actions.write(1, "Try offline")
    assert user.messages()[-1]["content"] == (
        "The user did not allow this command to use the internet. They wrote: Try offline")


def test_a_cut_off_command_needs_a_clear_yes(user):
    """A second click, or an old browser tab, must not run it again."""
    wants_internet(user, "waiting", CUT_OFF)
    with pytest.raises(NotNow, match="may already have done its work.*again=true"):
        actions.answer_internet(1, True, ask_id=CUT_OFF["id"])
    assert user.status == "waiting" and user.task["ask"] == CUT_OFF
    actions.answer_internet(1, True, again=True, ask_id=CUT_OFF["id"])
    assert user.status == "pending" and user.task["ask"]["allowed"] and "started" not in user.task["ask"]


def test_allow_counts_only_for_the_question_the_user_saw(user):
    user.script[:] = [asks_for_tools(online("i", "first")), asks_for_tools(online("j", "second")), answers("Done")]
    user.finish(until="waiting")
    seen = user.task["ask"]["id"]
    actions.answer_internet(1, True, ask_id=seen)
    user.finish(until="waiting")
    for old in (seen, ""):
        with pytest.raises(NotNow, match="another request"):
            actions.answer_internet(1, True, ask_id=old)
    assert ("second", True) not in user.ran and user.status == "waiting"


def test_each_cut_off_is_a_new_question():
    again = coder.cut_off({**CUT_OFF, "allowed": True, "started": True})
    assert len({"one", CUT_OFF["id"], again["id"]}) == 3


@pytest.mark.parametrize("act", [lambda: actions.answer_internet(1, False), lambda: actions.write(1, "no")])
def test_refusing_a_cut_off_command_says_it_may_have_run(user, act):
    wants_internet(user, "waiting", CUT_OFF)
    act()
    assert user.messages()[-1]["content"].startswith(coder.CUT_OFF)


@pytest.mark.parametrize("ask", [STARTED, {**CUT_OFF, "allowed": True}], ids=["started", "allowed again"])
@pytest.mark.parametrize("status, act", [("pending", lambda: actions.stop(1)), ("failed", lambda: actions.carry_on(1))])
def test_the_warning_of_a_cut_off_command_is_never_lost(user, ask, status, act):
    wants_internet(user, status, ask)
    act()
    assert user.status == "waiting" and without_id(user.task["ask"]) == without_id(CUT_OFF)


def test_writing_after_a_failure_says_the_command_may_have_run(user):
    wants_internet(user, "failed", STARTED)
    actions.write(1, "carry on differently")
    assert [m["content"] for m in user.messages()[1:]] == [coder.CUT_OFF, "carry on differently"]


def test_stop_before_it_started_asks_again(user):
    user.script[:] = [asks_for_tools(online("i")), answers("Done")]
    user.finish(until="waiting")
    asked = user.task["ask"]
    actions.answer_internet(1, True, ask_id=asked["id"])
    actions.stop(1)
    assert user.task["ask"] == PAUSED
    actions.carry_on(1)
    user.finish(until="waiting")
    assert without_id(user.task["ask"]) == without_id(asked) and ("fetch", True) not in user.ran


def test_approve_then_the_packages_go(user):
    user.finish()
    assert approve() == {"changed": ["app.py"], "note": None}
    assert user.status == "approved" and user.removed == ["packages"]


def test_uv_lock_reminder(user):
    user.finish()
    user.task["packages"] = {"entries": ["six", "uv.lock 123"], "digest": "b", "original": "a", "ready": True}
    assert "uv lock" in approve()["note"]


def test_discard(user):
    user.finish()
    actions.discard(1)
    assert user.status == "discarded" and user.removed == ["packages", "copy"]


def test_two_tabs_one_wins(user, monkeypatch):
    """With the real database the second waits for the first; here a lock plays that part."""
    user.finish()
    real, lock = user.locked, threading.Lock()

    @contextmanager
    def one_at_a_time(task_id, pickup=None):
        with lock, real(task_id, pickup) as task:
            time.sleep(0.05)
            yield task

    monkeypatch.setattr(actions.db, "locked_task", one_at_a_time)
    results = []

    def click(action):
        try:
            action()
            results.append("ok")
        except NotNow:
            results.append("refused")

    tabs = [threading.Thread(target=click, args=(a,)) for a in (lambda: approve(),
                                                                lambda: actions.write(1, "change it"))]
    for tab in tabs:
        tab.start()
    for tab in tabs:
        tab.join()
    assert sorted(results) == ["ok", "refused"]


CONVERSATION = [
    asks_for_tools(ask("1")),
    asks_for_tools(edit("2", "a - b", "a + b")
, tool_call("3", "run_command", {"command": "x"}),
                   tool_call("4", "write_file", {"name": "n.py", "content": "n"})),
    asks_for_tools(add_six("5"), packages("6")),
    asks_for_tools(online("8")),
    answers("Done"),
    asks_for_tools(tool_call("7", "write_file", {"name": "app.py", "content": "both"})),
    answers("Fixed both"),
]


def test_a_crash_anywhere_with_the_real_actions(world, monkeypatch):
    # after a crash the user clicks again; if the first click was saved, the second is refused
    def answer(w):
        with suppress(NotNow):
            actions.write(1, "Percentage")
        w.stop_after = "3"

    def carry_on(w):
        w.stop_after = None
        with suppress(NotNow):
            actions.carry_on(1)

    def allow(w):
        with suppress(NotNow):
            actions.answer_packages(1, True, digest=(w.task["ask"] or {}).get("digest", ""))

    def allow_online(w):
        with suppress(NotNow):
            ask = w.task["ask"] or {}
            actions.answer_internet(1, True, again=bool(ask.get("cut_off")), ask_id=ask.get("id", ""))

    def approve_with_clash(w):
        result = approve()
        assert result == {"clash": ["app.py"]}

    def finish(name, crash_at=None):
        w = user_fakes(world(CONVERSATION, name=name), monkeypatch)
        w.clash = True
        w.finish(crash_at=crash_at, actions=[answer, carry_on, allow, allow_online, allow_online], until="done")
        try:
            approve_with_clash(w)
        except Crash:
            try:
                approve_with_clash(w)
            except NotNow:
                pass  # the first click was saved just before the crash

        w.finish(crash_at=None)
        assert approve() == {"changed": ["app.py"], "note": None}
        return w

    first = finish("first")
    assert [s["kind"] for s in first.steps].count("clash") == 1 and first.status == "approved"
    assert first.task["base"] == "user" and first.task["before"]["status"] == "passed"
    for point in range(1, first.points + 1):

        crashed = finish(f"crash{point}", crash_at=point)
        assert crashed.messages() == first.messages() and crashed.status == "approved", point
        assert crashed.ran.count(("fetch", True)) <= crashed.permissions, point


def test_clash_after_a_half_done_batch_answers_every_call_first(user):
    user.finish()
    user.steps.append({"kind": "model_reply", "content": {"role": "assistant", "tool_calls": [
        tool_call("a", "read_file", {"name": "app.py"}), tool_call("b", "run_command", {"command": "x"})]},
        "tokens": 1, "save_point": None, "finish_reason": "tool_calls"})
    user.steps.append({"kind": "tool_result", "content": {"role": "tool", "tool_call_id": "a", "name": "read_file",
                                                          "content": "ok"}, "tokens": None, "save_point": None})
    put(user, "waiting", PAUSED)
    user.clash = True
    assert approve() == {"clash": ["app.py"]}
    assert [m.get("tool_call_id") or m["role"] for m in user.messages()[-4:]] == ["assistant", "a", "b", "user"]


def test_tasks_from_before_this_piece_can_continue(user):
    """They have test results but no record of installed packages."""
    user.finish()
    user.task["packages"] = None
    put(user, "waiting", PAUSED)
    user.script.append(answers("Still done"))
    actions.carry_on(1)
    user.finish()
    assert user.task["packages"]["ready"] and user.status == "done"


KEY = {**INTERNET, "key": "WEATHER_KEY", "websites": ["api.weather.com"], "warning": coder.KEY_WARNING}


@pytest.mark.parametrize("key", ["", "OTHER_KEY"])
def test_key_must_be_named_to_allow_it(user, key):
    user.keys = {"WEATHER_KEY": ["api.weather.com"], "OTHER_KEY": ["x.com"]}
    wants_internet(user, "waiting", KEY)
    with pytest.raises(NotNow, match="also uses the key WEATHER_KEY. To allow both, add key_name=WEATHER_KEY"):
        actions.answer_internet(1, True, ask_id="one", key_name=key)
    assert user.status == "waiting" and user.task["ask"] == KEY
    actions.answer_internet(1, True, ask_id="one", key_name="WEATHER_KEY")
    assert user.status == "pending" and user.task["ask"] == {**KEY, "allowed": True}


def test_unsaved_key_cannot_be_allowed(user):
    wants_internet(user, "waiting", {**KEY, "websites": []})
    with pytest.raises(NotNow, match="Save the key WEATHER_KEY first"):
        actions.answer_internet(1, True, ask_id="one", key_name="WEATHER_KEY")
    assert user.status == "waiting"
    user.keys = {"WEATHER_KEY": ["api.weather.com"]}
    actions.answer_internet(1, True, ask_id="one", key_name="WEATHER_KEY")
    assert user.status == "pending" and user.task["ask"]["websites"] == ["api.weather.com"]


def test_naming_a_key_for_a_command_without_one(user):
    wants_internet(user, "waiting", INTERNET)
    with pytest.raises(NotNow, match="does not use a key"):
        actions.answer_internet(1, True, ask_id="one", key_name="WEATHER_KEY")


def test_refused_key_tells_the_coder(user):
    wants_internet(user, "waiting", KEY)
    actions.answer_internet(1, False)
    assert user.messages()[-1]["content"] == (
        "The user did not allow this command to use the internet and the key WEATHER_KEY.")


@pytest.mark.parametrize("ask, warning", [(KEY, coder.KEY_WARNING), (
    {**KEY, "cut_off": True, "warning": "old"}, f"{coder.CUT_OFF} {coder.KEY_WARNING}")], ids=["new", "cut off"])
def test_changed_websites_are_shown_before_they_can_be_allowed(user, ask, warning):
    user.keys = {"WEATHER_KEY": ["b.com"]}
    wants_internet(user, "waiting", ask)
    with pytest.raises(NotNow, match="now works with b.com"):
        actions.answer_internet(1, True, ask_id="one", key_name="WEATHER_KEY", again=True)
    shown = user.task["ask"]
    assert user.status == "waiting" and without_id(shown) == {**without_id(ask), "websites": ["b.com"], "warning": warning}
    with pytest.raises(NotNow, match="another request"):  # a second click on the old one
        actions.answer_internet(1, True, ask_id="one", key_name="WEATHER_KEY", again=True)
    actions.answer_internet(1, True, ask_id=shown["id"], key_name="WEATHER_KEY", again=True)
    assert user.status == "pending" and user.task["ask"] == {**shown, "allowed": True}
