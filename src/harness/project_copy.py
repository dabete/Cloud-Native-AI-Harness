"""Copy a real project, show what changed in the copy, and bring approved changes back.

Everything is plain git commands on ordinary folders. Nothing is written to the real project's .git.
"""
import os
import re
import shutil
import stat
import subprocess
import tempfile
import uuid
from pathlib import Path


class CopyError(Exception):
    """The message is shown to the user."""


class UnknownCopy(CopyError):
    pass


def _run(command, cwd, stdin=None, env=None, ok=(0,)) -> bytes:
    done = subprocess.run(command, cwd=cwd, input=stdin, env=env, capture_output=True)
    if done.returncode not in ok:
        raise CopyError(done.stderr.decode("utf-8", errors="replace").strip())
    return done.stdout


def _git(copy: Path, *args, worktree: Path | None = None, stdin=None, env=None, ok=(0,)) -> bytes:
    # The copy's .git with someone else's files lets git read the real project without using its .git.
    worktree = worktree or copy
    command = ["git", f"--git-dir={copy / '.git'}", f"--work-tree={worktree}", *args]
    return _run(command, worktree, stdin, env, ok)


def _snapshot(copy: Path, worktree: Path, parent: str) -> str:
    """Commit what is in worktree on top of parent, using a throwaway index so no branch moves."""
    with tempfile.TemporaryDirectory() as temp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(temp) / "index")}
        _git(copy, "read-tree", parent, worktree=worktree, env=env)
        _git(copy, "add", "-A", worktree=worktree, env=env)
        tree = _git(copy, "write-tree", worktree=worktree, env=env).decode().strip()
        return _git(copy, "commit-tree", tree, "-p", parent, "-m", "snapshot").decode().strip()


def _open(copies: Path, copy_id: str) -> tuple[Path, str]:
    copy = copies / copy_id
    if not re.fullmatch(r"[0-9a-f]{8}", copy_id) or not (copy / ".git").is_dir():
        raise UnknownCopy("There is no copy with that ID.")
    try:
        return copy, _git(copy, "rev-parse", "--verify", "refs/harness/base").decode().strip()
    except CopyError:
        raise UnknownCopy("That copy was never finished, so it cannot be used.") from None


def _force_delete(function, path, error):
    os.chmod(path, stat.S_IWRITE)  # git marks its object files read-only, which Windows will not delete
    function(path)


def make_copy(project: Path, copies: Path, source: str) -> str:
    if not (project / ".git").is_dir():
        raise CopyError("This project does not use git, or it is a git worktree or submodule. "
                        "Only projects with their own .git folder can be copied.")
    try:
        _run(["git", "rev-parse", "--verify", "-q", "HEAD"], project)
    except CopyError:
        raise CopyError("This project has no commits yet. Make a first commit and try again.") from None

    copy_id = uuid.uuid4().hex[:8]
    copy = copies / copy_id
    try:
        _run(["git", "clone", "-q", "--no-hardlinks", "--no-checkout", str(project), str(copy)], copies)
        for key, value in [("core.autocrlf", "false"), ("core.fileMode", "false"), ("user.name", "harness"),
                           ("user.email", "harness@localhost"), ("harness.source", source)]:
            _git(copy, "config", key, value)
        # These attributes override the project's own .gitattributes, so no file is ever converted.
        (copy / ".git/info").mkdir(exist_ok=True)
        (copy / ".git/info/attributes").write_text("* -text -ident -filter -working-tree-encoding\n")
        exclude = project / ".git/info/exclude"
        if exclude.is_file():
            shutil.copyfile(exclude, copy / ".git/info/exclude")
        head = _git(copy, "rev-parse", "HEAD").decode().strip()
        snapshot = _snapshot(copy, project, head)
        _git(copy, "reset", "-q", "--hard", snapshot)
        _git(copy, "update-ref", "refs/harness/base", snapshot)  # last, so a half-made copy has no base
    except BaseException:
        if copy.exists():
            shutil.rmtree(copy, onexc=_force_delete)
        raise
    return copy_id


def show_changes(copies: Path, copy_id: str) -> str:
    copy, base = _open(copies, copy_id)
    now = _snapshot(copy, copy, base)
    return _git(copy, "diff", "--no-color", base, now).decode("utf-8", errors="replace")
