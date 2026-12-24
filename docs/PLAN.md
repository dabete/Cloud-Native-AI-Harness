# Build plan: stage A

What we are building and why: `docs/superpowers/specs/2026-12-17-agent-library-design.md`. This page holds the order and the progress.

## How to use it

- Work on the first step without a tick. Tick it when its "Done when" is true and its check passes, not when the code is written.
- Each piece is one branch, ends with something you can run, and merges into `main` before the next starts.
- A piece starts with a design the user approves. Its detailed plan is written then, so it can use what the previous piece taught us. If the design changes the steps below, change them here too.
- `uv run pytest` must pass before any tick.

The AI is chosen under Settings on the page, or in `.env`.

**Next:** stage A is finished. See "After stage A".

## 1. Local-only ports (`fix/local-only-ports`)

Nothing else on your Wi-Fi can reach the app or the database.

- [x] **1.1 Close the ports.** Done when every port in `compose.yaml` is published on `127.0.0.1`.
  Check: `grep -A1 "ports:" compose.yaml`

## 2. Any AI (`feat/any-ai`)

Run the harness with Groq, Ollama or another compatible AI. Plan: `superpowers/plans/2026-12-17-any-ai.md`

- [x] **2.1 One interface for every AI.** Done when the agent loop uses only `ModelClient`, and incomplete replies from other AIs still work.
  Check: `uv run pytest tests/test_model_client.py`
- [x] **2.2 Choose the AI in `.env`.** Done when address, key and model come from `.env`, a missing one is named, and Groq's key is never sent to another address.
  Check: `uv run pytest tests/test_model_client.py -k "groq or settings or empty_values"`
- [x] **2.3 Old tasks still resume.** Done when steps saved by the Groq-only version can be carried on.
  Check: `uv run pytest tests/test_agent_loop.py -k groq_version`

## 3. Project copy (`feat/project-copy`)

Copy a real project, change the copy, and approve the change back. Plan: `superpowers/plans/2026-12-18-project-copy.md`

- [x] **3.1 Make a copy.** Done when the copy matches the real files, including uncommitted work, and the real project is unchanged.
  Check: `uv run pytest tests/test_project_copy.py -k "copy_matches or unusable"`
- [x] **3.2 Approve.** Done when edits, new files and deletions reach the real project, and Windows line endings are kept.
  Check: `uv run pytest tests/test_project_copy.py -k "approve_brings_back or different_parts"`
- [x] **3.3 Clashes change nothing.** Done when changes to the same lines are refused with the file's name, and the real files stay as they were.
  Check: `uv run pytest tests/test_project_copy.py -k "clash"`
- [x] **3.4 A failed approval is undone.** Done when a write that fails partway leaves the real files as they were, or names those it could not put back.
  Check: `uv run pytest tests/test_project_copy.py -k "partway or undo"`
- [x] **3.5 Actions on the `/docs` page.** Done when copying, showing changes and approving work there, and other websites are refused.
  Check: `uv run pytest tests/test_api.py -k "copy_changes or other_websites"`

## 4. Sandbox service (`feat/sandbox-service`)

Run a Python project's tests in a sandbox, with packages installed first and the internet then off. Plan: `superpowers/plans/2026-12-20-sandbox-service.md`

- [x] **4.1 A clean package list.** Done when setup reads only names and versions, and refuses anything that could run code.
  Check: `uv run pytest tests/test_python_project.py`
- [x] **4.2 Shut-in commands.** Done when each command gets a new container with no internet, limits on memory and time, and no way to change `.git` or the packages.
  Check: `uv run pytest tests/test_sandbox.py`
- [x] **4.3 One service holds the Docker socket.** Done when only `sandbox` mounts it in `compose.yaml`, and the API and workers reach it through `sandbox_client.py`.
  Check: `grep docker.sock compose.yaml` shows one line, under `sandbox`; `uv run pytest tests/test_sandbox_service.py`

## 5. Coder tools (`feat/coder-tools`)

Give the Coder a task and see its changes in the copy. Plan: `superpowers/plans/2026-12-20-coder-tools.md`

- [x] **5.1 Save points.** Done when every file can be put back to a saved point.
  Check: `uv run pytest tests/test_project_copy.py -k "save_point or restore"`
- [x] **5.2 File tools.** Done when the Coder can list, search, read, edit, write and delete, but only inside its copy and outside `.git`.
  Check: `uv run pytest tests/test_coder_files.py`
- [x] **5.3 Tests before and after.** Done when only failures the Coder caused count against it, and go back to it at most 2 times.
  Check: `uv run pytest tests/test_test_runs.py tests/test_coder.py -k "failures or failing or hang"`
- [x] **5.4 Short messages.** Done when a long conversation fits the AI's limit and the task and newest steps are always sent.
  Check: `uv run pytest tests/test_short_messages.py`
- [x] **5.5 Crash recovery.** Done when a crash at any point gives the same result as no crash, and a worker that lost its task cannot save over the new one.
  Check: `uv run pytest tests/test_coder.py tests/test_agent_loop.py -k "crash or lost_task or newer_workers"`
- [x] **5.6 Start and check a task.** Done when `/docs` can start a task and shows its summary, changes and real test results.
  Check: `uv run pytest tests/test_api.py -k "coder_task or task_changes"`
- [x] **5.7 One real task.** Done when a real AI finished a task and the result is written down.
  Check: "Learned" in `superpowers/specs/2026-12-20-coder-tools-design.md`

## 6. Pause and ask (`feat/pause-and-ask`)

Answer the Coder's questions, stop it, give it more budget, ask for changes. Plan: `superpowers/plans/2026-12-20-pause-and-ask.md`

- [x] **6.1 Questions.** Done when a question makes the task wait without using a worker, and the answer carries it on.
  Check: `uv run pytest tests/test_coder.py -k "question or six_answers"`
- [x] **6.2 The user's words are kept.** Done when nothing the user wrote is left out, however long the conversation.
  Check: `uv run pytest tests/test_short_messages.py -k "users_words or allowance"`
- [x] **6.3 Stop, pause and continue.** Done when Stop runs no further tools, a used-up budget pauses instead of ending, and Continue gives a new budget.
  Check: `uv run pytest tests/test_agent_loop.py tests/test_coder.py tests/test_coder_actions.py -k "stop or out_of_budget or every_action"`
- [x] **6.4 New packages need permission.** Done when the user sees what really changes, and nothing is installed if the list changed after they allowed it.
  Check: `uv run pytest tests/test_coder.py tests/test_coder_actions.py -k "packages or allow"`
- [x] **6.5 Clashes go back to the Coder.** Done when a clash changes nothing in the real project and returns as work, with both versions marked.
  Check: `uv run pytest tests/test_project_copy.py tests/test_coder.py tests/test_coder_actions.py -k "clash"`
- [x] **6.6 Every action, in every state.** Done when each action works or is refused with the reason, and a second click is refused.
  Check: `uv run pytest tests/test_coder_actions.py tests/test_api.py -k "action or click or two_tabs or discard"`
- [x] **6.7 Tests that started passing are named.** Done when the review lists tests that failed before the task and no longer fail.
  Check: `uv run pytest tests/test_test_runs.py -k now_pass`
- [x] **6.8 A real AI asks and carries on.** Done when a real task asked, got an answer and finished, and the result is written down.
  Check: "Learned" in `superpowers/specs/2026-12-20-pause-and-ask-design.md`

## 6b. Internet for one command (`feat/allow-internet`)

The Coder asks, you allow it, and that one command can use the internet. Design: `superpowers/specs/2026-12-24-allow-internet-design.md`

- [x] **6b.1 Agree the design.** Done when the design is marked approved by the user.
- [x] **6b.2 Build the fence.** A proxy, the door, is the only way out. Done when a sandbox with internet, including the one that installs packages, opens a public website but cannot reach the app (8000), the database (5434), `host.docker.internal` or a home network address. Test each on the real stack.
- [x] **6b.3 The Coder can ask.** Done when asking makes the task wait and shows the exact command, the reason, the warning and the files the Coder changed.
- [x] **6b.4 Allow it once.** Done when the allowed command reaches the internet, exactly as shown, and the next command has none.
- [x] **6b.5 Refuse it.** Done when nothing runs, and the Coder gets the refusal and the user's reason, then carries on.
- [x] **6b.6 Survive crashes.** Done when a command cut off by a crash is asked about again, and the crash-at-every-point test shows it never runs twice on one permission.
- [x] **6b.7 Try it and finish.** Done when all of the above worked on the real stack, the README describes it, and the branch is merged.

## 6c. Keys for APIs (`feat/api-keys`)

One command with internet can use a key you have named. The AI never sees the key. Design: `superpowers/specs/2026-12-24-api-keys-design.md`

- [x] **6c.1 Agree the design.** It must settle where keys are kept and what happens if a command prints one.
  Done when the design is marked approved by the user.
- [x] **6c.2 Save a key under a name.** Done when a key can be added and removed, and no request to the app ever returns its value.
- [x] **6c.3 Ask for a key by name.** Done when the user sees which key, which command and why, as a separate permission from the internet.
- [x] **6c.4 Give it to one command.** Done when only the allowed command receives the key, and the next one does not.
- [x] **6c.5 Only its own websites.** Done when a command with a key can reach the websites saved with that key and no others.
- [x] **6c.6 Keep it from the AI.** Done when a command that prints the key or tries to save it in a file leaves no trace of it in the messages to the AI, the saved steps, the logs or the project copy.
- [x] **6c.7 Try it and finish.** Done when a command used a real API with a key on the real stack, the README describes it, and the branch is merged.

## 7. The web page (`feat/web-page`)

Do all of that from a page that updates live. Design: `superpowers/specs/2026-12-24-web-page-design.md`. Plan: `superpowers/plans/2026-12-24-web-page.md`

- [x] **7.1 Agree the design.** Done when the design is marked approved by the user.
- [x] **7.2 The task list.** Done when tasks appear under Needs you, Working and Ready to review, and a new one can be started.
- [x] **7.3 The conversation.** Done when opening a task shows what you and the Coder said and did, and text containing HTML is shown as text.
- [x] **7.4 Live updates.** Done when new steps appear without reloading, and after a dropped connection none is missing or shown twice.
- [x] **7.5 Answer and stop.** Done when questions, packages, internet and keys can be answered from the page, and a working task has a Stop button.
- [x] **7.6 Review.** Done when a finished task shows its summary, test results and exact changes, with Approve, Ask for changes and Discard.
- [x] **7.7 The trust question.** Done when the first use of a project asks whether you trust it, and later uses do not.
- [x] **7.8 Try it and finish.** Done when a task went from start to approval using only the page, the README describes it, and the branch is merged.

## 8. AI settings (`feat/ai-settings`)

Choose and test your AI on the settings page. Design: `superpowers/specs/2026-12-24-ai-settings-design.md`. Plan: `superpowers/plans/2026-12-24-ai-settings.md`

- [x] **8.1 Agree the design.** Done when the design is marked approved by the user.
- [x] **8.2 Save the settings.** Done when address, key, model and message size can be saved on the page, the key is never shown again, the next task uses them without editing `.env`, and a later edit of `.env` wins after a restart.
- [x] **8.3 The Test button.** Done when it says clearly whether the AI answers and whether it can use tools, and is tried with one that works, a wrong key and one without tools.
- [x] **8.4 Finish.** Done when the README describes it and the branch is merged.

## 9. Score the Coder (`test/coder-evals`)

About 5 small jobs, to rerun after changes and to compare AIs. Design: `superpowers/specs/2026-12-24-coder-evals-design.md`. Plan: `superpowers/plans/2026-12-24-coder-evals.md`

- [x] **9.1 Agree the jobs.** Done when the user has approved about 5 jobs and how each is checked.
- [x] **9.2 Automatic checks.** Done when each check passes on a correct solution and fails on the untouched project.
- [x] **9.3 One command runs them.** Done when it prints pass or fail for each job, with requests and tokens used.
- [x] **9.4 The first score.** Before it, remind the user to set `PROJECT_DIR` in `.env`, as in `.env.example`. Done when a run with a real AI, agreed with the user first because it uses quota, is recorded in the README.

## After stage A

The pixel-art library, then installation for others, then teams. Each gets its own design and plan.
