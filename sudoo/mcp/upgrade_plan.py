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
from sudoo.mcp.sent_modules import Checked, Finding, ModuleFindings, SentModules
from sudoo.mcp.upgrade_rule_texts import new_form, rule_text
from sudoo.mcp.upgrade_texts import text
from sudoo.mcp.upgrade_wording import in_language

MAX_LOCATIONS = 20
MAX_UNREAD = 3  # files of one module that the summary names
MAX_ITEMS = 100
_ORDER = {"critical": 0, "warning": 1, "info": 2}
_READ = (".py", ".xml", ".csv", ".js")
_COMMENT_LINE = {"py": ("#",), "js": ("//", "/*", "*")}
_XML_COMMENT = re.compile(r"<!--.*?-->", re.S)
# A model name as code, records and access files write it: in quotes, or alone between two tags.
_MODEL_NAME = re.compile(r"""["'>]([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+)["'<]""")
# The check tells some problems once for a view, with every line in the text.
_LINES = re.compile(r"\(line ([\d, ]+)\)")


@dataclass(frozen=True)
class KnownChange:
    severity: str
    title: str
    detail: str
    code: tuple[str, ...]  # how the old form is written in a file
    where: tuple[str, ...]  # the part of Odoo that changed
    field_of: tuple[str, ...] = ()  # the models that lost the field, when `code` is the name of a field

    def is_named_in(self, finding: Finding) -> bool:
        """Whether a finding of the module check speaks of the old form."""
        words = (re.search(r"\w[\w.-]+", code) for code in self.code)
        names = "|".join(re.escape(word.group()) for word in words if word)
        return re.search(rf"(?<![\w-])({names})(?!\w)", f"{finding.message} {finding.fix}") is not None

    def is_told_by(self, finding: Finding) -> bool:
        """Whether a finding that names the old form says the same. A field of that name can be one of another model."""
        named = any(f"`{model}`" in finding.message for model in self.field_of)
        return named or not self.field_of or finding.message.startswith("This uses the name ")


def known_changes(changes: VersionChanges, lang: str) -> list[KnownChange]:
    """The curated changes between two versions. What two sources tell about the same code is listed once."""
    to = changes.to_version
    listed = [
        *_field_changes(changes, lang),
        *(_view_change(vc, to, lang) for vc in changes.view_changes),
        *(
            KnownChange(
                "info" if rule.severity == "tip" else rule.severity,
                *rule_text(
                    lang,
                    rule.code,
                    rule.min_version,
                    rule.title,
                    f"{rule.summary} Instead: {rule.right}" if rule.right and "\n" not in rule.right else rule.summary,
                ),
                rule.code,
                where=rule.models,
            )
            for rule in get_matching_gotchas(to, topics=["migrations"], limit=100)
            if _ver_num(rule.min_version) > _ver_num(changes.from_version)
        ),
        *(
            KnownChange(
                g.severity,
                *rule_text(lang, g.code, g.since or to, g.area, f"{g.description} {g.migration}"),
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
    old, new = vc.old or vc.attribute, new_form(lang, vc.new)
    detail = vc.note if lang == "en" else ""
    return KnownChange(
        "warning",
        text(lang, "view_change", old=old, new=new or text(lang, "removed")),
        detail or text(lang, "view_detail" if new else "view_gone", old=old, new=new, to=to),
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

    def __init__(self, db: V4SnapshotDB | None) -> None:
        self.db = db
        self._fields: dict[str, frozenset[str]] = {}

    def _of(self, model: str) -> frozenset[str]:
        if model not in self._fields:
            info = self.db.get_model(model) if self.db else None
            self._fields[model] = frozenset(info["fields"]) if info else frozenset()
        return self._fields[model]

    def certain(self, change: KnownChange, content: str) -> bool:
        """The file names the model that lost the field, and no other model that still has one of that name."""
        named = set(_MODEL_NAME.findall(content))
        others = named - set(change.field_of)
        return named != others and not any(change.code[0] in self._of(model) for model in others)


class UpgradeCheck:
    """Finds what the step to a newer version breaks in the modules of a repository.

    That is what the module check finds for the new version and not for the old one, and the known changes whose old
    form stands in the code on a line the check says nothing about.
    """

    def __init__(
        self,
        changes: VersionChanges,
        sent: SentModules,
        db_from: V4SnapshotDB | None,
        db_to: V4SnapshotDB | None,
        lang: str = "en",
    ) -> None:
        self.sent, self.db_from, self.db_to, self.lang = sent, db_from, db_to, lang
        self.to = changes.to_version
        self.known = known_changes(changes, lang)
        self.fields = _Fields(db_to)

    def check(self, name: str) -> ModuleFindings:
        module = self._newly_refused(name)
        files = self.sent.files[name]
        told: dict[tuple[str, int], list[Finding]] = {}
        for finding in module.findings:
            lines = _LINES.search(finding.message)
            for line in map(int, lines.group(1).split(",")) if lines else (finding.line,):
                told.setdefault((finding.path, line), []).append(finding)
        about: dict[Finding, KnownChange] = {}
        known: list[Finding] = []
        reworded: set[Finding] = set()
        found = _find(files, {code for change in self.known for code in change.code})
        for change in self.known:
            for path, line in dict.fromkeys(hit for code in change.code for hit in found.get(code, [])):
                same = [f for f in told.get((path, line), ()) if change.is_named_in(f)]
                sure = [f for f in same if change.is_told_by(f)] if self.lang != "en" else []
                if same and not sure:
                    about.update(dict.fromkeys(same, change))
                    continue
                severity = sure[0].severity if sure else change.severity
                detail = change.detail
                if change.field_of and (
                    severity == "warning" if sure else not self.fields.certain(change, files[path])
                ):
                    severity, detail = "warning", f"{detail} {text(self.lang, 'unsure', old=change.code[0])}"
                known.append(Finding(severity, "upgrade", path, line, change.title, detail))
                reworded.update(sure)
        rest = [f for f in module.findings if f not in reworded]
        if self.lang != "en":
            rest = [in_language(self.lang, f, self.to, about[f].detail if f in about else "") for f in rest]
        module.findings = sorted([*rest, *known], key=lambda f: _ORDER.get(f.severity, 2))
        return module

    def _newly_refused(self, name: str) -> ModuleFindings:
        def key(f: Finding) -> tuple[str, int, str, str]:
            return f.path, f.line, f.category, re.sub(r"\d\d\.0\+?", "", f.message)

        module = self.sent.check(name, self.db_to)
        if self.db_to and self.db_from and any(f.severity != "info" for f in module.findings):
            before = {key(f) for f in self.sent.check(name, self.db_from).findings}
            module.findings = [f for f in module.findings if key(f) not in before]
        module.findings = [f for f in module.findings if f.severity != "info"]
        return module


def first_of(names: list[str], limit: int) -> list[str]:
    """The first names of a list, with how many more there are."""
    return names[:limit] + ([f"+{len(names) - limit}"] if names[limit:] else [])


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
            "locations": first_of(where, MAX_LOCATIONS),
        }
        for (severity, title, detail), where in places.items()
    ]


def _unread(module: ModuleFindings) -> str:
    """The module with the files that could not be read, or only its name when that is all of them."""
    files = [path.removeprefix(f"{module.folder}/") for path in module.unread if path != module.folder]
    return f"{module.name} ({', '.join(first_of(files, MAX_UNREAD))})" if files else module.name


def build_plan(
    changes: VersionChanges, lang: str, checked: Checked | None = None, *, left_out: bool = False
) -> dict[str, Any]:
    """The plan and its summary: about the modules that were read, or about Odoo itself when none was.

    ``left_out`` says that there are modules, but they could not be read."""
    from_version, to = changes.from_version, changes.to_version
    modules = sorted(checked.modules, key=lambda module: module.name) if checked else []
    if modules:
        items = _as_items(modules)
    else:
        items = [
            {"severity": c.severity, "title": c.title, "detail": c.detail, "locations": list(c.where)}
            for c in known_changes(changes, lang)
        ]
    counts = {severity: sum(1 for i in items if i["severity"] == severity) for severity in _ORDER}
    # Nothing is said about a module that could not be read, except where something was found in it all the same.
    read = [module for module in modules if module.findings or not module.unread]
    said = []
    if read or not modules:
        sentence = "not_read" if not modules else "read" if items else "nothing_found"
        names, files = ", ".join(module.name for module in read), sum(module.files for module in read)
        said.append(text(lang, sentence, modules=names, files=files, old=from_version, to=to, **counts))
    if len(items) > MAX_ITEMS:
        said.append(text(lang, "first_ones", shown=MAX_ITEMS))
    if not modules and changes.missing_steps:
        said.append(text(lang, "no_list", steps=", ".join(f"{old} -> {new}" for old, new in changes.missing_steps)))
    if left_out:
        said.append(text(lang, "left_out"))
    if unread := ", ".join(_unread(module) for module in modules if module.unread):
        said.append(text(lang, "unread", files=unread, to=to))
    if unseen := sorted({name for module in modules for name in module.unseen}):
        said.append(text(lang, "unseen", modules=", ".join(unseen)))
    if checked and checked.not_checked:
        said.append(text(lang, "no_time", modules=", ".join(checked.not_checked)))
    return {
        "summary": " ".join(said),
        "plan": {
            "module": ", ".join(module.name for module in modules) or text(lang, "core"),
            "from_version": from_version,
            "to_version": to,
            "counts": counts,
            "items": items[:MAX_ITEMS],
        },
    }
