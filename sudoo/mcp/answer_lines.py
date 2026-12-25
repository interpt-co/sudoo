"""How the answers of the odoo_* tools write one field, method, access right, rule, route or component."""

from __future__ import annotations

import json
from typing import Any

from sudoo.intelligence.class_order import ORM_BASE
from sudoo.intelligence.js_components import OWL_COMPONENT
from sudoo.intelligence.model_reader import AUTOMATIC
from sudoo.mcp.answer_parts import first_few

# What `perms` and `for` mean, said once above a list.
PERMISSION_LETTERS = "R = read, W = write, C = create, U = delete (unlink)"
# What every model has. Models bring it along, but it says nothing about them.
_EVERYWHERE = {"base": "`base`, for every model", ORM_BASE: "Odoo's own code, for every model", AUTOMATIC: AUTOMATIC}


def names(values: list[str]) -> str:
    return ", ".join(f"`{value}`" for value in values)


def _origin(model: str) -> str:
    return _EVERYWHERE.get(model, f"`{model}`")


def _permissions(row: dict[str, Any]) -> str:
    letters = (("R", "perm_read"), ("W", "perm_write"), ("C", "perm_create"), ("U", "perm_unlink"))
    return "".join(letter for letter, key in letters if row[key]) or "-"


def _state(row: dict[str, Any]) -> str:
    return "" if row.get("active", 1) else ", **switched off, so it has no effect**"


def _changes(row: dict[str, Any]) -> str:
    """Who changed a record after it was made, and what."""
    found = [f"{module} ({', '.join(fields)})" for module, fields in row.get("changes", [])]
    return f" | changed by: {', '.join(found)}" if found else ""


def _one_line(domain: str) -> str:
    return " ".join(domain.split())


def access_line(acl: dict[str, Any]) -> str:
    some = f", **only for the records in** `{_one_line(acl['domain'])}`" if acl.get("domain") else ""
    return (
        f"- `{acl['xml_id']}`: model=`{acl['model_name']}` group=`{acl['group_xml_id'] or 'ALL'}` "
        f"perms=`{_permissions(acl)}`{some}{_state(acl)}{_changes(acl)}"
    )


def rule_line(rule: dict[str, Any]) -> str:
    scope = "GLOBAL, limits everyone" if rule["is_global"] else f"groups={rule['groups_json']}"
    return (
        f"- Rule `{rule['xml_id']}` on `{rule['model_name']}` ({scope}, for `{_permissions(rule)}`{_state(rule)}): "
        f"`{_one_line(rule['domain_force'])}` (`{rule['file_path']}`){_changes(rule)}"
    )


def group_line(group: dict[str, Any]) -> str:
    kind = "privilege" if group["privilege_xml_id"] else "category"
    implied = json.loads(group["implied_ids_json"] or "[]")
    return (
        f"- `{group['xml_id']}`: **{group['name']}** ({kind}=`{group[f'{kind}_xml_id']}`, implies={implied}) "
        f"(`{group['file_path']}`){_changes(group)}"
    )


def record_line(record: dict[str, Any], *, whole: bool = False) -> str:
    values = [f"{name}={value}" for name, value in json.loads(record["fields_json"] or "{}").items()]
    if not whole:
        values = [value if len(value) <= 80 else f"{value[:80]}..." for value in values]
    return (
        f"- **[{record['kind']}]** `{record['xml_id']}` (model=`{record['model_name']}`): "
        f"{first_few(values, len(values) if whole else 5)} (`{record['file_path']}`){_changes(record)}"
    )


def field_line(field: dict[str, Any]) -> str:
    facts: list[str] = []
    if field["comodel_name"]:
        inverse = f".{field['inverse_name']}" if field["inverse_name"] else ""
        facts.append(f"-> {field['comodel_name']}{inverse}")
    if not field["through"]:  # else the value belongs to the other record
        facts += [f"{part}={field[part]}" for part in ("compute", "related") if field[part]]
        if field["compute"] or field["related"] or not field["store"]:
            facts.append("stored" if field["store"] else "not stored")
    facts += [part for part in ("required", "readonly") if field[part]]
    if field["company_dependent"]:
        facts.append("a value for each company")
    if field["other_parts"]:
        facts.append(f"and what `{field['other_parts']}` sets")
    values = json.loads(field["selection_json"] or "[]")
    code = f"`{field['selection_from']}`" if field["selection_from"] else ""
    if values:
        facts.append(f"selection={values}{f' and the values of {code}' if code else ''}")
    elif code:
        facts.append(f"selection from {code}")
    if field["field_type"] == "Selection" and not (field["selection_whole"] or code or field["related"]):
        facts.append(f"{'the other' if values else 'the'} values are not in this data")
    where = field["source_module"]
    if field["changed_by"]:
        where += f", changed by {', '.join(field['changed_by'])}"
    if field["inherited_from"]:
        where += f", from {_origin(field['inherited_from'])}"
        where += f" through `{field['through']}`" if field["through"] else ""
    about = f" ({', '.join(facts)})" if facts else ""
    return f"- `{field['field_name']}`: **{field['field_type']}**{about} [{where}]"


def method_line(method: dict[str, Any], modules: list[str]) -> str:
    chain = " -> ".join([*modules[:5], "..."] if len(modules) > 5 else modules)
    signature = f"{method['method_name']}{method['signature']}"
    return f"- `{signature}` [{chain}] (`{method['file_path']}:{method['line_no']}`)"


def members_section(
    kind: str,
    entries: dict[str, dict[str, Any]],
    lines: dict[str, str],
    *,
    own_total: int,
    limit: int | None,
    filtered: bool,
) -> list[str]:
    """The fields or methods of a model: first its own, then what it gets from others.

    ``limit`` is how many of its own are shown (None: all). What it gets from others is only named, except when a
    filter asked for these names.
    """
    own = [name for name, entry in entries.items() if not entry["inherited_from"]]
    others = {name: entry for name, entry in entries.items() if entry["inherited_from"]}
    shown = own[:limit]
    count = str(own_total) if len(shown) == own_total else f"{len(shown)} of {own_total}"
    result = ["", f"## {kind.capitalize()} ({count})", *(lines[name] for name in shown)]
    if len(own) > len(shown):
        result.append(f"- ... ({len(own) - len(shown)} more: pass `detail='{kind}'` or `filter_text='...'`)")
    if others:
        result.extend(["", f"## Inherited {kind} ({len(others)})"])
        result += [lines[name] for name in others] if filtered else _inherited(kind, others, short=limit is not None)
    return result


def _inherited(kind: str, others: dict[str, dict[str, Any]], *, short: bool) -> list[str]:
    """One line for each model that brings something along, with the names."""
    groups: dict[tuple[str, str], list[str]] = {}
    for name, entry in others.items():
        groups.setdefault((entry["inherited_from"], entry.get("through", "")), []).append(name)
    result = []
    for (model, through), found in sorted(groups.items(), key=lambda group: group[0][0] in _EVERYWHERE):
        listed = found[:12] if short or model in _EVERYWHERE else found
        more = f", ... {len(found) - len(listed)} more" if len(found) > len(listed) else ""
        link = f" through `{through}`" if through else ""
        result.append(f"- from {_origin(model)}{link} ({len(found)}): {names(listed)}{more}")
    if any(", ... " in line for line in result):
        result.append(f"- `filter_text='...'` shows inherited {kind} with their details.")
    return result


def method_origin(entry: dict[str, Any]) -> str:
    """Where a definition of a method stands when it is not on the model that was asked for."""
    model = entry.get("from_mixin")
    if not model:
        return ""
    if model == ORM_BASE:
        return " (Odoo's own code, every model has it)"
    return " (on `base`, for every model)" if model == "base" else f" (via mixin `{model}`)"


def route_line(route: dict[str, Any]) -> str:
    about = [
        f"type=`{route['route_type']}`" if route["route_type"] else "type inherited",
        f"auth=`{route['auth']}`" if route["auth"] else "auth inherited",
        f"csrf={bool(route['csrf'])}",
    ]
    methods = json.loads(route["methods_json"] or "[]")
    if methods:
        about.append(f"methods={methods}")
    changed = f", changes the handler of `{route['overrides']}`" if route.get("overrides") else ""
    if "{" in route["route_pattern"]:
        changed += ", **code fills in the part in { }, so there are more addresses like this one**"
    return (
        f"- `{route['route_pattern'] or 'address inherited'}` -> "
        f"`{route['controller_class']}.{route['method_name']}{route['signature']}` "
        f"({', '.join(about)}{changed}) (`{route['file_path']}:{route['line_no']}`)"
    )


def component_line(component: dict[str, Any]) -> str:
    services, hooks = json.loads(component["services_json"] or "[]"), json.loads(component["hooks_json"] or "[]")
    props = json.loads(component["props_json"] or "[]")
    parent = component["extends"]
    if props is None:
        shown = "none declared" if parent in OWL_COMPONENT else f"those of `{parent}`"
    elif props and props[-1] == f"...{parent}":
        shown = f"{props[:-1]} (its parent `{parent}` may take more)"
    else:
        shown = props
    return (
        f"- **`{component['name']}`** extends `{component['extends']}` | template=`{component['template'] or '-'}` "
        f"| props={shown} | services={services} | hooks={hooks} (`{component['file_path']}:{component['line_no']}`)"
    )
