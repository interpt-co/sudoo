"""What a newer Odoo version would break, as a plan of steps.

With the files of the modules, the plan names only what was found in them, with the real file and line: what the
module check refuses in the new version and accepted in the old one, and the known changes whose old form still
stands in the code. Without files it is the list of known changes between the two versions, and says that no code
was read.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.knowledge.loader import VersionChanges, ViewChange
from sudoo.knowledge.playbooks import _ver_num, get_matching_gotchas
from sudoo.mcp.sent_modules import Finding, ModuleFindings, check_sent_modules, module_folders
from sudoo.mcp.upgrade_texts import text

MAX_LOCATIONS = 20
MAX_ITEMS = 100
_ORDER = {"critical": 0, "warning": 1, "info": 2}
_READ = (".py", ".xml", ".csv", ".js")
_COMMENT_LINE = {"py": ("#",), "js": ("//", "/*", "*")}
_XML_COMMENT = re.compile(r"<!--.*?-->", re.S)
# A model name as code, records and access files write it: in quotes, or alone between two tags.
_MODEL_NAME = re.compile(r"""["'>]([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+)["'<]""")


@dataclass(frozen=True)
class KnownChange:
    severity: str
    title: str
    detail: str
    code: tuple[str, ...]  # how the old form is written in a file
    where: tuple[str, ...]  # the part of Odoo that changed
    field_of: tuple[str, ...] = ()  # the models that lost the field, when `code` is the name of a field


def known_changes(changes: VersionChanges, lang: str) -> list[KnownChange]:
    """The curated changes between two versions. What two sources tell about the same code is listed once."""
    to = changes.to_version
    listed = [
        *_field_changes(changes, lang),
        *(_view_change(vc, to, lang) for vc in changes.view_changes),
        *(
            KnownChange(
                "info" if rule.severity == "tip" else rule.severity,
                f"[{rule.min_version}] {rule.title}",
                f"{rule.summary} Instead: {rule.right}" if rule.right and "\n" not in rule.right else rule.summary,
                rule.code,
                where=rule.models,
            )
            for rule in get_matching_gotchas(to, topics=["migrations"], limit=100)
            if _ver_num(rule.min_version) > _ver_num(changes.from_version)
        ),
        *(
            KnownChange(
                g.severity,
                f"[{g.since or to}] {g.area}",
                f"{g.description} {g.migration}",
                tuple(g.code),
                where=tuple(g.models),
            )
            for g in changes.gotchas
        ),
    ]
    out: list[KnownChange] = []
    told: set[str] = set()
    for change in listed:
        code = tuple(form for form in change.code if form not in told)
        if code:
            out.append(replace(change, code=code))
            told.update(code)
    return sorted(out, key=lambda change: _ORDER.get(change.severity, 2))


def _view_change(vc: ViewChange, to: str, lang: str) -> KnownChange:
    old = vc.old or vc.attribute
    detail = vc.note if lang == "en" else ""
    return KnownChange(
        "warning",
        text(lang, "view_change", old=old, new=vc.new or text(lang, "removed")),
        detail or text(lang, "view_detail" if vc.new else "view_gone", old=old, new=vc.new, to=to),
        tuple(vc.code),
        where=(text(lang, "views", to=to),),
    )


def _field_changes(changes: VersionChanges, lang: str) -> list[KnownChange]:
    """One change per field name, also when several models lose the same one."""
    models: dict[tuple[str, str], list[str]] = {}
    notes: dict[tuple[str, str], str] = {}
    for old, new, model, note in [
        *((r.old, r.new, r.model, r.note) for r in changes.field_renames),
        *((r.field, "", r.model, r.note) for r in changes.field_removals),
    ]:
        if not new and any(name == old and model in having for (name, _), having in models.items()):
            continue  # a renamed field is gone too
        models.setdefault((old, new), []).append(model)
        notes.setdefault((old, new), note)
    out = []
    for (old, new), having in models.items():
        names = ", ".join(f"`{m}`" for m in having)
        detail = text(lang, "renamed" if new else "field_gone", old=old, new=new, model=names, to=changes.to_version)
        if lang == "en" and notes[old, new]:
            detail += f" {notes[old, new].rstrip('.')}."
        gone = f"{old} ({text(lang, 'gone_in', to=changes.to_version)})"
        out.append(
            KnownChange(
                "critical",
                f"{', '.join(having)}: {f'{old} -> {new}' if new else gone}",
                detail,
                (old,),
                where=tuple(text(lang, "core_model", model=m) for m in having),
                field_of=tuple(having),
            )
        )
    return out


def _is_view_form(code: str) -> bool:
    """A tag, an XPath or an attribute. In other files the same letters mean something else."""
    return code.startswith(("<", "//")) or code.endswith("=")


def _whole(code: str) -> str:
    """A pattern for an old form as a whole word. One that ends with "_" is only the start of a name."""
    before = r"(?<![\w-])" if re.match(r"\w", code) else ""
    after = r"(?!\w)" if code[-1].isalnum() else ""
    if re.fullmatch(r"\w+(\.\w+)+", code):
        after = r"(?!\w|\.\w)"  # `sale.order` is another model than `sale.order.line`
    return before + re.escape(code) + after


def _finder(codes: Iterable[str]) -> re.Pattern[str] | None:
    parts = [_whole(code) for code in sorted(codes, key=len, reverse=True)]
    return re.compile("|".join(parts)) if parts else None


def _find(files: Mapping[str, str], codes: set[str]) -> dict[str, list[tuple[str, int]]]:
    """Where each old form stands, by path and line. Comments and migration scripts may name it."""
    anywhere = _finder(c for c in codes if not _is_view_form(c))
    in_views = _finder(codes)
    found: dict[str, list[tuple[str, int]]] = {}
    for path, content in sorted(files.items()):
        if not path.endswith(_READ) or re.search(r"/(migrations|upgrades)/", path):
            continue
        is_xml = path.endswith(".xml")
        finder = in_views if is_xml and "/static/" not in path else anywhere
        if finder is None:
            continue
        comment = _COMMENT_LINE.get(path.rpartition(".")[2], ("\0",))
        if is_xml:
            content = _XML_COMMENT.sub(lambda m: "\n" * m.group().count("\n"), content)
        for number, line in enumerate(content.splitlines(), 1):
            if line.lstrip().startswith(comment):
                continue
            for code in dict.fromkeys(finder.findall(line)):
                found.setdefault(code, []).append((path, number))
    return found


class _Fields:
    """Tells whether a field name in a file can only be the one that changed."""

    def __init__(self, files: Mapping[str, str], db: V4SnapshotDB | None) -> None:
        self.files, self.db = files, db
        self._fields: dict[str, frozenset[str]] = {}

    def _of(self, model: str) -> frozenset[str]:
        if model not in self._fields:
            info = self.db.get_model(model) if self.db else None
            self._fields[model] = frozenset(info["fields"]) if info else frozenset()
        return self._fields[model]

    def certain(self, change: KnownChange, path: str) -> bool:
        """The file names the model that lost the field, and no other model that still has one of that name."""
        named = set(_MODEL_NAME.findall(self.files[path]))
        others = named - set(change.field_of)
        return named != others and not any(change.code[0] in self._of(model) for model in others)


def upgrade_findings(
    changes: VersionChanges,
    files: Mapping[str, str],
    db_from: V4SnapshotDB | None,
    db_to: V4SnapshotDB | None,
    lang: str = "en",
    only: list[str] | None = None,
) -> list[ModuleFindings]:
    """What the step to a newer version breaks in each module.

    That is what the module check finds for the new version and not for the old one, and the known changes whose old
    form stands in the code on a line the check says nothing about. Raises RefusedFiles.
    """
    modules = _newly_refused(files, db_from, db_to, changes.from_version, only)
    known = known_changes(changes, lang)
    fields = _Fields(files, db_to)
    for module in modules:
        told = {(f.path, f.line) for f in module.findings}
        own_files = {path: content for path, content in files.items() if path.startswith(f"{module.folder}/")}
        found = _find(own_files, {code for change in known for code in change.code})
        for change in known:
            hits = dict.fromkeys(hit for code in change.code for hit in found.get(code, []) if hit not in told)
            for path, line in hits:
                severity, detail = change.severity, change.detail
                if change.field_of and not fields.certain(change, path):
                    severity, detail = "warning", f"{detail} {text(lang, 'unsure', old=change.code[0])}"
                module.findings.append(Finding(severity, "upgrade", path, line, change.title, detail))
        module.findings.sort(key=lambda f: _ORDER.get(f.severity, 2))
    return modules


def _newly_refused(
    files: Mapping[str, str],
    db_from: V4SnapshotDB | None,
    db_to: V4SnapshotDB | None,
    from_version: str,
    only: list[str] | None,
) -> list[ModuleFindings]:
    if db_to is None:
        return [ModuleFindings(name, folder) for name, folder in module_folders(files).items()]

    def key(f: Finding) -> tuple[str, int, str, str]:
        return f.path, f.line, f.category, re.sub(r"\d\d\.0\+?", "", f.message)

    modules = check_sent_modules(files, db_to, from_version=from_version, only=only)
    old = check_sent_modules(files, db_from, only=only) if db_from else []
    before = {key(f) for module in old for f in module.findings}
    for module in modules:
        module.findings = [f for f in module.findings if f.severity != "info" and key(f) not in before]
    return modules


def _as_items(modules: list[ModuleFindings]) -> list[dict[str, Any]]:
    """One item per problem, with every place where it was found."""
    places: dict[tuple[str, str, str], list[str]] = {}
    for f in sorted((f for module in modules for f in module.findings), key=lambda f: _ORDER.get(f.severity, 2)):
        places.setdefault((f.severity, f.message, f.fix), []).append(f.where)
    return [
        {
            "severity": severity,
            "title": title,
            "detail": detail,
            "locations": where[:MAX_LOCATIONS] + ([f"+{len(where) - MAX_LOCATIONS}"] if where[MAX_LOCATIONS:] else []),
        }
        for (severity, title, detail), where in places.items()
    ]


def build_plan(
    changes: VersionChanges,
    files: Mapping[str, str],
    db_from: V4SnapshotDB | None,
    db_to: V4SnapshotDB | None,
    lang: str,
) -> dict[str, Any]:
    """The plan and its summary. Raises RefusedFiles when the files cannot be checked."""
    from_version, to = changes.from_version, changes.to_version
    folders = module_folders(files)
    names = ", ".join(sorted(folders))
    read = sum(1 for path in files if any(path.startswith(f"{folder}/") for folder in folders.values()))
    if folders:
        items = _as_items(upgrade_findings(changes, files, db_from, db_to, lang))
    else:
        items = [
            {"severity": c.severity, "title": c.title, "detail": c.detail, "locations": list(c.where)}
            for c in known_changes(changes, lang)
        ]
    counts = {severity: sum(1 for i in items if i["severity"] == severity) for severity in _ORDER}
    sentence = "not_read" if not folders else "read" if items else "nothing_found"
    summary = text(lang, sentence, modules=names, files=read, old=from_version, to=to, **counts)
    if len(items) > MAX_ITEMS:
        summary += " " + text(lang, "first_ones", shown=MAX_ITEMS)
    return {
        "summary": summary,
        "plan": {
            "module": names or text(lang, "core"),
            "from_version": from_version,
            "to_version": to,
            "counts": counts,
            "items": items[:MAX_ITEMS],
        },
    }
