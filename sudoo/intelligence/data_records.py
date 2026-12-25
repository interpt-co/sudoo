"""Read access rights, rules, groups, actions, menus and other records from the data files of Odoo modules.

Odoo keeps one record per xml_id. Many modules only change a part of a record of another module: `base.group_user` gets
one more implied group, a rule gets another domain, a menu moves. What such a change does not name stays as it was. So
the collector keeps every definition of a record and lays them over each other in the order in which Odoo loads them.
"""

from __future__ import annotations

import ast
import csv
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from lxml import etree

from sudoo.intelligence.view_records import qualify_xml_id

# The records that are neither views nor access rights, with the word that the tools use for them.
ARTIFACT_KINDS: dict[str, str] = {
    "ir.actions.act_window": "action_window",
    "ir.actions.server": "action_server",
    "ir.actions.report": "action_report",
    "ir.actions.client": "action_client",
    "ir.ui.menu": "menu",
    "ir.cron": "cron",
    "mail.template": "mail_template",
    "ir.sequence": "sequence",
}
_SECURITY_MODELS = {"ir.model.access", "ir.access", "ir.rule", "res.groups", "res.groups.privilege"}
# Fields with a list of user groups. A change can add to the list or take from it.
_GROUP_LISTS = {"groups", "implied_ids", "implied_by_ids", "group_ids", "groups_id"}
_PERMISSIONS = ("perm_read", "perm_write", "perm_create", "perm_unlink")
_COMMANDS = {2: "remove", 3: "remove", 4: "add", 5: "set", 6: "set"}
_COMMAND_NAMES = {"delete": "remove", "unlink": "remove", "link": "add", "clear": "set", "set": "set"}
_RE_REF = re.compile(r"\bref\(\s*(['\"])([^'\"]+)\1")
_RE_ONLY_REF = re.compile(r"\s*ref\(\s*(['\"])([^'\"]+)\1\s*\)\s*")
_RE_MODEL_SEARCH = re.compile(r"search\(\[\(\s*['\"]model['\"]\s*,\s*['\"]=['\"]\s*,\s*['\"]([\w.]+)['\"]")

# One definition of a record: the module, the file, and the fields that it sets.
Definition = tuple[str, str, dict[str, Any]]


class RecordCollector:
    """Collects the records of all modules. Feed the modules and their files in the order in which Odoo loads them."""

    def __init__(self, version: str) -> None:
        self._menu_groups = "groups_id" if float(version) < 19 else "group_ids"
        self._records: dict[tuple[str, str], list[Definition]] = {}
        self._made_models: dict[str, str] = {}

    def add_xml(self, root: etree._Element, module: str, file_path: str) -> None:
        for node in root.iter("record", "menuitem"):
            model = "ir.ui.menu" if node.tag == "menuitem" else (node.get("model") or "").strip()
            xml_id = (node.get("id") or "").strip()
            if xml_id and model == "ir.model" and (name := node.findtext("field[@name='model']")):
                self._made_models[qualify_xml_id(xml_id, module)] = name.strip()
            if xml_id and (model in _SECURITY_MODELS or model in ARTIFACT_KINDS):
                values = self._menu_values(node, module) if node.tag == "menuitem" else _record_values(node, module)
                self._add(model, xml_id, module, file_path, values)
                self._add_implied(qualify_xml_id(xml_id, module), values.get("implied_by_ids", []), module, file_path)

    def _add_implied(self, group: str, commands: list[list[Any]], module: str, file_path: str) -> None:
        """From 19.0 a group can also name the groups that imply it, which changes those other groups."""
        for action, others in commands:
            for other in others:
                if ("res.groups", other) in self._records:  # Odoo loads a group before anything points to it
                    change = {"implied_ids": [["remove" if action == "remove" else "add", [group]]]}
                    self._add("res.groups", other, module, file_path, change)

    def add_csv(self, path: Path, module: str, file_path: str) -> None:
        """Read a CSV file. Its name is the model: `ir.model.access.csv`, `ir.rule.csv`, or `ir.access-more.csv`."""
        model = path.stem.partition("-")[0]
        if model not in _SECURITY_MODELS and model not in ARTIFACT_KINDS:
            return
        with path.open(encoding="utf-8", errors="replace", newline="") as lines:
            for row in csv.DictReader(lines):
                values = dict(
                    _csv_value(column, (text or "").strip(), module) for column, text in row.items() if column
                )
                if xml_id := values.pop("id", ""):
                    self._add(model, xml_id, module, file_path, values)

    def _add(self, model: str, xml_id: str, module: str, file_path: str, values: dict[str, Any]) -> None:
        self._records.setdefault((model, qualify_xml_id(xml_id, module)), []).append((module, file_path, values))

    def _menu_values(self, item: etree._Element, module: str) -> dict[str, Any]:
        """`<menuitem>` is the short way to write a menu. One menu item inside another is below it."""
        values: dict[str, Any] = {
            key: text for key, text in item.attrib.items() if key not in ("id", "parent", "groups")
        }
        above = item.getparent()
        parent = item.get("parent") or (above.get("id") if above is not None and above.tag == "menuitem" else "")
        if parent:
            values["parent_id"] = f"ref({qualify_xml_id(parent, module)})"
        if item.get("action"):
            values["action"] = f"ref({qualify_xml_id(item.get('action'), module)})"
        if item.get("groups"):
            names = [name.strip() for name in item.get("groups").split(",") if name.strip()]
            values[self._menu_groups] = [
                ["remove" if name.startswith("-") else "add", [qualify_xml_id(name.lstrip("-"), module)]]
                for name in names
            ]
        return values

    def rows(self, models: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
        """The rows for the index, for each table. `models` are the names of all models of this Odoo version."""
        # An external id has an underscore for every dot, so only the list of models tells them apart.
        names = {f"model_{name.replace('.', '_')}": name for name in models} | self._made_models
        tables: dict[str, list[dict[str, Any]]] = {
            table: []
            for table in ("security_access", "security_rules", "security_groups", "security_privileges", "artifacts")
        }
        for (model, xml_id), definitions in self._records.items():
            module, file_path, _values = definitions[0]
            values = merge_values(definitions)
            place = {"xml_id": xml_id, "name": values.get("name") or xml_id.partition(".")[2], "source_module": module}
            changes = json.dumps(definitions if len(definitions) > 1 else [], separators=(",", ":"))
            where = {**place, "file_path": file_path, "changes_json": changes}
            if model in ARTIFACT_KINDS:
                about = values.get("res_model") or values.get("model") or _model_name(values.get("model_id", ""), names)
                # The code of a server action or the text of an email is only shown in part.
                shown = {name: value[:500] for name, value in values.items()}
                kind = {"kind": ARTIFACT_KINDS[model], "model_name": about, "fields_json": json.dumps(shown)}
                tables["artifacts"].append({**where, **kind})
            elif model == "res.groups":
                tables["security_groups"].append({**where, **group_columns(values)})
            elif model == "res.groups.privilege":
                tables["security_privileges"].append({**place, "category_xml_id": _target(values.get("category_id"))})
            else:
                about_model = {"model_name": _model_name(values.get("model_id", ""), names)}
                if model != "ir.rule":
                    row = {**place, "changes_json": changes, **about_model, **access_columns(values)}
                    tables["security_access"].append(row)
                if model == "ir.rule" or (
                    model == "ir.access" and (values.get("domain") or not _target(values.get("group_id")))
                ):
                    tables["security_rules"].append({**where, **about_model, **rule_columns(values)})
        return tables


def merge_values(definitions: Iterable[Definition]) -> dict[str, Any]:
    """The fields of a record after all these definitions."""
    merged: dict[str, Any] = {}
    for _module, _file, values in definitions:
        merged = _with_change(merged, values)
    return merged


def _with_change(record: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    lists = {name: _with_commands(record.get(name, []), values[name]) for name in values if name in _GROUP_LISTS}
    return {**record, **values, **lists}


def for_modules(row: dict[str, Any], installed: frozenset[str] | None) -> dict[str, Any]:
    """A row of the index as it is when only these modules are installed, with the changes that then count.

    `changes` has the modules that changed the record of another one, with the fields that are different since then.
    """
    definitions: list[Definition] = [tuple(item) for item in json.loads(row.get("changes_json") or "[]")]
    active = [item for item in definitions if installed is None or item[0] in installed]
    values: dict[str, Any] = {}
    changes = []
    for module, _file, change in active:
        before, values = values, _with_change(values, change)
        # Every module has an id of its own for the same model: `model_hr_job` in hr and in hr_recruitment.
        different = sorted(name for name in change if values[name] != before.get(name) and name != "model_id")
        if different and module != row["source_module"]:
            changes.append((module, different))
    result = {**row, "changes": changes}
    if len(active) < len(definitions):
        is_rule, is_access = "domain_force" in row, "group_xml_id" in row
        columns = rule_columns if is_rule else access_columns if is_access else group_columns
        result.update(columns(values), name=values.get("name") or row["name"])
    return result


def access_columns(values: dict[str, Any]) -> dict[str, Any]:
    if "operation" in values:
        permissions = _permissions_of(values["operation"])
    else:
        permissions = {name: int(_is_on(values.get(name, "0"))) for name in _PERMISSIONS}
    return {
        "group_xml_id": _target(values.get("group_id")),
        "domain": values.get("domain", ""),  # only in `ir.access` of Odoo 20.0
        "active": int(_is_on(values.get("active", "1"))),
        **permissions,
    }


def rule_columns(values: dict[str, Any]) -> dict[str, Any]:
    if "operation" in values:  # `ir.access` of Odoo 20.0: one group at most, and a domain
        groups = [group for group in [_target(values.get("group_id"))] if group]
        domain = values.get("domain") or "[(1, '=', 1)]"
        permissions = _permissions_of(values["operation"])
    else:
        groups = values.get("groups", [])
        domain = values.get("domain_force", "")
        permissions = {name: int(_is_on(values.get(name, "1"))) for name in _PERMISSIONS}
    return {
        "domain_force": domain,
        "groups_json": json.dumps(groups, separators=(",", ":")),
        "is_global": int(not groups and _is_on(values.get("global", "1"))),
        "active": int(_is_on(values.get("active", "1"))),
        **permissions,
    }


def group_columns(values: dict[str, Any]) -> dict[str, Any]:
    return {
        "category_xml_id": _target(values.get("category_id")),
        "privilege_xml_id": _target(values.get("privilege_id")),
        "implied_ids_json": json.dumps(values.get("implied_ids", []), separators=(",", ":")),
    }


def _permissions_of(operation: str) -> dict[str, int]:
    """Odoo 20.0 writes the letters of create, read, update and delete."""
    return {name: int(letter in operation.lower()) for name, letter in zip(_PERMISSIONS, "rucd")}


def _record_values(record: etree._Element, module: str) -> dict[str, Any]:
    """The fields that a `<record>` sets. What it leaves out is not in the result."""
    values: dict[str, Any] = {}
    for item in record.findall("field"):
        name = item.get("name") or ""
        ref, code, text = item.get("ref"), item.get("eval"), (item.text or "").strip()
        if name in _GROUP_LISTS:
            values[name] = [["add", [qualify_xml_id(ref, module)]]] if ref else _commands(code or "", module)
        elif ref:
            values[name] = f"ref({qualify_xml_id(ref.strip(), module)})"
        elif code:
            only_ref = _RE_ONLY_REF.fullmatch(code)
            values[name] = f"ref({qualify_xml_id(only_ref.group(2), module)})" if only_ref else f"eval({code})"
        elif item.get("search"):
            values[name] = f"search({item.get('search')})"
        else:
            values[name] = text or " ".join("".join(item.itertext()).split())
    values.pop("", None)
    return values


def access_of(record: etree._Element, module: str) -> tuple[str, str]:
    """The model and the group that the `<record>` of an access right is about, however they are written."""
    values = _record_values(record, module)
    return _model_name(values.get("model_id", ""), {}), _target(values.get("group_id"))


def _csv_value(column: str, text: str, module: str) -> tuple[str, Any]:
    """The field and the value of a cell. `group_id/id` and `group_id:id` have the external id of another record."""
    name, _, part = column.replace(":", "/").partition("/")
    if name in _GROUP_LISTS:
        return name, [["set", [qualify_xml_id(one.strip(), module) for one in text.split(",") if one.strip()]]]
    return name, f"ref({qualify_xml_id(text, module)})" if part == "id" and text else text


def _commands(code: str, module: str) -> list[list[Any]]:
    """`[(4, ref('a')), Command.unlink(ref('b'))]` as `[["add", ["a"]], ["remove", ["b"]]]`."""
    try:
        tree = ast.parse(code.strip(), mode="eval").body
    except SyntaxError:
        return [["add", _refs(code, module)]]
    if not isinstance(tree, (ast.List, ast.Tuple)):
        return [["set", _refs(code, module)]]
    found = []
    for item in tree.elts:
        action = "add"
        if isinstance(item, (ast.Tuple, ast.List)) and item.elts and isinstance(item.elts[0], ast.Constant):
            action = _COMMANDS.get(item.elts[0].value, "")
        elif isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute):
            action = _COMMAND_NAMES.get(item.func.attr, "")
        if action:
            found.append([action, _refs(ast.unparse(item), module)])
    return found


def _refs(code: str, module: str) -> list[str]:
    return [qualify_xml_id(match.group(2), module) for match in _RE_REF.finditer(code)]


def _with_commands(groups: list[str], commands: list[list[Any]]) -> list[str]:
    for action, names in commands:
        kept = [] if action == "set" else [group for group in groups if group not in names]
        groups = kept if action == "remove" else list(dict.fromkeys([*(groups if action == "add" else []), *names]))
    return groups


def _is_on(value: str) -> bool:
    """Whether a yes or no field is on. It is written as text or as eval="...", with a number or a word."""
    return value.removeprefix("eval(").removesuffix(")").strip().lower() not in ("", "0", "false", "none", "no", "off")


def _target(value: str | None) -> str:
    """The record that a value points to, "" for none: a field can also be emptied with eval="False"."""
    return value.removeprefix("ref(").removesuffix(")") if value and _is_on(value) else ""


def _model_name(ref: str, names: dict[str, str]) -> str:
    """`ref(sale.model_sale_order)` becomes `sale.order`. A plain model name stays as it is.

    ``names`` also has the complete id of a model that a data file makes, which can be anything.
    """
    if searched := _RE_MODEL_SEARCH.match(ref):
        return searched.group(1)
    target = _target(ref)
    short = target.rpartition(".")[2]
    if not short.startswith("model_"):
        return "" if ref.startswith(("eval(", "search(")) else names.get(target, target)
    return names.get(short, short.removeprefix("model_").replace("_", "."))
