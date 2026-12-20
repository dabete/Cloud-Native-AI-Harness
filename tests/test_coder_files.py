import subprocess

import pytest

from harness.coder_files import CoderFiles
from harness.project_copy import make_copy


@pytest.fixture
def copy(tmp_path):
    project, copies = tmp_path / "project", tmp_path / "copies"
    (project / "src").mkdir(parents=True)
    copies.mkdir()
    (project / "src/app.py").write_bytes(b"one\r\ntwo\r\nthree\r\n")
    (project / "notes.txt").write_bytes(b"Two things\r\n")
    (project / "photo.png").write_bytes(b"\x89PNG\x00\xff")
    for command in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "1"]):
        subprocess.run(["git", *command], cwd=project, check=True)
    return copies / make_copy(project, copies, "here")


@pytest.fixture
def tools(copy):
    return CoderFiles(copy.parent, copy.name)


def test_list_and_search(tools):
    assert tools.list_files().splitlines() == ["notes.txt", "photo.png", "src/app.py"]
    assert tools.list_files("src") == "src/app.py"
    assert tools.search("two").splitlines() == ["notes.txt:1: Two things", "src/app.py:2: two"]
    assert "No matches" in tools.search("absent")


def test_read_in_parts(tools, copy):
    assert tools.read_file("src/app.py") == "Lines 1-3 of 3\none\ntwo\nthree"
    (copy / "long.py").write_text("".join(f"line {n}\n" for n in range(1, 501)))
    first = tools.read_file("long.py")
    assert first.startswith("Lines 1-200 of 500\nline 1\n") and first.endswith("line 200")
    assert tools.read_file("long.py", 401).startswith("Lines 401-500 of 500\nline 401\n")
    (copy / "wide.py").write_text("x" * 50_000)
    assert len(tools.read_file("wide.py")) < 6_200


def test_edit_keeps_windows_line_endings(tools, copy):
    tools.edit_file("src/app.py", "one\ntwo", "1\n2\n2b")
    assert (copy / "src/app.py").read_bytes() == b"1\r\n2\r\n2b\r\nthree\r\n"


def test_edit_leaves_other_lines_of_a_mixed_file_alone(tools, copy):
    (copy / "mixed.py").write_bytes(b"a\nb\r\nc\nd\r\n")
    tools.edit_file("mixed.py", "c", "C")
    assert (copy / "mixed.py").read_bytes() == b"a\nb\r\nC\nd\r\n"


@pytest.mark.parametrize("old, message", [("absent", "not found"), ("t", "3 times"), ("", "empty")])
def test_unclear_edits_change_nothing(tools, copy, old, message):
    (copy / "t.py").write_bytes(b"t t t")
    with pytest.raises(ValueError, match=message):
        tools.edit_file("t.py", old, "x")
    assert (copy / "t.py").read_bytes() == b"t t t"


def test_write_and_delete(tools, copy):
    tools.write_file("new/deep.py", "a\nb\n")
    assert (copy / "new/deep.py").read_bytes() == b"a\r\nb\r\n"  # as the rest of the project
    (copy / "linux.sh").write_bytes(b"x\n")
    tools.write_file("linux.sh", "a\nb\n")
    assert (copy / "linux.sh").read_bytes() == b"a\nb\n"
    tools.delete_file("linux.sh")
    assert not (copy / "linux.sh").exists()


def test_files_that_are_not_text_are_refused(tools):
    for action in (lambda: tools.read_file("photo.png"), lambda: tools.edit_file("photo.png", "PNG", "x")):
        with pytest.raises(ValueError, match="not a text file"):
            action()


@pytest.mark.parametrize("name", ["../other.py", "/etc/passwd", ".git/config", "src/.GIT/hooks/x", "src/../.git/config"])
def test_paths_outside_are_refused(tools, name):
    for action in (lambda: tools.read_file(name), lambda: tools.write_file(name, "x"),
                   lambda: tools.delete_file(name), lambda: tools.edit_file(name, "a", "b")):
        with pytest.raises(ValueError, match="not allowed"):
            action()


def test_shortcuts_are_followed_before_checking(tools, copy, monkeypatch):
    # Windows needs special rights to create a real one
    real = type(copy).resolve
    monkeypatch.setattr(type(copy), "resolve",
                        lambda path, strict=False: copy.parent if path.name == "link" else real(path, strict))
    with pytest.raises(ValueError, match="not allowed"):
        tools.read_file("link")


def test_search_does_not_follow_shortcuts_to_other_folders(tools, copy, monkeypatch):
    real = type(copy).resolve
    monkeypatch.setattr(type(copy), "resolve", lambda path, strict=False: (
        copy.parent / "elsewhere/app.py" if path.name == "app.py" else real(path, strict)))
    assert tools.search("two") == "notes.txt:1: Two things"
