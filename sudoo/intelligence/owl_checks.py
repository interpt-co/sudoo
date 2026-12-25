"""Screen components that an Odoo version cannot open, because it ships another OWL."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

from lxml import etree

from sudoo.intelligence.check_report import ModuleCheckReport
from sudoo.knowledge.playbooks import changed_by

_OWL_IMPORT = re.compile(r"""import\s*\{([^}]*)\}\s*from\s*["']@odoo/owl["']|\{([^}]*)\}\s*=\s*owl\b""")
# Names of OWL 2 that OWL 3 does not have. A module gets `undefined` for them.
_OWL_2_ONLY = {"useState", "useRef", "reactive", "useExternalListener", "useChildSubEnv", "onRendered"}
_STATIC_PROPS = re.compile(r"^[ \t]*(?:static\s+(?:get\s+)?|[A-Z]\w*\.)(props|defaultProps)\b(?=\s*[=({])", re.M)
_TEMPLATE_NAME = re.compile(r"""\btemplate\s*=\s*["']([\w.-]+)["']""")
# `state.x` or `props.x` that is not `this.state.x` or the end of another name.
_WITHOUT_THIS = re.compile(r"(?<![\w.$])(state|props)\.\w")
_TEXT = re.compile(r"'[^']*'|\"[^\"]*\"")
_REMOVED_DIRECTIVES = ("t-slot", "t-portal", "t-raw")


def check_owl(module_path: Path, vnum: float, report: ModuleCheckReport) -> None:
    """Report OWL 2 code in a module for a version that has OWL 3."""
    component, directives = changed_by("owl_version_3_20", vnum), changed_by("owl_template_directives_20", vnum)
    if component is None or directives is None:
        return
    version = report.target_version
    static_src = module_path / "static" / "src"
    templates: set[str] = set()
    for file in sorted(static_src.glob("**/*.js")):
        rel, source = str(file.relative_to(module_path)), file.read_text(encoding="utf-8", errors="replace")
        templates.update(_TEMPLATE_NAME.findall(source))
        for line, text in _old_component_code(source, version):
            report.add("critical", "owl_js", rel, line, text, component.do)

    for file in sorted(static_src.glob("**/*.xml")):
        try:
            root = etree.parse(str(file)).getroot()
        except etree.XMLSyntaxError:
            continue  # reported with the other files
        rel = str(file.relative_to(module_path))
        for template in root.iterchildren(etree.Element):
            for element in template.iter(etree.Element):
                for name in _REMOVED_DIRECTIVES:
                    if element.get(name) is not None:
                        text = f"Template `{template.get('t-name')}` uses `{name}`, which Odoo {version} does not know."
                        report.add("critical", "owl_js", rel, element.sourceline, text, directives.do)
            if parent := template.get("t-inherit"):
                for line, name in _names_without_this(template):
                    text = f"The change to `{parent}` reads `{name}`, which is undefined unless that template sets it."
                    report.add("warning", "owl_js", rel, line, text, component.do)
            elif template.get("t-name") in templates:
                for line, name in _names_without_this(template):
                    text = f"Template `{template.get('t-name')}` reads `{name}` without `this.`, so it is undefined."
                    report.add("critical", "owl_js", rel, line, text, component.do)


def _old_component_code(source: str, version: str) -> Iterator[tuple[int, str]]:
    def line_of(position: int) -> int:
        return source.count("\n", 0, position) + 1

    for match in _OWL_IMPORT.finditer(source):
        names = {re.split(r"\s+as\s+|:", name)[0].strip() for name in (match[1] or match[2]).split(",")}
        for name in sorted(names & _OWL_2_ONLY):
            yield line_of(match.start()), f"`{name}` is not in the OWL of Odoo {version}, so the screen does not open."
    for match in _STATIC_PROPS.finditer(source):
        what = f"`static {match[1]}`, and Odoo {version} does not open such a component"
        yield line_of(match.start(1)), f"The component has {what}."


def _names_without_this(template: etree._Element) -> Iterator[tuple[int, str]]:
    """Where a template reads the state or the props of its component as OWL 2 allowed it."""
    elements = list(template.iter(etree.Element))
    own_names = {element.get(key) for element in elements for key in ("t-as", "t-set", "t-slot-scope")}
    for element in elements:
        found = {
            match[1]
            for key, value in element.attrib.items()
            if str(key).startswith("t-") and key != "t-else"  # OWL does not read what stands in t-else
            for match in _WITHOUT_THIS.finditer(_TEXT.sub("''", str(value)))
        }
        for name in sorted(found - own_names):
            yield element.sourceline or 1, name
