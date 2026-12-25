"""What changed for a model or a view between two Odoo versions."""

from __future__ import annotations

import ast
import json
from typing import Any

from lxml import etree

from sudoo.intelligence.v4_store import V4SnapshotDB, selection_values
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
}
# A fact that is neither in the data nor follows from another fact.
_UNKNOWN = object()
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
        for label, names in (("Fields", only["fields"]), ("Methods", only["methods"])):
            shown = sorted(name for name in names if wanted in name)
            body.extend(["", f"## {label} it {'had' if before else 'has'} ({len(shown)})", *_name_lines(label, shown)])
        return head, body

    if set(before["inherit_chain"]) != set(after["inherit_chain"]):
        head.append(
            f"- **Inherits**: {_names(before['inherit_chain']) or 'nothing'} -> "
            f"{_names(after['inherit_chain']) or 'nothing'}"
        )
    head.append(
        "Compared: which fields and methods the modules define for this model, what the fields are, and what the methods "
        "take. A method that every model has, such as `create` or `write`, is listed when a version of its own came or "
        "went. Not compared: the code inside methods (`odoo_method`), access rights (`odoo_security`) and views (this "
        "tool with a view id). "
        f"`odoo_guide('migrations', '{new.version}')` has the changes that every module meets."
    )

    old_facts, new_facts = _field_facts(old, before), _field_facts(new, after)
    changed_fields = []
    not_known: dict[str, list[str]] = {}
    for name in sorted(old_facts.keys() & new_facts.keys()):
        if wanted not in name:
            continue
        changes = []
        for fact, label in _FIELD_FACTS.items():
            was, now = old_facts[name][fact], new_facts[name][fact]
            if was is _UNKNOWN or now is _UNKNOWN:
                not_known.setdefault(label, []).append(name)
            elif None not in (was, now):
                changes.extend(_change(label, was, now))
        calculated = old_facts[name]["compute"], new_facts[name]["compute"]
        if None in calculated and any(calculated):
            not_known.setdefault("compute", []).append(name)
        if changes:
            changed_fields.append(f"- `{name}`: {'; '.join(changes)}")
    for label, names in not_known.items():
        changed_fields.extend(_name_lines(f"Not compared, because the data does not have the {label} of", names))
    changed_fields.extend(
        f"- The data of Odoo {db.version} is an older edition that does not have every compute, domain, inverse field "
        "and value, so it can also not tell whether a field is stored or readonly when that follows from its compute. "
        f"To compare all of them run `{db.update_command}` and start sudoo again."
        for db in (old, new)
        if db.outdated_note
    )

    old_methods, new_methods = before["methods"], after["methods"]
    changed_methods = [
        f"- `{name}`: `{old_methods[name]['signature']}` -> `{new_methods[name]['signature']}`"
        for name in sorted(old_methods.keys() & new_methods.keys())
        if wanted in name and _arguments(old_methods[name]["signature"]) != _arguments(new_methods[name]["signature"])
    ]
    old_parents, new_parents = old.inherited_names(model), new.inherited_names(model)
    body = []
    for kind, was_there, is_there, changed in (
        ("field", before["fields"], after["fields"], changed_fields),
        ("method", old_methods, new_methods, changed_methods),
    ):
        gone, still = _split_off(was_there.keys() - is_there.keys(), new_parents[kind], wanted)
        came, had = _split_off(is_there.keys() - was_there.keys(), old_parents[kind], wanted)
        number = sum(line.startswith("- `") for line in changed)
        body += ["", f"## {kind.title()}s ({len(gone)} removed, {len(came)} added, {number} changed)"]
        body += _name_lines(f"Removed {kind}s", gone) + _name_lines(f"Added {kind}s", came)
        for parent, names in still.items():
            body += _name_lines(f"Still there, but only through `{parent}` now", names)
        for parent, names in had.items():
            body += _name_lines(f"There before through `{parent}`, now also defined here", names)
        body += changed
    return head, body


def _split_off(names: set[str], inherited: dict[str, str], wanted: str) -> tuple[list[str], dict[str, list[str]]]:
    """The names without those that the other version inherits, and the inherited ones by the model they come from."""
    own: list[str] = []
    by_parent: dict[str, list[str]] = {}
    for name in sorted(name for name in names if wanted in name):
        (by_parent.setdefault(inherited[name], []) if name in inherited else own).append(name)
    return own, by_parent


def _change(label: str, was: Any, now: Any) -> list[str]:
    if isinstance(was, list):  # the order of the values means nothing
        gone, came = [v or "''" for v in was if v not in now], [v or "''" for v in now if v not in was]
        return [f"{label} {what} {_names(some)}" for what, some in (("removed", gone), ("added", came)) if some]
    return [f"{label} `{_shown(was)}` -> `{_shown(now)}`"] if was != now else []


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
    """What each field is once every module had its say. None is one that must not be compared.

    A module that only changes the label of a field repeats nothing else, so the definitions are laid over each other.
    """
    facts = {}
    for name, definitions in model["field_stacks"].items():
        given: dict[str, Any] = {}
        fact: dict[str, Any] = dict.fromkeys(_FIELD_FACTS, "")
        if name == "display_name":  # every model has it
            fact["compute"] = "_compute_display_name"
        for row in definitions:
            own = json.loads(row["attrs_json"] or "{}")
            given.update(own)
            for key in ("field_type", "comodel_name", "inverse_name", "related", "compute", "domain"):
                # `related=False` takes away what an earlier definition says
                fact[key] = (own[key] or "") if key in own else row[key] or fact[key]
        fact["domain"] = _as_code(fact["domain"]) if fact["domain"] else ""
        if db.outdated_note:  # older data left out every domain that is a list, and most inverse fields
            fact |= {key: fact[key] if definitions[-1][key] else None for key in ("inverse_name", "domain")}
        # A field that shows another one (`related`) takes its linked model and its values from there.
        missing = None if fact["related"] else _UNKNOWN
        if fact["field_type"] in ("Many2one", "One2many", "Many2many"):
            fact["comodel_name"] = fact["comodel_name"] or missing
        values = selection_values(definitions) if fact["field_type"] == "Selection" else []
        fact["selection"] = missing if isinstance(values, str) else values
        # As Odoo does it: a calculated field is neither stored nor editable, unless the definition says so.
        calculated = bool(fact["compute"] or fact["related"])
        fact["store"] = bool(given.get("store", not calculated))
        fact["required"] = bool(given.get("required", False))
        fact["readonly"] = bool(given.get("readonly", calculated and not given.get("inverse")))
        if db.outdated_note and not calculated:  # or by code (`compute=lambda self: ...`), which older data left out
            fact |= {key: fact[key] if key in given else None for key in ("compute", "store", "readonly")}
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
