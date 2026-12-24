"""The Coder with a fake AI, database and sandbox. A crash is simulated at every point where one could hurt."""
import json
import subprocess
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import harness.coder as coder
import harness.coder_files as coder_files
import harness.conversation as conversation
import harness.project_copy as project_copy
import harness.test_runs as test_runs
from harness.database import LostTask
from harness.logger import Logger
from harness.model_client import AILimitReached, Reply
from harness.short_messages import tokens
from harness.python_project import SandboxBusy, SandboxError, SandboxUnavailable

ID = "ab12cd34"
REAL_EXECUTE = coder.CoderTools.execute
PASSED = {"passed": True, "exit_code": 0, "output": "2 passed in 0.1s"}


def tool_call(call_id, name, args):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def asks_for_tools(*calls):
    return {"role": "assistant", "tool_calls": list(calls)}


def answers(text):
    return {"role": "assistant", "content": text}


def edit(call_id, old, new):
    return tool_call(call_id, "edit_file", {"name": "app.py", "old_text": old, "new_text": new})


def failed(*names):
    return {"passed": False, "exit_code": 1,
            "output": "\n".join(["=== short test summary info ===", *(f"FAILED {name} - assert" for name in names), f"{len(names)} failed, 1 passed"])}


class Crash(BaseException):
    """Not an Exception, so nothing can handle it by accident: the worker is simply gone."""


class World:
    """Everything that outlives a worker: the database, the copy's files, and the sandbox."""

    def __init__(self, monkeypatch, tmp_path, script):
        self.copy = tmp_path / ID
        self.copy.mkdir()
        (self.copy / "app.py").write_bytes(b"return a - b\r\n")
        self.script, self.requests = script, []
        self.steps, self.status, self.calls = [], "running", []
        self.task = {"copy_id": ID, "before": None, "after": None, "outcome": None, "ask": None, "stop": False,
                     "base": None, "packages": None, "since_step": 0, "crashes_from": 0}
        self.relocks, self.stop_after = [], None
        self.ran, self.permissions, self.asked_again = [], 0, False
        self.keys, self.keys_used, self.busy = {}, [], 0
        self.pickup, self.points, self.crash_at = 0, 0, None
        self.saved_files = {"start": self.files()}
        self.logger = Logger(tmp_path / "run.jsonl")
        self.message_tokens = 6_000

        monkeypatch.setattr(coder, "COPIES", tmp_path)
        monkeypatch.setattr(coder_files, "project_files", lambda copies, copy_id: sorted(self.files()))
        fakes = {
            coder.project_copy: {"base": lambda copies, copy_id: "start",
                                 "save_point": self.point(self.save_point), "restore": self.point(self.restore),
                                 "is_ignored": lambda copies, copy_id, name: name.endswith(".log"),
                                 "ignored_files": lambda copies, copy_id: ["scratch/"],
                                 "changed_files": lambda copies, copy_id, old, new: sorted(
                                     name for name in {*self.saved_files[old], *self.saved_files[new]}
                                     if self.saved_files[old].get(name) != self.saved_files[new].get(name))},
            coder: {"package_list": lambda copy: self.package_list()},
            coder.sandbox_client: {"stop": self.point(lambda copy_id: self.calls.append("stop")),
                                   "set_up": self.point(lambda copy_id, relock=False: (
                                       self.relocks.append(relock), self.set_up())[1]),
                                   "list_keys": lambda: self.keys,
                                   "run_command": self.point(self.run_command)},
            test_runs: {"run_command": self.point(self.run_command)},
            coder.db: {"get_coder_task": lambda task_id: dict(self.task),
                       "save_coder_task": self.point(self.save_coder_task),
                       "update_task_status": self.point(self.update_status),
                       "last_save_point": lambda task_id: next(
                           (s["save_point"] for s in reversed(self.steps) if s["save_point"]), None),
                       "spent": lambda task_id: (
                           sum(s["kind"] == "model_reply" for s in self.steps[self.task["since_step"]:]),
                           sum(s["tokens"] or 0 for s in self.steps[self.task["since_step"]:]), 0.0),
                       "stop_requested": lambda task_id: self.task["stop"],
                       "step_kinds": lambda task_id: [s["kind"] for s in self.steps],
                       "last_finish_reason": lambda task_id: next(
                           (s["finish_reason"] for s in reversed(self.steps) if s["kind"] == "model_reply"), None),
                       "locked_task": self.locked},
            conversation: {"add_step": self.point(self.add_step),
                           "build_steps_from_task": lambda task_id: self.messages(),
                           "fetch_saved_result": lambda task_id, call_id: next(
                               (m for m in self.messages() if m.get("tool_call_id") == call_id), None)},
        }
        for module, replacements in fakes.items():
            for name, fake in replacements.items():
                monkeypatch.setattr(module, name, fake)
        monkeypatch.setattr(coder.CoderTools, "execute", self.point(REAL_EXECUTE))

    def point(self, action):
        """A worker can die just before or just after this."""
        def wrapped(*args, **options):
            self.maybe_crash()
            result = action(*args, **options)
            self.maybe_crash()
            return result
        return wrapped  # a plain function, so it also works as a method

    def maybe_crash(self):
        self.points += 1
        if self.points == self.crash_at:
            raise Crash

    # files
    def files(self):
        return {p.relative_to(self.copy).as_posix(): p.read_bytes() for p in self.copy.rglob("*") if p.is_file()}

    def save_point(self, copies, copy_id, parent):
        if self.files() == self.saved_files[parent]:
            return parent
        name = f"commit{len(self.saved_files)}"
        self.saved_files[name] = self.files()
        return name

    def restore(self, copies, copy_id, commit):
        self.calls.append("restore")
        for name in self.files():
            (self.copy / name).unlink()
        for name, data in self.saved_files[commit].items():
            (self.copy / name).write_bytes(data)

    # sandbox
    def set_up(self):
        return PASSED

    def tests(self):
        return failed("tests/test_app.py::test_add") if b"a * b" in self.files()["app.py"] else PASSED

    def package_list(self):
        listed = self.copy / "packages.txt"
        entries = sorted(listed.read_text().split()) if listed.exists() else ["pytest"]
        return {"entries": entries, "digest": " ".join(entries)}

    def run_command(self, copy_id, command, internet=False, key=None):
        if key and self.busy:
            self.busy -= 1
            raise SandboxBusy("Another command with a key is running.")
        self.ran.append((command, internet))
        if key:
            self.keys_used.append((command, key))
        if command.startswith("pytest"):
            (self.copy / "leftover.txt").write_text("x")
            return self.tests()

        with open(self.copy / "made.txt", "ab") as made:
            made.write(b"made\r\n")
        return {"passed": True, "exit_code": 0, "output": "made it"}

    # database
    def messages(self):
        return [step["content"] for step in self.steps]

    def add_step(self, task_id, step_number, kind, content, tokens, pickup, save_point, seconds, finish_reason=None):
        assert step_number == len(self.steps) + 1 and pickup == self.pickup
        self.steps.append(json.loads(json.dumps({"kind": kind, "content": content, "tokens": tokens,
                                                 "save_point": save_point, "finish_reason": finish_reason})))
        if self.stop_after is not None and content.get("tool_call_id") == self.stop_after:

            self.task["stop"] = True  # the user presses Stop just after this tool

    def save_coder_task(self, task_id, pickup, **values):
        assert pickup == self.pickup and set(values) <= {"before", "after", "outcome", "packages"}
        self.task.update({name: value for name, value in values.items() if value is not None})

    @contextmanager
    def locked(self, task_id, pickup=None):
        """Like the database: changes are saved together at the end, or not at all."""
        assert pickup in (None, self.pickup)
        state = {**json.loads(json.dumps(self.task)), "status": self.status}
        steps = []
        locked = SimpleNamespace(**state, prompt="Make it add.", pickups=self.pickup,
                                 kinds=[s["kind"] for s in self.steps],
                                 messages=self.messages(),
                                 save_point=next((s["save_point"] for s in reversed(self.steps) if s["save_point"]), None))

        def add_step(kind, content, save_point=None):
            steps.append(json.loads(json.dumps({"kind": kind, "content": content, "tokens": None,
                                                "save_point": save_point, "finish_reason": None})))
            locked.kinds.append(kind)
            locked.messages.append(content)


        def change(**columns):
            state.update(columns)
            for name, value in columns.items():
                setattr(locked, name, value)

        locked.add_step, locked.change = add_step, change
        self.maybe_crash()
        yield locked
        self.maybe_crash()
        self.steps += steps
        ask = state["ask"] or {}
        self.permissions += bool(ask.get("allowed") and not (self.task["ask"] or {}).get("allowed"))
        self.asked_again = self.asked_again or bool(ask.get("cut_off"))
        self.status = state.pop("status")
        self.task.update({name: state[name] for name in self.task})
        self.maybe_crash()

    def update_status(self, task_id, status, pickup=None, reason=None):
        self.status = status

    # AI
    def ask(self, messages, tools):
        self.requests.append(messages)
        reply = self.script[sum(m["role"] == "assistant" for m in messages)]
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, Reply) else Reply(reply, tokens=10, finish_reason="stop")

    def work(self):
        self.pickup += 1
        coder.run_coder_task(1, "Make it add.", self.pickup, self, self.logger, self.message_tokens)

    def finish(self, crash_at=None, actions=(), until="done"):
        """Run the worker, and play the user whenever it waits, until the task is `until`."""
        self.crash_at, actions = crash_at, list(actions)
        while True:
            if self.status != "waiting":  # no worker picks up a waiting task
                try:
                    self.work()
                except Crash:
                    if self.status != "waiting":  # it may have died just after saving that it waits
                        self.work()

            if self.status != "waiting" or not actions:

                break
            action = actions.pop(0)
            try:
                action(self)
            except Crash:
                action(self)  # the user clicks again
        assert self.status == until, self.status
        task = {name: value for name, value in self.task.items() if name != "crashes_from"}
        return SimpleNamespace(files=self.files(), messages=self.messages(), **task)


SCRIPT = [
    asks_for_tools(edit("1", "a - b", "a * b")),
    asks_for_tools(tool_call("2", "run_command", {"command": "make-a-file"}),
                   tool_call("3", "write_file", {"name": "new.py", "content": "x\n"})),
    answers("Done"),
    asks_for_tools(edit("4", "a * b", "a + b")),
    answers("Fixed"),
]


@pytest.fixture
def world(monkeypatch, tmp_path):
    def make(script=SCRIPT, name="world"):
        (tmp_path / name).mkdir()
        return World(monkeypatch, tmp_path / name, script)
    return make


def test_a_crash_anywhere_gives_the_same_result(world):
    first = world(name="no-crash")
    expected = first.finish()
    assert expected.outcome == "finished"
    assert expected.files == {"app.py": b"return a + b\r\n", "made.txt": b"made\r\n", "new.py": b"x\r\n"}
    assert [m["role"] for m in expected.messages] == [
        "assistant", "tool", "assistant", "tool", "tool", "assistant", "user", "assistant", "tool", "assistant"]
    assert (expected.before["status"], expected.after["status"]) == ("passed", "passed")
    assert first.points > 40
    for point in range(1, first.points + 1):
        assert world(name=f"crash{point}").finish(crash_at=point) == expected, f"crashed at point {point}"


def test_old_command_is_stopped_before_restoring(world):
    w = world()
    w.finish(crash_at=30)
    assert w.calls.count("stop") == 2
    assert w.calls[0:2] == ["stop", "restore"]
    second = len(w.calls) - 1 - w.calls[::-1].index("stop")
    assert w.calls[second + 1] == "restore"


def test_first_test_run_is_remembered(world, monkeypatch):
    w = world([answers("Nothing to change")])
    monkeypatch.setattr(w, "tests", lambda: failed("old"))
    result = w.finish()
    assert result.before["failing"] == result.after["failing"] == ["old"]
    assert [m["role"] for m in result.messages] == ["assistant"] and result.outcome == "finished"


def test_failures_go_back_twice_at_most(world):
    result = world([asks_for_tools(edit("1", "a - b", "a * b")), *[answers("Done")] * 3]).finish()
    feedback = [m["content"] for m in result.messages if m["role"] == "user"]
    assert len(feedback) == 2 and "tests/test_app.py::test_add" in feedback[0]
    assert (result.outcome, result.after["status"]) == ("finished", "failed")


def refuse():
    raise SandboxError("no list")


@pytest.mark.parametrize("set_up, reason", [
    (refuse, "no list"),
    (lambda: {"passed": False, "exit_code": 1, "output": "no such package"}, "could not be installed"),
])
def test_setup_problem_still_lets_the_coder_work(world, monkeypatch, set_up, reason):
    w = world([asks_for_tools(edit("1", "a - b", "a * b")), answers("Done")])
    monkeypatch.setattr(w, "set_up", set_up)
    result = w.finish()
    for run in (result.before, result.after):
        assert run["status"] == "not tested" and reason in run["reason"]
    assert result.files["app.py"] == b"return a * b\r\n" and result.outcome == "finished"


def test_sandbox_down_fails_the_task(world, monkeypatch):
    def down():
        raise SandboxUnavailable("down")

    w = world()
    monkeypatch.setattr(w, "set_up", down)
    with pytest.raises(SandboxUnavailable):
        w.work()
    assert w.task["before"] is None


@pytest.mark.parametrize("last, outcome", [
    (AILimitReached("wait"), "AI limit reached"),
    (None, "out of budget"),
])
def test_out_of_budget_and_ai_limit_pause(world, monkeypatch, last, outcome):
    if last is None:
        monkeypatch.setattr(coder.LIMITS, "max_llm_calls", 1)
    result = world([asks_for_tools(edit("1", "a - b", "a * b")), last]).finish(until="waiting")
    assert result.outcome == outcome and result.ask == {"kind": "paused", "reason": outcome}
    if last is not None:  # with one request allowed, the edit is never run
        assert result.files["app.py"] == b"return a * b\r\n" and result.after["status"] == "failed"



@pytest.mark.parametrize("call", [
    tool_call("1", "format_disk", {}),
    tool_call("1", "read_file", {"wrong": 1}),
    tool_call("1", "read_file", {"name": "../secret"}),
    {"id": "1", "type": "function", "function": {"name": "read_file", "arguments": "{bad"}},
    {"id": "1", "type": "function", "function": {"name": "read_file", "arguments": "[1]"}},
])
def test_tool_errors_are_text(world, call):
    result = world([asks_for_tools(call), answers("Done")]).finish()
    assert result.messages[1]["content"].startswith("Error:")


def test_token_budget_grows_with_the_message_size():
    assert [coder.budget_for(size).max_tokens for size in (4_000, 6_000, 50_000)] == [100_000, 100_000, 833_333]
    assert coder.budget_for(50_000).max_llm_calls == 25


@pytest.mark.parametrize("size, room_for_all", [(4_000, False), (12_000, True)])
def test_message_size_limits_what_is_sent(world, size, room_for_all):
    reads = [asks_for_tools(tool_call(str(n), "read_file", {"name": "app.py"})) for n in range(4)]
    w = world([*reads, answers("Done")])
    (w.copy / "app.py").write_bytes(b"x" * 99 + b"\n" + b"y" * 5_000)
    w.saved_files = {name: w.files() for name in w.saved_files}
    w.message_tokens = size
    w.finish()
    assert tokens(w.requests[-1]) + tokens(coder.CoderTools.schemas) <= size
    results = [m["content"] for m in w.requests[-1] if m["role"] == "tool"]
    assert (len(results) == 4 and all("y" * 5_000 in text for text in results)) == room_for_all


def test_long_command_output_is_cut(world, monkeypatch):
    w = world([asks_for_tools(tool_call("1", "run_command", {"command": "x"})), answers("Done")])
    monkeypatch.setattr(coder.sandbox_client, "run_command", lambda copy_id, command, internet, key: {
        "passed": True, "exit_code": 0, "output": "START" + "x" * 20_000 + "END"})
    content = w.finish().messages[1]["content"]
    assert "START" in content and content.endswith("END") and len(content) < 6_200


def test_instructions_and_task_are_always_sent(world):
    w = world()
    w.finish()
    for request in w.requests:
        assert [m["role"] for m in request[:2]] == ["system", "user"]
        assert request[1]["content"] == "Make it add."


def test_schemas_match_the_tools():
    for schema in coder.CoderTools.schemas:
        name, parameters = schema["function"]["name"], schema["function"]["parameters"]
        method = getattr(coder_files.CoderFiles, name, None) or getattr(coder.CoderTools, name)
        code = method.__code__
        names = code.co_varnames[1:code.co_argcount]
        optional = len(method.__defaults__ or ())
        assert list(parameters["properties"]) == list(names)
        assert parameters["required"] == list(names[:len(names) - optional])


def test_a_crash_with_real_git(world, monkeypatch, tmp_path):
    """The other tests fake save points, because git is slow. This one does not."""
    project, copies = tmp_path / "project", tmp_path / "copies"
    project.mkdir()
    copies.mkdir()
    (project / "app.py").write_bytes(b"return a - b\r\n")
    for command in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "1"]):
        subprocess.run(["git", *command], cwd=project, check=True)
    real = {name: getattr(project_copy, name) for name in ("base", "save_point", "restore", "project_files")}
    copy_id = project_copy.make_copy(project, copies, "here")

    w = world()
    w.copy, w.task["copy_id"] = copies / copy_id, copy_id
    monkeypatch.setattr(w, "files", lambda: {
        p.name: p.read_bytes() for p in w.copy.iterdir() if p.is_file()})
    monkeypatch.setattr(coder, "COPIES", copies)
    for name in ("base", "save_point", "restore"):
        monkeypatch.setattr(coder.project_copy, name, real[name])
    monkeypatch.setattr(coder_files, "project_files", real["project_files"])
    execute = coder.CoderTools.execute
    done = []

    def crash_after_third(self, call):
        result = execute(self, call)
        done.append(call["id"])
        if done == ["1", "2", "3"]:
            raise Crash
        return result

    monkeypatch.setattr(coder.CoderTools, "execute", crash_after_third)
    result = w.finish()
    assert done == ["1", "2", "3", "3", "4"]
    assert result.files == {"app.py": b"return a + b\r\n", "made.txt": b"made\r\n", "new.py": b"x\r\n"}
    assert project_copy.approve(project, copies, copy_id, "here") == ["app.py", "made.txt", "new.py"]


def test_sandbox_that_is_still_starting_is_waited_for(world, monkeypatch):
    tries = []

    def starting(copy_id):
        tries.append(1)
        if len(tries) < 4:
            raise SandboxUnavailable("starting")

    w = world()
    monkeypatch.setattr(coder.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(coder.sandbox_client, "stop", starting)
    assert w.finish().outcome == "finished" and len(tries) == 4
    monkeypatch.setattr(coder.sandbox_client, "stop", lambda copy_id: refuse_service())
    with pytest.raises(SandboxUnavailable):
        w.work()


def refuse_service():
    raise SandboxUnavailable("down")


def test_put_back_removes_what_no_step_describes(world):
    w = world()
    w.pickup = 1
    (w.copy / "half.py").write_text("half")
    coder.put_back(1, 1)
    assert w.files() == {"app.py": b"return a - b\r\n"} and w.calls == ["stop", "restore"]


def test_put_back_leaves_a_newer_workers_files_alone(world, monkeypatch):
    def lost(task_id, pickup, **values):
        raise LostTask

    w = world()
    monkeypatch.setattr(coder.db, "save_coder_task", lost)
    with pytest.raises(LostTask):
        coder.put_back(1, 1)
    assert w.calls == []


@pytest.mark.parametrize("already, told", [
    ([], None),
    # the model once read "leave them alone" as "do not edit the test" and changed the code under it instead
    (["a", "b"], "These tests already failed before you started: a, b. Do not make them pass, by changing either "
                 "the tests or the code they check"),
    ([f"t{n:02}" for n in range(25)], "t19 and 5 more. Do not make them pass"),  # a long list would fill the message
])
def test_coder_is_told_what_already_failed(world, monkeypatch, already, told):
    w = world([answers("Done")])
    monkeypatch.setattr(w, "tests", lambda: failed(*already) if already else PASSED)
    w.finish()
    instructions = w.requests[0][0]["content"]
    assert instructions.startswith(coder.INSTRUCTIONS)
    assert (told in instructions) if told else (instructions == coder.INSTRUCTIONS)


def test_choices_belong_inside_the_question():
    # "Give the choices" once made the model send ask_user a choices argument it does not take
    assert "Write the choices, and the one you would pick, inside the question" in " ".join(coder.INSTRUCTIONS.split())


# ---------- the user, as coder_actions will do it ----------


def answer(text):
    def act(w):
        with w.locked(1) as task:
            if task.status != "waiting":
                return  # a second click: the first one was saved
            task.add_step("user_answer", {"role": "tool", "tool_call_id": task.ask["call_id"],
                                          "name": "ask_user", "content": text})
            task.change(status="pending", ask=None, crashes_from=task.pickups)
    return act


def write(text):
    def act(w):
        with w.locked(1) as task:
            if task.status not in ("waiting", "done"):
                return
            task.add_step("user_message", {"role": "user", "content": text})
            task.change(status="pending", ask=None, after=None, outcome=None, since_step=len(task.kinds),
                        crashes_from=task.pickups)
    return act


def carry_on(w):
    with w.locked(1) as task:
        if task.status != "waiting":
            return
        task.change(status="pending", ask=None, since_step=len(task.kinds), crashes_from=task.pickups)


def allow(w):
    with w.locked(1) as task:
        if task.status != "waiting":
            return
        task.change(status="pending", ask={**task.ask, "allowed": True}, crashes_from=task.pickups)


def allow_internet(w):
    with w.locked(1) as task:
        if task.status != "waiting":
            return
        task.change(status="pending", ask={**task.ask, "allowed": True}, crashes_from=task.pickups)


def online(call_id, command="fetch", reason="To read the docs", **key):
    return tool_call(call_id, "run_with_internet", {"command": command, "reason": reason, **key})


def ask(call_id, question="Percent or amount?"):
    return tool_call(call_id, "ask_user", {"question": question})


def packages(call_id, reason="It needs six"):
    return tool_call(call_id, "ask_for_packages", {"reason": reason})


def add_six(call_id, extra=""):
    return tool_call(call_id, "write_file", {"name": "packages.txt", "content": f"pytest\nsix{extra}\n"})


def test_question_waits_and_the_answer_continues(world):
    w = world([asks_for_tools(ask("2"), edit("1", "a - b", "a * b")), asks_for_tools(edit("3", "a * b", "a + b")),
               answers("Done")])
    w.finish(until="waiting")
    assert w.task["ask"] == {"kind": "question", "call_id": "2", "question": "Percent or amount?"}
    assert w.files()["app.py"] == b"return a * b\r\n" and len(w.requests) == 1
    result = w.finish(actions=[answer("Percentage")])
    assert result.messages[2] == {"role": "tool", "tool_call_id": "2", "name": "ask_user", "content": "Percentage"}
    assert [m["tool_call_id"] for m in result.messages if m["role"] == "tool"] == ["1", "2", "3"]
    assert result.ask is None and result.outcome == "finished"


def test_second_question_in_one_reply_is_refused(world):
    w = world([asks_for_tools(ask("1", "First?"), ask("2", "Second?")), answers("Done")])
    w.finish(until="waiting")
    assert w.task["ask"]["call_id"] == "1"
    assert w.messages()[1]["tool_call_id"] == "2" and w.messages()[1]["content"].startswith(
        "Error: Ask one question at a time")


@pytest.mark.parametrize("question", ["", "x" * 1001])
def test_empty_or_long_question_is_an_error(world, question):
    result = world([asks_for_tools(ask("1", question)), answers("Done")]).finish()
    assert result.messages[1]["content"].startswith("Error:")


def test_stop_pauses_with_the_work_so_far(world):
    w = world([asks_for_tools(edit("1", "a - b", "a * b"), tool_call("2", "run_command", {"command": "x"}),
                              tool_call("3", "write_file", {"name": "n.py", "content": "n"})), answers("Done")])
    w.stop_after = "2"
    result = w.finish(until="waiting")
    assert result.ask == {"kind": "paused", "reason": "You stopped it"} and result.stop is False
    assert result.messages[3]["content"] == conversation.STOPPED and result.after["status"] == "failed"
    assert "n.py" not in result.files and len(w.requests) == 1


def test_cut_off_answer_goes_back_once(world):
    cut = Reply(answers("Half"), tokens=10, finish_reason="length")
    result = world([cut, cut, answers("Whole")]).finish()
    users = [m["content"] for m in result.messages if m["role"] == "user"]
    assert len(users) == 1 and "cut off" in users[0] and result.messages[-1]["content"] == "Half"



def test_feedback_counts_again_after_the_user_writes(world):
    broken = asks_for_tools(edit("1", "a - b", "a * b"))
    w = world([broken, answers("Done"), answers("Done"), answers("Done"), answers("Done"), answers("Done"),
               answers("Done")])
    w.finish()
    assert [s["kind"] for s in w.steps].count("test_feedback") == 2
    write("Again please")(w)
    w.finish()
    kinds = [s["kind"] for s in w.steps]
    assert kinds.count("test_feedback") == 4 and kinds.count("user_message") == 1


def test_six_answers_do_not_fail_the_task(world, monkeypatch):
    import harness.worker as worker
    script = [asks_for_tools(ask(str(n))) for n in range(7)] + [answers("Done")]
    w = world(script)
    result = w.finish(actions=[answer(f"a{n}") for n in range(7)])
    assert result.outcome == "finished" and w.pickup == 8
    assert w.pickup - w.task["crashes_from"] <= worker.MAX_PICKUPS


def test_writing_an_ignored_file_says_so(world):
    result = world([asks_for_tools(tool_call("1", "write_file", {"name": "x.log", "content": "x"})),
                    answers("Done")]).finish()
    assert result.messages[1]["content"] == (
        "Wrote x.log. Git ignores this file, so it will not reach the user when they approve.")


def test_packages_are_asked_for_and_installed(world):
    w = world([asks_for_tools(add_six("1"), packages("2")), answers("Done")])
    w.finish(until="waiting")
    asked = w.task["ask"]
    assert (asked["kind"], asked["added"], asked["removed"], asked["reason"]) == ("packages", ["six"], [], "It needs six")
    result = w.finish(actions=[allow])
    assert w.relocks == [False, True] and result.packages["entries"] == ["pytest", "six"]
    assert result.messages[2]["tool_call_id"] == "2" and "installed" in result.messages[2]["content"]
    assert result.ask is None


def test_asking_without_a_change_is_an_error(world):
    result = world([asks_for_tools(packages("1")), answers("Done")]).finish()
    assert result.messages[1]["content"].startswith("Error: The package list has not changed")


def test_list_changed_after_allowing_is_refused(world):
    w = world([asks_for_tools(add_six("1"), packages("2")), answers("Done")])
    w.finish(until="waiting")
    w.task["ask"]["digest"] = "pytest six evil"  # as if the list was different when the user allowed it
    result = w.finish(actions=[allow])
    assert "changed after the user allowed it" in result.messages[2]["content"] and w.relocks == [False]


def test_failed_install_can_be_undone_without_asking(world, monkeypatch):
    w = world([asks_for_tools(add_six("1"), packages("2")),
               asks_for_tools(tool_call("3", "delete_file", {"name": "packages.txt"}), packages("4")),
               answers("Done")])
    w.finish(until="waiting")
    monkeypatch.setattr(w, "set_up", lambda: PASSED if w.relocks[-1] is False else {
        "passed": False, "exit_code": 1, "output": "no wheel for six"})
    w.finish(actions=[allow])  # the install fails; the Coder puts the list back and asks again
    assert w.relocks == [False, True, False] and w.task["packages"]["ready"]
    assert "installing failed" in w.messages()[2]["content"] and w.messages()[5]["content"] == (
        "The packages are installed.")



def test_after_a_clash_the_first_test_run_is_redone_on_the_users_files(world, monkeypatch):
    w = world([answers("Done"), asks_for_tools(edit("1", "user", "both")), answers("Fixed")])
    w.finish()
    w.saved_files["user"] = {"app.py": b"user\r\n"}
    w.saved_files["merged"] = {"app.py": b"user\r\n"}
    tested = []
    monkeypatch.setattr(w, "tests", lambda: tested.append(w.files()["app.py"]) or PASSED)
    with w.locked(1) as task:
        task.add_step("clash", {"role": "user", "content": "A clash: app.py"}, save_point="merged")
        task.change(status="pending", base="user", before=None, crashes_from=task.pickups)
    result = w.finish()
    assert tested[0] == b"user\r\n" and result.files["app.py"] == b"both\r\n"


def test_after_a_clash_users_own_packages_install_without_asking(world):
    w = world([answers("Done"), answers("Fixed")])
    w.finish()
    w.saved_files["user"] = {"app.py": b"return a - b\r\n", "packages.txt": b"pytest\nrequests\n"}
    w.saved_files["merged"] = dict(w.saved_files["user"])
    with w.locked(1) as task:
        task.add_step("clash", {"role": "user", "content": "A clash"}, save_point="merged")
        task.change(status="pending", base="user", before=None, crashes_from=task.pickups)
    result = w.finish()
    assert result.packages["entries"] == ["pytest", "requests"] and w.relocks == [False, False]


ASKED = {"kind": "internet", "call_id": "2", "command": "fetch", "reason": "To read the docs",
         "warning": coder.WARNING, "changed": ["app.py"], "ignored_by_git": ["scratch/"]}


def without_id(ask):
    return {name: value for name, value in ask.items() if name != "id"}

ONLINE = [asks_for_tools(online("2"), edit("1", "a - b", "a + b")), answers("Done")]


def test_internet_is_asked_for_and_used_once(world):
    w = world([ONLINE[0], asks_for_tools(tool_call("3", "run_command", {"command": "next"})), answers("Done")])
    w.finish(until="waiting")
    assert without_id(w.task["ask"]) == ASKED and ("fetch", True) not in w.ran
    result = w.finish(actions=[allow_internet])
    assert [ran for ran in w.ran if not ran[0].startswith("pytest")] == [("fetch", True), ("next", False)]
    assert result.messages[2] == {"role": "tool", "tool_call_id": "2", "name": "run_with_internet",
                                  "content": "Passed (exit code 0)\n\nmade it"}
    assert result.files["made.txt"] == b"made\r\nmade\r\n" and result.ask is None


@pytest.mark.parametrize("command, reason", [("", "r"), ("c", " "), ("c" * 1001, "r"), ("c", "r" * 1001)])
def test_empty_or_long_internet_request_is_an_error(world, command, reason):
    w = world([asks_for_tools(online("1", command, reason)), answers("Done")])
    assert "must have 1 to 1000 characters" in w.finish().messages[1]["content"]


def test_internet_needs_installed_packages(world, monkeypatch):
    w = world([asks_for_tools(online("1")), answers("Done")])
    monkeypatch.setattr(w, "set_up", refuse)
    assert w.finish().messages[1]["content"] == (
        "Error: The project's packages are not installed, so commands cannot run")


def online_only(w, monkeypatch, action):
    """Replace what an allowed command does; other commands stay as they are."""
    monkeypatch.setattr(coder.sandbox_client, "run_command", lambda copy_id, command, internet=False, key=None: (
        action() if internet else w.run_command(copy_id, command)))


def test_long_online_output_is_cut(world, monkeypatch):
    w = world(ONLINE)
    online_only(w, monkeypatch, lambda: {
        "passed": True, "exit_code": 0, "output": "START" + "x" * 20_000 + "END"})
    content = w.finish(actions=[allow_internet]).messages[2]["content"]
    assert "START" in content and content.endswith("END") and len(content) < 6_200
    assert w.steps[2]["kind"] == "tool_result"  # the user's answers are never shortened; this must be


def test_sandbox_lost_while_online_asks_again(world, monkeypatch):
    w = world(ONLINE)
    online_only(w, monkeypatch, refuse_service)
    w.finish(actions=[allow_internet], until="waiting")
    assert without_id(w.task["ask"]) == {**ASKED, "cut_off": True, "warning": f"{coder.CUT_OFF} {coder.WARNING}"}
    assert w.files() == {"app.py": b"return a + b\r\n"} and len(w.steps) == 2


def test_refused_command_is_explained(world, monkeypatch):
    w = world(ONLINE)
    online_only(w, monkeypatch, refuse)
    assert w.finish(actions=[allow_internet]).messages[2]["content"] == "Error: no list"


@pytest.mark.parametrize("again", [False, True])
def test_stop_before_the_command_starts_is_obeyed(world, again):
    """The worker already has the task, but has not reached the command."""
    w = world(ONLINE)
    w.finish(until="waiting")
    allow_internet(w)
    if again:
        w.task["ask"] = {**coder.cut_off(w.task["ask"]), "allowed": True}
    w.task["stop"] = True
    w.finish(until="waiting")
    assert ("fetch", True) not in w.ran and not w.task["stop"]
    if again:
        assert w.task["ask"]["cut_off"] and "allowed" not in w.task["ask"]
    else:
        assert w.task["ask"] == {"kind": "paused", "reason": "You stopped it"}


def test_a_crash_anywhere_never_runs_an_allowed_command_twice(world):
    actions = [allow_internet, allow_internet]  # the second is needed only when the user is asked again
    first = world(ONLINE, name="no-crash")
    expected = first.finish(actions=actions)
    assert (first.permissions, first.ran.count(("fetch", True)), first.asked_again) == (1, 1, False)
    asked_again = 0
    for point in range(1, first.points + 1):
        w = world(ONLINE, name=f"crash{point}")
        assert w.finish(crash_at=point, actions=actions) == expected, point
        assert w.ran.count(("fetch", True)) <= w.permissions, point
        assert w.permissions == 1 + w.asked_again, point
        asked_again += w.asked_again
    assert asked_again >= 3  # just before the command, just after it, and before its result is saved


PAUSING = [
    asks_for_tools(ask("1")),
    asks_for_tools(edit("2", "a - b", "a * b"), tool_call("3", "run_command", {"command": "x"}),
                   tool_call("4", "write_file", {"name": "n.py", "content": "n"})),
    asks_for_tools(add_six("5"), packages("6")),
    answers("Done"),
    asks_for_tools(edit("7", "a * b", "a + b")),
    answers("Fixed"),
]


def stop_during_next_command(w):
    answer("Percentage")(w)
    w.stop_after = "3"


def stop_no_more(w):
    w.stop_after = None
    carry_on(w)



def test_a_crash_anywhere_in_a_conversation_gives_the_same_result(world):
    actions = [stop_during_next_command, stop_no_more, allow]
    first = world(PAUSING, name="no-crash")
    expected = first.finish(actions=actions)
    assert expected.outcome == "finished" and expected.packages["entries"] == ["pytest", "six"]
    assert expected.files["app.py"] == b"return a + b\r\n" and "n.py" not in expected.files
    for point in range(1, first.points + 1):
        assert world(PAUSING, name=f"crash{point}").finish(crash_at=point, actions=actions) == expected, point


def test_old_task_after_a_clash_installs_the_users_list_not_the_coders(world):
    w = world([answers("Done"), answers("Fixed")])
    w.finish()
    w.task["packages"] = None
    w.saved_files["user"] = {"app.py": b"return a - b\r\n", "packages.txt": b"pytest\nrequests\n"}
    w.saved_files["merged"] = {"app.py": b"return a - b\r\n", "packages.txt": b"pytest\nrequests\nevil\n"}
    with w.locked(1) as task:
        task.add_step("clash", {"role": "user", "content": "A clash"}, save_point="merged")
        task.change(status="pending", base="user", before=None, crashes_from=task.pickups)
    result = w.finish()
    assert result.packages["entries"] == ["pytest", "requests"]


def test_users_own_packages_are_not_asked_about_after_a_clash(world, monkeypatch):
    def listing():
        text = (w.copy / "packages.txt").read_text() if (w.copy / "packages.txt").exists() else "pytest"
        if "<<<" in text:
            raise SandboxError("pyproject.toml could not be read")
        return {"entries": sorted(text.split()), "digest": " ".join(sorted(text.split()))}

    w = world([answers("Done"),
               asks_for_tools(tool_call("1", "write_file", {"name": "packages.txt", "content": "pytest\nrequests\nsix\n"}),
                              packages("2")),
               answers("Fixed")])
    monkeypatch.setattr(coder, "package_list", lambda copy: listing())
    w.finish()
    w.saved_files["user"] = {"app.py": b"return a - b\r\n", "packages.txt": b"pytest\nrequests\n"}
    w.saved_files["merged"] = {"app.py": b"return a - b\r\n", "packages.txt": b"<<<\nrequests\n===\nsix\n>>>\n"}
    with w.locked(1) as task:
        task.add_step("clash", {"role": "user", "content": "A clash"}, save_point="merged")
        task.change(status="pending", base="user", before=None, crashes_from=task.pickups)
    w.finish(until="waiting")
    assert w.task["ask"]["added"] == ["six"]


WITH_KEY = [asks_for_tools(online("2", key="WEATHER_KEY"), edit("1", "a - b", "a + b")),
            asks_for_tools(online("3", "next")), answers("Done")]
ASKED_KEY = {**ASKED, "key": "WEATHER_KEY", "websites": ["api.weather.com"], "warning": coder.KEY_WARNING}


@pytest.fixture
def keyed(world, monkeypatch):
    monkeypatch.setattr(coder.time, "sleep", lambda seconds: None)

    def make(script=WITH_KEY, **options):
        w = world(script, **options)
        w.keys = {"WEATHER_KEY": ["api.weather.com"]}
        return w
    return make


def test_key_is_asked_for_and_used_once(keyed):
    w = keyed()
    w.finish(until="waiting")
    assert without_id(w.task["ask"]) == ASKED_KEY and w.keys_used == []
    w.finish(actions=[allow_internet, allow_internet])
    assert w.keys_used == [("fetch", "WEATHER_KEY")]
    assert ("fetch", True) in w.ran and ("next", True) in w.ran


def test_unsaved_key_can_be_asked_for(keyed):
    w = keyed()
    w.keys = {}
    w.finish(until="waiting")
    assert without_id(w.task["ask"]) == {**ASKED_KEY, "websites": [],
                                         "warning": f"{coder.NOT_SAVED} {coder.KEY_WARNING}"}


def test_bad_key_name_is_an_error(keyed):
    w = keyed([asks_for_tools(online("1", key="my key")), answers("Done")])
    assert w.finish().messages[1]["content"].startswith("Error: A key's name has only capital letters")


def test_coder_is_told_the_saved_keys(keyed):
    w = keyed([answers("Done")])
    w.finish()
    assert "Saved keys: WEATHER_KEY (api.weather.com)" in w.requests[0][0]["content"]


def test_cut_off_keeps_the_key(keyed, monkeypatch):
    w = keyed()
    online_only(w, monkeypatch, refuse_service)
    w.finish(actions=[allow_internet], until="waiting")
    assert without_id(w.task["ask"]) == {**ASKED_KEY, "cut_off": True,
                                         "warning": f"{coder.CUT_OFF} {coder.KEY_WARNING}"}


def test_busy_sandbox_is_tried_again(keyed):
    w = keyed()
    w.busy = 2
    result = w.finish(actions=[allow_internet, allow_internet])
    assert w.busy == 0 and w.keys_used == [("fetch", "WEATHER_KEY")] and w.permissions == 2
    assert result.messages[2]["content"] == "Passed (exit code 0)\n\nmade it"


def test_stop_while_the_sandbox_is_busy(keyed, monkeypatch):
    w = keyed()
    w.busy = 100
    w.finish(until="waiting")
    monkeypatch.setattr(coder.time, "sleep", lambda seconds: w.task.update(stop=True))
    w.finish(actions=[allow_internet], until="waiting")
    assert w.task["ask"] == {"kind": "paused", "reason": "You stopped it"} and w.keys_used == []


def test_a_crash_anywhere_never_uses_a_key_twice(keyed):
    script = [WITH_KEY[0], answers("Done")]
    actions = [allow_internet, allow_internet]  # the second is needed only when the user is asked again

    def run(name, crash_at=None):
        w = keyed(script, name=name)
        w.busy = 1
        return w, w.finish(crash_at=crash_at, actions=actions)

    first, expected = run("no-crash")
    assert (first.permissions, len(first.keys_used), first.asked_again) == (1, 1, False)
    asked_again = 0
    for point in range(1, first.points + 1):
        w, result = run(f"crash{point}", point)
        assert result == expected, point
        assert len(w.keys_used) <= w.permissions == 1 + w.asked_again, point
        asked_again += w.asked_again
    assert asked_again >= 3
