# Keys for APIs: design

**Status: approved by the user on 2026-12-24.**

Piece 6c of `docs/PLAN.md`, branch `feat/api-keys`. It adds keys to the internet permission from `2026-12-24-allow-internet-design.md`.

## Why

Let the Coder try the project's code against a real API that needs a key, without the AI seeing the key. It fails if a key reaches the AI, the saved steps, the logs or the real project, if a command uses a key the user did not allow, or if a command can send a key to a website the user did not choose.

## What the user can do

- **Save a key** with a name and its websites: `WEATHER_KEY`, for `api.weather.com`. Saving the same name again replaces it.
- **See the saved keys:** names and websites, never values.
- **Remove a key.**
- **Answer a request:**

```
The Coder wants to run ONE command with internet and a key:
  python fetch.py
Why: "Check that the forecast API returns what the code expects."
Key: WEATHER_KEY, which works only with api.weather.com
It can read this project copy and send it, and the key, to that website.
Changed by the Coder so far: fetch.py
```

Allow once, refuse, write or discard, as for internet today.

## Decided by the user

- From the main design: a command that needs a key asks for it by name, as a second kind of permission.
- The command gets the real key. The sandbox service hides it in the output afterwards.
- Keys are kept by the sandbox service, in storage only it can open.
- A key works only with the websites saved with it.

**A command with a key cannot change the project's files.** The user first chose to undo a command's file changes if the key is found in them, then approved this instead. Undoing leaves files that git ignores, such as `.env`, and a search misses a disguised key. With the project read-only for that command, no key can reach a file in any form, and there is nothing to search or undo. The command can still write to `/tmp`, which is deleted with it.

The cost: it cannot save an API's reply into the project, for example as test data. It can print the reply, and the Coder can write the file from that.

## Approaches

| Question | Ways considered | Chosen by the user |
|---|---|---|
| Keeping the key from the AI | Hide it in the output; hold back the output until the user has read it; have the door add the key so the command never has it | Hide it. The second needs the user after every command; the third means opening encrypted traffic |
| Where keys are kept | Sandbox service; database; `.env` | Sandbox service, so workers never hold a key |
| Which websites | Any; saved with the key; named in each request | Saved with the key, so a tricked Coder cannot choose the website |

## How it works (builder's calls)

**Saving.** A new volume, `keys`, mounted only in `sandbox`. The API passes a new key on once and keeps nothing.
- Actions: `PUT /keys/{name}` with the value and websites in the body, `GET /keys`, `DELETE /keys/{name}`. The body, because web addresses are written to the server's log.
- FastAPI repeats bad input in its error messages, so for these actions both services must leave it out.
- A name is capital letters, digits and `_`, and not one the sandbox sets itself, such as `PATH`. A value is 8 to 4,000 visible ASCII characters without spaces, because hiding a very short one would garble normal output.
- Websites are exact names, at least one. No `*`, no addresses made of numbers.
- Stored unencrypted. The key to unlock them would have to sit beside them.

**Asking.** `run_with_internet` gets an optional `key`, one name for each command. The Coder's instructions list the saved names and websites. It may ask for a name that is not saved; the request then says so, and Allow is refused until the user saves it.

**Allowing.** The internet action gets a `key_name` parameter, which must name the key in the request. Without it, Allow is refused with the reason. If the user changed the key's websites since the request, Allow is refused once and the request shows the new ones. This is the separate permission. Allowing only the internet is not offered, because the command would fail.

**Running it.** The worker sends the name, and the sandbox service sets the value as an environment variable with that name for this one container. Setup, tests, ordinary commands and internet commands without a key never get one.

**Hiding it.** In `sandbox.py`, before the output is searched, cut or returned, so that no half of a key survives a cut. It replaces the key, and any piece of it of 8 characters or more, with `[WEATHER_KEY hidden]`, also when written with the escapes of web addresses and JSON (`%2B`, `\/`).

**The fence for keys.** The door treats all callers alike, and a command could drop any label it was given. So commands with a key get their own network, `keyed`, whose only way out is a second door, `key-door`.
- It is the same program, started in a mode that opens only listed websites, only for `https://` on port 443. Private addresses are still refused.
- The sandbox service writes the list to a small shared volume just before the command and clears it afterwards. `key-door` can only read it. An empty or missing list opens nothing.
- One command with a key runs at a time, across all tasks, so none can use another's list or reach another's sandbox. If one is running, the worker tries again every few seconds. The service never queues it, because a queued command could start after its worker had crashed.
- `key-door` logs the websites it opened. For one it refused, it logs only that it refused, because a command could put the key in the name.
- When a connection fails, the output says which websites the key works with.

**Crashes.** As for internet: once started, it is never repeated without asking again.

**A second stack** (`verify-harness`) needs its own names for the new network and volumes.

The Coder's instructions change from "It cannot use a key or password" to:

```text
  To use a key, give its name: the command finds it in the environment variable with that name. You never see it.
  A command with a key reaches only that key's websites and cannot change the project's files.
```

## Not in this piece

Two keys in one command, keys for one project only, keys for tests the app runs itself, passwords for databases or anything else that is not a web request, and a page for keys (piece 7).

**Known limits**
- A command that disguises the key before printing it, for example backwards or in base64, gets it past the hiding. Use test keys with low limits.
- Pieces of a key shorter than 8 characters are not hidden. A common piece of 8 or more, such as `api-key-`, is hidden wherever it appears.
- A command can misuse the key on its allowed websites.
- Some websites share servers with others. The door checks the website a command asks for but cannot see inside `https://`, so a command built for it might reach another website on the same servers.
- A key the user writes in a message, or that is already in a project file, is not protected.
- Removing a key here does not cancel it at the company that issued it.

## Testing

- Automatic, offline: no response or error contains a saved value; hiding, including a key where the output is cut; Allow with a missing, wrong or unsaved key; only the allowed command gets the value; the project is read-only for it; `key-door` refuses unlisted websites, `http://`, other ports and private addresses, and everything when the list is empty; two commands with keys at once; the crash-at-every-point test with a key.
- By hand, on the real stack, with a scripted AI (0 Groq requests): a real API accepts a test key; an unlisted website does not open, with the proxy, when ignoring it, or by looking up its name; a command that prints the key and tries to save it leaves no trace in the database, the logs of any service or the copy; the next command has no key.

## Learned while building

Tried on the real stack on 2026-12-24 with a scripted AI and a made-up key:

- A command with the key opened its website. Another website, the same one by `http://`, a connection that ignored the proxy, and looking up a name all failed. The names of the other door, the sandbox service, the database and the user's computer did not resolve.
- It printed the key and tried to write it to `leak.txt` and `.env`. The output said `[TEST_KEY hidden]`, and both writes failed.
- The next two commands, ordinary and with internet, had no key and could write.
- Two commands with keys, allowed together, ran one after the other. The second waited about 3 seconds after the first ended, because the worker tries again every 5 seconds.
- A worker killed during such a command led to a new question 27 seconds later, with the key, its website and the warning.
- The key's value was not in the database, any service's log, any worker's log file, the copies or the installed packages. A known word was found in each, so the search worked.

Found by a review afterwards:

- `pytest` shortens long values in its messages by itself (`'sk-this-is-no...ey-0123456789'`), so hiding only the whole key left most of a short one. Pieces are now hidden too.
- On the real stack, a failing `pytest` check of a 35-character key showed the AI 6 characters of it, below the limit of 8.
- `key-door` opened every public website when its setting was present but empty. It now opens none, and `tests/test_compose.py` guards the settings that keep keys safe.

A real API, on the same day, with a scripted AI: NASA's asteroid service answered 200 with its public `DEMO_KEY`, and 403 with a wrong key. Its picture service was down, with or without the harness.
