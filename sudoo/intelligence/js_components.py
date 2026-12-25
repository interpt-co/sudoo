"""Read OWL components from JavaScript files: their template, settings (props), services and hooks.

This is no JavaScript parser. It knows strings, comments and brackets, which is enough to tell where a class or an
object ends and which names stand directly in it.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

_RE_CLASS = re.compile(r"\bclass\s+(\w+)\s+extends\s+([\w.]+)")
_RE_SERVICE = re.compile(r"useService\(\s*[\"']([^\"']+)[\"']\s*\)")
_RE_HOOK = re.compile(
    r"\b(useState|useRef|useEffect|onWillStart|onMounted|onWillUnmount|onPatched|onWillUpdateProps|useSubEnv|useEnv|useComponent)\s*\("
)
_TEXT = r"[\"']([^\"']+)[\"']"
# What can hold a bracket or a comma that means nothing: comments, strings, and patterns (`/["'{]/`).
_SKIPPED = (
    r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`"
    r"|(?<=[=(,:\[!&|?{};>])\s*/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/"
)
_RE_TOKEN = re.compile(rf"(?P<skip>{_SKIPPED})|(?P<open>[{{(\[])|(?P<close>[}})\]])|(?P<comma>[,;])", re.DOTALL)
_RE_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)
_RE_KEY = re.compile(r"(?:async\s+)?(?:[\"']([^\"']+)[\"']|(\w+))\s*(?=[:(]|$)")
_RE_OPTIONAL = re.compile(r"\boptional\s*:\s*true\b|\.optional\(")


@dataclass
class Component:
    name: str
    extends: str
    line: int
    template: str
    props: list[str] | None  # None when the class says nothing: then those of the class it extends count
    services: list[str]
    hooks: list[str]


def read_components(text: str) -> Iterator[Component]:
    """The classes of a file that extend another one."""
    for match in _RE_CLASS.finditer(text):
        name = match.group(1)
        start = text.find("{", match.end())
        body = text[start : _end_of(text, start)] if start >= 0 else ""
        template = re.search(rf"\bstatic\s+template\s*=\s*{_TEXT}", body)
        template = template or re.search(rf"\b{re.escape(name)}\.template\s*=\s*{_TEXT}", text)
        yield Component(
            name=name,
            extends=match.group(2),
            line=text.count("\n", 0, match.start()) + 1,
            template=template.group(1) if template else "",
            props=_props(text, body, name),
            services=sorted(set(_RE_SERVICE.findall(body))),
            hooks=sorted(set(_RE_HOOK.findall(body))),
        )


def _props(text: str, body: str, name: str) -> list[str] | None:
    """The settings of a component, `size?` for one that can be left out and `...other` for a list from elsewhere."""
    # Odoo 17.0 to 19.0 write them in the class, 16.0 mostly after it, and 20.0 as a call in the class.
    for pattern, source in (
        (r"\bstatic\s+props\s*=(?![=>])", body),
        (rf"\b{re.escape(name)}\.props\s*=(?![=>])", text),
        (r"\bprops\s*=\s*useProps\(", body),
    ):
        if match := re.search(pattern, source):
            return _names_in(source[match.end() :], text, body)
    return None


def _names_in(value: str, text: str, body: str, depth: int = 0) -> list[str]:
    """The names in `{ size: Number, ...others }`, in `["size?", "*"]`, or in the constant that is meant."""
    value = (
        _RE_COMMENT.sub("", value[: _end_of(value, 0)]).strip() if value.lstrip()[:1] in ("{", "[") else value.lstrip()
    )
    if value.startswith("{"):
        return [name for entry in _entries(value) if (name := _name_of_entry(entry))]
    if value.startswith("["):
        return [entry.strip("\"'") for entry in _entries(value)]
    if value.startswith(")"):
        return ["*"]  # `useProps()` takes whatever it gets
    reference = re.match(r"[\w.]+", value)
    if reference is None:
        return []
    written_as = reference.group()
    short = re.escape(written_as.rpartition(".")[2])
    if written_as == short:
        found, source = re.search(rf"^(?:export\s+)?const\s+{short}\s*=(?![=>])", text, re.MULTILINE), text
    elif written_as.startswith("this.constructor."):
        found, source = re.search(rf"\bstatic\s+{short}\s*=(?![=>])", body), body
    else:
        found, source = None, text
    if found and depth < 3:
        return _names_in(source[found.end() :], text, body, depth + 1)
    return [f"...{written_as}"]


def _name_of_entry(entry: str) -> str:
    if entry.startswith("..."):
        return " ".join(entry.split())
    key = _RE_KEY.match(entry)
    if key is None:
        return ""
    return f"{key.group(1) or key.group(2)}{'?' if _RE_OPTIONAL.search(entry) else ''}"


def _entries(value: str) -> list[str]:
    """What stands between the commas of an object or a list, without looking into nested ones."""
    entries, depth, start = [], 0, 1
    for token in _RE_TOKEN.finditer(value):
        if token.group("open"):
            depth += 1
        elif token.group("close"):
            depth -= 1
        if (token.group("comma") and depth == 1) or (token.group("close") and depth == 0):
            entries.append(value[start : token.start()].strip())
            start = token.end()
        if depth == 0:
            break
    return [entry for entry in entries if entry]


def _end_of(text: str, start: int) -> int:
    """The place after the bracket that closes the first one from ``start`` on, or the end of the text."""
    depth = 0
    for token in _RE_TOKEN.finditer(text, start):
        if token.group("open"):
            depth += 1
        elif token.group("close"):
            depth -= 1
            if depth <= 0:
                return token.end()
    return len(text)
