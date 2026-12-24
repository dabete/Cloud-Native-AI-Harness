"""Everything the user can do to a Coder task. Each action locks the task, checks that it is allowed now, and
changes it in that one transaction, so a second click or a second browser tab is refused with the reason."""
import os
from pathlib import Path

from . import database as db
from . import project_copy, sandbox_client
from .ai_settings import DEFAULT_MESSAGE_TOKENS
from .coder import COPIES, CUT_OFF, KEPT, asked_again, cut_off
from .python_project import SandboxError, package_list
from .short_messages import kept_size, tokens

PROJECT = Path("/project")
SOURCE = os.environ.get("PROJECT_DIR", "")
LONGEST = 4_000  # characters in one message
SHORT_ANSWER = 300  # an answer this short is always taken, so a question is never a dead end
UNANSWERED = "Not run: the task was stopped"
STATES = {"pending": "working", "running": "working", "waiting": "needs you", "done": "ready to review",
          "failed": "failed", "approved": "approved", "discarded": "discarded"}
TOOL = {"question": "ask_user", "packages": "ask_for_packages", "internet": "run_with_internet"}


class NotNow(Exception):
    """The message says why, and is shown to the user."""


def state(status: str) -> str:
    return STATES.get(status, status)


def allowed(status: str, ask: dict | None) -> list[str]:
    """The actions the user can take now."""
    kind = ask and ask["kind"]
    if status in ("pending", "running"):
        return ["stop"]
    if status == "waiting":
        return {"question": ["write", "discard"],
                "packages": ["write", "allow", "refuse", "discard"],
                "internet": ["write", "allow_internet", "refuse_internet", "discard"],
                "paused": ["write", "carry_on", "approve_task", "discard"]}[kind]
    return {"done": ["write", "approve_task", "discard"], "failed": ["write", "carry_on", "discard"]}.get(status, [])


def _require(task, action: str) -> None:
    if action not in allowed(task.status, task.ask):
        if task.status in ("pending", "running"):
            raise NotNow("The Coder is working on this task. Stop it first.")
        raise NotNow(f"This cannot be done now: the task is {state(task.status)}.")


def _may_have_run(ask: dict | None) -> bool:
    """The user allowed this command once, it started, and its result was never saved."""
    return bool(ask and (ask.get("started") or ask.get("cut_off")))


def _refusal(ask: dict) -> str:
    if ask["kind"] == "packages":
        return "The user did not allow the packages."
    if _may_have_run(ask):
        return f"{CUT_OFF} The user did not allow it to run again."
    and_key = f" and the key {ask['key']}" if ask.get("key") else ""
    return f"The user did not allow this command to use the internet{and_key}."


def _carry_on(task, new_budget: bool) -> None:
    """Hand the task back to a worker. Crashes are counted from here."""
    task.change(status="pending", ask=None, after=None, outcome=None, reason=None, stop=False,
                crashes_from=task.pickups, **({"since_step": len(task.kinds)} if new_budget else {}))


def _answer_missing(task, but: str | None = None) -> None:
    """Every call in the last reply needs a result before anything else is added."""
    replies = [i for i, message in enumerate(task.messages) if message["role"] == "assistant"]
    if not replies:
        return
    unsure = task.ask["call_id"] if _may_have_run(task.ask) else None
    answered = {m.get("tool_call_id") for m in task.messages[replies[-1]:]}
    for call in task.messages[replies[-1]].get("tool_calls") or []:
        if call["id"] not in answered and call["id"] != but:
            task.add_step("tool_result", {"role": "tool", "tool_call_id": call["id"],
                                          "name": call["function"]["name"],
                                          "content": CUT_OFF if call["id"] == unsure else UNANSWERED})


def _check_length(text: str) -> None:
    if not text.strip() or len(text) > LONGEST:
        raise NotNow("Write 1 to 4,000 characters.")


def _users_words(task) -> int:
    messages = [{"role": "user", "content": task.prompt}, *task.messages]
    return kept_size(messages, frozenset({0} | {i + 1 for i, kind in enumerate(task.kinds) if kind in KEPT}))


def write(task_id: int, text: str) -> None:
    """Answer the Coder's question, give new directions, or ask for changes."""
    _check_length(text)
    message_tokens = db.read_ai_settings()["message_tokens"] or DEFAULT_MESSAGE_TOKENS
    with db.locked_task(task_id) as task:
        _require(task, "write")
        ask = task.ask if task.status == "waiting" else None
        answering = ask is not None and ask["kind"] == "question"
        message = {"role": "user", "content": text}
        if _users_words(task) + tokens(message) > message_tokens * 2 // 5 and not (
                answering and len(text) <= SHORT_ANSWER):
            raise NotNow("This task already holds as much of your writing as the AI can read at once. "
                         "Approve or discard it, and start a new task.")
        asked = ask["call_id"] if ask and ask["kind"] in TOOL else None
        _answer_missing(task, but=asked)
        if asked:
            content = text if answering else f"{_refusal(ask)} They wrote: {text}"
            task.add_step("user_answer", {"role": "tool", "tool_call_id": asked, "name": TOOL[ask["kind"]],
                                          "content": content})
            _carry_on(task, new_budget=False)
        else:
            task.add_step("user_message", message)
            _carry_on(task, new_budget=True)


def stop(task_id: int) -> None:
    with db.locked_task(task_id) as task:
        _require(task, "stop")
        if task.status == "pending" and _may_have_run(task.ask):
            task.change(status="waiting", ask=cut_off(task.ask), stop=False)
        elif task.status == "pending":  # no worker has it, so it pauses at once
            task.change(status="waiting", ask={"kind": "paused", "reason": "You stopped it"},
                        outcome="You stopped it", stop=False)
        elif task.stop:
            raise NotNow("The Coder is already stopping.")
        else:
            task.change(stop=True)


def carry_on(task_id: int) -> None:
    """Continue a paused or failed task, with a new budget."""
    with db.locked_task(task_id) as task:
        _require(task, "carry_on")
        if _may_have_run(task.ask):  # it failed while an allowed command ran: that question comes first
            task.change(status="waiting", ask=cut_off(task.ask), outcome=None, reason=None, stop=False,
                        since_step=len(task.kinds))
            return
        _carry_on(task, new_budget=True)


def answer_packages(task_id: int, allow: bool, reason: str = "", digest: str = "") -> None:
    """To allow, `digest` must be that of the list the user saw."""
    if reason:
        _check_length(reason)
    with db.locked_task(task_id) as task:
        _require(task, "allow" if allow else "refuse")
        if allow:
            if digest != task.ask["digest"]:
                raise NotNow("The package list changed since you looked at it. Read it again, then allow it.")
            try:
                now = package_list(COPIES / task.copy_id)["digest"]
            except SandboxError:
                now = None
            if now != task.ask["digest"]:
                raise NotNow("The package list changed since the Coder asked. Refuse, or write to the Coder.")
            task.change(status="pending", ask={**task.ask, "allowed": True}, crashes_from=task.pickups)
        else:
            _refuse(task, reason)


def answer_internet(task_id: int, allow: bool, reason: str = "", again: bool = False,
                    ask_id: str = "", key_name: str = "") -> None:
    """To allow, `ask_id` must name the question that waits now, so an old click cannot allow a command the user
    never saw. A command that was cut off also needs `again`, and one that uses a key needs that key's name."""
    if reason:
        _check_length(reason)
    changed = None
    with db.locked_task(task_id) as task:
        _require(task, "allow_internet" if allow else "refuse_internet")
        if not allow:
            _refuse(task, reason)
        elif ask_id != task.ask["id"]:
            raise NotNow("This is another request than the one you allowed. Read it, then allow it with its own id "
                         "as ask_id.")
        elif _may_have_run(task.ask) and not again:
            raise NotNow(f"{CUT_OFF} To run it again, allow it with again=true.")
        elif key_name != task.ask.get("key", ""):
            wanted = task.ask.get("key")
            raise NotNow(f"This command also uses the key {wanted}. To allow both, add key_name={wanted}." if wanted else
                         "This command does not use a key.")
        else:
            websites = sandbox_client.list_keys().get(key_name) if key_name else None
            if key_name and not websites:
                raise NotNow(f"Save the key {key_name} first.")
            if key_name and task.ask["websites"] and websites != task.ask["websites"]:
                changed = websites
                task.change(ask=asked_again(task.ask, websites=websites))
            else:
                task.change(status="pending", crashes_from=task.pickups,
                            ask={**task.ask, **({"websites": websites} if key_name else {}), "allowed": True})
    if changed:  # only now, because an exception inside would undo the new question
        raise NotNow(f"You changed this key since the Coder asked: it now works with {', '.join(changed)}. "
                     "Read the request again, then allow it with its new id.")


def _refuse(task, reason: str) -> None:
    text = _refusal(task.ask) + (f" Their reason: {reason}" if reason else "")
    task.add_step("user_answer", {"role": "tool", "tool_call_id": task.ask["call_id"],
                                  "name": TOOL[task.ask["kind"]], "content": text})
    _carry_on(task, new_budget=False)


def approve_task(task_id: int, save_point: str | None) -> dict:
    """Bring the last saved work back to the real project. A clash goes back to the Coder instead.
    `save_point` names the work the user saw, None when nothing was saved, so nothing unseen is approved."""
    with db.locked_task(task_id) as task:
        _require(task, "approve_task")
        if save_point != task.save_point:
            raise NotNow("The work changed since you looked at it. Look again, then approve.")
        start = task.base or project_copy.base(COPIES, task.copy_id)
        try:
            changed = project_copy.approve(PROJECT, COPIES, task.copy_id, SOURCE, base=task.base,
                                           work=task.save_point or start)
        except project_copy.AlreadyApproved:
            changed = []  # approved before a crash, but not yet marked
        except project_copy.Clash as clash:
            text = ("The user changed the same files while you worked, so approving stopped and nothing was "
                    "applied. Their files are now the starting point, with your changes on top:\n"
                    f"{project_copy.describe_clash(COPIES, task.copy_id, clash)}\n"
                    "Make both work, run the tests, and answer again. The user will approve again.")
            _answer_missing(task)
            task.add_step("clash", {"role": "user", "content": text}, save_point=clash.merged)

            task.change(base=clash.user, before=None)
            _carry_on(task, new_budget=True)
            return {"clash": clash.names}
        task.change(status="approved", ask=None)
        packages = task.packages or {}
    try:
        sandbox_client.remove_packages(task.copy_id)  # the copy stays: it holds the files from before approving
    except SandboxError as error:
        print(f"Could not remove the packages of task {task_id}: {error}")
    lock = any(entry.startswith("uv.lock ") for entry in packages.get("entries", []))
    note = ("Run 'uv lock' in your project: its uv.lock does not list the packages the Coder added."
            if lock and packages.get("digest") != packages.get("original") else None)
    return {"changed": changed, "note": note}


def discard(task_id: int) -> None:
    """Delete the copy and its packages. The conversation stays."""
    with db.locked_task(task_id) as task:
        _require(task, "discard")
        sandbox_client.remove_packages(task.copy_id)
        project_copy.delete_copy(COPIES, task.copy_id)
        task.change(status="discarded", ask=None)
