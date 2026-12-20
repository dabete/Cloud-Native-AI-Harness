import tomllib

import pytest

from harness.python_project import SandboxError, clean_package_list

PYPROJECT = """
[project]
name = "shop"
dynamic = ["version"]
requires-python = ">=3.12"
dependencies = ["idna>=3"]
[project.optional-dependencies]
test = ["six"]
docs = ["sphinx"]
[dependency-groups]
dev = ["pytest", {include-group = "lint"}]
lint = ["ruff"]
[build-system]
requires = ["hatchling"]
[tool.uv]
no-binary-package = ["idna"]
"""
SYNC = "uv sync --no-config --no-build --no-install-project"


def write(folder, **files):
    for name, text in files.items():
        (folder / name.replace("__", ".")).write_bytes(text if isinstance(text, bytes) else text.encode())


def test_pyproject_keeps_only_names_and_versions(tmp_path):
    write(tmp_path, pyproject__toml=PYPROJECT, requirements__txt="ignored")
    files, commands = clean_package_list(tmp_path)
    assert tomllib.loads(files["pyproject.toml"]) == {
        "project": {"name": "shop", "version": "0", "requires-python": ">=3.12", "dependencies": ["idna>=3"],
                    "optional-dependencies": {"test": ["six"], "docs": ["sphinx"]}},
        "dependency-groups": {"dev": ["pytest", "ruff"]},
    }
    assert list(files) == ["pyproject.toml"]
    assert commands == [f"{SYNC} --extra test"]


def test_lock_file_is_passed_on_and_used_exactly(tmp_path):
    write(tmp_path, pyproject__toml=PYPROJECT, uv__lock="version = 1\n")
    files, commands = clean_package_list(tmp_path)
    assert files["uv.lock"] == "version = 1\n"
    assert commands == [f"{SYNC} --frozen --extra test"]


def test_requirements_files_are_joined(tmp_path):
    write(tmp_path,
          pyproject__toml="[tool.ruff]\n",
          requirements__txt=b"\xef\xbb\xbf# web\r\nidna==3.22 \\\r\n    --hash=sha256:ab\r\n\r\nsix  # small\r\n")
    (tmp_path / "requirements-dev.txt").write_bytes("-r requirements.txt\r\npytest\r\n".encode("utf-16"))
    files, commands = clean_package_list(tmp_path)
    assert sorted(files["requirements.txt"].splitlines()) == ["idna==3.22 --hash=sha256:ab", "pytest", "six"]
    assert commands == ["uv venv --no-config /env/venv",
                        "uv pip install --no-config --no-build -r requirements.txt"]


@pytest.mark.parametrize("line", [
    "-e .", "  --editable=.", "--no-binary :all:", "--index-url https://example.com", "-r other.txt",
    "idna --no-binary idna", "idna --config-settings=x=y", "./local", "git+https://example.com/x.git",
])
def test_other_requirement_lines_are_refused_by_name(tmp_path, line):
    write(tmp_path, requirements__txt=f"six\n{line}\n")
    with pytest.raises(SandboxError) as error:
        clean_package_list(tmp_path)
    assert line.strip() in str(error.value)


@pytest.mark.parametrize("files, message", [
    ({}, "pyproject.toml or requirements.txt"),
    ({"pyproject__toml": "[project"}, "pyproject.toml could not be read"),
    ({"pyproject__toml": '[project]\nname="a"\ndynamic=["dependencies"]'}, "build code"),
    ({"pyproject__toml": '[project]\nname="a"\n[tool.uv.sources]\nb={path="b"}'}, "uv.lock"),
    ({"pyproject__toml": '[project]\nname="a"\n[tool.uv]\nconstraint-dependencies=["b<2"]'}, "uv.lock"),
    ({"pyproject__toml": '[project]\nname="a"\n[tool.uv]\noverride-dependencies=["b<2"]'}, "uv.lock"),
    ({"pyproject__toml": '[project]\nname="a"\n[tool.uv]\nindex-url="https://example.com"'}, "uv.lock"),
    ({"pyproject__toml": '[project]\nname="a"\n[[tool.uv.index]]\nurl="https://example.com"'}, "uv.lock"),
])
def test_unusable_projects_are_refused(tmp_path, files, message):
    write(tmp_path, **files)
    with pytest.raises(SandboxError, match=message):
        clean_package_list(tmp_path)


@pytest.mark.parametrize("name", ["pyproject.toml", "uv.lock", "requirements.txt"])
def test_shortcuts_are_refused(tmp_path, monkeypatch, name):
    write(tmp_path, requirements__txt="six")
    if name != "requirements.txt":
        write(tmp_path, pyproject__toml=PYPROJECT, uv__lock="version = 1\n")
    # Windows needs special rights to create a real one
    monkeypatch.setattr("pathlib.Path.is_symlink", lambda path: path.name == name)
    with pytest.raises(SandboxError, match="shortcut"):
        clean_package_list(tmp_path)


def test_older_uv_dev_packages_are_kept(tmp_path):
    write(tmp_path, pyproject__toml='[project]\nname = "a"\n[tool.uv]\ndev-dependencies = ["pytest"]\n')
    files, _ = clean_package_list(tmp_path)
    assert tomllib.loads(files["pyproject.toml"])["dependency-groups"] == {"dev": ["pytest"]}


@pytest.mark.parametrize("files, command", [
    ({"pyproject__toml": '[project]\nname = "a"\n'}, f"{SYNC} --python 3.11"),
    ({"requirements__txt": "six"}, "uv venv --no-config --python 3.11 /env/venv"),
])
def test_chosen_python_version_is_used(tmp_path, files, command):
    write(tmp_path, **files)
    (tmp_path / ".python-version").write_bytes(b"3.11\r\n")
    assert clean_package_list(tmp_path)[1][0] == command


def test_unusual_python_version_is_refused(tmp_path):
    write(tmp_path, requirements__txt="six")
    (tmp_path / ".python-version").write_text("/project/evil")
    with pytest.raises(SandboxError, match="/project/evil"):
        clean_package_list(tmp_path)


def test_each_group_is_included_once(tmp_path):
    """Groups that each include the one before twice would otherwise double the list every time."""
    groups = ['g0 = ["ruff"]'] + [f'g{n} = [{{include-group = "g{n - 1}"}}, {{include-group = "g{n - 1}"}}]'
                                  for n in range(1, 11)]
    write(tmp_path, pyproject__toml='[project]\nname = "a"\n[dependency-groups]\n' + "\n".join(groups)
          + '\ndev = [{include-group = "g10"}]\n')
    files, _ = clean_package_list(tmp_path)
    assert tomllib.loads(files["pyproject.toml"])["dependency-groups"] == {"dev": ["ruff"]}


def test_group_that_includes_itself_is_refused(tmp_path):
    write(tmp_path, pyproject__toml='[project]\nname = "a"\n[dependency-groups]\n'
                                    'dev = [{include-group = "b"}]\nb = [{include-group = "dev"}]\n')
    with pytest.raises(SandboxError, match="includes itself"):
        clean_package_list(tmp_path)


def test_package_list_names_every_change(tmp_path):
    import hashlib
    from harness.python_project import package_list
    write(tmp_path, pyproject__toml=PYPROJECT.replace('"six"', '"pytest"'), uv__lock="version = 1\n")
    (tmp_path / ".python-version").write_text("3.12\n")

    found = package_list(tmp_path)
    lock = hashlib.sha256(b"version = 1\n").hexdigest()[:12]
    assert found["entries"] == ["Python 3.12", "idna>=3", "pytest", "ruff", f"uv.lock {lock}"]
    write(tmp_path, uv__lock="version = 2\n")
    changed = package_list(tmp_path)
    assert changed["entries"] != found["entries"] and changed["digest"] != found["digest"]


def test_package_list_of_requirements(tmp_path):
    from harness.python_project import package_list
    write(tmp_path, requirements__txt="six\n# note\nidna==3.4\n")
    assert package_list(tmp_path)["entries"] == ["idna==3.4", "six"]


def test_relock_drops_frozen(tmp_path):
    write(tmp_path, pyproject__toml=PYPROJECT, uv__lock="version = 1\n")
    assert "--frozen" in clean_package_list(tmp_path)[1][0]
    assert "--frozen" not in clean_package_list(tmp_path, relock=True)[1][0]


def test_relock_refuses_special_settings(tmp_path):
    write(tmp_path, pyproject__toml=PYPROJECT + 'sources = {idna = {path = "x"}}\n', uv__lock="version = 1\n")
    clean_package_list(tmp_path)
    with pytest.raises(SandboxError, match="run 'uv lock' yourself"):
        clean_package_list(tmp_path, relock=True)
