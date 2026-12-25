"""Read and search a local copy of the Odoo source, never outside the folder of the version."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

SEARCH_TIMEOUT_S = 30
LINES_PER_FILE = 3
LINES_PER_READ = 200


def _checkouts(vdir: Path) -> list[Path]:
    """The folder of a version, and the checkouts in it that are links to another place (`18.0/odoo`)."""
    return [vdir, *sorted(p for p in vdir.iterdir() if p.is_symlink() and p.is_dir())]


def _inside(vdir: Path, relative: str) -> Path | None:
    """The path in the source folder, or None when it leads out of it."""
    path = vdir / relative.lstrip("/")
    real = path.resolve()
    return path if any(real.is_relative_to(checkout.resolve()) for checkout in _checkouts(vdir)) else None


def read_source(vdir: Path, version: str, path: str, start_line: int, end_line: int) -> str:
    target = _inside(vdir, path)
    if target is None:
        return "Error: Path escapes Odoo source root."
    if not target.is_file():
        return f"Error: File not found: {path} (in Odoo {version})"
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    first = max(1, int(start_line))
    if first > len(lines):
        return f"Error: `{path}` has only {len(lines)} lines."
    last = min(first + LINES_PER_READ - 1, max(first, int(end_line)), len(lines))
    numbered = "\n".join(f"{i}: {line}" for i, line in enumerate(lines[first - 1 : last], start=first))
    return f"# `{path}` (Odoo {version}, lines {first}-{last} of {len(lines)})\n```\n{numbered}\n```"


def search_source(vdir: Path, version: str, pattern: str, scope: str, file_glob: str, limit: int) -> str:
    if not pattern:
        return "Error: The search pattern is empty."
    root = _inside(vdir, scope)
    if root is None or not root.exists():
        return f"Error: Invalid scope '{scope}'. It must be a folder or file inside the Odoo {version} source."
    roots = [root] if scope else _checkouts(vdir)
    cap = min(max(limit, 1), 60)
    per_file = cap if root.is_file() else LINES_PER_FILE

    def run(literal: bool) -> subprocess.CompletedProcess[str]:
        # --no-config: options in the user's own ripgrep settings would change the answer.
        # One line more per file than is shown tells whether a file has more. "--" ends the options.
        # --engine=auto: an expression that only the second engine of ripgrep knows, such as `(?!_)`, works too.
        options = ["--no-config", "--engine=auto", "--line-number", "--with-filename", "--no-heading", "--color=never"]
        options += [f"--max-count={per_file + 1}", "--max-columns=300", "--max-columns-preview"]
        options += [f"--glob={file_glob}"] if file_glob else []
        options += ["--fixed-strings"] if literal else []
        # Without this option ripgrep looks at each line alone, and `_name.*\n.*_inherit` never matches.
        options += ["--multiline"] if "\\n" in pattern or "\n" in pattern else []
        return subprocess.run(
            ["rg", *options, "-e", pattern, "--", *map(str, roots)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=SEARCH_TIMEOUT_S,
        )

    where = f"in Odoo {version} (scope=`{scope or '/'}`{f', files `{file_glob}`' if file_glob else ''})"
    try:
        result, literal = run(literal=False), False
        refused = _reason(result.stderr) if "regex parse error" in result.stderr else ""
        if not result.stdout and set(pattern) & set(r"\^$*+?{}[]|()"):
            # `def action_confirm(` is no valid expression, and `self.create(vals)` is one that means something else.
            as_text = run(literal=True)
            if as_text.stdout or refused:
                result, literal = as_text, True
    except FileNotFoundError:
        return (
            "Error: Searching the source needs the program ripgrep (`rg`), which is not installed on this computer: "
            "https://github.com/BurntSushi/ripgrep#installation. "
            "`odoo_search` finds models, fields, methods and views by name without it."
        )
    except subprocess.TimeoutExpired:
        return (
            f"Error: The search did not finish in {SEARCH_TIMEOUT_S} seconds. "
            "Limit it with `scope` (such as 'odoo/addons/sale') or `file_glob` (such as '*.py')."
        )

    if not result.stdout:
        if result.returncode > 1:
            return "Error: The search could not be completed, so this does not mean that there is no match: " + _reason(
                result.stderr
            )
        if refused:
            return (
                f"Error: `{pattern}` is not a valid regular expression ({refused}), so it was not searched as one, and "
                f"this does not mean that there is no match. As plain text it does not occur {where}. Correct the "
                "expression, with a backslash in front of a character that stands for itself, such as `\\(`."
            )
        return f"No source matches for `{pattern}` {where}."
    return _format_hits(result.stdout, vdir, f"`{pattern}`{' as plain text' if literal else ''} {where}", cap, per_file)


def _reason(errors: str) -> str:
    """What ripgrep says is wrong. For a wrong expression that comes after the expression itself."""
    lines = [line.strip() for line in errors.splitlines() if line.strip()]
    return next(
        (line.removeprefix("error: ") for line in lines if line.startswith("error: ")), (lines or ["unknown"])[0]
    )


def _format_hits(output: str, vdir: Path, title: str, cap: int, per_file: int) -> str:
    by_file: dict[str, list[str]] = {}
    for line in output.splitlines():
        hit = line.removeprefix(f"{vdir}{os.sep}")
        by_file.setdefault(re.split(r":\d+:", hit, maxsplit=1)[0], []).append(hit)
    fuller = sum(len(hits) > per_file for hits in by_file.values())
    # Odoo Community first: Enterprise and the themes build on it.
    names = sorted(by_file, key=lambda name: (not name.startswith("odoo/"), name))
    hits = [hit[:220] for name in names for hit in by_file[name][:per_file]]
    notes = []
    if len(hits) > cap:
        notes.append(f"Only the first {cap} of {len(hits)} lines are shown.")
    if fuller:
        notes.append(f"{fuller} file(s) have more matches than the {per_file} lines per file that are listed here.")
    if notes:
        notes.append("Narrow it with `scope` (a folder, or one file) or `file_glob`.")
    shown = "\n".join(hits[:cap])
    return "\n".join([f"# Source Search {title}, {min(len(hits), cap)} line(s)", *notes, "```", shown, "```"])
