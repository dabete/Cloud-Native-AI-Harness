# Internet for one command: design

**Status: approved by the user on 2026-12-24.**

Piece 6b of `docs/PLAN.md`, branch `feat/allow-internet`. It builds the rest of "Sandbox internet" from `2026-12-17-agent-library-design.md`.

## Why

Let the Coder read docs and try the project's code against a real API, without the internet always being on. It fails if a command can reach the user's computer or home network, if a command runs with internet that the user did not allow, or if something is sent twice without the user knowing.

## What the user can do

When the Coder needs a website, the task becomes "needs you" and shows:

```
The Coder wants to run ONE command with internet:
  python fetch.py
Why: "Check that the rates API returns what the code expects."
It can read and send anything in this project copy.
Changed by the Coder so far: fetch.py, rates.py
```

- **Allow once.** That command runs with internet. The next one has none.
- **Refuse**, with a reason if they like, or **write** to the Coder instead, which also refuses. Nothing runs, and the Coder carries on.
- **Discard** the task.

## Decided by the user

- From the main design: any public site, one command at a time, never the user's computer or home network. Commands that need a key wait for piece 6c.
- An allowed command sees the whole project copy, as other commands do. The request warns that it can read and send it.
- If a crash cuts an allowed command off, the user is asked again before it is repeated.
- The fence is a guarded door (proxy), not a list of banned addresses (firewall).
- The request shows the command, the reason, the warning and which files the Coder changed, not the contents of files the command names.

## Approaches to the fence

| Way | Trade-off | Outcome |
|---|---|---|
| Proxy: the sandbox has no internet, and one small service is the only way out | A mistake usually means no internet, which is safe; programs that ignore proxies, and connections that are not web requests, do not work | **Chosen by the user** |
| Firewall: normal internet, with private addresses banned | Almost every program works; a mistake can mean no fence, and each command needs a helper with extra network rights | Rejected |

## How it works (builder's calls)

**The door.** A new Compose service, `door`, written here with Python's standard library.
- Sandboxes with internet join a network that has no way out except the door. The door also joins a network of its own that reaches the internet. It is not on the database's network or the sandbox service's, and publishes no port.
- For each connection it looks up the name, refuses any address that is not public, and connects to the address it just checked, so a name cannot change its answer in between. It uses IPv4 only.
- It passes on both `https://` and `http://` requests, to any port. It cannot read what goes through `https://`.
- It logs each address it opened or refused.

**Setup goes through the door too**, because installing packages has internet today with no fence. The rule that only ready-built packages are installed stays.

**Asking.** A new Coder tool, `run_with_internet`, takes a command and a reason. It works like `ask_for_packages`: other tools in the same reply run first, only one request is made at a time, and waiting uses no worker and no tokens.

**What runs is what the user saw.** The command is saved with the request and run from there. The copy's files cannot change while the task waits.

**Running it.** The same sandbox and limits as other commands: 5 minutes, 2 GB, and read-only `.git` and packages. Only the network differs. Files it changes get a save point, stored together with its result.

**Crashes.** The worker saves "started" just before running the command.
- Crash before that: the permission still holds, and the command runs.
- Crash after that: the files go back to the last save point, and the user is asked again, with "This was cut off and may already have done its work."
- Once the result is saved, it never runs again.

**When a connection fails**, the result adds that only web requests that use the proxy work, and that private addresses are refused, so the Coder does not look for a bug in the code.

**Budget.** Allowing or refusing does not give a new one, the same as answering a question.

**Actions.** `POST /coder-tasks/{id}/internet?allow=true|false&reason=...&ask_id=...&again=true|false`, safe to click twice like the others.

Added to the Coder's instructions, replacing "Commands have no internet":

```text
- Commands have no internet. If one needs a public website, use run_with_internet: the user is asked each time.
  Put everything you need in one command. It cannot use a key or password, or reach the user's own computer.
- To install packages, use ask_for_packages, not run_with_internet.
```

## Not in this piece

Keys (6c), allowing a site or a task permanently, choosing which sites are allowed, showing the user which sites a command contacted (the door only logs them), internet for `run_python` or for commands run by hand in a copy, and programs that ignore proxies.

**Known limits**
- The fence controls where a command connects, not what it sends.
- Anything the user has published on the internet from home counts as public.
- Two sandboxes with internet at the same moment could reach each other.
- Stop takes effect only when the running command ends, as today.

## Testing

- Automatic, offline: the door refuses private, local and reserved addresses, names that point to them, and a name that changes its answer; the request, allow, refuse, write and second clicks in every state; the crash-at-every-point test with an internet command, which must never run twice after one permission.
- By hand, on the real stack, with a scripted AI (0 Groq requests): a public site opens; the app (8000), the database (5434), `host.docker.internal` and the home router do not, with the proxy and when ignoring it; the same from setup; installing packages still works; the next command has no internet; a worker killed during an allowed command leads to a new question.

## Learned from an experiment on 2026-12-24

- A container on the network that setup uses today opened a server listening only on the computer's `127.0.0.1`.
- On a network with no way out, a program that ignored the proxy could not connect to a public site. Through a small test proxy, a public site opened, and the computer and the home router's address were refused.
- The router did not answer even without a fence, so blocking the home network needs a better test: use a device that does answer.
- A firewall also blocked the computer. Its first version broke website names, because Docker's name lookup uses a private address.

## Learned while building

- A second click on Allow could allow the next command, which the user had not seen. Each question now has its own `id`, which Allow must name. Repeating a cut-off command also needs `again=true`.
- The list of changed files comes from git, so it missed files git ignores. The request now lists those too, as `ignored_by_git`.
- Stop, pressed after a worker took the task but before the command started, is now obeyed.
- On an internal Docker network, services of Docker's own machine still answered a sandbox at the network's gateway (port 111). The fenced network now uses Docker's isolated gateway mode, which needs Docker 28 or newer.
- Without `NO_PROXY=localhost,127.0.0.1`, a program's call to its own server goes to the door and fails.
- Python calls multicast addresses public, so the door refuses them by name.
- If a task fails while an allowed command runs, `continue` must show the question again, and the Coder must not be told that the command did not run.
- On the real stack: a public site opened; the app, port 5434, `host.docker.internal` and this computer's home network address did not, with the proxy and when ignoring it. The computer's home address did not answer an ordinary container either, so for the home network the proof is the door's refusal and the missing route, not a before-and-after comparison.
- A worker killed during an allowed command led to a new question 29 seconds later. It survived a restart of the whole stack, and the website had been opened once until the user allowed it again.
- With the default model (`openai/gpt-oss-20b`), the Coder did not ask on its own when told to check a real API; it tried ordinary commands and gave up. Now the ordinary command tool points to `run_with_internet`, and a failed connection says so even when the command reports success. In a second trial it still finished without checking, but after one message from the user it asked, repaired its command and used the internet.
