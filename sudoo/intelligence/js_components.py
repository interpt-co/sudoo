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
_RE_SKIPPED = re.compile(_SKIPPED, re.DOTALL)
_RE_TOKEN = re.compile(rf"(?P<skip>{_SKIPPED})|(?P<open>[{{(\[])|(?P<close>[}})\]])|(?P<comma>[,;])", re.DOTALL)
_RE_KEY = re.compile(r"(?:async\s+)?(?:[\"']([^\"']+)[\"']|(\w+))\s*(?=[:(]|$)")
# Odoo 20.0 calls a function for them, as often as it likes and under any name: `props = useProps({...})`,
# `color = useProps({...})`, `props = props({...})`, or `menuRef = useProps.static("menuRef", t.signal())` for one.
_RE_USE_PROPS = re.compile(r"\buseProps(?P<one>\.static)?\s*\(|=\s*props\s*\(")
# A class can also only name the list that the function in the class it extends then reads.
_RE_SCHEMA = re.compile(r"\bstatic\s+(?!defaultProps\b)(?:props?(?:Schema|Shape)|\w+Props)\s*=(?![=>])")
OWL_COMPONENT = ("Component", "owl.Component")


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
    text, code = _blank(text, comments_only=True), _blank(text)  # names in a comment or a string mean nothing
    for match in _RE_CLASS.finditer(code):
        name, extends = match.groups()
        start = code.find("{", match.end())
        end = _end_of(code, start) if start >= 0 else match.end()
        body = text[start:end] if start >= 0 else ""
        template = re.search(rf"\bstatic\s+template\s*=\s*{_TEXT}", body)
        template = template or re.search(rf"\b{re.escape(name)}\.template\s*=\s*{_TEXT}", text)
        yield Component(
            name=name,
            extends=extends,
            line=text.count("\n", 0, match.start()) + 1,
            template=template.group(1) if template else "",
            props=_props(text, body, name, extends),
            services=sorted(set(_RE_SERVICE.findall(body))),
            hooks=sorted(set(_RE_HOOK.findall(body))),
        )


def _props(text: str, body: str, name: str, extends: str) -> list[str] | None:
    """The settings of a component, `size?` for one that can be left out and `...other` for a list from elsewhere."""
    # Odoo 17.0 to 19.0 write them in the class and 16.0 mostly after it. Such a list replaces that of the parent.
    for pattern, source in (
        (r"\bstatic\s+props\s*=(?![=>])", body),
        (rf"\b{re.escape(name)}\.props\s*=(?![=>])", text),
    ):
        if match := re.search(pattern, source):
            return _names_in(source[match.end() :], text, body)

    names: list[str] = []
    code = _blank(body)
    for match in _RE_USE_PROPS.finditer(code):
        call = body[match.end() - 1 : _end_of(code, match.end() - 1)]
        if match.group("one"):
            prop, *kind = _entries(call)
            names.append(prop.strip("\"'") + ("?" if kind and _is_optional(kind[0], text, body) else ""))
        else:
            names += _names_in(call[1:], text, body)
    for match in _RE_SCHEMA.finditer(code):
        names += _names_in(body[match.end() :], text, body)
    if not names:
        return None
    if extends not in OWL_COMPONENT and "*" not in names:
        names.append(f"...{extends}")  # the calls in the class it extends count as well
    return list(dict.fromkeys(names))


def _names_in(value: str, text: str, body: str, depth: int = 0) -> list[str]:
    """The names in `{ size: Number, ...others }`, in `["size?", "*"]`, or in the constant that is meant."""
    value = value.lstrip()
    if value.startswith("{"):
        return [name for entry in _entries(value) if (name := _name_of_entry(entry, text, body))]
    if value.startswith("["):
        return [entry.strip("\"'") for entry in _entries(value)]
    if value.startswith(")"):
        return ["*"]  # `useProps()` takes whatever it gets
    reference = re.match(r"[\w.]+", value)
    if reference is None:
        return []
    written_as, rest = reference.group(), value[reference.end() :]
    if rest.startswith("("):
        owner, _, function = written_as.rpartition(".")
        if function not in ("assign", "concat", "toShape"):
            return [f"...{' '.join(value[: reference.end() + _end_of(rest, 0)].split())}"]
        # `Object.assign({}, Pager.props, {...})`, `Pager.props.concat(["size?"])`, `DialogSchema.toShape()`
        parts = [*([] if owner == "Object" else [owner]), *_entries(rest)]
        return [name for part in parts for name in _names_in(part, text, body, depth)]
    found = _definition(written_as, text, body) if depth < 3 else None
    return [f"...{written_as}"] if found is None else _names_in(found, text, body, depth + 1)


def _definition(reference: str, text: str, body: str) -> str | None:
    """What stands behind `const reference =` in the file or behind `static reference =` in the class."""
    short = re.escape(reference.rpartition(".")[2])
    if reference == short:
        found, source = re.search(rf"^(?:export\s+)?const\s+{short}\s*=(?![=>])", text, re.MULTILINE), text
    elif reference.startswith("this.constructor."):
        found, source = re.search(rf"\bstatic\s+{short}\s*=(?![=>])", body), body
    else:
        return None
    return source[found.end() :] if found else None


def _name_of_entry(entry: str, text: str, body: str) -> str:
    if entry.startswith("..."):
        return " ".join(entry.split())
    key = _RE_KEY.match(entry)
    if key is None:
        return ""
    name = key.group(1) or key.group(2)
    return f"{name}{'?' if _is_optional(entry[key.end() :].removeprefix(':') or name, text, body) else ''}"


def _is_optional(value: str, text: str, body: str, depth: int = 0) -> bool:
    """Whether `{ type: Number, optional: true }` or `t.number().optional()` says so, and not a value inside of it."""
    value = value.lstrip()
    if value.startswith("{"):
        return any(re.match(r"optional\s*:\s*true\b", entry) for entry in _entries(value))
    reference = re.match(r"[\w.]+(?=\s*(?:[,;]|$))", value)
    if reference:
        found = _definition(reference.group(), text, body) if depth < 3 else None
        return found is not None and _is_optional(found, text, body, depth + 1)
    while (bracket := re.match(r"[^{(\[,;]*[{(\[]", value)) and not bracket.group().endswith(".optional("):
        value = value[_end_of(value, bracket.end() - 1) :]
    return bracket is not None


def _entries(value: str) -> list[str]:
    """What stands between the commas of an object, a list or a call, without looking into nested ones."""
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


def _blank(text: str, comments_only: bool = False) -> str:
    """The text with spaces instead of comments, and of strings too, so that every other place stays where it is."""

    def spaces(skipped: re.Match[str]) -> str:
        found = skipped.group()
        if comments_only and not found.startswith(("//", "/*")):
            return found
        return re.sub(r"[^\n]", " ", found)

    return _RE_SKIPPED.sub(spaces, text)
