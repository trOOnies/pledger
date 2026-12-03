"""history.py: the changes made to the data files while pledger runs, to undo the last ones."""

from __future__ import annotations

import datetime as dt
import hashlib
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from pledger.web.store.common import _atomic_write

HISTORY_SIZE = 20  # the changes kept to undo, the newest


def _digest(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()


def read_files(paths: dict[str, Path]) -> dict[str, bytes | None]:
    """The bytes of each of these files, by name: None for a missing one."""
    return {name: path.read_bytes() if path.is_file() else None for name, path in paths.items()}


@dataclass
class Change:
    """
    A change of the data files, by a request: `what` it was, and of each file it changed (by its
    name in an export, e.g. movements/ledger.csv) its bytes `before` and a digest of them `after`.
    """

    id: int
    when: dt.datetime
    what: str
    paths: dict[str, Path]
    before: dict[str, bytes | None]
    after: dict[str, str | None] = field(default_factory=dict)

    @property
    def files(self) -> list[str]:
        return sorted(self.before)


class History:
    """
    The last changes of the data files (HISTORY_SIZE of them), in memory: each request that changes
    data is recorded (see app.one_change_at_a_time), and the newest can be undone, one at a time.
    """

    def __init__(self, size: int = HISTORY_SIZE):
        self.changes: deque[Change] = deque(maxlen=size)
        self._next_id = 1

    def record(self, what: str, paths: dict[str, Path], before: dict[str, bytes | None]) -> Change | None:
        """
        Record what a request changed, from the bytes of the files `before` it: only the files
        whose bytes differ now. None if it changed nothing.
        """
        after = read_files(paths)
        changed = [name for name in paths if after.get(name) != before.get(name)]
        if not changed:
            return None
        change = Change(
            self._next_id, dt.datetime.now().replace(microsecond=0), what,
            {name: paths[name] for name in changed},
            {name: before.get(name) for name in changed},
            {name: _digest(after[name]) for name in changed},
        )
        self._next_id += 1
        self.changes.append(change)
        return change

    @property
    def last(self) -> Change | None:
        return self.changes[-1] if self.changes else None

    def undo(self, change_id: int | None = None) -> Change:
        """
        Put the files of the newest change (the one of this id, which must be it) back as they
        were before it, if they still are as it left them: else nothing is done (ValueError).
        """
        change = self.last
        if change is None:
            raise ValueError("Nothing to undo")
        if change_id is not None and change_id != change.id:
            raise ValueError("Only the last change can be undone: reload the page to see it")
        moved = [name for name, path in change.paths.items() if _digest(path.read_bytes() if path.is_file() else None) != change.after[name]]
        if moved:
            raise ValueError(f"Can't undo it: {', '.join(moved)} changed since. Undo it by hand, or import a backup")
        for name, path in change.paths.items():
            data = change.before[name]
            if data is None:
                path.unlink(missing_ok=True)
            else:
                _atomic_write(path, data)
        self.changes.pop()
        return change


def describe(method: str, path: str) -> str:
    """What a request did, in a word or two, from its route, e.g. 'Deleted (movements)'."""
    parts = [p for p in path.strip("/").split("/") if p]
    if parts and parts[0] == "api":
        parts = parts[1:]
    action = {"delete": "Deleted", "edit": "Edited", "stop": "Stopped", "import": "Imported"}.get(parts[-1] if parts else "")
    if action is None:
        action = {"DELETE": "Deleted", "PUT": "Edited"}.get(method, "Saved")
    words = [p for p in parts if not p.isdigit() and p not in {"delete", "edit", "stop", "import", "form"}]
    return f"{action} ({' '.join(words).replace('-', ' ')})" if words else action
