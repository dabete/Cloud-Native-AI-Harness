# Pause and ask: design

**Status: built and tried on Groq on 2026-12-20, on branch `feat/pause-and-ask`, not yet merged.**

Piece 6 of `docs/superpowers/plans/roadmap.md`, branch `feat/pause-and-ask`. It builds "Waiting, budgets and endings" and the rest of "Approving" from `2026-12-17-agent-library-design.md`.

## Why

Make the Coder something you work with, not a job you submit and hope for. It fails if the Coder guesses when it should ask, asks about things that do not matter, forgets what the user told it, or loses work while it waits.

## What the user can do

On the `/docs` page, each task shows one state:

| State | Meaning | What the user can do |
|---|---|---|
| Working | Queued or running | Stop |
| Needs you | It asked something, wants a package, or paused | Write to it, allow or refuse a package, continue, discard |
| Ready to review | It says it is done, and the app has run the tests | Approve, write to it, discard |
| Failed | Something went wrong, with the reason | Write to it, continue, discard |
| Approved, Discarded | Over | Read the conversation |

- **Write to the Coder** is one action for everything said in words: the answer to its question, new directions, or changes to finished work. It is refused while the Coder is working; stop it first.
- **Stop** lets it finish the tool it is running, then pauses.
- **Continue** carries on a paused or failed task without saying anything.
- **Approve** also works on a paused task, to keep partial work, but not while a question is unanswered.
- **A list of tasks**, those that need the user first.

## Decided by the user

- Split from internet permission, which becomes piece 6b with its own design.
- From the main design: ask only when the answer would change the result; waiting uses no tokens; Stop finishes the current step; a clash sends the newer version to the Coder, which then asks for approval again.
- New packages need the user's permission, and then setup runs again.

## Approaches

| Way | Trade-off | Outcome |
|---|---|---|
| Waiting is a saved state, and the answer is the next step | Uses the crash recovery already built; any worker can carry on | **Used** |
| The worker waits for the answer | Simpler code; a waiting task holds a worker, and a restart loses its place | Breaks "takes other work" |
| Each answer starts a new task | No waiting state; the Coder forgets what it did | Rejected |

## How it works (builder's calls)

**Asking.** A new tool, `ask_user`. The other tools in the same reply run first. Then the question is saved, the task becomes "needs you", and the worker takes other work. The answer is saved as that tool's result. If one reply asks two questions, the second is told to ask one at a time.

**The user's words are never left out.** Shortening a long conversation drops old steps, but always keeps the task, everything the user wrote, and the question each answer belongs to. One message from the user can be up to 4,000 characters.

**Actions are safe to repeat.** Each one checks the task's state and changes it in one database transaction. A second click, or an answer to a question already answered, is refused with the reason.

**Stop.** Saved as a request on the task, so it survives a crash. The worker checks it between tools and before each AI request. Tools it did not reach get the result "Not run: the user stopped the task".

**Pauses.** Stopped, out of budget and AI limit reached all become "needs you", with the reason, the work so far and the test results. Piece 5 called these finished tasks.

**Budget.** Writing to the Coder or continuing gives it a full new budget: 25 AI requests, 100,000 tokens and 30 minutes. Answering its question does not, so it cannot get more by asking.

**Crash limit.** Today a task fails after being picked up 5 times. Every answer causes a pickup, so a long conversation would fail. Count crashes instead, starting again from 0 whenever the user does something.

**Test failures sent back.** Still at most 2 times, counted again after each message from the user. The user's messages and the app's are told apart by the step's `kind`.

**New packages.** The Coder adds the package to the project's list, then calls `ask_for_packages` with the reason. The app compares the list with what is installed and shows the user the real difference, not the Coder's description. If allowed, setup runs again, but only if the list is still exactly what the user saw. If refused, the Coder is told, with the user's reason if there is one. Every rule from piece 4 still applies.
- If the project has a `uv.lock`, it does not contain the new package. Setup uses it for the other versions, and the result reminds the user to run `uv lock` after approving.

**A clash when approving.**
1. Nothing in the real project changes.
2. The app snapshots the user's files as the copy's new starting point, and puts the Coder's changes on top. Files where both changed the same part contain both versions, marked the way git does.
3. The Coder gets a message naming those files and goes back to work. The first test run is done again, on the new starting point, so the user's own failures are not blamed on it.
4. The task returns to "ready to review".

The new starting point, the message and its save point are saved together, so a crash leaves the old state or the new one.

**Discard.** Deletes the copy and its packages, and keeps the conversation. Approving deletes the packages but keeps the copy, because it holds the user's files from just before the approval.

**Copies made by a task** can be approved, set up or changed only through the task.

**Left from piece 5.** An answer cut off by the AI's length limit is sent back once, asking for a shorter one. Writing a file git ignores tells the Coder that it will not reach the user.

Added to the Coder's instructions:

```text
- If a decision is the user's and would change the result, use ask_user. Write the choices, and the one you
  would pick, inside the question. Do not ask about details you can settle by looking at the project.
- To use a new package, add it to the project's package list, then call ask_for_packages.
- If a file contains <<<<<<< and >>>>>>> marks, both you and the user changed it. Keep what each was trying to do.
```

## Not in this piece

Internet for a command (piece 6b), the web page and its notifications (piece 7), writing to the Coder while it works, undoing an approval, and deleting old copies automatically.

**Known limits**
- A wait for the AI's rate limit, up to 5 minutes, or a command, also up to 5, has to end before Stop takes effect.
- If the Coder asks its question as its final answer instead of using the tool, the task shows "ready to review". Writing back still works.

## Testing

- Automatic, offline: the crash-at-every-point test, extended with a question, a stop, a package, changes to finished work and a clash; every action in every state; repeated clicks; a conversation of more than 5 answers; a long conversation that still holds every word from the user; changed package lists after permission was given.
- By hand, in Docker, with the scripted AI (0 Groq requests): each action once, plus a restart while a question is waiting. Then one real task that should make it ask, about 15 requests and at most 25, after asking the user.

## Learned on 2026-12-20

- **Two real tasks** with `gpt-oss-120b` used 26 requests and about 57,000 tokens, one more request than the 25 promised. Nothing stops a task at a request count, so a promise like that can only be estimated.
- "Add a discount to the cart." (12 requests, 26,236 tokens) did not ask. The shop already had a `discount_percent` setting, so the Coder settled the meaning by looking, as its instructions say. A request to make it ask must leave a choice the project cannot answer.
- "Add free delivery for big orders." (14 requests, 31,029 tokens) asked after 8 requests: what fee, what threshold, and where in the code. After the answer it carried on, added `cost_with_delivery()` and 2 tests, and all 5 tests passed. Pausing, answering and carrying on work with a real model.
- **Its first question failed**: it called `ask_user` with a `choices` argument, which the tool does not take, and got `Error: ... unexpected keyword argument 'choices'`. It asked again without it, at the cost of one request. The instructions tell it to "give the choices", which likely invites the argument.
- **Both tasks added `owner = "nobody"` to `Cart`** to make `test_old_problem` pass, although the instructions name that test as already failing and say to leave it alone. Not editing the test file is not enough: it changed the code under the test instead.
- **Both fixed by wording only** (chosen by the user on 2026-12-20): the instructions now say to write the choices, and the one it would pick, inside the question; and not to make already-failing tests pass, by changing either the tests or the code they check, but to mention them in the final answer. A `choices` argument and a review line for tests that started passing were left for later, if the wording is not enough.
- **Checked again on Groq on 2026-12-21** ("Add free delivery for big orders.", 19 requests, 46,509 tokens): it did not ask this time, choosing a threshold of 100 and a fee of 5 itself, so the choices wording is still untried. It added `owner = "nobody"` again, despite the new wording, and called it satisfying a legacy test. Three runs out of three, under two wordings: a sentence in the instructions does not stop it.
- **So the review now shows it** (chosen by the user on 2026-12-21): `GET /coder-tasks/{id}` has `tests.now_passing`, the tests that failed before the task and no longer fail, worked out from the two saved runs each time the task is shown. Sending the Coder back once to undo it was left for later.
