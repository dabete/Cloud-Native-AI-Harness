"""The Coder's file tools. They work only inside one copy, and never in its git data."""
import re
from pathlib import Path

from .project_copy import project_files

MAX_LINES = 200
MAX_CHARACTERS = 6_000
MAX_NAMES = 200
MAX_MATCHES = 50
MAX_MATCH_LENGTH = 200


def _text(path: Path) -> str:
    """The file's text with its line endings as they are."""
    data = path.read_bytes()
    try:
        if b"\0" in data:
            raise ValueError
        return data.decode("utf-8")
    except ValueError:
        raise ValueError(f"{path.name} is not a text file") from None


def _uses_windows_endings(text: str) -> bool:
    windows = text.count("\r\n")
    return windows > text.count("\n") - windows


def _with_endings(text: str, windows: bool) -> str:
    text = text.replace("\r\n", "\n")
    return text.replace("\n", "\r\n") if windows else text


class CoderFiles:
    """Each method returns text for the AI, or raises ValueError with a message for it."""

    def __init__(self, copies: Path, copy_id: str):
        self._copies, self._copy_id = copies, copy_id
        self._root = copies / copy_id

    def _path(self, name: str) -> Path:
        path = self._root / name
        root, real = self._root.resolve(), path.resolve()  # resolve follows shortcuts (symlinks)
        inside = real.is_relative_to(root)
        parts = [*Path(name).parts, *(real.relative_to(root).parts if inside else ())]
        if not inside or any(part.casefold() == ".git" for part in parts):
            raise ValueError(f"{name} is not allowed: use a path inside the project, outside .git")
        return path

    def _file(self, name: str) -> Path:
        path = self._path(name)
        if not path.is_file():
            raise ValueError(f"There is no file called {name}")
        return path

    def _names(self, folder: str) -> list[str]:
        place = self._path(folder).relative_to(self._root).as_posix()
        names = project_files(self._copies, self._copy_id)
        return names if place == "." else [n for n in names if n.startswith(place.rstrip("/") + "/")]

    def list_files(self, folder: str = ".") -> str:
        names = self._names(folder)
        lines = names[:MAX_NAMES]
        if len(names) > MAX_NAMES:
            lines.append(f"[{len(names) - MAX_NAMES} more files: list a folder to see fewer]")
        return "\n".join(lines) or f"No files in {folder}"

    def search(self, text: str, folder: str = ".") -> str:
        if not text:
            raise ValueError("The text to search for is empty")
        found = []
        for name in self._names(folder):
            path = self._root / name
            if path.is_symlink() or not path.is_file():
                continue
            try:
                lines = _text(self._path(name)).splitlines()  # a folder on the way can be a shortcut too
            except ValueError:
                continue
            for number, line in enumerate(lines, 1):
                if text.casefold() in line.casefold():
                    if len(found) == MAX_MATCHES:
                        return "\n".join([*found, "[More matches left out: search for something more exact]"])
                    found.append(f"{name}:{number}: {line.strip()[:MAX_MATCH_LENGTH]}")
        return "\n".join(found) or f"No matches for {text}"

    def read_file(self, name: str, start_line: int = 1) -> str:
        lines = _text(self._file(name)).replace("\r\n", "\n").removesuffix("\n").split("\n")
        if not 1 <= start_line <= len(lines):
            raise ValueError(f"{name} has {len(lines)} lines, so it cannot be read from line {start_line}")
        part, size = [], 0
        for line in lines[start_line - 1:start_line - 1 + MAX_LINES]:
            size += len(line) + 1
            if size > MAX_CHARACTERS:
                break
            part.append(line)
        if not part:  # one line longer than the limit
            part = [lines[start_line - 1][:MAX_CHARACTERS] + " [rest of this line left out]"]
        return "\n".join([f"Lines {start_line}-{start_line + len(part) - 1} of {len(lines)}", *part])

    def edit_file(self, name: str, old_text: str, new_text: str) -> str:
        if not old_text:
            raise ValueError("old_text is empty: give the exact text to replace")
        path = self._file(name)
        text = _text(path)
        # Searching the original text, not a converted one, leaves every other line's ending alone.
        pattern = r"\r?\n".join(re.escape(line) for line in old_text.replace("\r\n", "\n").split("\n"))
        count = len(re.findall(pattern, text))
        if count == 0:
            raise ValueError(f"old_text was not found in {name}. Read the file again and copy the text exactly")
        if count > 1:
            raise ValueError(f"old_text appears {count} times in {name}. Include more lines around it")
        new = _with_endings(new_text, _uses_windows_endings(text))
        path.write_bytes(re.sub(pattern, lambda match: new, text).encode("utf-8"))
        return f"Edited {name}"

    def write_file(self, name: str, content: str) -> str:
        path = self._path(name)
        if path.is_dir():
            raise ValueError(f"{name} is a folder")
        windows = _uses_windows_endings(_text(path)) if path.is_file() else self._project_uses_windows_endings()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_with_endings(content, windows).encode("utf-8"))
        return f"Wrote {name}"

    def delete_file(self, name: str) -> str:
        self._file(name).unlink()
        return f"Deleted {name}"

    def _project_uses_windows_endings(self) -> bool:
        votes = []
        for name in self._names("."):
            path = self._root / name
            if len(votes) == 50:
                break
            if path.is_file() and not path.is_symlink():
                try:
                    votes.append(_uses_windows_endings(_text(self._path(name))))
                except ValueError:
                    pass
        return sum(votes) * 2 > len(votes)
