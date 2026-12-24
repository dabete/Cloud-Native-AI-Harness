"""Read which packages a Python project needs, keeping only what is safe to install with the internet on.

Settings in the project's own files can make uv run a package's code while installing it, so they are
never passed on as they are.
"""
import codecs
import hashlib
import json
import re
import shlex
import tomllib
from pathlib import Path
from typing import TypedDict

TEST_EXTRAS = ("dev", "test", "tests")
# [tool.uv] settings that change which packages are installed; a uv.lock already includes their effect
NEED_LOCK = ("sources", "index", "index-url", "extra-index-url", "find-links",
             "constraint-dependencies", "override-dependencies")
# a package name, then the end or the start of a version, extras, marker or address
REQUIREMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?=$|[\[ <>=!~;@])")


class Packages(TypedDict):
    entries: list[str]  # sorted: each requirement, "Python <version>" and "uv.lock <first 12 of its sha256>"
    digest: str  # changes whenever what would be installed changes


class SandboxError(Exception):
    """The message is shown to the user."""


class SandboxUnavailable(SandboxError):
    """The sandbox service itself is down or failing, so this says nothing about the project."""


class SandboxBusy(SandboxError):
    """Another command with a key is running. Nothing was started, so asking again later is safe."""


def _read(path: Path) -> bytes | None:
    if path.is_symlink():
        raise SandboxError(f"{path.name} is a shortcut (symlink) to another file, so it was not read.")
    return path.read_bytes() if path.is_file() else None


def _python_option(copy: Path) -> str:
    """The version in .python-version, as a uv option."""
    version = (_read(copy / ".python-version") or b"").decode("utf-8", errors="replace").strip()
    if version and not re.fullmatch(r"\d+(\.\d+){0,2}", version):
        raise SandboxError(f".python-version must hold a plain version such as 3.13, not: {version}")
    return f" --python {version}" if version else ""


def package_list(copy: Path) -> Packages:
    """What setup would install, in a form the user can compare."""
    files, commands = clean_package_list(copy)
    if "pyproject.toml" in files:
        project = tomllib.loads(files["pyproject.toml"])
        extras = project["project"].get("optional-dependencies", {})
        entries = [*project["project"]["dependencies"], *project.get("dependency-groups", {}).get("dev", []),
                   *(name for extra in TEST_EXTRAS for name in extras.get(extra, []))]
    else:
        entries = [line for line in files["requirements.txt"].splitlines() if line]

    version = re.search(r"--python (\S+)", commands[0])
    if version:
        entries.append(f"Python {version[1]}")
    if "uv.lock" in files:
        entries.append(f"uv.lock {hashlib.sha256(files['uv.lock'].encode()).hexdigest()[:12]}")
    digest = hashlib.sha256(json.dumps([files, commands], sort_keys=True).encode()).hexdigest()
    return {"entries": sorted(set(entries)), "digest": digest}


def clean_package_list(copy: Path, relock: bool = False) -> tuple[dict[str, str], list[str]]:
    """The files to write (name -> text), and the uv commands that install from them.
    relock: the list changed, so the lock file may not name every package and cannot be used exactly."""
    python = _python_option(copy)
    text = _read(copy / "pyproject.toml")
    if text is not None:
        try:
            pyproject = tomllib.loads(text.decode("utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
            raise SandboxError(f"pyproject.toml could not be read: {error}") from None
        if "project" in pyproject:
            return _from_pyproject(pyproject, _read(copy / "uv.lock"), python, relock)
    requirements = {path.name: _read(path) for path in sorted(copy.glob("requirements*.txt"))}
    requirements = {name: text for name, text in requirements.items() if text is not None}
    if not requirements:
        raise SandboxError("This project does not list its packages in pyproject.toml or requirements.txt, "
                           "so it cannot be set up.")
    return _from_requirements(requirements, python)


def _names(value, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
        raise SandboxError(f"pyproject.toml could not be read: {where} must be a list of package names.")
    return value


def _table(value, where: str) -> dict:
    if not isinstance(value, dict):
        raise SandboxError(f"pyproject.toml could not be read: {where} must be a table.")
    return value


def _group(groups: dict, name: str, seen: set, inside: tuple = ()) -> list[str]:
    if name in inside or not isinstance(groups.get(name), list):
        raise SandboxError(f"pyproject.toml could not be read: the dependency group '{name}' is missing "
                           "or includes itself.")
    if name in seen:  # or groups that include each other twice would double the list every time
        return []
    seen.add(name)
    found = []
    for item in groups[name]:
        if isinstance(item, dict) and isinstance(item.get("include-group"), str):
            found += _group(groups, item["include-group"], seen, (*inside, name))
        else:
            found += _names([item], f"the dependency group '{name}'")
    return found


def _from_pyproject(pyproject: dict, lock: bytes | None, python: str,
                    relock: bool = False) -> tuple[dict[str, str], list[str]]:
    project = _table(pyproject["project"], "[project]")
    if {"dependencies", "optional-dependencies"} & set(project.get("dynamic", [])):
        raise SandboxError("This project works out its packages by running its own build code, "
                           "which is not supported.")
    uv = _table(_table(pyproject.get("tool", {}), "[tool]").get("uv", {}), "[tool.uv]")
    special = [name for name in NEED_LOCK if uv.get(name)]
    if lock is None and special:
        raise SandboxError(f"This project has special package settings ([tool.uv] {', '.join(special)}), "
                           "so it needs a uv.lock file. Run 'uv lock' to make one.")
    if relock and lock is not None and special:
        # without --frozen, uv would look these packages up itself, ignoring the settings that were removed
        raise SandboxError(f"This project has special package settings ([tool.uv] {', '.join(special)}), "
                           "so new packages cannot be added here. Add them and run 'uv lock' yourself.")

    extras = _table(project.get("optional-dependencies", {}), "optional-dependencies")
    lines = ["[project]", f"name = {json.dumps(str(project.get('name', 'project')))}", 'version = "0"']
    if "requires-python" in project:
        lines.append(f"requires-python = {json.dumps(str(project['requires-python']))}")
    lines.append(f"dependencies = {json.dumps(_names(project.get('dependencies', []), 'dependencies'))}")
    if extras:
        lines.append("[project.optional-dependencies]")
        lines += [f"{json.dumps(name)} = {json.dumps(_names(value, name))}" for name, value in extras.items()]
    groups = _table(pyproject.get("dependency-groups", {}), "[dependency-groups]")
    dev = _group(groups, "dev", set()) if "dev" in groups else []
    dev += _names(uv.get("dev-dependencies", []), "dev-dependencies")  # the older way to write the dev group
    if dev:
        lines += ["[dependency-groups]", f"dev = {json.dumps(dev)}"]

    files = {"pyproject.toml": "\n".join(lines) + "\n"}
    command = "uv sync --no-config --no-build --no-install-project" + python
    if lock is not None:
        files["uv.lock"] = lock.decode("utf-8", errors="replace")
        command += "" if relock else " --frozen"

    command += "".join(f" --extra {shlex.quote(name)}" for name in extras if name in TEST_EXTRAS)
    return files, [command]


def _decode(name: str, text: bytes) -> str:
    utf16 = text.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))  # PowerShell's > writes this
    try:
        return text.decode("utf-16" if utf16 else "utf-8-sig")
    except UnicodeDecodeError:
        raise SandboxError(f"{name} could not be read as text.") from None


def _from_requirements(requirements: dict[str, bytes], python: str) -> tuple[dict[str, str], list[str]]:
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
            [f"uv venv --no-config{python} /env/venv", "uv pip install --no-config --no-build -r requirements.txt"])
