import subprocess

import pytest

import harness.project_copy as project_copy
from harness.project_copy import (Clash, CopyError, UnknownCopy, _links_out, approve, base, make_copy,
                                  project_files, restore, save_point, show_changes)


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


@pytest.mark.parametrize("rule", [b"* merge=union", b"* -merge"])
def test_project_settings_cannot_change_the_clash_rule(project, copies, rule):
    copy_id = make_copy(project, copies, "here")
    copy = copies / copy_id
    (copy / ".gitattributes").write_bytes(rule)
    (copy / "app.py").write_bytes(lines(l10="coder"))
    (copy / "untouched.py").write_bytes(lines(l18="coder"))
    (project / "app.py").write_bytes(lines(l10="user"))
    (project / "untouched.py").write_bytes(lines(l2="user"))
    before = files(project)
    with pytest.raises(Clash) as clash:
        approve(project, copies, copy_id, "here")
    assert "app.py" in str(clash.value) and "untouched.py" not in str(clash.value)
    assert files(project) == before


def test_an_image_changed_on_both_sides_is_a_clash(project, copies):
    (project / "image.png").write_bytes(b"\x89PNG\x00one")
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "image.png").write_bytes(b"\x89PNG\x00coder")
    (project / "image.png").write_bytes(b"\x89PNG\x00user")
    with pytest.raises(Clash, match="image.png"):
        approve(project, copies, copy_id, "here")
    assert (project / "image.png").read_bytes() == b"\x89PNG\x00user"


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


def test_when_the_undo_cannot_be_checked_the_files_are_named(project, copies, monkeypatch):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "app.py").write_bytes(b"coder\r\n")

    def fail(*args):
        raise CopyError("file is locked")

    def break_everything(*args):
        monkeypatch.setattr(project_copy, "_snapshot", fail)
        fail()

    monkeypatch.setattr(project_copy, "_apply", break_everything)
    with pytest.raises(CopyError, match="app.py.*before-approval"):
        approve(project, copies, copy_id, "here")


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


def test_restore_puts_every_file_back(project, copies):
    copy_id = make_copy(project, copies, "here")
    copy = copies / copy_id
    (copy / "app.py").write_bytes(lines(l1="first edit"))
    (copy / "added.py").write_bytes(b"added\r\n")
    saved = save_point(copies, copy_id, base(copies, copy_id))
    expected = files(copy)
    (copy / "app.py").unlink()
    (copy / "untouched.py").write_bytes(b"changed")
    (copy / "folder").mkdir()
    (copy / "folder/leftover.py").write_bytes(b"x")
    git(copy / "folder", "init", "-q")  # git normally refuses to delete a project inside a project
    (copy / ".git/index.lock").touch()  # left when a worker dies while git is writing
    restore(copies, copy_id, saved)
    assert files(copy) == expected and not (copy / "folder").exists()


def test_save_point_without_changes_is_the_same_one(project, copies):
    copy_id = make_copy(project, copies, "here")
    start = base(copies, copy_id)
    assert save_point(copies, copy_id, start) == start


def test_save_points_do_not_change_what_is_shown_or_approved(project, copies):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "app.py").write_bytes(lines(l10="uncommitted", l1="edit"))
    restore(copies, copy_id, save_point(copies, copy_id, base(copies, copy_id)))
    assert "+edit" in show_changes(copies, copy_id)
    assert approve(project, copies, copy_id, "here") == ["app.py"]


def test_project_files_leaves_out_ignored_and_deleted(project, copies):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "secret.txt").write_bytes(b"ignored")
    (copies / copy_id / "app.py").unlink()
    assert project_files(copies, copy_id) == [".gitignore", "new file é.py", "untouched.py"]


def test_copy_does_not_name_the_real_project_as_origin(project, copies):
    assert git(copies / make_copy(project, copies, "here"), "remote") == b""


@pytest.mark.parametrize("target, refused", [
    ("app.py", False), ("../app.py", False), ("../../outside", True), ("/etc/passwd", True), ("C:/Windows", True),
])
def test_shortcuts_out_of_the_project_are_found(project, copies, target, refused):
    copy = copies / make_copy(project, copies, "here")
    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=copy, input=target.encode(),
                          capture_output=True, check=True).stdout.decode().strip()
    folder = subprocess.run(["git", "mktree"], cwd=copy, input=f"120000 blob {blob}\tlink\n".encode(),
                            capture_output=True, check=True).stdout.decode().strip()
    tree = subprocess.run(["git", "mktree"], cwd=copy, input=f"040000 tree {folder}\tsub\n".encode(),
                          capture_output=True, check=True).stdout.decode().strip()
    assert _links_out(copy, tree, ["sub/link"]) == (["sub/link"] if refused else [])


def test_approval_with_a_shortcut_out_is_refused(project, copies, monkeypatch):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "app.py").write_bytes(lines(l10="uncommitted", l1="edit"))
    monkeypatch.setattr(project_copy, "_links_out", lambda copy, tree, names: names)
    before = files(project)
    with pytest.raises(CopyError, match="shortcut.*app.py"):
        approve(project, copies, copy_id, "here")
    assert files(project) == before
