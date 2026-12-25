"""Checks modules that are sent as text, for callers whose files are not on this machine.

The caller sends the files of a repository by path. The modules in it are written to a temporary folder, side by
side as the module check expects them, and are gone again when the answer is ready. Findings name the paths that
were sent.
"""

from __future__ import annotations

import logging
import re
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.intelligence.v4_validator import check_custom_module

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
    findings: list[Finding] = field(default_factory=list)

    def count(self, severity: str) -> int:
        return sum(1 for f in self.findings if f.severity == severity)


def module_folders(paths: Iterable[str]) -> dict[str, str]:
    """Module name to its folder. A repository may keep its modules at the top or in folders such as addons/."""
    found: dict[str, str] = {}
    for path in sorted(paths, key=lambda p: (p.count("/"), p)):
        folder, _, name = path.rpartition("/")
        module = folder.rpartition("/")[2]
        inside_another = any(folder.startswith(f"{other}/") for other in found.values())
        if name == "__manifest__.py" and not inside_another and _MODULE_NAME.fullmatch(module):
            found.setdefault(module, folder)
    return found


def _refuse_what_cannot_be_written(files: Mapping[str, str]) -> None:
    if len(files) > MAX_FILES:
        raise RefusedFiles(f"{len(files)} files are too many. The limit is {MAX_FILES}.")
    if sum(map(len, files.values())) > MAX_CHARS:
        raise RefusedFiles(f"The files are too large. Together they may have {MAX_CHARS} characters.")
    for path in files:
        if "\\" in path or "\0" in path or {"", ".", ".."} & set(path.split("/")):
            raise RefusedFiles(f"{path[:200]!r} is not a path inside a repository.")


@contextmanager
def _on_disk(files: Mapping[str, str], folders: Mapping[str, str]) -> Iterator[Path]:
    _refuse_what_cannot_be_written(files)
    with tempfile.TemporaryDirectory(prefix="sudoo-modules-") as tmp:
        root = Path(tmp).resolve()
        for path, text in files.items():
            home = next(((name, folder) for name, folder in folders.items() if path.startswith(f"{folder}/")), None)
            if home is None:
                continue
            target = root / home[0] / path[len(home[1]) + 1 :]
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8", errors="replace")
            except OSError as exc:
                raise RefusedFiles(f"{path[:200]!r} cannot be written: {exc.strerror}.") from exc
        yield root


def check_sent_modules(
    files: Mapping[str, str],
    db: V4SnapshotDB,
    *,
    from_version: str | None = None,
    only: list[str] | None = None,
) -> list[ModuleFindings]:
    """Check the modules in ``files`` against one Odoo version. ``only`` names the ones to report on.

    The others still count, because a module may build on another one of the same repository.
    """
    folders = module_folders(files)
    unknown = [name for name in only or [] if name not in folders]
    if unknown:
        there = ", ".join(sorted(folders)) or "none"
        raise RefusedFiles(f"There is no module {', '.join(unknown)} in these files. Modules here: {there}.")
    with _on_disk(files, folders) as root:
        return [
            _check(root / name, folder, db, from_version)
            for name, folder in sorted(folders.items())
            if not only or name in only
        ]


def _check(module: Path, folder: str, db: V4SnapshotDB, from_version: str | None) -> ModuleFindings:
    try:
        report = check_custom_module(module, db, from_version=from_version)
    except Exception:  # code that nobody foresaw must not take the answer about the other modules along
        logger.exception("The check of a sent module failed")
        unread = "This module could not be checked, so nothing is known about it."
        return ModuleFindings(
            module.name, folder, [Finding("warning", "check", f"{folder}/__manifest__.py", 1, unread)]
        )
    here = f"{module.parent}/"
    order = {"critical": 0, "warning": 1}
    found = [
        Finding(f.severity, f.category, f"{folder}/{f.file}", f.line, f.message.replace(here, ""), f.fix)
        for f in report.findings
    ]
    return ModuleFindings(
        module.name, folder, sorted(found, key=lambda f: (order.get(f.severity, 2), f.path, f.line, f.message))
    )
