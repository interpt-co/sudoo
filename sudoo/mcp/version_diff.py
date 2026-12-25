"""What changed for a model or a view between two Odoo versions."""

from __future__ import annotations

import ast
import json
from typing import Any

from lxml import etree

from sudoo.intelligence.v4_store import V4SnapshotDB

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
}


def compare_versions(
    old: V4SnapshotDB, new: V4SnapshotDB, target: str, kind: str = "auto", filter_text: str = ""
) -> tuple[list[str], list[str]]:
    """The head (what happened to the target as a whole) and the details."""
    if kind not in ("auto", "model", "view"):
        raise ValueError(f"Unknown kind '{kind}'. Use auto, model or view.")
    title = [f"# Diff `{target}`: Odoo {old.version} -> {new.version}"]
    if old.is_community != new.is_community:
        with_enterprise, without = (new, old) if old.is_community else (old, new)
        title.append(
            f"**The two sides are not alike**: the data of Odoo {with_enterprise.version} includes Enterprise and that of "
            f"Odoo {without.version} does not, so everything from Enterprise looks removed or new."
        )
    if kind in ("auto", "model"):
        models = old.get_model(target), new.get_model(target)
        if any(models):
            head, body = _compare_models(old, new, target, *models, filter_text.strip().lower())
            return [*title, *head], body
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
    ], []


def _names(names: list[str]) -> str:
    return ", ".join(f"`{name}`" for name in names)


def _existence(
    old: V4SnapshotDB, new: V4SnapshotDB, what: str, before: dict[str, Any] | None, after: dict[str, Any] | None
) -> list[str]:
    """One line when the model or view exists in only one of the two versions."""
    if before and after:
        return []
    if before:
        return [
            f"**The {what} was removed or renamed**: it exists in Odoo {old.version} and not in Odoo {new.version}."
        ]
    return [f"**The {what} is new**: it does not exist in Odoo {old.version}."]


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
        for label, names in (("Fields", only["fields"]), ("Methods", only["methods"])):
            shown = sorted(name for name in names if wanted in name)
            body.extend(["", f"## {label} it {'had' if before else 'has'} ({len(shown)})", _names(shown) or "none"])
        return head, body

    if set(before["inherit_chain"]) != set(after["inherit_chain"]):
        head.append(
            f"- **Inherits**: {_names(before['inherit_chain']) or 'nothing'} -> "
            f"{_names(after['inherit_chain']) or 'nothing'}"
        )
    head.append(
        "Compared: which fields and methods exist, what the fields are, and what the methods take. Not compared: the "
        "code inside methods (`odoo_method`), access rights (`odoo_security`) and views (this tool with a view id). "
        f"`odoo_guide('migrations', '{new.version}')` has the changes that every module meets."
    )

    old_facts, new_facts = _field_facts(old, before), _field_facts(new, after)
    changed_fields = []
    for name in sorted(old_facts.keys() & new_facts.keys()):
        changes = [
            f"{label} `{_shown(old_facts[name][fact])}` -> `{_shown(new_facts[name][fact])}`"
            for fact, label in _FIELD_FACTS.items()
            if old_facts[name][fact] != new_facts[name][fact]
        ]
        if changes and wanted in name:
            changed_fields.append(f"- `{name}`: {'; '.join(changes)}")

    old_methods, new_methods = before["methods"], after["methods"]
    changed_methods = [
        f"- `{name}`: `{old_methods[name]['signature']}` -> `{new_methods[name]['signature']}`"
        for name in sorted(old_methods.keys() & new_methods.keys())
        if wanted in name and _arguments(old_methods[name]["signature"]) != _arguments(new_methods[name]["signature"])
    ]
    body = [
        *_section("Fields", before["fields"], after["fields"], changed_fields, wanted),
        *_section("Methods", old_methods, new_methods, changed_methods, wanted),
    ]
    return head, body


def _section(label: str, before: dict[str, Any], after: dict[str, Any], changed: list[str], wanted: str) -> list[str]:
    removed = sorted(name for name in before.keys() - after.keys() if wanted in name)
    added = sorted(name for name in after.keys() - before.keys() if wanted in name)
    lines = ["", f"## {label} ({len(removed)} removed, {len(added)} added, {len(changed)} changed)"]
    if removed:
        lines.append(f"- **Removed**: {_names(removed)}")
    if added:
        lines.append(f"- **Added**: {_names(added)}")
    return [*lines, *changed]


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


def _shown(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return ", ".join(value) if isinstance(value, tuple) else str(value) or "none"


def _field_facts(db: V4SnapshotDB, model: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """What each field is once every module had its say.

    A module that only changes the label of a field repeats nothing else, so the definitions are laid over each other.
    """
    definitions: dict[str, list[dict[str, Any]]] = {}
    for row in db.field_definitions(model["name"]):
        definitions.setdefault(row["field_name"], []).append(row)
    facts = {}
    for name, last in model["fields"].items():
        rows = definitions.get(name) or [last]
        given: dict[str, Any] = {}
        fact = dict.fromkeys(_FIELD_FACTS, "")
        for row in rows:
            given.update(json.loads(row["attrs_json"] or "{}"))
            for key in ("field_type", "comodel_name", "inverse_name", "related", "compute", "domain"):
                fact[key] = row[key] or fact[key]
            fact["selection"] = tuple(json.loads(row["selection_json"] or "[]")) or fact["selection"]
        # The index has these only when they are written in the field itself, not when code or another field sets them.
        if fact["field_type"] in ("Many2one", "One2many", "Many2many"):
            fact["comodel_name"] = fact["comodel_name"] or "not known"
        if fact["field_type"] == "Selection":
            fact["selection"] = fact["selection"] or "not known"
        # As Odoo does it: a calculated field is neither stored nor editable, unless the definition says so.
        calculated = bool(fact["compute"] or fact["related"])
        fact["store"] = bool(given.get("store", not calculated))
        fact["required"] = bool(given.get("required", False))
        fact["readonly"] = bool(given.get("readonly", calculated and not given.get("inverse")))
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
            head.append(
                f"Views of `{only['model']}` with the type {only['view_type']} in Odoo {other.version}: "
                f"{_names([v['xml_id'] for v in views[:8]])}"
            )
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
        f"- **Removed ({len(removed)})**: {_names(removed) or 'none'}",
        f"- **Added ({len(added)})**: {_names(added) or 'none'}",
        f"- **Views that make up the screen**: {len(before['chain'])} -> {len(after['chain'])}",
    ]


def _named_elements(arch: str) -> list[str]:
    root = etree.fromstring(arch.encode(), etree.XMLParser(recover=True))
    found = [f"{e.tag} {e.get('name')}" for e in root.iter("*") if e.get("name")] if root is not None else []
    return sorted(set(found))
