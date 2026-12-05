"""Analyze JS/OWL components for migration.

Enhanced regex-based analysis for ES modules, OWL lifecycle methods,
component props, registry registrations, patch calls, and template references.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class JsComponentInfo:
    """Information about a JS/OWL component."""

    name: str
    template: str = ""
    extends: str = ""
    source_file: str = ""
    is_owl: bool = False
    props: list[str] = field(default_factory=list)
    lifecycle_methods: list[str] = field(default_factory=list)


@dataclass
class JsImport:
    """An ES module import."""

    source: str  # module path, e.g. "@odoo/owl", "@web/core/utils"
    names: list[str] = field(default_factory=list)  # imported names
    default_name: str = ""  # default import name
    source_file: str = ""


@dataclass
class JsRegistryCall:
    """A registry.category().add() call."""

    category: str  # e.g. "actions", "fields", "services"
    key: str  # the registered name
    source_file: str = ""


@dataclass
class JsPatchCall:
    """A patch() call on a component."""

    target: str  # e.g. "ListRenderer.prototype"
    source_file: str = ""


@dataclass
class JsAnalysis:
    """Analysis of JS files in a module."""

    components: list[JsComponentInfo] = field(default_factory=list)
    template_references: list[str] = field(default_factory=list)
    bundle_references: list[str] = field(default_factory=list)
    imports: list[JsImport] = field(default_factory=list)
    registry_calls: list[JsRegistryCall] = field(default_factory=list)
    patch_calls: list[JsPatchCall] = field(default_factory=list)


# OWL lifecycle methods
OWL_LIFECYCLE = {
    "setup",
    "willStart",
    "willUpdateProps",
    "willPatch",
    "patched",
    "willUnmount",
    "willDestroy",
    "onMounted",
    "onWillUnmount",
    "onWillStart",
    "onWillUpdateProps",
    "onWillRender",
    "onRendered",
    "onPatched",
    "onError",
}

# Patterns
_RE_CLASS = re.compile(r"class\s+(\w+)\s+extends\s+([\w.]+)")
_RE_TEMPLATE_ASSIGN = re.compile(r'(\w+)\.template\s*=\s*["\']([^"\']+)')
_RE_TEMPLATE_STATIC = re.compile(r'static\s+template\s*=\s*["\']([^"\']+)["\']')
_RE_TEMPLATE_REF = re.compile(r'template\s*[:=]\s*["\']([^"\']+)["\']')
_RE_IMPORT = re.compile(
    r"import\s+"
    r"(?:(?P<default>\w+)\s*,?\s*)?"
    r"(?:\{(?P<named>[^}]+)\}\s*)?"
    r'from\s+["\'](?P<source>[^"\']+)["\']'
)
_RE_REGISTRY = re.compile(r'registry\s*\.\s*category\s*\(\s*["\'](\w+)["\']\s*\)\s*\.\s*add\s*\(\s*["\']([^"\']+)["\']')
_RE_PATCH = re.compile(r"patch\s*\(\s*(\w[\w.]*\.prototype)")
_RE_PROPS = re.compile(r"static\s+props\s*=\s*\{([^}]+)\}", re.DOTALL)
_RE_PROP_KEY = re.compile(r'["\']?(\w+)["\']?\s*:')


def analyze_js_files(module_path: Path) -> JsAnalysis:
    """Analyze all JS files in a module."""
    analysis = JsAnalysis()

    static_dir = module_path / "static" / "src"
    if not static_dir.is_dir():
        return analysis

    for js_file in sorted(static_dir.glob("**/*.js")):
        try:
            content = js_file.read_text(errors="replace")
        except OSError:
            continue

        source_file = str(js_file.relative_to(module_path))
        _analyze_single_file(content, source_file, analysis)

    # Also analyze XML templates in static/src/**/*.xml
    for xml_file in sorted(static_dir.glob("**/*.xml")):
        try:
            content = xml_file.read_text(errors="replace")
        except OSError:
            continue
        # Extract template names from t-name attributes
        for match in re.finditer(r't-name=["\']([^"\']+)["\']', content):
            tmpl = match.group(1)
            if tmpl not in analysis.template_references:
                analysis.template_references.append(tmpl)

    # Check manifest for bundle references
    manifest_path = module_path / "__manifest__.py"
    if manifest_path.is_file():
        manifest_content = manifest_path.read_text(errors="replace")
        for match in re.finditer(r'["\']web\.assets_\w+["\']', manifest_content):
            analysis.bundle_references.append(match.group(0).strip("\"'"))

    return analysis


def _analyze_single_file(content: str, source_file: str, analysis: JsAnalysis) -> None:
    """Analyze a single JS file."""
    # ES module imports
    for match in _RE_IMPORT.finditer(content):
        default_name = match.group("default") or ""
        named_raw = match.group("named") or ""
        source = match.group("source")

        names = []
        if named_raw:
            names = [n.strip().split(" as ")[0].strip() for n in named_raw.split(",") if n.strip()]

        analysis.imports.append(
            JsImport(
                source=source,
                names=names,
                default_name=default_name,
                source_file=source_file,
            )
        )

    # Class definitions (components)
    for match in _RE_CLASS.finditer(content):
        name = match.group(1)
        extends = match.group(2)
        is_owl = extends in ("Component", "owl.Component", "EventBus")

        # Look for template
        template = ""
        tmpl_match = re.search(rf'{name}\.template\s*=\s*["\']([^"\']+)', content)
        if tmpl_match:
            template = tmpl_match.group(1)
        # Also check static template inside class body
        class_start = match.end()
        # Find the approximate class body (look for next closing brace at same indent)
        class_body = content[class_start : class_start + 5000]
        static_tmpl = _RE_TEMPLATE_STATIC.search(class_body)
        if static_tmpl:
            template = static_tmpl.group(1)

        # Extract props
        props: list[str] = []
        props_match = _RE_PROPS.search(class_body)
        if props_match:
            props_body = props_match.group(1)
            props = _RE_PROP_KEY.findall(props_body)

        # Detect lifecycle methods
        lifecycle: list[str] = []
        for lc in OWL_LIFECYCLE:
            if re.search(rf"\b{lc}\s*\(", class_body):
                lifecycle.append(lc)

        analysis.components.append(
            JsComponentInfo(
                name=name,
                template=template,
                extends=extends,
                source_file=source_file,
                is_owl=is_owl,
                props=props,
                lifecycle_methods=lifecycle,
            )
        )

    # Template references
    for match in _RE_TEMPLATE_REF.finditer(content):
        tmpl = match.group(1)
        if tmpl not in analysis.template_references:
            analysis.template_references.append(tmpl)

    # Registry registrations
    for match in _RE_REGISTRY.finditer(content):
        analysis.registry_calls.append(
            JsRegistryCall(
                category=match.group(1),
                key=match.group(2),
                source_file=source_file,
            )
        )

    # Patch calls
    for match in _RE_PATCH.finditer(content):
        analysis.patch_calls.append(
            JsPatchCall(
                target=match.group(1),
                source_file=source_file,
            )
        )
