"""Runs the check of sent modules in a process of its own.

Nobody knows how long the code of somebody else keeps a check busy or how much memory it takes, and nothing stops
a thread. A process can be stopped. It writes the answer about every module as soon as it has it, so what was
finished until then is not lost.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.knowledge.loader import KnowledgeLoader
from sudoo.mcp.sent_modules import Checked, Finding, ModuleFindings, RefusedFiles, on_disk
from sudoo.mcp.upgrade_plan import UpgradeCheck

logger = logging.getLogger(__name__)

STOP_AFTER_S = 32.0
MEMORY = 256 * 1024 * 1024
# A module with more problems than this has one cause for many of them, and nobody reads the rest.
MAX_FINDINGS = 500
_MAX_TEXT = 2_000
_NO_MEMORY = 3  # the exit code


class TooMuch(Exception):
    """Not even one module was finished with the time and the memory that a check has."""


def check_apart(
    files: Mapping[str, str],
    db_to: Path | None,
    *,
    versions: tuple[str, str] | None = None,
    db_from: Path | None = None,
    only: Sequence[str] = (),
    first: str = "",
    lang: str = "en",
) -> Checked:
    """Check the modules in ``files``. With ``versions``, say what the step from the one to the other breaks.

    Raises RefusedFiles when the files cannot be checked, and TooMuch.
    """
    job = {
        "files": dict(files),
        "db_to": str(db_to) if db_to else None,
        "db_from": str(db_from) if db_from else None,
        "versions": versions,
        "only": list(only),
        "first": first,
        "lang": lang,
    }
    # What the process leaves on the disk when it is stopped goes with this folder.
    with tempfile.TemporaryDirectory(prefix="sudoo-check-") as tmp:
        try:
            done = subprocess.run(
                [sys.executable, "-m", "sudoo.mcp.check_process"],
                input=json.dumps(job).encode(),
                stdout=subprocess.PIPE,
                timeout=STOP_AFTER_S,
                env={**os.environ, "TMPDIR": tmp},
            )
            said, ended = done.stdout, done.returncode
        except subprocess.TimeoutExpired as exc:
            said, ended = exc.stdout or b"", None
    lines = [json.loads(line) for line in said.splitlines(keepends=True) if line.endswith(b"\n")]
    if lines and "refused" in lines[0]:
        raise RefusedFiles(lines[0]["refused"])
    modules = [ModuleFindings(**{**line, "findings": [Finding(**f) for f in line["findings"]]}) for line in lines[1:]]
    if ended:
        logger.error("The process that checks modules ended with %s", ended)
    if not modules and ended == 1:  # an error that nobody foresaw
        raise RuntimeError("The check failed. The log says why.")
    if not modules and ended != 0:
        raise TooMuch
    finished = {module.name for module in modules}
    return Checked(modules, [name for name in lines[0]["names"] if name not in finished])


def _answers(job: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """First the names of the modules to check, then the findings of one after the other."""
    db_to, db_from = (V4SnapshotDB(Path(job[key])) if job[key] else None for key in ("db_to", "db_from"))
    with on_disk(job["files"], job["only"], job["first"]) as sent:
        yield {"names": sent.names}
        step = None
        if job["versions"]:
            changes = KnowledgeLoader().load(*job["versions"])
            step = UpgradeCheck(changes, sent, db_from, db_to, job["lang"])
        for name in sent.names:
            if step:
                module = step.check(name)
            elif db_to:
                module = sent.check(name, db_to)
            shown = [
                replace(f, message=f.message[:_MAX_TEXT], fix=f.fix[:_MAX_TEXT]) for f in module.findings[:MAX_FINDINGS]
            ]
            yield asdict(replace(module, findings=shown))


def main() -> None:
    if sys.platform != "win32":
        import resource

        os.nice(10)  # the lookups of everybody else go first
        resource.setrlimit(resource.RLIMIT_DATA, (MEMORY, MEMORY))
    try:
        for answer in _answers(json.load(sys.stdin.buffer)):
            print(json.dumps(answer), flush=True)
    except RefusedFiles as exc:
        print(json.dumps({"refused": str(exc)}), flush=True)
    except MemoryError:
        sys.exit(_NO_MEMORY)


if __name__ == "__main__":
    main()
