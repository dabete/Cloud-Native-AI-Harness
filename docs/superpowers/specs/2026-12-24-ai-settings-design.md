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

## Learned while building

Tried on the real stack on 2026-12-24, in a browser, with a stand-in AI (0 Groq requests):

- Three workers started together and brought in `.env` once. Test told apart an AI that works, one without tools, a wrong key and `localhost`.
- A task asked a question with one model, the user saved another model and key, and the same task finished with those.
- A task with a wrong key failed with `Incorrect API key provided: [AI key hidden]`, and carried on once the key was right.
- Groq, asked once with the user's permission by the same check the Test button runs, without the page: `openai/gpt-oss-20b` works and can use tools.
- A killed worker and a restart kept the page's choice. An edited `.env` then won, with all four settings.
- The keys were not in any service's log, the steps, the reasons, the copies or the workers' log files. Words known to be there were found, so the search worked.
- `ai_check.py` is not called `ai_test.py`, because pytest would take it for a test.
- An address with a password in `.env` is reported instead of used, because the page would show it.

Found by a review afterwards, and fixed:

- Some mistyped addresses, such as `http://192.168.1.300/v1`, could be saved. They would have blanked the page and stopped one worker after another. They are now refused, and settings a worker cannot use fail the task, not the worker.
- A paused task could fail after switching AI, because replies are saved with the first AI's private fields and the second may refuse those. When an AI refuses a conversation, it is sent once more with only the common fields. The saved steps do not change. Tested with a stand-in AI that refuses such fields, not with two real AIs.
- "The key was refused" is now said only for error 401. Some services answer 403 for a model or country the account may not use, so then the AI's own words are shown.
