"""Read which packages a Python project needs, keeping only what is safe to install with the internet on.

Settings in the project's own files can make uv run a package's code while installing it, so they are
never passed on as they are.
"""
import codecs
import json
import re
import shlex
import tomllib
from pathlib import Path

TEST_EXTRAS = ("dev", "test", "tests")
# a package name, then the end or the start of a version, extras, marker or address
REQUIREMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?=$|[\[ <>=!~;@])")


class SandboxError(Exception):
    """The message is shown to the user."""


def _read(path: Path) -> bytes | None:
    if path.is_symlink():
        raise SandboxError(f"{path.name} is a shortcut (symlink) to another file, so it was not read.")
    return path.read_bytes() if path.is_file() else None


def clean_package_list(copy: Path) -> tuple[dict[str, str], list[str]]:
    """The files to write (name -> text), and the uv commands that install from them."""
    text = _read(copy / "pyproject.toml")
    if text is not None:
        try:
            pyproject = tomllib.loads(text.decode("utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
            raise SandboxError(f"pyproject.toml could not be read: {error}") from None
        if "project" in pyproject:
            return _from_pyproject(pyproject, _read(copy / "uv.lock"))
    requirements = {path.name: _read(path) for path in sorted(copy.glob("requirements*.txt"))}
    requirements = {name: text for name, text in requirements.items() if text is not None}
    if not requirements:
        raise SandboxError("This project does not list its packages in pyproject.toml or requirements.txt, "
                           "so it cannot be set up.")
    return _from_requirements(requirements)


def _names(value, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
        raise SandboxError(f"pyproject.toml could not be read: {where} must be a list of package names.")
    return value


def _table(value, where: str) -> dict:
    if not isinstance(value, dict):
        raise SandboxError(f"pyproject.toml could not be read: {where} must be a table.")
    return value


def _group(groups: dict, name: str, inside: tuple = ()) -> list[str]:
    if name in inside or not isinstance(groups.get(name), list):
        raise SandboxError(f"pyproject.toml could not be read: the dependency group '{name}' is missing "
                           "or includes itself.")
    found = []
    for item in groups[name]:
        if isinstance(item, dict) and isinstance(item.get("include-group"), str):
            found += _group(groups, item["include-group"], (*inside, name))
        else:
            found += _names([item], f"the dependency group '{name}'")
    return found


def _from_pyproject(pyproject: dict, lock: bytes | None) -> tuple[dict[str, str], list[str]]:
    project = _table(pyproject["project"], "[project]")
    if {"dependencies", "optional-dependencies"} & set(project.get("dynamic", [])):
        raise SandboxError("This project works out its packages by running its own build code, "
                           "which is not supported.")
    uv = _table(_table(pyproject.get("tool", {}), "[tool]").get("uv", {}), "[tool.uv]")
    if lock is None and (uv.get("sources") or uv.get("index")):
        raise SandboxError("This project takes packages from special places ([tool.uv] sources or index), "
                           "so it needs a uv.lock file. Run 'uv lock' and commit the result.")

    extras = _table(project.get("optional-dependencies", {}), "optional-dependencies")
    lines = ["[project]", f"name = {json.dumps(str(project.get('name', 'project')))}", 'version = "0"']
    if "requires-python" in project:
        lines.append(f"requires-python = {json.dumps(str(project['requires-python']))}")
    lines.append(f"dependencies = {json.dumps(_names(project.get('dependencies', []), 'dependencies'))}")
    if extras:
        lines.append("[project.optional-dependencies]")
        lines += [f"{json.dumps(name)} = {json.dumps(_names(value, name))}" for name, value in extras.items()]
    groups = _table(pyproject.get("dependency-groups", {}), "[dependency-groups]")
    if "dev" in groups:
        lines += ["[dependency-groups]", f"dev = {json.dumps(_group(groups, 'dev'))}"]

    files = {"pyproject.toml": "\n".join(lines) + "\n"}
    command = "uv sync --no-config --no-build --no-install-project"
    if lock is not None:
        files["uv.lock"] = lock.decode("utf-8", errors="replace")
        command += " --frozen"
    command += "".join(f" --extra {shlex.quote(name)}" for name in extras if name in TEST_EXTRAS)
    return files, [command]


def _decode(name: str, text: bytes) -> str:
    utf16 = text.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))  # PowerShell's > writes this
    try:
        return text.decode("utf-16" if utf16 else "utf-8-sig")
    except UnicodeDecodeError:
        raise SandboxError(f"{name} could not be read as text.") from None


def _from_requirements(requirements: dict[str, bytes]) -> tuple[dict[str, str], list[str]]:
    kept = []
    for name, text in requirements.items():
        joined = re.sub(r"\\\r?\n", " ", _decode(name, text))
        for original in joined.splitlines():
            line = " ".join(re.sub(r"(^|\s)#.*", "", original).split())
            included = re.fullmatch(r"(?:-r|--requirement)[ =]?(?:\./)?(.+)", line)
            if not line or (included and included[1] in requirements):
                continue
            options = re.findall(r"(?:^| )-\S*", line)
            if not REQUIREMENT.match(line) or not all(o.startswith(" --hash=") for o in options):
                raise SandboxError(f"{name} has a line that is not a plain package name and version, "
                                   f"so nothing was installed: {original.strip()}")
            kept.append(line)
    return ({"requirements.txt": "\n".join(kept) + "\n"},
            ["uv venv --no-config /env/venv", "uv pip install --no-config --no-build -r requirements.txt"])
