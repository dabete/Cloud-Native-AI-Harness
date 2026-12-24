# Agent Library: design

**Status: approved by the user on 2026-12-17.**

The user is the architect. Everything under "Design" was chosen or approved by them. For anything new that changes the design, explain the options and let them choose.

## Why

Make agentic engineering easier than staring at terminals: super intuitive and easy to use. The vision is a cozy, warmly lit, pixel-art library where agents are people at work, and a notification appears next to one that needs you. People can use any AI, hosted or local, and later work together in a Slack-like way.

The user is also building this to learn agentic engineering. They have never used Slack, so explain its ideas in plain words.

## Stages

1. **A, this document:** a reliable Coder for one user on their own computer, with a plain page.
2. **Library:** the pixel-art room, characters and notifications.
3. **B:** other people can install it and use their own AI.
4. **C:** a team shares one library, with channels (a room per project), threads (one task's conversation) and @mentions (give an agent work, or be called over).

Each later stage gets its own design. Planner and Reviewer agents come some time after the Coder.

## Stage A goals

- The user can hand a coding task to the Coder, answer its questions, and approve the result without using a terminal, once the app is running.
- The user's real files change only when they approve.
- Work survives crashes and restarts.
- Python projects work first. More languages come afterwards, so keep the Python-specific setup in one place.
- Any AI that accepts the OpenAI-compatible format and can use tools will work.

**Not in stage A:** the pixel-art library, more than one kind of agent, languages other than Python, logins, teams, easy installation for others.

**It has failed if** it loses or overwrites the user's work, asks so many questions that it is as tiring as a terminal, or claims to be finished when it is not.

## Design

### A task from start to finish

1. The user chooses a project folder that uses git and describes a task.
2. The Coder gets its own copy, so the real files stay untouched.
3. It reads code, makes edits and runs tests inside a sandbox.
4. If a decision is the user's, it stops and notifies them, then carries on from the answer.
5. When done, it shows a plain-English summary, the test results and the exact changes.
6. The user chooses Approve, Ask for changes or Discard.

### Where it runs

- Everything runs in Docker. The user points the app at one project folder, and the engine may access only that folder on their computer. (Changed by the user on 2026-12-18; it was a parent folder holding several projects.)
- A small separate sandbox service is the only part holding the Docker socket. It sets the sandbox's limits and mounts itself and accepts only narrow requests such as "run this command for task 12", so a compromised worker cannot open other folders.
- Only the API service can reach that folder. It makes the copies and applies approved changes; workers get only the copies. (Chosen by the user on 2026-12-18.)
- The web page and database ports are published on `127.0.0.1` only.

### The copy

1. `git clone` the project, which brings its past commits.
2. Make the copy's files match the project's current files, including uncommitted work and deletions, skipping what git ignores.
3. Commit that in the copy as save point 0.

Edits the user makes after the task starts are not seen by the Coder.

Copies live in Docker's own storage, not in a folder on the user's computer. (Chosen by the user on 2026-12-18.)

Starting a task makes the copy automatically; the user never does it by hand. Until the Coder can edit copies, making a copy, showing changes and approving are actions on the existing `/docs` page. (Chosen by the user on 2026-12-18.)

### Save points and crashes

- Commit in the copy after each step that changes files, and store the commit ID with the saved step.
- A worker picking up a task resets the copy to the last stored ID and redoes the unfinished step.

### Approving

- Approved changes go straight into the user's files, uncommitted, as if they had typed them.
- A clash means both changed the same lines, or lines right next to each other. Edits to different parts of the same file are both kept. (Chosen by the user on 2026-12-18.)
- If the user's newer edits clash with the Coder's, change nothing in the real project. Send the task back to the Coder with the newer version so it fits its changes around them, then ask for approval again.

### AI connection

- The agent loop depends on a small interface, not on any AI company's library (dependency inversion, strategy pattern). Stage A has one real implementation, for the OpenAI-compatible format. The tests' fake client is another.
- A settings page takes the web address, key and model name. Its Test button checks that the AI works and can use tools, and says clearly if it cannot. The key is stored in the database and never shown again.
- The page also sets how much is sent to the AI at once. If the page and `.env` disagree, the latest change wins; an edit of `.env` counts from the next start. Paused tasks carry on with the new AI, and settings can be saved without a passed test. Details: `2026-12-24-ai-settings-design.md`. (Chosen by the user on 2026-12-24.)

### The Coder's tools

List files, read file, search, edit file, write file, delete file, ask the user, and run any command inside the sandbox.

It asks the user only when the answer would change the result.

When the Coder says it is done, the app runs the tests itself. Failures the Coder caused go back to it, up to 2 times, and the user always sees the real result. The tests also run once before it starts, to tell its failures from older ones. (Chosen by the user on 2026-12-20.)

### Sandbox internet

On only during setup, which downloads the packages the project lists before the Coder starts. Off while the Coder works. If it needs a new package it asks the user, then setup runs again.

Every command gets a new sandbox, deleted afterwards. The internet stays off for all commands until piece 6b, which lets the user allow it for one command. (Chosen by the user on 2026-12-20.)

An allowed command reaches the open internet, any site, to call APIs, read docs and the like, but never the user's computer or home network. It can call APIs that need no key; a command that needs a key asks for it by name, as a second kind of permission. Piece 6b builds the fence and internet without keys; piece 6c adds keys. (Chosen by the user on 2026-12-21.)

The only way out is a small proxy that refuses private addresses. An allowed command sees the whole project copy, and the request shows the command, the reason and which files the Coder changed. If a crash cuts an allowed command off, the user is asked again before it is repeated. (Chosen by the user on 2026-12-24.)

### Waiting, budgets and endings

- **Question:** the worker saves it, marks the task as waiting and takes other work. The answer is saved as the next step, the task goes back in the queue, and any free worker resumes it. Waiting uses no tokens.
- **Budget reached:** pause and ask in the same way, showing the work so far. The user can give it more budget, look at the partial work, or discard it.
- **Stop button:** on a working task. The Coder finishes the step it is on, then pauses in the same way, so the user can give new directions or discard the task.
- "Finished", "ran out of budget" and "failed" look different.

### The page

```
┌─ Tasks ───────────────┬─ Add dark mode ───────────────────────────┐
│ [+ New task]          │ You:    Add a dark mode to the site       │
│                       │ Coder:  Edited style.css                  │
│ NEEDS YOU             │ Coder:  Should it follow the system       │
│  • Add dark mode      │         setting, or be a button?          │
│ WORKING               │                                           │
│  • Fix login bug      │ [ Type your answer...            ] [Send] │
│ READY TO REVIEW       │                                           │
│  • Tidy the README    │                                           │
│ [Settings]            │                                           │
└───────────────────────┴───────────────────────────────────────────┘
```

- It is built with React and TypeScript. (Chosen by the user on 2026-12-24.)
- Questions, permissions and reviews open in a tab beside the conversation, not under it as drawn above, and the changes so far have a tab of their own. Details: `2026-12-24-web-page-design.md`. (Chosen by the user on 2026-12-24.)
- It already follows the pixel-art cozy library theme; the room and characters come in the library stage. (Chosen by the user on 2026-12-24.)
- A working task shows a Stop button.
- The first time a project is used, the page asks whether the user trusts it. This adds to the sandbox's protections and replaces none of them. (Chosen by the user on 2026-12-20.)
- A finished task shows the summary, test results and exact changes, with Approve, Ask for changes and Discard.
- The app pushes updates to the page with Server-Sent Events. After a dropped connection, the page says which saved step it saw last and receives everything after it.
- To find changes, the API reads the database every second while a page is open. (Chosen by the user on 2026-12-24.)
- When a task needs the user, is ready to review or has failed, the browser tab shows it and a desktop notification appears, if the user turned notifications on. They work only while the page is open. (Chosen by the user on 2026-12-24.)

### Leaving room for teams

Save each task as a conversation that records who said what, and keep the screen separate from the engine.

### Measuring the Coder

Build the Coder first, then add about 5 small coding jobs, each with an automatic pass/fail check. Rerun them after changes and to compare AIs.

## Ways considered

| Way | Trade-off | Outcome |
|---|---|---|
| Grow the existing harness | Teaches every part and reuses crash recovery; the Coder starts weaker than polished tools and needs Docker | **Chosen by the user** |
| Put the library on an existing coding agent | A capable Coder sooner; hides the part worth learning | Rejected |
| Restart as a desktop app | Easiest to install; rebuilds what already works | Rejected |

## What changes in today's code

- `conversation.py` and `worker.py` use the Groq client directly; move that behind the interface.
- `resume` treats the model's last reply as unfinished work. After "Ask for changes" the last reply is already finished and a user message follows it, so `resume` must ask the model again instead of ending the task.
- `resume` sends every row in `steps` to the model, so who-said-what and save point IDs must not go inside a step's `content`.
- There is no waiting status, and a task stopped by its budget is marked `done`.
- The budget restarts each time a task is resumed, so repeated crashes could exceed it.
- `run_python` runs a snippet in an empty container with 256 MB and a 10 second limit; project commands need the copy and roomier limits. `edit_file` is a stub.
- `bench/bench.py` relies on the `done` status and on projectless tasks.

## Safety the builder must keep

- The sandbox can change the copy's files but not its git data. Otherwise a command could plant a git hook that later runs outside the sandbox.
- File tools stay inside the copy and cannot touch its git data.
- With no login, other websites open in the browser must not be able to send requests to the app.
- Text the Coder wrote or read is shown on the page as text, never run as HTML.
- If applying approved changes fails, the real project is left exactly as it was.

## Left to the builder

Table layouts, names, sandbox limits, default budgets, how long copies are kept, and shortening very long tool output.

**Risk to test early:** Windows and Linux end lines of text differently, which can make git see clashes that are not real. Try a full copy and approve on a Windows folder before building on top of it.
