"""Checks modules that are sent as text, for callers whose files are not on this machine.

The caller sends the files of a repository by path. The modules in it are written to a temporary folder, side by
side as the module check expects them, and are gone again when the answer is ready. Findings name the paths that
were sent.
"""

from __future__ import annotations

import logging
import re
import tempfile
from collections.abc import Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from sudoo.intelligence.module_source import ModuleSource
from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.intelligence.v4_validator import check_custom_module
from sudoo.knowledge.loader import KnowledgeLoader
from sudoo.knowledge.old_forms import find_old_forms, line_list

logger = logging.getLogger(__name__)

MAX_FILES = 8_000
MAX_CHARS = 8_000_000
_MODULE_NAME = re.compile(r"[A-Za-z0-9_]{1,100}")


class RefusedFiles(ValueError):
    """The files cannot be checked. The text says why."""


@dataclass(frozen=True)
class Finding:
    severity: str  # critical | warning | info
    category: str
    path: str
    line: int
    message: str
    fix: str = ""

    @property
    def where(self) -> str:
        return f"{self.path}:{self.line}"


@dataclass
class ModuleFindings:
    name: str
    folder: str
    files: int = 0  # how many were read
    findings: list[Finding] = field(default_factory=list)
    # What could not be read, by path: encrypted, broken or not there. The folder of the module stands for all of it.
    unread: list[str] = field(default_factory=list)
    unseen: list[str] = field(default_factory=list)  # modules it builds on that are neither here nor in the data

    def count(self, severity: str) -> int:
        return sum(1 for f in self.findings if f.severity == severity)


@dataclass
class Checked:
    """The answer about the modules of one request."""

    modules: list[ModuleFindings]
    not_checked: list[str]  # there was no time for these


def module_folders(paths: Iterable[str]) -> dict[str, str]:
    """Module name to its folder. A repository may keep its modules at the top or in folders such as addons/."""
    found: dict[str, str] = {}
    homes: set[str] = set()
    manifests = (path for path in paths if path.endswith("/__manifest__.py"))
    for path in sorted(manifests, key=lambda p: (p.count("/"), p)):
        folder = path.removesuffix("/__manifest__.py")
        module = folder.rpartition("/")[2]
        if _MODULE_NAME.fullmatch(module) and module not in found and _home(folder, homes) is None:
            found[module] = folder
            homes.add(folder)
    return found


def _home(path: str, homes: Collection[str]) -> str | None:
    """The folder out of `homes` that a path is in."""
    parts = path.split("/")[:-1]
    return next((home for end in range(1, len(parts) + 1) if (home := "/".join(parts[:end])) in homes), None)


def _refuse_what_cannot_be_written(files: Mapping[str, str]) -> None:
    if len(files) > MAX_FILES:
        raise RefusedFiles(f"{len(files)} files are too many. The limit is {MAX_FILES}.")
    if sum(map(len, files.values())) > MAX_CHARS:
        raise RefusedFiles(f"The files are too large. Together they may have {MAX_CHARS} characters.")
    for path in files:
        if len(path) > 1000 or "\\" in path or "\0" in path or {"", ".", ".."} & set(path.split("/")):
            raise RefusedFiles(f"{path[:200]!r} is not a path inside a repository.")


class SentModules:
    """The modules of one request, written to a folder of their own."""

    def __init__(self, root: Path, files: Mapping[str, str], only: Collection[str] = ()) -> None:
        """`only` names the modules to check. The others still count, because a module may build on another one of
        the same repository."""
        _refuse_what_cannot_be_written(files)
        self.root = root
        self.folders = module_folders(files)
        unknown = [name for name in only if name not in self.folders]
        if unknown:
            there = ", ".join(sorted(self.folders)) or "none"
            raise RefusedFiles(f"There is no module {', '.join(unknown)} in these files. Modules here: {there}.")
        self.files: dict[str, dict[str, str]] = {name: {} for name in self.folders}
        names = {folder: name for name, folder in self.folders.items()}
        for path, text in files.items():
            home = _home(path, names)
            if home is not None:
                self.files[names[home]][path] = text
                self._write(path, root / names[home] / path[len(home) + 1 :], text)
        # The small ones go first: when the time is over, as many modules as possible have their answer.
        self.names = sorted(only or self.folders, key=lambda name: (sum(map(len, self.files[name].values())), name))

    @staticmethod
    def _write(path: str, target: Path, text: str) -> None:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", errors="replace")
        except OSError as exc:
            raise RefusedFiles(f"{path[:200]!r} cannot be written: {exc.strerror}.") from exc

    def check(self, name: str, db: V4SnapshotDB) -> ModuleFindings:
        """Check one module against one Odoo version."""
        folder = self.folders[name]
        checked = ModuleFindings(name, folder, len(self.files[name]))
        try:
            module = ModuleSource(self.root / name)
            report = check_custom_module(module.path, db)
        except Exception:  # code that nobody foresaw must not take the answer about the other modules along
            logger.exception("The check of a sent module failed")
            checked.unread = [folder]
            return checked
        unread = report.unreadable_files.get(name, [])
        checked.unread = [f"{folder}/{rel}" for rel in (["__manifest__.py"] if module.manifest_error else []) + unread]
        checked.files -= len(self.files[name].keys() & checked.unread)
        checked.unseen = report.unseen_modules
        here = f"{self.root}/"
        order = {"critical": 0, "warning": 1}
        found = [
            Finding(f.severity, f.category, f"{folder}/{f.file}", f.line, f.message.replace(here, ""), f.fix)
            for f in report.findings
        ]
        checked.findings = sorted(found, key=lambda f: (order.get(f.severity, 2), f.path, f.line, f.message))
        return checked

    def check_step(self, name: str, db_from: V4SnapshotDB, db: V4SnapshotDB) -> ModuleFindings:
        """What the step to a newer version breaks: the problems that the module does not have today."""

        def key(f: Finding) -> tuple[str, int, str, str]:
            return f.path, f.line, f.category, re.sub(r"\d\d\.0\+?", "", f.message)

        checked = self.check(name, db)
        if checked.findings:
            today = {key(f) for f in self.check(name, db_from).findings}
            checked.findings = [f for f in checked.findings if f.severity != "info" and key(f) not in today]
        checked.findings += self._to_look_at(name, db_from.version, db.version)
        return checked

    def _to_look_at(self, name: str, old: str, new: str) -> Iterator[Finding]:
        """Places that can be the old form of a known change, and right code as well."""
        folder = self.folders[name]
        files = {path[len(folder) + 1 :]: text for path, text in self.files[name].items()}
        for change, places in find_old_forms(files, KnowledgeLoader().load(old, new).gotchas):
            for place in places:
                if not place.certain:
                    lines = f" (line {line_list(place.lines)})" if place.lines[1:] else ""
                    text = f"This can be old or right code, so look at it{lines}. {change.description}"
                    yield Finding(
                        "warning", "upgrade", f"{folder}/{place.path}", place.lines[0], text, change.migration
                    )


@contextmanager
def on_disk(files: Mapping[str, str], only: Collection[str] = ()) -> Iterator[SentModules]:
    """Write the modules in ``files`` to a folder that is gone at the end. Raises RefusedFiles."""
    with tempfile.TemporaryDirectory(prefix="sudoo-modules-") as tmp:
        yield SentModules(Path(tmp).resolve(), files, only)
