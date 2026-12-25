"""What changed for a model or a view between two Odoo versions."""

from __future__ import annotations

import ast
import json
from dataclasses import dataclass
from typing import Any

from lxml import etree

from sudoo.intelligence.class_order import ORM_BASE
from sudoo.intelligence.model_reader import AUTOMATIC
from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.knowledge.loader import KnowledgeLoader
from sudoo.knowledge.rules import _ver_num
from sudoo.mcp.answer_parts import first_few

# What is compared of a field, with the words used in the answer.
_FIELD_FACTS = {
    "field_type": "type",
    "comodel_name": "linked model",
    "inverse_name": "inverse field",
    "related": "related",
    "compute": "compute",
    "store": "stored",
    "required": "required",
    "readonly": "readonly",
    "domain": "domain",
    "selection": "values",
    "other_parts": "the rest is set by",
}
# Stands for a fact that is neither in the data nor follows from another fact.
_UNKNOWN = "?"
_NAMES_PER_LINE = 40


def compare_versions(
    old: V4SnapshotDB, new: V4SnapshotDB, target: str, kind: str = "auto", filter_text: str = ""
) -> tuple[list[str], list[str]]:
    """The head (what happened to the target as a whole) and the details."""
    if kind not in ("auto", "model", "view"):
        raise ValueError(f"Unknown kind '{kind}'. Use auto, model or view.")
    title = [f"# Diff `{target}`: {old.label} -> {new.label}"]
    if old.is_community != new.is_community:
        with_enterprise, without = (new, old) if old.is_community else (old, new)
        title.append(
            f"**The two sides are not alike**: the data of Odoo {with_enterprise.version} includes Enterprise and that of "
            f"Odoo {without.version} does not, so everything from Enterprise looks removed or new."
        )
    if kind in ("auto", "model"):
        models = old.get_model(target), new.get_model(target)
        if any(models):
            wanted = filter_text.strip().lower()
            head, body = _compare_models(old, new, target, *models, wanted)
            return [*title, *head, *_what_to_use(target, old.version, new.version, wanted)], body
    if kind in ("auto", "view"):
        views = old.resolve_view(target), new.resolve_view(target)
        if any(views):
            head, body = _compare_views(old, new, target, *views, filter_text.strip().lower())
            return [*title, *head], body
    what = {"auto": "model or view", "model": "model", "view": "view"}[kind]
    similar = list(dict.fromkeys(new.suggest_models(target) + old.suggest_models(target)))[:8]
    hint = f" Similar models: {_names(similar)}." if similar and kind != "view" else ""
    return [
        *title,
        f"**No {what} `{target}`** in Odoo {old.version} and none in Odoo {new.version}, so nothing was compared. "
        f"Check the spelling with `odoo_search`.{hint}",
        *_not_covered(new if new.is_community else old),
    ], []


def _what_to_use(model: str, old: str, new: str, wanted: str) -> list[str]:
    """What the change lists know about the names of the model that are gone."""
    if _ver_num(old) >= _ver_num(new):
        return []
    changes = KnowledgeLoader().load(old, new)
    lines = [f"- {g.description} {g.migration}" for g in changes.gotchas if g.area == "models" and g.models == [model]]
    lines += [
        f"- `{r.old}` is `{r.new}` now.{f' {r.note}.' if r.note else ''}"
        for r in changes.field_renames
        if r.model == model and wanted in r.old
    ]
    lines += [
        f"- `{r.field}` is gone. {r.note}."
        for r in changes.field_removals
        if r.model == model and r.note and wanted in r.field
    ]
    return ["", "## What to use instead", *lines] if lines else []


def _names(names: list[str]) -> str:
    return ", ".join(f"`{name}`" for name in names)


def _name_lines(label: str, names: list[str]) -> list[str]:
    """The names in lines that each say what they list, because a long answer is split between two lines."""
    lines = [names[start : start + _NAMES_PER_LINE] for start in range(0, len(names), _NAMES_PER_LINE)]
    return [f"- **{label}**: {_names(line)}" for line in lines]


def _existence(
    old: V4SnapshotDB, new: V4SnapshotDB, what: str, before: dict[str, Any] | None, after: dict[str, Any] | None
) -> list[str]:
    """One line when the model or view exists in only one of the two versions."""
    if before and after:
        return []
    if before:
        gone = "was removed or renamed" + (", or moved to Enterprise" if new.is_community else "")
        return [f"**The {what} {gone}**: it exists in {old.label} and not in {new.label}.", *_not_covered(new)]
    came = "is new" + (", or was in Enterprise before" if old.is_community else "")
    return [f"**The {what} {came}**: it does not exist in {old.label}.", *_not_covered(old)]


def _not_covered(db: V4SnapshotDB) -> list[str]:
    """What the data where nothing was found does not hold: missing there is not missing in Odoo."""
    return [db.coverage_note] if db.coverage_note else []


def _compare_models(
    old: V4SnapshotDB,
    new: V4SnapshotDB,
    model: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    wanted: str,
) -> tuple[list[str], list[str]]:
    head = _existence(old, new, f"model `{model}`", before, after)
    if before is None or after is None:
        only = before or after or {}
        body = []
        for label, entries in (("Fields", only["fields"]), ("Methods", only["methods"])):
            shown = sorted(name for name in entries if wanted in name and not entries[name]["inherited_from"])
            body.extend(["", f"## {label} it {'had' if before else 'has'} ({len(shown)})", *_name_lines(label, shown)])
        return head, body

    if set(before["inherit_chain"]) != set(after["inherit_chain"]):
        head.append(
            f"- **Inherits**: {_names(before['inherit_chain']) or 'nothing'} -> "
            f"{_names(after['inherit_chain']) or 'nothing'}"
        )
    head.extend(
        f"- **Note**: The data of Odoo {db.version} is an older edition that does not have every compute, domain, inverse "
        "field and value, so it can also not tell whether a field is stored or readonly when that follows from its "
        f"compute. To compare all of them run `{db.update_command}` and start sudoo again."
        for db in (old, new)
        if db.outdated_note
    )
    parents = [*after["inherit_chain"], *after["inherits_map"]]
    if parents:
        head.append(f"What it inherits is compared by name only. Compare {_names(parents)} for the details.")
    head.append(
        "Compared: which fields and methods the model has, what its own fields are, and what its own methods take. What "
        "every model has, such as `create` or `write`, is listed when a version of its own came or went. Not compared: "
        "the code inside methods (`odoo_method`), access rights (`odoo_security`) and views (this tool with a view id). "
        f"`odoo_guide('migrations', '{new.version}')` has the changes that every module meets."
    )

    changed = {
        "field": _changed_fields(old, new, before, after, wanted),
        "method": _changed_methods(before, after, wanted),
    }
    body = []
    for kind, lines in changed.items():
        gone, came, moved = _came_and_went(kind, before, after, wanted)
        number = sum(line.startswith("- `") for line in lines)
        counts = [sum(map(len, names.values())) for names in (gone, came)]
        body += ["", f"## {kind.title()}s ({counts[0]} removed, {counts[1]} added, {number} changed)"]
        for label, names in [*gone.items(), *came.items(), *moved.items()]:
            body += _name_lines(label, names)
        body += lines
    return head, body


def _came_and_went(
    kind: str, before: dict[str, Any], after: dict[str, Any], wanted: str
) -> tuple[dict[str, list[str]], dict[str, list[str]], dict[str, list[str]]]:
    """The names of fields or methods that are gone, new, or now come from another model, each under what to say.

    What the modules define for the model itself comes from "". A name that is still there is never called removed,
    whichever model has it now.
    """
    # Every model has these. What came or went there belongs to the comparison of `base`.
    everywhere = () if after["name"] == "base" else ("base", ORM_BASE)
    gone: dict[str, list[str]] = {}
    came: dict[str, list[str]] = {}
    moved: dict[str, list[str]] = {}
    entries, later = before[f"{kind}s"], after[f"{kind}s"]
    for name in sorted(name for name in entries.keys() | later.keys() if wanted in name):
        was = entries[name]["inherited_from"] if name in entries else None
        now = later[name]["inherited_from"] if name in later else None
        if now is None and was not in everywhere:
            gone.setdefault(f"Removed {kind}s{_in_what_it_gets(was)}", []).append(name)
        elif was is None and now not in everywhere:
            came.setdefault(f"Added {kind}s{_in_what_it_gets(now)}", []).append(name)
        elif was == "" and now:
            moved.setdefault(f"Still there, but only through {_origin(now)} now", []).append(name)
        elif was and now == "":
            moved.setdefault(f"There before through {_origin(was)}, now also defined here", []).append(name)
        elif was and now and was != now and was not in everywhere:
            moved.setdefault(f"Still there, now through {_origin(now)} instead of {_origin(was)}", []).append(name)
    return gone, came, moved


def _origin(model: str) -> str:
    everywhere = {"base": "`base` (for every model)", ORM_BASE: "Odoo's own code (for every model)"}
    return everywhere.get(model, f"`{model}`")


def _in_what_it_gets(origin: str | None) -> str:
    return " on every model" if origin == AUTOMATIC else f" in what it gets from {_origin(origin)}" if origin else ""


def _changed_methods(before: dict[str, Any], after: dict[str, Any], wanted: str) -> list[str]:
    """The methods that take other arguments, without those that the model gets from the same place as before."""
    lines = []
    for name in sorted(name for name in before["methods"].keys() & after["methods"].keys() if wanted in name):
        was, now = before["methods"][name], after["methods"][name]
        origins = was["inherited_from"], now["inherited_from"]
        inherited = all(origins) and (origins[0] == origins[1] or origins[0] in ("base", ORM_BASE))
        if not inherited and _arguments(was["signature"]) != _arguments(now["signature"]):
            lines.append(f"- `{name}`: `{was['signature']}` -> `{now['signature']}`")
    return lines


def _changed_fields(
    old: V4SnapshotDB, new: V4SnapshotDB, before: dict[str, Any], after: dict[str, Any], wanted: str
) -> list[str]:
    """What changed about the fields that the model defines in both versions."""
    old_facts, new_facts = _field_facts(old, before), _field_facts(new, after)
    lines = []
    not_known: dict[str, list[str]] = {}
    for name in sorted(name for name in old_facts.keys() & new_facts.keys() if wanted in name):
        changes = []
        for fact, label in _FIELD_FACTS.items():
            was, now = old_facts[name].get(fact), new_facts[name].get(fact)
            if was is None or now is None:
                continue
            if isinstance(was, _Values):
                changes += was.changes(now)
            elif _UNKNOWN not in (was, now) and was != now:
                changes.append(f"{label} `{_shown(was)}` -> `{_shown(now)}`")
            unknown = not (was.all_known and now.all_known) if isinstance(was, _Values) else _UNKNOWN in (was, now)
            if unknown:
                not_known.setdefault(label, []).append(name)
        calculated = old_facts[name].get("compute"), new_facts[name].get("compute")
        if None in calculated and any(calculated):
            not_known.setdefault("compute", []).append(name)
        if changes:
            lines.append(f"- `{name}`: {'; '.join(changes)}")
    for label, names in not_known.items():
        lines += _name_lines(f"Not completely compared, because the data does not have the {label} of", names)
    return lines


@dataclass
class _Values:
    """The values of a selection field, and whether these are all of them."""

    keys: list[str]
    all_known: bool

    def changes(self, now: _Values) -> list[str]:
        # The order means nothing. A value is only gone when every value of today is known, and the other way round.
        gone = [key or "''" for key in self.keys if key not in now.keys] if now.all_known else []
        came = [key or "''" for key in now.keys if key not in self.keys] if self.all_known else []
        return [f"values {what} {_names(some)}" for what, some in (("removed", gone), ("added", came)) if some]


def _arguments(signature: str) -> str:
    """The arguments without their type hints: Odoo 19.0 and 20.0 add many hints and a caller notices none of them."""
    try:
        arguments = ast.parse(f"def method{signature}: ...").body[0].args  # type: ignore[attr-defined]
    except SyntaxError:
        return signature
    for argument in ast.walk(arguments):
        if isinstance(argument, ast.arg):
            argument.annotation = None
    return ast.unparse(arguments)


def _shown(value: str | bool) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return value or "none"


def _as_code(domain: str) -> str:
    """A domain without differences in spelling: `[('a','=',1)]` in a text and `[("a", "=", 1)]` in code are the same."""
    try:
        return ast.unparse(ast.parse(domain.strip(), mode="eval"))
    except (SyntaxError, ValueError):
        return domain


def _field_facts(db: V4SnapshotDB, model: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """What is compared of each field that the model itself defines. None is something that must not be compared."""
    facts = {}
    for name, field in model["fields"].items():
        if field["inherited_from"]:
            continue
        fact = {key: field[key] for key in _FIELD_FACTS if key != "selection"}
        fact["domain"] = _as_code(field["domain"]) if field["domain"] else ""
        if db.outdated_note:  # older data left out every domain that is a list, and most inverse fields
            last = field["definitions"][-1]
            fact |= {key: fact[key] if last[key] else None for key in ("inverse_name", "domain")}
            if not (field["compute"] or field["related"]):  # or by code, which older data left out as well
                given = json.loads(field["attrs_json"])
                fact |= {key: fact[key] if key in given else None for key in ("compute", "store", "readonly")}
        # A field that shows another one (`related`) takes its linked model and its values from there.
        if field["field_type"] in ("Many2one", "One2many", "Many2many"):
            fact["comodel_name"] = field["comodel_name"] or (None if field["related"] else _UNKNOWN)
        if field["field_type"] == "Selection" and not field["related"]:
            # Older data does not say what a later definition adds.
            whole = field["selection_whole"] and not (db.outdated_note and len(field["definitions"]) > 1)
            fact["selection"] = _Values(json.loads(field["selection_json"]), whole)
        if field["other_parts"]:
            # Only the code of that function knows the rest, so nothing is said about it.
            given = json.loads(field["attrs_json"])
            fact = {key: value for key, value in fact.items() if key in ("field_type", "other_parts", *given)}
        facts[name] = fact
    return facts


def _compare_views(
    old: V4SnapshotDB,
    new: V4SnapshotDB,
    target: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    wanted: str,
) -> tuple[list[str], list[str]]:
    head = _existence(old, new, f"view `{target}`", before, after)
    if before is None or after is None:
        only = before or after or {}
        other = new if before else old
        views = other.find_views_for_model(only["model"], only["view_type"]) if only["model"] else []
        views = [view for view in views if view["mode"] == "primary"]
        if views:
            ids = first_few([f"`{view['xml_id']}`" for view in views])
            head.append(f"Views of `{only['model']}` with the type {only['view_type']} in Odoo {other.version}: {ids}")
        return head, []
    if before["xml_id"] != after["xml_id"] or target not in (before["xml_id"], before["xml_id"].partition(".")[2]):
        head.append(f"- **Compared views**: `{before['xml_id']}` -> `{after['xml_id']}`")
    head.append(
        "Compared: which named elements (fields, buttons, pages, groups) the complete screen has, with all modules "
        "installed. Not compared: their place, order and attributes. `odoo_view` shows the screen of one version."
    )
    head.extend(f"- **Note**: {db.outdated_note}" for db in (old, new) if db.outdated_note)
    old_elements, new_elements = _named_elements(before["arch"]), _named_elements(after["arch"])
    removed = [e for e in old_elements if e not in new_elements and wanted in e]
    added = [e for e in new_elements if e not in old_elements and wanted in e]
    return head, [
        "",
        *(_name_lines(f"Removed ({len(removed)})", removed) or ["- **Removed (0)**: none"]),
        *(_name_lines(f"Added ({len(added)})", added) or ["- **Added (0)**: none"]),
        f"- **Views that make up the screen**: {len(before['chain'])} -> {len(after['chain'])}",
    ]


def _named_elements(arch: str) -> list[str]:
    root = etree.fromstring(arch.encode(), etree.XMLParser(recover=True))
    found = [f"{e.tag} {e.get('name')}" for e in root.iter("*") if e.get("name")] if root is not None else []
    return sorted(set(found))
