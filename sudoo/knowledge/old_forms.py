"""Finds where the files of a module still have the old form of something that Odoo changed.

A change list says in `code`, `maybe` and `xpath` how an old form is written. Only code counts here: a comment, a
docstring or a message may name what is gone, and so may a migration script.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import NamedTuple, Protocol, TypeVar

from lxml import etree

_READ = (".py", ".xml", ".csv", ".js")
_NOT_READ = re.compile(r"(^|/)(migrations|upgrades|i18n|node_modules|static/(lib|description|tests))/")
_XML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_JS_COMMENT = re.compile(r"/\*.*?\*/|(?:^|(?<=\s))//[^\n]*", re.S)
# A text that can be a name: `sale.order`, `tree,form`, `security/ir.model.access.csv`. Everything else is a message.
_NAME = re.compile(r"[rRuUbB]*(['\"])[\w.,/@-]+\1")
_CALLED = re.compile(r"(?:(\w+)\(|^name=\"(\w+)\")$")


class OldForm(Protocol):
    """How the old form of a change is written in a file."""

    @property
    def code(self) -> Iterable[str]: ...  # nothing but the old form

    @property
    def maybe(self) -> Iterable[str]: ...  # can be the old form, and right code as well

    @property
    def xpath(self) -> str: ...  # the old form in the XML of a view


Change = TypeVar("Change", bound=OldForm)


class Found(NamedTuple):
    path: str
    lines: list[int]
    certain: bool


def line_list(lines: list[int], limit: int = 10) -> str:
    more = f" and {len(lines) - limit} more" if len(lines) > limit else ""
    return ", ".join(str(line) for line in lines[:limit]) + more


def read_module(folder: Path) -> dict[str, str]:
    """The files of a module that can hold an old form, by their path in the module."""
    paths = ((path.relative_to(folder).as_posix(), path) for path in sorted(folder.rglob("*")))
    return {
        rel: path.read_text(encoding="utf-8", errors="replace")
        for rel, path in paths
        if rel.endswith(_READ) and not _NOT_READ.search(rel) and path.is_file()
    }


def find_old_forms(
    files: Mapping[str, str], changes: Iterable[Change], known_methods: Iterable[str] = ()
) -> list[tuple[Change, list[Found]]]:
    """The changes whose old form stands in the files, each with the files and lines.

    `known_methods` are methods that other modules bring along, so a call of one is no old form.
    """
    changes = list(changes)
    files = {rel: text for rel, text in files.items() if rel.endswith(_READ) and not _NOT_READ.search(rel)}
    trees = {rel: tree for rel, text in files.items() if _is_data(rel) and (tree := _parse(text)) is not None}
    known = _own_methods(files) | set(known_methods)
    forms = {form for change in changes for form in (*change.code, *change.maybe)}
    calls = {
        form: called[1] or called[2]
        for form in forms
        if (called := _CALLED.search(form)) and not form.startswith("def ")
    }
    places = _find(files, {form for form in forms if calls.get(form) not in known})
    result = []
    for change in changes:
        certain: dict[str, set[int]] = {}
        for form in change.code:
            for rel, line in places.get(form, ()):
                # A view is read as XML where the change says how to look, that is more exact than its text.
                if not (change.xpath and rel in trees and is_view_form(form)):
                    certain.setdefault(rel, set()).add(line)
        for rel, tree in trees.items() if change.xpath else ():
            if lines := {node.sourceline or 1 for node in tree.xpath(change.xpath)}:
                certain.setdefault(rel, set()).update(lines)
        maybe: dict[str, set[int]] = {}
        for form in change.maybe:
            for rel, line in places.get(form, ()):
                if line not in certain.get(rel, ()):
                    maybe.setdefault(rel, set()).add(line)
        found = [Found(rel, sorted(lines), True) for rel, lines in sorted(certain.items())]
        found += [Found(rel, sorted(lines), False) for rel, lines in sorted(maybe.items())]
        if found:
            result.append((change, found))
    return result


def _find(files: Mapping[str, str], forms: set[str]) -> dict[str, list[tuple[str, int]]]:
    """Where each form stands, by path and line."""
    pattern = {form: re.compile(_whole(form)) for form in forms}
    places: dict[str, list[tuple[str, int]]] = {}
    for rel, text in sorted(files.items()):
        # Most files have nothing of it. That is quick to see, and reading the code of a file is not.
        here = [form for form in forms if max(form.split(), key=len) in text]
        here = [form for form in here if _is_data(rel) or not is_view_form(form)]
        lines = _code_lines(rel, text) if here else []
        if rel.endswith(".py") and any(form.startswith("from ") for form in here):
            lines += _imports(text)
        for number, line in lines:
            for form in here:
                if form in line and pattern[form].search(line):
                    places.setdefault(form, []).append((rel, number))
    return places


def _own_methods(files: Mapping[str, str]) -> set[str]:
    """Methods that the module brings along itself, so it does not miss the ones that Odoo removed."""
    text = "\n".join(text for rel, text in files.items() if rel.endswith(".py"))
    extended = set(re.findall(r"\bsuper\([^()]*\)\.(\w+)\(", text))
    return set(re.findall(r"\bdef (\w+)\(", text)) - extended


def _is_data(rel: str) -> bool:
    """Whether a file has records and views. The XML in static/ is for the browser."""
    return rel.endswith(".xml") and "static/" not in rel


def is_view_form(form: str) -> bool:
    """A tag, an XPath or an attribute. In other files the same letters mean something else."""
    return form.startswith(("<", "//", "]/")) or form.endswith("=")


def _whole(form: str) -> str:
    """A pattern for an old form as a whole word."""
    before = r"(?<![\w-])" if re.match(r"\w", form) else ""
    if form.endswith("("):
        before += r"(?<!def )"
    after = r"(?!\w)" if re.search(r"\w$", form) else ""
    if re.fullmatch(r"\w+(\.\w+)+", form):
        after = r"(?!\w|\.\w)"  # `sale.order` is another model than `sale.order.line`
    return before + re.escape(form) + after


def _parse(text: str) -> etree._Element | None:
    try:
        return etree.fromstring(text.encode())
    except etree.XMLSyntaxError:
        return None


def _code_lines(rel: str, text: str) -> list[tuple[int, str]]:
    """The lines of a file with their number, without comments and messages."""
    if rel.endswith(".py"):
        return _python_lines(text)
    comment = {"xml": _XML_COMMENT, "js": _JS_COMMENT}.get(rel.rpartition(".")[2])
    if comment:
        text = comment.sub(lambda found: "\n" * found[0].count("\n"), text)
    return list(enumerate(text.split("\n"), 1))


def _python_lines(text: str) -> list[tuple[int, str]]:
    lines = text.split("\n")
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (SyntaxError, tokenize.TokenError):
        return [(number, line) for number, line in enumerate(lines, 1) if not line.lstrip().startswith("#")]
    for token in reversed(tokens):
        if token.type == tokenize.COMMENT or (token.type == tokenize.STRING and not _NAME.fullmatch(token.string)):
            (first, start), (last, end) = token.start, token.end
            rest = lines[last - 1][end:]
            for row in range(first, last + 1):
                lines[row - 1] = "" if row > first else lines[row - 1][:start]
            lines[last - 1] += f'""{rest}'
    return list(enumerate(lines, 1))


def _imports(text: str) -> list[tuple[int, str]]:
    """`from odoo import api, registry` as one line for each name."""
    try:
        nodes = [node for node in ast.walk(ast.parse(text)) if isinstance(node, ast.ImportFrom)]
    except (SyntaxError, ValueError):
        return []
    return [(node.lineno, f"from {node.module} import {alias.name}") for node in nodes for alias in node.names]
