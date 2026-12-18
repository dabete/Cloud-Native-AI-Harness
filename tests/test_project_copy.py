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
