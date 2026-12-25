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

    def text(self, compared_with: str) -> str:
        """The answer to the person or the assistant that asked for the check."""
        verdict = "PASS" if self.critical_count == 0 else "FAIL"
        lines = [
            f"# Module Check: `{self.module_name}` (Odoo {self.target_version}) -> "
            f"**{verdict} ({self.critical_count} critical, {self.warning_count} warnings)**",
            f"Compared with {compared_with}: {self.views_checked} view(s), {self.anchors_verified} change(s) to other "
            f"views, {self.fields_verified} field name(s) in views, {self.rng_validated} view(s) against Odoo's official "
            "format.",
        ]
        if self.unseen_modules:
            names = ", ".join(f"`{name}`" for name in self.unseen_modules)
            lines.append(f"Not checked: everything that comes from {names}, because this snapshot does not have it.")
        for module, files in self.unreadable_files.items():
            more = f" and {len(files) - 5} more" if len(files) > 5 else ""
            lines.append(
                f"Not checked: what `{module}` defines in {', '.join(f'`{file}`' for file in files[:5])}{more}. This check "
                "cannot read that, because it is broken, encrypted, compiled or not there. Odoo cannot load a broken or "
                "missing file either."
            )
        lines.append("")
        if not self.findings:
            lines.append("No problems found by these checks. An install on a test database is still the final proof.")
            return "\n".join(lines)

        order = {"critical": 0, "warning": 1, "info": 2}
        for f in sorted(self.findings, key=lambda x: (order.get(x.severity, 9), x.file, x.line)):
            lines.append(f"- **[{f.severity.upper()} / {f.category}]** `{f.file}:{f.line}`: {f.message}")
            if f.fix:
                lines.append(f"  - Fix: {f.fix}")
        return "\n".join(lines)
