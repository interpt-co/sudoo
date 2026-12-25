"""How the answers of the odoo_* tools write one field, method, access right, rule, route or component."""

from __future__ import annotations

import json
from typing import Any


def component_line(component: dict[str, Any]) -> str:
    services, hooks = json.loads(component["services_json"] or "[]"), json.loads(component["hooks_json"] or "[]")
    props = json.loads(component["props_json"] or "[]")
    shown = f"those of `{component['extends']}`" if props is None else props
    return (
        f"- **`{component['name']}`** extends `{component['extends']}` | template=`{component['template'] or '-'}` "
        f"| props={shown} | services={services} | hooks={hooks} (`{component['file_path']}:{component['line_no']}`)"
    )
