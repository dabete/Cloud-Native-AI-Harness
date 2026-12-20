# Coder tools: design

**Status: approved by the user on 2026-12-20.**

Piece 5 of `docs/superpowers/plans/roadmap.md`, branch `feat/coder-tools`. It builds "The Coder's tools", "Save points and crashes" and the first steps of "A task from start to finish" from `2026-12-17-agent-library-design.md`.

## Why

Prove the whole idea: hand over a real coding task, and get back changes worth approving. It fails if the Coder claims something works when it does not, if a crash leaves the files and the conversation disagreeing, or if it can touch anything outside its copy.

## What the user can do

On the `/docs` page:

1. **Start a Coder task** by describing it. The app makes the copy, installs the packages and runs the tests once.
2. **Check it:** what the Coder did, its summary, how it ended and the real test result.
3. **Show changes and approve**, as today.

## Decided by the user

- Build and test with Groq's free tier. Other AIs come later by changing `.env`.
- The app runs the tests itself when the Coder says it is done. If the Coder broke something, it sees the output and tries again, up to 2 times. The user sees the real result either way. The tests also run once before the Coder starts, so failures that were already there are not blamed on it.
- From the main design: a save point after each step that changes files, and workers reach only the copies.

## Approaches

| Way | Trade-off | Outcome |
|---|---|---|
| Extend the current agent loop | Reuses tested crash recovery; the loop must handle two kinds of task | **Approved by the user** |
| A separate Coder program | Simpler to read alone; crash recovery would exist twice | Rejected |
| When done: trust the AI, or check without sending failures back | Cheaper; mistakes reach the user | Rejected by the user |

## How it works (builder's calls)

**Starting.** The API makes the copy, then saves the task with the copy's ID. A worker sets up the copy and runs `pytest`, saves that first result, and puts the files back as they were. If setup fails or there are no tests, the Coder still works and the result says "not tested" and why.

**Tools.** List files, search, read, edit, write, delete, and run a command.
- Reading is by line range. Editing replaces a piece of text that must appear exactly once.
- Each file keeps its line endings, and new files follow the project's. Files that are not text cannot be edited.
- Paths must stay inside the copy, even through shortcuts (symlinks), and may not touch `.git`.

**Save points.** After a tool that can change files, the worker commits in the copy, then saves the step and the commit ID together. The ID goes in its own column, never in the step's `content`.

**Crashes.** A worker picking up a task first stops any command still running in that copy (one new request to the sandbox service), puts the files back to the last save point, and carries on from the saved steps.
- Each pickup gets a number, and saving requires the latest one. A worker that lost its task, such as after the laptop slept, cannot save over the new one or mark the task failed.
- After 5 pickups the task fails with a clear message, so one that keeps crashing cannot run forever.

**Finishing.** When the Coder gives its answer, the app runs `pytest` and compares the failing tests with the first run. New failures go back to it as a user message, saved as a step, so it survives a crash. Files the test run itself created are removed. The result shows the counts before and after, so deleted tests are noticeable.

**Endings.** The task records one of: finished, out of budget, AI limit reached, or failed with the reason. The first three run the tests and keep the changes. Piece 6 lets the user continue from them.

**Budget.** 25 AI requests, 100,000 tokens and 30 minutes of work, not counting setup and the first test run. All three continue after a crash instead of starting again.

**Small messages.** Each message stays under 6,000 tokens, changeable in `.env` for other AIs. Tool results are cut to a fixed size. When a message would be too long, the oldest tool results are replaced by a short note, then the oldest exchanges are left out. The task and the newest steps are always sent. Saved steps are never changed.

**The AI's daily limit.** If the AI asks for a wait of more than 5 minutes, the task ends as "AI limit reached" instead of holding a worker.

**Approving.** Refused while the task is still working, as are setting up and running commands by hand. Also refused if a change adds a shortcut that points outside the project. Copies no longer keep the link (`origin`) that names the real project's folder.

**Old tasks** keep their own action, tools and budget, because the benchmarks use them.

## Not in this piece

Asking the user, stopping a task, giving it more budget, asking for changes, sending clashes back, discarding, the web page, and scoring the Coder.

**Known limits**
- Files git ignores are not in save points, so a crash does not put them back.
- Only `pytest` is recognised as a way to test.
- One AI request in progress when a worker dies is not counted in the budget.

## Testing

- Automatic, offline, with the fake AI and real git on temporary folders: a crash at every point between a tool running and its step being saved; a worker that lost its task; resuming after test failures were sent back; failures that were already there; every ending; both kinds of line ending; shortcuts and `.git` paths; shortening a long conversation into one that is still valid.
- By hand, in Docker, with a scripted stand-in for the AI: crashes, approving and the endings, for 0 Groq requests. Then one real task with `gpt-oss-120b`: about 15 requests, never more than 25, so ask first. (The user asked for fewer than the first plan's 60.)

## Learned on 2026-12-20

- Groq's free tier now allows 100 requests a day, 8,000 tokens a minute, and by its website 200,000 tokens a day, for both `gpt-oss-20b` and `gpt-oss-120b`.
- A single message over 8,000 tokens is refused with error 413. Waiting does not help.
- **Git obeys the settings of a project inside a project**, and those can run commands. Code in the sandbox could use that to run something in the worker or the API, outside the sandbox. The app now deletes any inner `.git` in a copy and keeps git from looking inside inner projects. The same attack on the real stack then ran nothing.
- A worker killed during a command was replaced, and the task finished about 54 seconds after the kill. Restarting the whole stack during a task also ended well.
- **First real task**, with `gpt-oss-120b`: fixed a discount bug and added 2 tests in 45 seconds, with 13 requests and about 22,000 tokens. It got two tool calls wrong and corrected both from the error messages.
- It also changed `cart.py` to fix an unrelated test that was already failing, which nobody asked for. It had not been told which tests failed before it started; now its instructions name them and say to leave them alone. (Chosen by the user on 2026-12-20.)
