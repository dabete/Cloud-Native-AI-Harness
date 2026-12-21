# Stage A roadmap

Spec: `docs/superpowers/specs/2026-12-17-agent-library-design.md`

Each piece is one branch, ends with something you can run, and merges into `main` before the next starts. Its detailed plan is written when it is next in line, so it can use what the previous piece taught us.

| # | Branch | What you can do when it is finished |
|---|---|---|
| 1 | `fix/local-only-ports` | Nothing else on your Wi-Fi can reach the app or database. Two edits in `compose.yaml`, so no separate plan. |
| 2 | `feat/any-ai` | Run today's harness with Groq, Ollama or another compatible AI. Plan: `2026-12-17-any-ai.md` |
| 3 | `feat/project-copy` | Copy a real project, change the copy by hand, and approve the change back. Tests the Windows line ending risk before anything depends on it. Plan: `2026-12-18-project-copy.md` |
| 4 | `feat/sandbox-service` | Run a Python project's tests in a sandbox, with packages installed first and the internet then off. Workers lose the Docker socket. Plan: `2026-12-20-sandbox-service.md` |
| 5 | `feat/coder-tools` | Give the Coder a task and see its changes in the copy, with save points and crash recovery. Plan: `2026-12-20-coder-tools.md` |
| 6 | `feat/pause-and-ask` | Answer the Coder's questions, stop it, give it more budget, ask for changes. Endings look different. |
| 6b | `feat/allow-internet` | Let one command use the internet, after the Coder asks. First stops sandboxes with internet from reaching your computer and network. |
| 6c | `feat/api-keys` | Let one command with internet use a key you have named, for an API that needs it. The AI never sees the key. |
| 7 | `feat/web-page` | Do all of that from the page, updating live. Asks whether you trust a project the first time you use it. |
| 8 | `feat/ai-settings` | Choose and test your AI on the settings page. |
| 9 | `test/coder-evals` | Score the Coder on about 5 small jobs. |

Until piece 8, the AI is chosen in `.env`.
