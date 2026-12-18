# Project Copy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Copy the project the app is pointed at, show what changed in the copy, and bring approved changes back without ever losing the user's work.

**Architecture:** `project_copy.py` does everything with git commands, on ordinary folders, and knows nothing about Docker or the web. `api.py` exposes it as three actions. Compose gives only the `api` service the real project and the copies.

**Tech Stack:** Python 3.13, the git command line (2.38 or newer, for `merge-tree --write-tree`), FastAPI, pytest. No new Python packages.

**Spec:** `docs/superpowers/specs/2026-12-18-project-copy-design.md`

## Global Constraints

- Real files change only in `approve`. Nothing is ever written to the real project's `.git`.
- Files are copied byte for byte: no line ending conversion anywhere.
- A clash means the same lines, or lines right next to each other. It changes nothing.
- Only the `api` service can reach the real project.
- Tests stay offline and use temporary folders, never a real project.
- Branch `feat/project-copy`. Conventional Commits, naming only the user: no co-author or attribution lines.

## Review Focus

1. The Coder adds a file where the user has an ignored one, such as `.env`: refuse, and leave the user's file alone. (Task 2)
2. The app crashes after applying changes but before recording it: approving again changes nothing. (Task 2)
3. The user deleted a file the Coder edited: a clash that names the file. (Task 2)
4. A changed file is an image, or has spaces or accents in its name: it comes back exactly. (Task 2)
5. The project is a git worktree or submodule, where `.git` is a file: refuse with a clear message. (Task 1)

## Files

- Create `src/harness/project_copy.py`: copy, show changes, approve.
- Modify `src/harness/api.py`: the three actions, and refusing other websites.
- Modify `Dockerfile`, `compose.yaml`, `README.md`.
- Create `tests/test_project_copy.py`, `tests/test_api.py`.

---

### Task 1: Make a copy and show its changes

**Files:**
- Create: `src/harness/project_copy.py`
- Test: `tests/test_project_copy.py`

**Interfaces:**
- Produces:

```python
class CopyError(Exception): ...       # the message is shown to the user
class UnknownCopy(CopyError): ...

def make_copy(project: Path, copies: Path, source: str) -> str      # the copy's ID
def show_changes(copies: Path, copy_id: str) -> str                 # git's diff; "" if none

# for Task 2
def _git(copy: Path, *args, worktree: Path | None = None, ...) -> bytes   # raises CopyError with git's message
def _snapshot(copy: Path, worktree: Path, parent: str) -> str             # commit ID
def _open(copies: Path, copy_id: str) -> tuple[Path, str]                 # the copy and save point 0
```

`source` is the project's folder on the user's computer. Inside Docker every project is at `/project`, so this is how Task 2 tells them apart.

- [ ] **Step 1: Write the failing tests**

```python
import subprocess

import pytest

from harness.project_copy import CopyError, UnknownCopy, make_copy, show_changes


def git(folder, *args):
    return subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True).stdout


def lines(**edits):
    """20 lines with Windows endings; lines(l2="x") replaces line 2."""
    text = [edits.get(f"l{n}", f"line {n}") for n in range(1, 21)]
    return "\r\n".join(text).encode() + b"\r\n"


def files(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes()
            for p in folder.rglob("*") if p.is_file() and ".git" not in p.relative_to(folder).parts}


def git_data(project):
    return {p: p.read_bytes() for p in (project / ".git").rglob("*") if p.is_file()}


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    git(folder, "init", "-q")
    for name in ("app.py", "gone.py", "untouched.py"):
        (folder / name).write_bytes(lines())
    (folder / ".gitignore").write_bytes(b"secret.txt\r\n")
    git(folder, "add", "-A")
    git(folder, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one")
    (folder / ".git/info/exclude").write_text("private.txt\n")
    (folder / "gone.py").unlink()
    (folder / "app.py").write_bytes(lines(l10="uncommitted"))
    (folder / "new file é.py").write_bytes(b"new\r\n")
    (folder / "secret.txt").write_bytes(b"s")
    (folder / "private.txt").write_bytes(b"p")
    return folder


@pytest.fixture
def copies(tmp_path):
    folder = tmp_path / "copies"
    folder.mkdir()
    return folder


def test_copy_matches_the_real_files_and_leaves_them_alone(project, copies):
    before, before_git = files(project), git_data(project)
    copy_id = make_copy(project, copies, "here")
    expected = {name: data for name, data in before.items() if name not in ("secret.txt", "private.txt")}
    assert files(copies / copy_id) == expected
    assert show_changes(copies, copy_id) == ""
    assert (files(project), git_data(project)) == (before, before_git)


@pytest.mark.parametrize("setup, message", [
    (lambda folder: None, "does not use git"),
    (lambda folder: (folder / ".git").write_text("gitdir: elsewhere"), "does not use git"),
    (lambda folder: git(folder, "init", "-q"), "no commits"),
])
def test_unusable_projects_are_refused(tmp_path, copies, setup, message):
    folder = tmp_path / "unusable"
    folder.mkdir()
    setup(folder)
    with pytest.raises(CopyError, match=message):
        make_copy(folder, copies, "here")
    assert list(copies.iterdir()) == []


@pytest.mark.parametrize("copy_id", ["00000000", "../project"])
def test_unknown_copies_are_refused(project, copies, copy_id):
    with pytest.raises(UnknownCopy):
        show_changes(copies, copy_id)
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_project_copy.py -v`
Expected: an error that `harness.project_copy` does not exist

- [ ] **Step 3: Write `src/harness/project_copy.py`**

- `_git` passes `--git-dir=<copy>/.git --work-tree=<worktree>` and runs in `worktree`, which defaults to the copy. This is what lets git read the real files without using the real `.git`.
- `_snapshot` uses a temporary `GIT_INDEX_FILE`: `read-tree parent`, `add -A`, `write-tree`, then `commit-tree` with that parent. It moves no branch.
- `make_copy`, in order:
  1. Refuse if `.git` is not a folder, or `HEAD` has no commit.
  2. `git clone --no-hardlinks --no-checkout` into `copies/<id>`. The ID is `uuid4().hex[:8]`.
  3. In the copy's git config, set `core.autocrlf` and `core.fileMode` to `false`, a `user.name` and `user.email`, and `harness.source`.
  4. Write `* -text -ident -filter -working-tree-encoding` to the copy's `.git/info/attributes`, which overrides the project's own `.gitattributes`. Copy over the project's `.git/info/exclude`.
  5. Snapshot the real files on top of `HEAD`, `reset --hard` the copy to it, and save it as `refs/harness/base`. This comes last, so a half-made copy has no base.
  6. On any failure, delete the copy and raise the error again.
- `_open` raises `UnknownCopy` unless the ID is 8 characters of `0-9a-f`, the folder exists and it has `refs/harness/base`.
- `show_changes` compares the base with a fresh snapshot of the copy, so it includes new files.

- [ ] **Step 4: Run all tests**

Run: `uv run pytest -v`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add src/harness/project_copy.py tests/test_project_copy.py
git commit -m "feat: copy a project and show what changed"
```

---

### Task 2: Approve changes

**Files:**
- Modify: `src/harness/project_copy.py`
- Test: `tests/test_project_copy.py`

**Interfaces:**
- Consumes: `_git`, `_snapshot`, `_open` from Task 1
- Produces:

```python
class Clash(CopyError): ...           # the message names the files

def approve(project: Path, copies: Path, copy_id: str, source: str) -> list[str]   # files changed
def _apply(copy: Path, project: Path, patch: bytes) -> None   # separate so a test can make it fail
```

- [ ] **Step 1: Add the failing tests**

Add `import harness.project_copy as project_copy`, and import `Clash` and `approve` too.

```python
def test_approve_brings_back_edits_new_files_and_deletions(project, copies):
    before, before_git = files(project), git_data(project)
    copy_id = make_copy(project, copies, "here")
    copy = copies / copy_id
    (copy / "app.py").write_bytes(lines(l10="uncommitted", l18="coder"))
    (copy / "new file é.py").write_bytes(b"changed\r\n")
    (copy / "image.png").write_bytes(b"\x89PNG\r\n\x00\xff\n")
    (copy / "untouched.py").unlink()
    assert "+coder" in show_changes(copies, copy_id)

    changed = approve(project, copies, copy_id, "here")

    assert sorted(changed) == ["app.py", "image.png", "new file é.py", "untouched.py"]
    assert files(project) == {**files(copy), "secret.txt": b"s", "private.txt": b"p"}
    assert git_data(project) == before_git  # so the changes are uncommitted


@pytest.mark.parametrize("user_line", [2, 16])
def test_edits_to_different_parts_are_both_kept(project, copies, user_line):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "app.py").write_bytes(lines(l10="uncommitted", l18="coder"))
    user = {f"l{user_line}": "user"}
    (project / "app.py").write_bytes(lines(l10="uncommitted", **user))
    approve(project, copies, copy_id, "here")
    assert (project / "app.py").read_bytes() == lines(l10="uncommitted", l18="coder", **user)


@pytest.mark.parametrize("user_line", [17, 18])
def test_a_clash_names_the_file_and_changes_nothing(project, copies, user_line):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "app.py").write_bytes(lines(l10="uncommitted", l18="coder"))
    (copies / copy_id / "untouched.py").write_bytes(b"would fit\r\n")
    (project / "app.py").write_bytes(lines(l10="uncommitted", **{f"l{user_line}": "user"}))
    before = files(project)
    with pytest.raises(Clash, match="app.py"):
        approve(project, copies, copy_id, "here")
    assert files(project) == before


def test_editing_a_file_the_user_deleted_is_a_clash(project, copies):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "untouched.py").write_bytes(lines(l3="coder"))
    (project / "untouched.py").unlink()
    with pytest.raises(Clash, match="untouched.py"):
        approve(project, copies, copy_id, "here")
    assert not (project / "untouched.py").exists()


def test_an_ignored_real_file_is_never_overwritten(project, copies):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / ".gitignore").write_bytes(b"")
    (copies / copy_id / "secret.txt").write_bytes(b"from the coder")
    before = files(project)
    with pytest.raises(CopyError):
        approve(project, copies, copy_id, "here")
    assert files(project) == before


def test_a_write_that_fails_partway_is_undone(project, copies, monkeypatch):
    copy_id = make_copy(project, copies, "here")
    copy = copies / copy_id
    (copy / "app.py").write_bytes(b"coder\r\n")
    (copy / "added.py").write_bytes(b"added\r\n")
    (copy / "untouched.py").unlink()
    before = files(project)
    real_apply = project_copy._apply

    def apply_then_fail(*args):
        real_apply(*args)
        raise CopyError("file is locked")

    monkeypatch.setattr(project_copy, "_apply", apply_then_fail)
    with pytest.raises(CopyError, match="put back"):
        approve(project, copies, copy_id, "here")
    assert files(project) == before
    monkeypatch.undo()
    assert approve(project, copies, copy_id, "here")  # it can be tried again


def test_approving_again_is_refused(project, copies):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "app.py").write_bytes(b"coder\r\n")
    approve(project, copies, copy_id, "here")
    with pytest.raises(CopyError, match="already approved"):
        approve(project, copies, copy_id, "here")


def test_approving_again_after_a_crash_is_harmless(project, copies):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "app.py").write_bytes(b"coder\r\n")
    approve(project, copies, copy_id, "here")
    after = files(project)
    git(copies / copy_id, "config", "--unset", "harness.approved")  # crashed before this was saved
    assert approve(project, copies, copy_id, "here") == []
    assert files(project) == after


def test_a_copy_only_goes_back_where_it_came_from(project, copies):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "app.py").write_bytes(b"coder\r\n")
    before = files(project)
    with pytest.raises(CopyError, match="here"):
        approve(project, copies, copy_id, "somewhere else")
    assert files(project) == before


def test_approving_without_changes_is_refused(project, copies):
    with pytest.raises(CopyError, match="No changes"):
        approve(project, copies, make_copy(project, copies, "here"), "here")
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_project_copy.py -v`
Expected: an import error for `Clash`

- [ ] **Step 3: Write `approve`**

One `threading.Lock` covers the whole function. In order:

1. Refuse if `harness.source` differs from `source`, if `harness.approved` is set, or if the copy has no changes.
2. Snapshot the copy, then the real files, both on top of the base. Keep the second as `refs/harness/before-approval`.
3. `merge-tree --write-tree -z --name-only --no-messages <coder> <user>`. It prints the merged tree, then any clashing files, and exits with 1 on a clash.
4. Make a patch from the user's snapshot to the merged tree with `diff --binary --no-renames`. If it is empty, skip to step 6.
5. Run `apply --check` first: if that fails, nothing was written, so raise without undoing anything. Undoing here could delete an ignored file of the user's. Then `_apply` runs `apply --whitespace=nowarn` in the real folder. If that fails, undo: delete patched files that are not in the user's snapshot, and restore the others from it with `checkout-index -f`. Snapshot the real files again and compare. Say the files were put back only if they match; otherwise name the files, and say their originals are kept in the copy.
6. Set `harness.approved` to `true` and return the changed files.

- [ ] **Step 4: Run all tests**

Run: `uv run pytest -v`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add src/harness/project_copy.py tests/test_project_copy.py
git commit -m "feat: bring approved changes back to the real project"
```

---

### Task 3: Actions on the `/docs` page

**Files:**
- Modify: `src/harness/api.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `make_copy`, `show_changes`, `approve`, `CopyError`, `Clash`, `UnknownCopy`
- Produces: `POST /copies`, `GET /copies/{copy_id}/changes` (plain text), `POST /copies/{copy_id}/approve`

- [ ] **Step 1: Write the failing tests**

```python
import pytest
from fastapi.testclient import TestClient

import harness.database as database
from harness.project_copy import Clash, CopyError, UnknownCopy


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(database, "create_tables", lambda: None)  # runs when api is imported
    import harness.api as api
    return api


@pytest.fixture
def client(api):
    return TestClient(api.app, base_url="http://localhost:8000")


def test_copy_changes_and_approve(api, client, monkeypatch):
    monkeypatch.setattr(api, "make_copy", lambda project, copies, source: "ab12cd34")
    monkeypatch.setattr(api, "show_changes", lambda copies, copy_id: f"changes in {copy_id}")
    monkeypatch.setattr(api, "approve", lambda project, copies, copy_id, source: ["app.py"])
    assert client.post("/copies").json() == {"id": "ab12cd34"}
    assert client.get("/copies/ab12cd34/changes").text == "changes in ab12cd34"
    assert client.post("/copies/ab12cd34/approve").json() == {"changed": ["app.py"]}


@pytest.mark.parametrize("error, status", [(UnknownCopy, 404), (Clash, 409), (CopyError, 400)])
def test_refusals_explain_themselves(api, client, monkeypatch, error, status):
    def refuse(*args):
        raise error("the reason")

    monkeypatch.setattr(api, "approve", refuse)
    response = client.post("/copies/ab12cd34/approve")
    assert (response.status_code, response.json()) == (status, {"detail": "the reason"})


@pytest.mark.parametrize("headers, status", [
    ({"Origin": "http://localhost:8000"}, 200),
    ({}, 200),
    ({"Origin": "https://evil.example"}, 403),
    ({"Origin": "http://localhost:3000"}, 403),
    ({"Origin": "null"}, 403),
    ({"Host": "evil.example"}, 400),
])
def test_other_websites_are_refused(api, client, monkeypatch, headers, status):
    copies_made = []
    monkeypatch.setattr(api, "make_copy", lambda *args: copies_made.append(1) or "ab12cd34")
    assert client.post("/copies", headers=headers).status_code == status
    assert len(copies_made) == (status == 200)
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_api.py -v`
Expected: failures, because `api` has no `make_copy`

- [ ] **Step 3: Change `api.py`**

- The project is at `/project`, the copies at `/copies`, and `source` is the `PROJECT_DIR` environment variable.
- One exception handler for `CopyError` gives the status codes in the test.
- Refuse a request whose `Origin` header is present and does not match its `Host` header. Browsers add `Origin` when a website sends a request; scripts such as `bench.py` do not.
- Add Starlette's `TrustedHostMiddleware` for `localhost` and `127.0.0.1`.

- [ ] **Step 4: Run all tests**

Run: `uv run pytest -v`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add src/harness/api.py tests/test_api.py
git commit -m "feat: copy and approve from the docs page"
```

---

### Task 4: Connect the real folder, and try it

**Files:**
- Modify: `Dockerfile`, `compose.yaml`, `README.md`

- [ ] **Step 1: Set up Docker**

- `Dockerfile`: install `git` with apt, and run `git config --system --add safe.directory '*'`. Without it, git refuses folders shared from Windows because they have a different owner.
- `compose.yaml`, `api` service only: set `PROJECT_DIR` from `${PROJECT_DIR:?...}` with a helpful message. Mount that folder at `/project` using the long form with `create_host_path: false`, so a typing mistake is an error instead of a new empty folder. Mount a new `copies` volume at `/copies`.

- [ ] **Step 2: Update `README.md`**

In "Run it", add `PROJECT_DIR=C:/path/to/your/project` to the `.env` example. Say that the project must use git and have a commit, that the app can open only that folder, and that switching means changing the line and restarting.

- [ ] **Step 3: Try it for real**

Make a practice project in a Windows folder, with Windows line endings, one commit and some uncommitted work. Put its folder in `.env` as `PROJECT_DIR`, leaving the other lines alone, and run `docker compose up --build`. Then:

1. Make a copy at http://localhost:8000/docs.
2. In Docker Desktop, open the `api` container's Files tab and edit a file under `/copies/<id>`.
3. Show changes, then approve. Expected: only that edit is added to the real project, uncommitted, and Windows line endings are kept.
4. Make another copy, edit the same line in both places and approve. Expected: a 409 naming the file, and the real file unchanged.
5. Run `docker compose exec worker ls /project`. Expected: no such folder.

If Docker Desktop's editor changes the line endings, record that and edit with `docker compose exec api` instead.

- [ ] **Step 4: Run all tests, then commit**

Run: `uv run pytest -v`
Expected: all pass

```bash
git add Dockerfile compose.yaml README.md
git commit -m "feat: point the app at a project folder"
```
