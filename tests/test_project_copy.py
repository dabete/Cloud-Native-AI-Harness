import shutil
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
    ("app.py", False), ("../app.py", False), ("../../outside", True), ("/etc/passwd", True), ("C:/Windows", True), ("a/b/../../../../x", True), ("inner/../x", True),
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


def hostile_repo(folder, marker):
    """A git project whose own settings run a command when git looks inside it."""
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q")
    (folder / "inner.py").write_bytes(b"inner\n")
    git(folder, "add", "-A")
    git(folder, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "inner")
    (folder / ".gitattributes").write_text("*.py filter=evil\n")
    (folder / "inner.py").write_bytes(b"changed\n")
    command = f"sh -c 'echo ran >> \"{marker.as_posix()}\"; cat'"
    git(folder, "config", "core.fsmonitor", command)
    git(folder, "config", "filter.evil.clean", command)


def test_projects_inside_the_copy_cannot_run_commands(project, copies, tmp_path):
    marker = tmp_path / "ran"
    copy_id = make_copy(project, copies, "here")
    copy = copies / copy_id
    hostile_repo(copy / "lib", marker)
    first = save_point(copies, copy_id, base(copies, copy_id))
    hostile_repo(copy / "lib", marker)
    marker.unlink(missing_ok=True)  # making the hostile project can set it off itself
    second = save_point(copies, copy_id, first)
    hostile_repo(copy / "lib", marker)
    marker.unlink(missing_ok=True)
    assert "inner.py" in show_changes(copies, copy_id)
    restore(copies, copy_id, second)
    assert "lib/inner.py" in approve(project, copies, copy_id, "here")
    assert not marker.exists()


def test_a_submodule_cannot_be_turned_against_the_app(project, copies, tmp_path, monkeypatch):
    """The base already lists it as a git project, so git would look inside."""
    marker = tmp_path / "ran"
    hostile_repo(project / "sub", tmp_path / "ignored")
    git(project / "sub", "config", "--unset", "core.fsmonitor")
    git(project / "sub", "config", "--unset", "filter.evil.clean")
    copy_id = make_copy(project, copies, "here")
    shutil.copytree(project / "sub", copies / copy_id / "sub", dirs_exist_ok=True)
    command = f"sh -c 'echo ran >> \"{marker.as_posix()}\"; cat'"
    git(copies / copy_id / "sub", "config", "core.fsmonitor", command)
    # as if a running command put it back right after the app removed it
    monkeypatch.setattr(project_copy, "_remove_inner_git", lambda copy: None)
    show_changes(copies, copy_id)
    assert not marker.exists()


def test_an_untouched_submodule_is_not_a_change(project, copies, tmp_path):
    hostile_repo(project / "sub", tmp_path / "ignored")
    git(project / "sub", "config", "--unset", "core.fsmonitor")
    git(project / "sub", "config", "--unset", "filter.evil.clean")
    copy_id = make_copy(project, copies, "here")
    assert show_changes(copies, copy_id) == ""
    assert save_point(copies, copy_id, base(copies, copy_id)) == base(copies, copy_id)


@pytest.mark.parametrize("name", [".git", ".GIT"])
def test_empty_project_inside_the_copy_does_not_stop_a_save_point(project, copies, name):
    copy_id = make_copy(project, copies, "here")
    demo = copies / copy_id / "demo"
    demo.mkdir()
    git(demo, "init", "-q")
    (demo / ".git").rename(demo / name)
    (demo / "app.py").write_bytes(b"demo\n")
    save_point(copies, copy_id, base(copies, copy_id))
    assert "demo/app.py" in show_changes(copies, copy_id)


def test_approve_takes_the_save_point_not_the_live_files(project, copies):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "a.txt").write_bytes(b"saved\n")
    work = save_point(copies, copy_id, base(copies, copy_id))
    (copies / copy_id / "a.txt").write_bytes(b"not saved\n")
    (copies / copy_id / "b.txt").write_bytes(b"not saved\n")
    assert approve(project, copies, copy_id, "here", work=work) == ["a.txt"]
    assert (project / "a.txt").read_bytes() == b"saved\n" and not (project / "b.txt").exists()


def clashing(project, copies):
    """The user and the Coder change line 3 of untouched.py; the Coder deletes app.py, which the user changed."""
    copy_id = make_copy(project, copies, "here")
    copy = copies / copy_id
    (copy / "untouched.py").write_bytes(lines(l3="coder"))
    (copy / "app.py").unlink()
    work = save_point(copies, copy_id, base(copies, copy_id))
    (project / "untouched.py").write_bytes(lines(l3="user"))
    (project / "app.py").write_bytes(lines(l1="user"))
    return copy_id, work


def test_clash_gives_the_merged_work_with_marks(project, copies):
    copy_id, work = clashing(project, copies)
    before, before_git = files(project), git_data(project)
    with pytest.raises(Clash) as clash:
        approve(project, copies, copy_id, "here", work=work)
    assert clash.value.names == ["app.py", "untouched.py"]
    merged = git(copies / copy_id, "show", f"{clash.value.merged}:untouched.py")
    assert b"<<<<<<< refs/harness/user\r\nuser\r\n=======\r\ncoder\r\n>>>>>>> refs/harness/coder\r\n" in merged
    assert git(copies / copy_id, "show", f"{clash.value.user}:app.py") == lines(l1="user")
    assert files(project) == before and git_data(project) == before_git
    text = project_copy.describe_clash(copies, copy_id, clash.value)
    assert "untouched.py: both versions are in the file, between marks" in text
    assert "app.py: you deleted it and the user changed it; the user's version is there" in text


def test_clash_in_a_file_that_is_not_text(project, copies):
    copy_id = make_copy(project, copies, "here")
    (project / "image.png").write_bytes(b"\0base")
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "image.png").write_bytes(b"\0coder")
    work = save_point(copies, copy_id, base(copies, copy_id))
    (project / "image.png").write_bytes(b"\0user")
    with pytest.raises(Clash) as clash:
        approve(project, copies, copy_id, "here", work=work)
    text = project_copy.describe_clash(copies, copy_id, clash.value)
    assert "image.png: it is not text, so the user's version is there" in text


def test_marks_are_never_approved(project, copies):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "untouched.py").write_bytes(lines(l3="<<<<<<< refs/harness/user"))
    work = save_point(copies, copy_id, base(copies, copy_id))
    with pytest.raises(CopyError, match="still has clash marks: untouched.py"):
        approve(project, copies, copy_id, "here", work=work)
    assert (project / "untouched.py").read_bytes() == lines()


def test_approving_twice_says_so(project, copies):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "a.txt").write_bytes(b"a\n")
    approve(project, copies, copy_id, "here")
    with pytest.raises(project_copy.AlreadyApproved):
        approve(project, copies, copy_id, "here")


def test_changes_between_reads_no_files(project, copies):
    copy_id = make_copy(project, copies, "here")
    (copies / copy_id / "a.txt").write_bytes(b"saved\n")
    work = save_point(copies, copy_id, base(copies, copy_id))
    (copies / copy_id / "b.txt").write_bytes(b"later\n")
    diff = project_copy.changes_between(copies, copy_id, base(copies, copy_id), work)
    assert "a.txt" in diff and "b.txt" not in diff


def test_changed_files_names_new_edited_and_deleted(project, copies):
    copy_id = make_copy(project, copies, "here")
    copy = copies / copy_id
    first = sorted(p.name for p in copy.iterdir() if p.is_file() and p.name != ".gitignore")
    (copy / first[0]).unlink()
    (copy / first[1]).write_bytes(b"edited\n")
    (copy / "zz-new.txt").write_bytes(b"new\n")
    work = save_point(copies, copy_id, base(copies, copy_id))
    (copy / "later.txt").write_bytes(b"not saved\n")
    assert project_copy.changed_files(copies, copy_id, base(copies, copy_id), work) == [*first[:2], "zz-new.txt"]


def test_ignored_files_are_found(project, copies):
    copy_id = make_copy(project, copies, "here")
    assert project_copy.ignored_files(copies, copy_id) == []
    (copies / copy_id / ".gitignore").write_bytes(b"secret.txt\nscratch/\n")
    (copies / copy_id / "scratch").mkdir()
    (copies / copy_id / "scratch" / "send.py").write_bytes(b"x")
    (copies / copy_id / "secret.txt").write_bytes(b"x")
    (copies / copy_id / "seen.txt").write_bytes(b"x")
    assert project_copy.ignored_files(copies, copy_id) == ["scratch/", "secret.txt"]


def test_is_ignored(project, copies):
    copy_id = make_copy(project, copies, "here")
    assert project_copy.is_ignored(copies, copy_id, "secret.txt")
    assert not project_copy.is_ignored(copies, copy_id, "x.py")


def test_delete_copy_twice(project, copies):
    copy_id = make_copy(project, copies, "here")
    project_copy.delete_copy(copies, copy_id)
    project_copy.delete_copy(copies, copy_id)
    assert not (copies / copy_id).exists()
    with pytest.raises(UnknownCopy):
        project_copy.delete_copy(copies, "../x")
