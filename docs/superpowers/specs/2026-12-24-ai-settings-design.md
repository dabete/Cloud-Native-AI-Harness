# AI settings: design

**Status: approved by the user on 2026-12-24.**

Piece 8 of `docs/PLAN.md`, branch `feat/ai-settings`.

## Why

Choose and change the AI on the page, without editing `.env`. It fails if a key is sent to another AI's address, if a saved key can be read back, or if the page shows one AI while the Coder uses another.

## What the user sees

A Settings screen, opened from the task list beside Keys:

```
Settings: your AI

Address       [ https://api.groq.com/openai/v1        ]
Key           [                                       ]  A key is saved. Leave empty to keep it.
              [ ] This AI needs no key
Model         [ openai/gpt-oss-20b                    ]
Message size  [ 6000 ]  The most tokens sent to the AI at once. Raise it if your AI can read more.

[Test]  [Save]
In use now: openai/gpt-oss-20b at api.groq.com. Works, tested today at 14:05.
```

- **Test** checks what is typed, saved or not, with one or two small requests. It says one of: works; answers but did not use the tool; key refused; no such model; usage limit reached; nothing answered; or the AI's own error.
- **Save** works without a passed test. Settings that were not tested, or failed, say so.
- When paused tasks exist, the screen says that they will carry on with the new AI, which then receives their conversations, including code in them.
- Until an AI is set up, starting a task is refused with a link to this screen.

## Decided by the user

| Question | Ways considered | Chosen |
|---|---|---|
| Where the message size is set | On the page; only in `.env` | On the page, starting at 6,000 |
| Page and `.env` disagree | Page always wins; latest change wins | Latest change wins, and the page shows what is in use |
| When an edit of `.env` counts | At the next `docker compose up`; at once, by watching the file | At the next `docker compose up` |
| Paused tasks after a change | Carry on with the new AI; keep the old one | The new AI |
| Saving without a passed test | Allowed with a warning; refused | Allowed with a warning |
| A task's token budget | Grows with the message size; stays at 100,000 | Grows, and is never below 100,000 |

From the main design: the key is stored in the database and never shown again.

A task a worker is running keeps its AI until it pauses, finishes or its worker crashes.

## How it works (builder's calls)

**Storage.** One row in a new table holds address, key, model and message size. The key is not encrypted: the key to unlock it would have to sit beside it.

**`.env`.** Workers already receive it. When one starts, it compares a hash of the AI settings in `.env` with the hash from last time, in one database transaction.
- Different, or no hash yet: the settings from `.env` replace all four saved ones. A message size missing from `.env` becomes 6,000. They are never mixed with saved ones, so a key cannot reach another address.
- The same: nothing changes. A worker restarting after a crash therefore never undoes a change made on the page.
- No AI settings in `.env`: the saved ones stay.
- Incomplete, such as an address without a model: the saved ones stay, and the screen says what is missing. Today the workers stop instead.

The existing rule that Groq's key is used only with Groq's address stays.

**Using them.** A worker reads the settings once each time it picks up a task, and uses that AI and message size until it lets the task go. With no AI set up, it picks up nothing. The API reads the saved message size when it checks how much the user may write.

**Actions.** `GET /ai-settings` returns everything except the key, only whether one is saved. `PUT /ai-settings` saves. `POST /ai-settings/test` tests. The key travels in the body, and error messages never repeat what was typed.

**The key and the address.** An empty key keeps the saved one only while the address is unchanged. With a new address, Save and Test are refused until a key is typed or "needs no key" is ticked. The API checks this, not only the page. An address starts with `http://` or `https://` and holds no user name or password.

**Test.** It asks the AI to call a harmless made-up tool; nothing is run. If the request is refused, it asks once more without tools, to tell "cannot use tools" from other errors. It does not retry on a usage limit, and gives up after 60 seconds, since a local AI may need to load its model. The last result is stored with a hash of the address, key and model it was for, so it is shown only for those.

**Hiding the key.** The AI's error messages can repeat the key. It is removed from them before they are shown, saved as a task's reason or logged.

## Not in this piece

- Several saved AIs to switch between, or a different AI for each task.
- Choosing the project folder on the page. `PROJECT_DIR` stays in `.env`, because Docker needs it before the app starts.
- Checking the message size against the AI's real limit. Compatible AIs have no common way to ask.

**Known limits**
- Any program on the user's computer that can open the database can read the key.
- An AI that can use tools may still answer in words, so Test can wrongly say it did not use the tool. Testing again settles it.
- Lowering the message size can leave an old task with more of the user's words than fit. The AI may then refuse it, until the size is raised.

## Testing

- **Automatic, offline:** each `.env` case above, and two workers starting at once; no response or error holds the key; a new address never gets the old key, in Save or Test; each Test result, with a fake AI; a running task keeps its AI and a continued one gets the new one; the message size reaches both the worker and the writing limit.
- **By hand, on the real stack with a scripted AI (0 Groq requests):** switch AI on the page and finish a paused task with it; restart and see it kept; edit `.env`, restart and see it win; Test with a working AI, a wrong key and one without tools.
- **Once with Groq, agreed with the user first:** Test, up to 2 requests.
