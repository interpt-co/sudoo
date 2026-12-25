"""The result of a module check: what was found and what was really tested."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CheckFinding:
    severity: str  # critical | warning | info
    category: str  # manifest | python | view | xpath | rng | security | owl_js | migration
    file: str
    line: int
    message: str
    fix: str = ""


@dataclass
class ModuleCheckReport:
    module_name: str
    target_version: str
    # Dependencies that the check could not read: what comes from them was not tested.
    unseen_modules: list[str] = field(default_factory=list)
    # Files that the check could not read, by module: what they define was not tested either.
    unreadable_files: dict[str, list[str]] = field(default_factory=dict)
    findings: list[CheckFinding] = field(default_factory=list)
    views_checked: int = 0
    anchors_verified: int = 0
    fields_verified: int = 0
    rng_validated: int = 0

    def add(self, severity: str, category: str, file: str, line: int | None, message: str, fix: str = "") -> None:
        self.findings.append(CheckFinding(severity, category, file, line or 1, message, fix))

    def count(self, severity: str) -> int:
        return sum(1 for f in self.findings if f.severity == severity)

    @property
    def critical_count(self) -> int:
        return self.count("critical")

    @property
    def warning_count(self) -> int:
        return self.count("warning")
