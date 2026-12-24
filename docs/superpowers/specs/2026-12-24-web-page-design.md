# The web page: design

**Status: approved by the user on 2026-12-24.**

Piece 7 of `docs/PLAN.md`, branch `feat/web-page`. It builds "The page" from `2026-12-17-agent-library-design.md`.

## Why

Hand a task to the Coder, answer it and approve its work from one page, without a terminal or `/docs`. It fails if the page misses a question, shows old information as current, lets the user approve or allow something they did not see, or needs watching like a terminal.

## What the user sees

```
┌─ Tasks ──────────┬─ Add a forecast command ──────┬─ • Question │ Changes so far ─┐
│ [New task]       │ You                           │ The Coder has a question        │
│ NEEDS YOU        │   Add a command that prints…  │ Should an unknown city stop     │
│  • Add a forec…  │ ▸ Read cli.py                 │ with an error, or suggest the   │
│ WORKING          │ Coder                         │ closest name?                   │
│    Fix the roun… │   I'll reuse the city list.   │ [ Type your answer            ] │
│ READY TO REVIEW  │ ▸ Edited cli.py               │ [Send answer]    [Discard task] │
│ FAILED           │ ▸ Ran pytest                  │                                 │
│ ▸ Finished (6)   │ Asked you a question.         │                         [Wider] │
└──────────────────┴───────────────────────────────┴─────────────────────────────────┘
```

- **Task list:** Needs you, Working, Ready to review, Failed, and Finished (approved and discarded), folded away.
- **Conversation:** what the user and the Coder wrote, in full. Each tool call is one line that opens to show its input and result. A question and its answer are also one line.
- **Side panel:** the first tab follows the task's state.

| State | First tab | In it |
|---|---|---|
| Working | none | Stop is at the top of the conversation |
| Needs you: question | Question | The question, an answer box, Discard |
| Needs you: packages or internet | Permission | Everything the request holds, Allow, Refuse with an optional reason, write instead, Discard |
| Needs you: paused | Paused | Why, the test results, write, Continue, Approve, Discard |
| Ready to review | Review | Summary and test results, with Approve, Ask for changes and Discard below both tabs |
| Failed | Failed | The reason, write, Continue, Discard |

The second tab, **Changes so far**, shows the exact changes as of the last save point.

## Decided by the user

- React and TypeScript. (First plain HTML, then changed.)
- To find changes, the API reads the database every second while a page is open.
- The browser tab and desktop notifications say when a task needs the user, is ready to review or has failed.
- The question sits in a tab beside the conversation, and the changes so far in another, so that the conversation stays uncluttered.
- Accepted with the mockup: the first tab follows the state; a new question opens its tab unless the user is reading the changes, when only a dot appears; the review buttons stay visible in both tabs; a Wider button.
- The page follows the pixel-art cozy library theme now, not only in the later library stage, in the colours of the mockup.
- The conversation and the side panel look like the two pages of one open book.
- From the main design: Server-Sent Events that miss nothing after a dropped connection; a trust question for each new project; text from the Coder is never run as HTML.

## Approaches

| Question | Ways considered | Chosen by the user |
|---|---|---|
| Building the page | Plain HTML and JavaScript; React and TypeScript; HTML from Python with HTMX | React and TypeScript. It adds Node, a build step and packages |
| Noticing changes | Read the database every second; PostgreSQL `LISTEN/NOTIFY` | Every second. Simpler, and a missed look fixes itself |
| Layout | Everything in the conversation; a side panel; tabs over the whole page | A side panel with tabs |

## How it works (builder's calls)

**Serving it.** The page lives in `web/`, built with Vite. The Docker build makes plain files in a Node stage, and the API serves them at `/`. No service is added, and Node is not in the final image. `/docs` stays. No libraries beyond React.

**The look.** The mockup is `2026-12-24-web-page-mockup.html`; open it in a browser. The task list is dark walnut. Beside it lies an open book in a red cloth cover: the conversation is the left page and the side panel the right one, with a fold between them and the edges of more pages around them. The pages are equally wide until Wider is pressed, which moves the fold. The rest is lamp yellow for whatever needs the user, book-cloth green for the main button, square corners with stepped pixel borders, and a small shelf of books with a lamp above the task list. Titles, tabs and buttons use a pixel font, Jersey 15 (free to use, its file is kept in `web/`, so nothing is fetched from another website). Messages use the normal system font and code a monospaced one, because long text in a pixel font is tiring. Colours are named once in one CSS file, so the library stage can change them there. Text keeps a contrast of at least 4.5 to 1.

**Live updates.** Each open page holds one connection, `GET /events?task=7&after=12`. It carries three kinds of message:
- `step`: a new step of the open task, with its number, kind and content.
- `task`: the open task's state, question, allowed actions, test results and last save point, sent when any of them changes.
- `tasks`: the task list, sent when it changes.

The task's steps and state are read from one moment in the database, and the steps are sent first. A step's number is the message's ID, so after a dropped connection the browser reports the last one it got and receives the rest. The page ignores a number it already has. `task` and `tasks` are sent again on every new connection, because a question or a pause does not always add a step. While disconnected, the page says so and its buttons are off.

**Who said it.** A step's `kind` tells the user's messages from the app's own, such as a clash or test failures sent back. The app's are labelled "App", not "You".

**Buttons.** The page shows only what the API's `can` list allows, and the API still checks every action. A refusal is shown in its own words. Discard asks for confirmation. Text being typed is kept when an update arrives.

**Approving what was seen.** With two tabs open, a task can go back to work and finish again with different changes. So the page sends the save point it showed, and Approve is refused if the work is now another. Internet requests already have this, through `ask_id`. The packages action gets the same check, with the list's digest.

**Text in the body.** The prompt, messages and reasons are now part of the web address, which the server writes to its log. They move to the request's body, as for keys. This changes how those actions look on `/docs`.

**Keys.** A request for a key that is not saved shows a form to save it, then Allow. A small Keys screen lists names and websites, and can add and remove. The value is never kept by the page after it is sent.

**Trust.** Before a project's first copy, the page shows its folder and asks: "Do you trust this project? The Coder will run its code in a sandbox, and its text will be sent to your AI." The answer is saved in the database for that folder. Until then the API refuses to start a task or make a copy, so `/docs` cannot skip the question. "No" saves nothing.

**Notifications.** The page asks the browser for permission only when the user clicks "Turn on notifications". One appears when a task changes to one of the three states while the page is open, not for what was already there when it opened, and not for the task being looked at. Clicking it opens that task. The tab's title shows how many tasks need the user, with or without permission.

**Safety.** React shows text as text, and the page never inserts HTML. A browser rule (Content Security Policy) allows only the app's own scripts on the page. Every response also forbids being shown inside another website, which could otherwise trick the user into clicking Approve.

## Not in this piece

The AI settings (piece 8), the library room with its characters, phones, dark mode, formatted Markdown, writing to the Coder while it works, and notifications while the page is closed.

**Known limits**
- A browser allows about 6 connections to one address, so more than about 5 open tabs of the page will hang.
- An update can be a second late.
- Changes made by a command appear only after it ends, at the next save point.

## Testing

- Automatic, offline: `/events` sends each step once and in order, carries on from the last one, and sends a question that added no step; the trust check; Approve and Allow with something other than what is waiting; no message text in a web address; the headers. The page's logic for joining updates and choosing a tab is kept in plain functions, tested with Node's own test runner.
- By hand, on the real stack with a scripted AI (0 Groq requests): one task from start to approval using only the page; each kind of question; a restart of the API while the page is open; a message containing `<script>` and `<img onerror>`; notifications on and refused.

## Learned while building

Tried on 2026-12-24 in a real, headless Chrome on the real stack, with a scripted AI (0 Groq requests):

- One task went from start to approval using only the page: a question, a key saved and allowed for one command, a request for changes, a second review, and the two new files in the project. The page contacted only `localhost`, and the key's value was not in the page, the saved steps or any service's log.
- The API was restarted while a task ran. The page said it was not connected, came back by itself, and showed every step once.
- A task, a command and an answer containing `<script>` and `<img onerror>` were shown as text, and nothing ran.
- "Start task" clicked twice in the same moment started one task. An approval naming older work was refused with 409.
- After a clash, the user's file was unchanged, and the page said that the Coder was fitting its changes around it.
- Everything needed to start a task and answer a question works with the keyboard.

Changed from the design:

- A tool line says when something failed or did not run ("Edited cli.py: failed"). Without it, the line would claim work that was not done.
- An address naming a task that does not exist goes to the start. The browser gives up on such a stream, and the page would have said "Not connected" for ever.
- Moving in the changes counts as reading them, so a question that arrives then shows only the dot.
- A task that fails right after an answer still holds the old request, so the page asks only while the state is "needs you".
- A deleted or renamed file says so in the review, also when it is binary. Before, "logo.png (binary)" hid a deletion.
- Text typed for a new task is kept like any other draft, and starting one moves the user only if they are still on that screen.
- While the user has typed directions for a paused or failed task, Continue and Approve are off, because they would drop the text.

Not seen: a real Windows pop-up, because headless Chrome shows none. A stand-in recorded that the right ones are asked for.

`POST /tasks`, for plain tasks on `/docs`, still takes its prompt in the address.
