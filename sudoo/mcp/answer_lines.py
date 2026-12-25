"""How the answers of the odoo_* tools write one field, method, access right, rule, route or component."""

from __future__ import annotations

import json
from typing import Any

from sudoo.mcp.answer_parts import first_few

# What `perms` and `for` mean, said once above a list.
PERMISSION_LETTERS = "R = read, W = write, C = create, U = delete (unlink)"


def _permissions(row: dict[str, Any]) -> str:
    letters = (("R", "perm_read"), ("W", "perm_write"), ("C", "perm_create"), ("U", "perm_unlink"))
    return "".join(letter for letter, key in letters if row[key]) or "-"


def _state(row: dict[str, Any]) -> str:
    return "" if row.get("active", 1) else ", **switched off, so it has no effect**"


def _changes(row: dict[str, Any]) -> str:
    """Who changed a record after it was made, and what."""
    found = [f"{module} ({', '.join(fields)})" for module, fields in row.get("changes", [])]
    return f" | changed by: {', '.join(found)}" if found else ""


def access_line(acl: dict[str, Any]) -> str:
    return (
        f"- `{acl['xml_id']}`: model=`{acl['model_name']}` group=`{acl['group_xml_id'] or 'ALL'}` "
        f"perms=`{_permissions(acl)}`{_state(acl)}"
    )


def rule_line(rule: dict[str, Any]) -> str:
    scope = "GLOBAL" if rule["is_global"] else f"groups={rule['groups_json']}"
    return (
        f"- Rule `{rule['xml_id']}` on `{rule['model_name']}` ({scope}, for `{_permissions(rule)}`{_state(rule)}): "
        f"`{rule['domain_force']}` (`{rule['file_path']}`){_changes(rule)}"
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
    return (
        f"- `{route['route_pattern'] or 'address inherited'}` -> "
        f"`{route['controller_class']}.{route['method_name']}{route['signature']}` "
        f"({', '.join(about)}{changed}) (`{route['file_path']}:{route['line_no']}`)"
    )


def component_line(component: dict[str, Any]) -> str:
    services, hooks = json.loads(component["services_json"] or "[]"), json.loads(component["hooks_json"] or "[]")
    props = json.loads(component["props_json"] or "[]")
    shown = f"those of `{component['extends']}`" if props is None else props
    return (
        f"- **`{component['name']}`** extends `{component['extends']}` | template=`{component['template'] or '-'}` "
        f"| props={shown} | services={services} | hooks={hooks} (`{component['file_path']}:{component['line_no']}`)"
    )
