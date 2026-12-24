"""Copy a real project, show what changed in the copy, and bring approved changes back.

Everything is plain git commands on ordinary folders. Nothing is written to the real project's .git.
"""
import os
import posixpath
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import uuid
from pathlib import Path


class CopyError(Exception):
    """The message is shown to the user."""


class UnknownCopy(CopyError):
    pass


class Clash(CopyError):
    """The message names the files. `merged` holds both sides, with marks where they clash."""

    def __init__(self, message: str, names: list[str], user: str, work: str, merged: str):
        super().__init__(message)
        self.names, self.user, self.work, self.merged = names, user, work, merged


class AlreadyApproved(CopyError):
    pass


MARKS = r"^(<<<<<<<|>>>>>>>) refs/harness/(user|coder)"


_approving = threading.Lock()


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


def _remove_inner_git(copy: Path) -> None:
    """Delete every .git below the copy's own. Git obeys the settings of a project inside a project,
    and those settings can run commands."""
    for folder, folders, names in os.walk(copy):
        for name in [n for n in (*folders, *names) if n.casefold() == ".git"]:
            path = Path(folder) / name
            if folder == str(copy) and name == ".git":
                folders.remove(name)
            elif path.is_symlink() or not path.is_dir():
                path.unlink()
            else:
                folders.remove(name)
                shutil.rmtree(path, onexc=_force_delete)


def _snapshot(copy: Path, worktree: Path, parent: str) -> str:
    """Commit what is in worktree on top of parent, using a throwaway index so no branch moves."""
    inner = []
    if worktree == copy:
        _remove_inner_git(copy)
        # A running command could put one back at once, and git looks inside the projects its index lists.
        # So they are left out while git reads the files.
        entries = _git(copy, "ls-tree", "-r", "-z", parent).split(b"\0")
        inner = [entry for entry in entries if entry.startswith(b"160000 ")]
    with tempfile.TemporaryDirectory() as temp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(temp) / "index")}
        _git(copy, "read-tree", parent, worktree=worktree, env=env)
        if inner:
            names = [entry.partition(b"\t")[2] for entry in inner]
            _git(copy, "update-index", "--force-remove", "-z", "--stdin", worktree=worktree, env=env,
                 stdin=b"\0".join(names) + b"\0")
        _git(copy, "add", "-A", worktree=worktree, env=env)
        if inner:
            _git(copy, "update-index", "--replace", "-z", "--index-info", worktree=worktree, env=env,
                 stdin=b"\0".join(inner) + b"\0")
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
        _git(copy, "remote", "remove", "origin")  # the Coder has no use for the real project's address
        for key, value in [("core.autocrlf", "false"), ("core.fileMode", "false"), ("user.name", "harness"),
                           ("user.email", "harness@localhost"), ("harness.source", source)]:
            _git(copy, "config", key, value)
        # These attributes override the project's own .gitattributes, so no file is converted and
        # the project cannot change what counts as a clash.
        (copy / ".git/info").mkdir(exist_ok=True)
        (copy / ".git/info/attributes").write_text("* -text -ident -filter -working-tree-encoding !merge\n")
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


def changes_between(copies: Path, copy_id: str, old: str, new: str) -> str:
    """The diff between two save points. Reads no files, so a running command cannot change it."""
    copy, _ = _open(copies, copy_id)
    return _git(copy, "diff", "--no-color", old, new).decode("utf-8", errors="replace")


def changed_files(copies: Path, copy_id: str, old: str, new: str) -> list[str]:
    """The names of the files that differ between two save points."""
    copy, _ = _open(copies, copy_id)
    return sorted(_names(copy, "diff", "--name-only", "-z", "--no-renames", old, new))


def ignored_files(copies: Path, copy_id: str) -> list[str]:
    """Files and folders git ignores. A new copy has none, so the Coder or a command made them, and no diff shows them."""
    copy, _ = _open(copies, copy_id)
    return sorted(_names(copy, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"))


def is_ignored(copies: Path, copy_id: str, name: str) -> bool:
    copy, _ = _open(copies, copy_id)
    return bool(_git(copy, "check-ignore", "--", name, ok=(0, 1)).strip())


def delete_copy(copies: Path, copy_id: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{8}", copy_id):
        raise UnknownCopy("There is no copy with that ID.")
    if (copies / copy_id).exists():
        shutil.rmtree(copies / copy_id, onexc=_force_delete)


def describe_clash(copies: Path, copy_id: str, clash: Clash) -> str:
    """A line per file, telling the Coder what is in it now."""
    copy, _ = _open(copies, copy_id)
    user = set(_names(copy, "ls-tree", "-r", "-z", "--name-only", clash.user))
    work = set(_names(copy, "ls-tree", "-r", "-z", "--name-only", clash.work))
    lines = []
    for name in clash.names:
        if name not in work:
            what = "you deleted it and the user changed it; the user's version is there"
        elif name not in user:
            what = "the user deleted it and you changed it; your version is there"
        elif _git(copy, "diff", "--numstat", clash.user, clash.work, "--", name).startswith(b"-"):
            what = "it is not text, so the user's version is there"
        else:
            what = "both versions are in the file, between marks"
        lines.append(f"- {name}: {what}")
    return "\n".join(lines)


def base(copies: Path, copy_id: str) -> str:
    """Save point 0: the copy as it was made."""
    return _open(copies, copy_id)[1]


def save_point(copies: Path, copy_id: str, parent: str) -> str:
    """Commit the copy's files on top of `parent`; `parent` itself if nothing changed."""
    copy, _ = _open(copies, copy_id)
    saved = _snapshot(copy, copy, parent)
    same = _git(copy, "rev-parse", f"{saved}^{{tree}}") == _git(copy, "rev-parse", f"{parent}^{{tree}}")
    return parent if same else saved


def restore(copies: Path, copy_id: str, commit: str) -> None:
    """Put the copy's files back as they were at a save point. Files git ignores stay as they are."""
    copy, _ = _open(copies, copy_id)
    for lock in (copy / ".git").rglob("*.lock"):
        lock.unlink()  # left by a worker that died while git was writing; only one worker uses a copy
    _remove_inner_git(copy)
    _git(copy, "reset", "-q", "--hard", commit)
    _git(copy, "clean", "-ffdq")


def project_files(copies: Path, copy_id: str) -> list[str]:
    """The copy's files, without those git ignores."""
    copy, _ = _open(copies, copy_id)
    names = _names(copy, "ls-files", "-co", "--exclude-standard", "-z")
    return sorted({name for name in names if os.path.lexists(copy / name)})


def _links_out(copy: Path, tree: str, names: list[str]) -> list[str]:
    """Which of these names are shortcuts (symlinks) to something outside the project."""
    found = []
    for entry in _git(copy, "ls-tree", "-r", "-z", tree).split(b"\0"):
        details, _, name = entry.partition(b"\t")
        if not details.startswith(b"120000 ") or name.decode() not in names:
            continue
        target = _git(copy, "cat-file", "blob", details.split()[2].decode()).decode("utf-8", errors="replace")
        target = target.replace("\\", "/")
        joined = posixpath.normpath(posixpath.join(posixpath.dirname(name.decode()), target))
        # going back up out of a named folder could pass through another shortcut, so its end is unknown
        unclear = re.search(r"(^|/)(?!\.{1,2}/)[^/]+/(.*/)?\.\.(/|$)", target)
        if re.match(r"/|[A-Za-z]:", target) or unclear or joined.split("/")[0] == "..":
            found.append(name.decode())
    return found


def _setting(copy: Path, key: str) -> str:
    return _git(copy, "config", "--get", key, ok=(0, 1)).decode().strip()


def _names(copy: Path, *args) -> list[str]:
    return [n.decode() for n in _git(copy, *args).split(b"\0") if n]


def _apply(copy: Path, project: Path, patch: bytes) -> None:
    _git(copy, "apply", "--whitespace=nowarn", "-", worktree=project, stdin=patch)


def _undo(copy: Path, project: Path, before: str, names: list[str]) -> str:
    """Put the patched files back as they were in the `before` snapshot; return what still differs."""
    kept = set(_names(copy, "ls-tree", "-r", "-z", "--name-only", before))
    for name in names:
        if name not in kept:
            try:
                (project / name).unlink(missing_ok=True)
            except OSError:
                pass  # a locked file: the comparison below reports it
    restore = [name for name in names if name in kept]
    with tempfile.TemporaryDirectory() as temp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(temp) / "index")}
        try:
            _git(copy, "read-tree", before, worktree=project, env=env)
            _git(copy, "checkout-index", "-f", "-z", "--stdin", worktree=project, env=env,
                 stdin="\0".join(restore).encode() + b"\0")
        except CopyError:
            pass  # some files may not be restorable: the comparison below says which
    try:
        now = _snapshot(copy, project, before)
    except CopyError:
        return ", ".join(names)  # cannot compare, so any of them may differ
    return ", ".join(_names(copy, "diff", "--name-only", "-z", "--no-renames", before, now))


def approve(project: Path, copies: Path, copy_id: str, source: str, base: str | None = None,
            work: str | None = None) -> list[str]:
    """Bring `work` (a save point; the live files if None) back, compared with `base` (the copy's start if None)."""
    with _approving:
        copy, start = _open(copies, copy_id)
        base = base or start
        origin = _setting(copy, "harness.source")
        if origin != source:
            raise CopyError(f"This copy was made from '{origin}', so it cannot be applied to '{source}'.")
        if _setting(copy, "harness.approved"):
            raise AlreadyApproved("These changes were already approved.")
        coder = work or _snapshot(copy, copy, base)
        if not _names(copy, "diff", "--name-only", "-z", base, coder):
            raise CopyError("No changes to approve.")
        marked = _names(copy, "diff", "--name-only", "-z", f"-G{MARKS}", base, coder)
        if marked:
            raise CopyError("This still has clash marks: " + ", ".join(marked))
        user = _snapshot(copy, project, base)
        # The reflog keeps the first snapshot findable if a crash partway means approving twice.
        _git(copy, "update-ref", "--create-reflog", "refs/harness/before-approval", user)
        _git(copy, "update-ref", "refs/harness/user", user)  # these names label the clash marks
        _git(copy, "update-ref", "refs/harness/coder", coder)

        merged = _git(copy, "merge-tree", "--write-tree", "-z", "--name-only", "--no-messages",
                      "refs/harness/user", "refs/harness/coder", ok=(0, 1)).split(b"\0")
        clashes = sorted({name.decode() for name in merged[1:] if name})
        if clashes:
            both = _git(copy, "commit-tree", merged[0].decode(), "-p", user, "-m", "clash").decode().strip()
            raise Clash("You and the Coder changed the same part of these files, so nothing was applied: "
                        + ", ".join(clashes), clashes, user, coder, both)
        tree = merged[0].decode()

        patch = _git(copy, "diff", "--binary", "--no-renames", user, tree)
        changed = _names(copy, "diff", "--name-only", "-z", "--no-renames", user, tree)
        outside = _links_out(copy, tree, changed)
        if outside:
            raise CopyError("These changes add a shortcut that points outside the project, so nothing was applied: "
                            + ", ".join(outside))
        if patch:
            try:  # this check writes nothing, so undoing is not needed and could delete an ignored file
                _git(copy, "apply", "--check", "--whitespace=nowarn", "-", worktree=project, stdin=patch)
            except CopyError as error:
                raise CopyError(f"The changes do not fit your files, so nothing was applied. {error}") from None
            try:
                _apply(copy, project, patch)
            except Exception as error:
                left = _undo(copy, project, user, changed)
                if not left:
                    raise CopyError(f"Applying the changes failed ({error}). "
                                    "Your files were put back as they were.") from None
                raise CopyError(f"Applying the changes failed ({error}) and these files may not be restored: "
                                f"{left}. Their originals are kept in the copy, in refs/harness/before-approval.") from None
        _git(copy, "config", "harness.approved", "true")
        return changed
