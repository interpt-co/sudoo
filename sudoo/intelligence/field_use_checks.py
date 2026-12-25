"""Looks up the fields that a module names inside a text: `related="order_id.name"`, a sort order, the expressions of
views and actions.

Odoo reads such a text only when it loads the module, opens the screen or runs the search, and stops there when a field
is not on the model.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator

from lxml import etree

from sudoo.intelligence.check_report import ModuleCheckReport
from sudoo.intelligence.field_expressions import (
    context_values,
    grouped_paths,
    names_used,
    parse,
    searched_paths,
    sorted_paths,
    text_of,
)
from sudoo.intelligence.module_scope import ModuleScope
from sudoo.intelligence.module_source import ModelClass, class_values

# Settings of a model that name fields of it.
_MODEL_SETTINGS = ("_order", "_rec_name", "_rec_names_search")
# Arguments of a field that name a field of the same model, or a path that starts there.
_FIELD_ARGUMENTS = ("related", "currency_field")
_VIEW_ATTRIBUTES = frozenset(
    {"invisible", "readonly", "required", "column_invisible", "context", "domain", "filter_domain", "default_order"}
)
# Records that search a model: the field that says which one, and the field with the condition.
_SEARCHES = {
    "ir.actions.act_window": ("res_model", "domain"),
    "ir.filters": ("model_id", "domain"),
    "ir.rule": ("model_id", "domain_force"),
    "ir.access": ("model_id", "domain"),
    "base.automation": ("model_id", "filter_domain"),
}

# Whose field it is (the model of the element, the one that its field points to, the one of the record around it, or a
# default value for the linked model) and the path of the field.
Use = tuple[str, str]
OWN, LINKED, OUTER, DEFAULT = "own", "linked", "outer", "default"


class FieldUses:
    """Reports the fields in one file that a model does not have."""

    def __init__(self, rel: str, scope: ModuleScope, report: ModuleCheckReport) -> None:
        self.rel = rel
        self.scope = scope
        self.report = report

    def look_up(self, model: str, path: str, category: str, line: int | None, where: str) -> None:
        found = self.scope.first_missing_field(model, path.split(".")) if model else None
        if found is None:
            return
        owner, name = found
        missing = self.scope.missing_field(owner, name)
        text = f"{where} uses the field `{name}` of `{owner}`: {missing.reason}."
        look = f"Call `odoo_model('{owner}', '{self.scope.db.version}')` to verify exact field names."
        self.report.add(missing.severity, category, self.rel, line, text, missing.fix or look)

    def look_up_default(self, model: str, name: str, category: str, line: int | None, where: str) -> None:
        """A default value for a field that is gone does nothing. Only a known old name says that it is about this model."""
        if hint := self.scope.renamed(model, name) if model else "":
            text = f"{where} gives a value to the field `{name}` of `{model}`, which Odoo no longer has, so it is lost."
            self.report.add("warning", category, self.rel, line, text, hint)

    # ------------------------------------------------------------------
    # Python
    # ------------------------------------------------------------------

    def check_model(self, cls: ModelClass) -> None:
        """Check the fields that a model names outside of its methods."""
        is_mixin = cls.kind == "AbstractModel"  # its order and domains can name fields of the models that use it
        for name, value, line in class_values(cls.node) if cls.named else ():
            if name in _MODEL_SETTINGS and not is_mixin:
                texts = (text_of(part) for part in ast.walk(value))
                for path in (path for text in texts for path in sorted_paths(text)):
                    self.look_up(cls.name, path, "python", line, f"`{name}`")
            if name not in cls.fields or not isinstance(value, ast.Call):
                continue
            arguments = {argument.arg: argument.value for argument in value.keywords}
            for argument in _FIELD_ARGUMENTS:
                if path := text_of(arguments.get(argument)):
                    self.look_up(cls.name, path, "python", line, f'`{name}` with `{argument}="{path}"`')
            if ast.unparse(value.func) == "fields.One2many":
                inverse = text_of(arguments.get("inverse_name") or (value.args[1] if len(value.args) > 1 else None))
                if inverse:
                    self.look_up(cls.fields[name], inverse, "python", line, f"`{name}`")
            domain = parse(text_of(arguments.get("domain")))  # one that is written as code is read with the methods
            for path in searched_paths(domain):
                self.look_up(cls.fields[name], path, "python", line, f"The domain of `{name}`")
            for used in () if is_mixin else sorted(names_used(domain)):
                if not used.startswith("parent."):
                    self.look_up(cls.name, used, "python", line, f"The domain of `{name}`")

    # ------------------------------------------------------------------
    # Views and other records
    # ------------------------------------------------------------------

    def check_attribute(self, view: str, tag: str, name: str, text: str, line: int, models: dict[str, str]) -> None:
        """Check the expression in an attribute of a view. `models` tells which model stands behind each kind of use."""
        where = f'View `{view}`: `{name}="{_short(text)}"`'
        for whose, path in _uses_in_view(tag, name, text):
            if whose == DEFAULT:
                self.look_up_default(models[LINKED], path, "view", line, where)
            else:
                self.look_up(models[whose], path, "view", line, where)

    def check_record(self, rec: etree._Element, model: str) -> None:
        """Check the search conditions and the context of an action, a rule or a saved filter."""
        about, condition = _SEARCHES.get(model, ("", ""))
        values = {field.get("name"): field for field in rec.findall("field")}
        if about not in values:
            return
        searched = (values[about].text or "").strip() or self.scope.model_of_ref(values[about].get("ref") or "")
        category = "security" if model in ("ir.rule", "ir.access") else "view"
        where = f"`{model}` record `{rec.get('id') or ''}`"
        if (field := values.get(condition)) is not None:
            for path in searched_paths(_written(field)):
                self.look_up(searched, path, category, field.sourceline, f"The {condition} of {where}")
        if (field := values.get("context")) is not None:
            for key, value in context_values(_written(field)).items():
                for path in grouped_paths(value) if key == "group_by" else ():
                    self.look_up(searched, path, category, field.sourceline, f"The context of {where}")
                if key.startswith("default_"):
                    name = key.removeprefix("default_")
                    self.look_up_default(searched, name, category, field.sourceline, f"The context of {where}")


def is_expression(attribute: str) -> bool:
    return attribute in _VIEW_ATTRIBUTES or attribute.startswith("decoration-")


def _uses_in_view(tag: str, name: str, text: str) -> Iterator[Use]:
    if name == "default_order":
        yield from ((OWN, path) for path in sorted_paths(text))
        return
    expression = parse(text)
    if name in ("domain", "filter_domain"):
        whose = LINKED if name == "domain" and tag == "field" else OWN
        yield from ((whose, path) for path in searched_paths(expression) if not path.startswith("parent."))
    if name == "context":
        for key, value in context_values(expression).items():
            if key == "group_by":
                yield from ((OWN, path) for path in grouped_paths(value))
            elif key.startswith("default_"):
                yield DEFAULT, key.removeprefix("default_")
    for used in sorted(names_used(expression)):
        outer = used.startswith("parent.")
        yield (OUTER if outer else OWN), used.removeprefix("parent.")


def _written(field: etree._Element) -> ast.expr | None:
    """The expression in a field of a record. In `eval` it is code already, or a text that holds the code."""
    if field.get("eval"):
        value = parse(field.get("eval") or "")
        return parse(text_of(value)) if text_of(value) else value
    return parse(field.text or "")


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= 80 else f"{text[:77]}..."
