"""Parse Odoo module structure and extract metadata."""

import ast
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from sudoo.exceptions import SudooError

# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------


@dataclass
class ParameterDef:
    """A method parameter."""

    name: str
    annotation: str = ""
    default: str = ""
    kind: str = ""  # "positional", "keyword", "var_positional", "var_keyword"


@dataclass
class DecoratorDef:
    """A decorator on a method."""

    name: str  # e.g., "api.depends", "api.model", "http.route"
    args: list[str] = field(default_factory=list)
    kwargs: dict[str, str] = field(default_factory=dict)
    raw: str = ""  # raw source text


@dataclass
class FieldDef:
    """An Odoo field definition."""

    name: str
    field_type: str
    comodel_name: str = ""
    related: str = ""
    compute: str = ""
    string: str = ""
    required: bool = False
    readonly: bool = False
    store: bool | None = None
    selection_keys: list[str] = field(default_factory=list)
    inverse_name: str = ""
    domain: str = ""
    attrs: dict = field(default_factory=dict)


@dataclass
class MethodDef:
    """An Odoo method definition with enriched context."""

    name: str
    parameters: list[ParameterDef] = field(default_factory=list)
    decorators: list[DecoratorDef] = field(default_factory=list)
    decorator_args: dict[str, list[str]] = field(default_factory=dict)  # kept for compat
    self_field_refs: list[str] = field(default_factory=list)
    calls_super: bool = False
    method_calls: list[str] = field(default_factory=list)
    source: str = ""
    return_annotation: str = ""


@dataclass
class ModelDef:
    """An Odoo model definition."""

    name: str
    inherit: list[str] = field(default_factory=list)
    inherits: dict[str, str] = field(default_factory=dict)
    description: str = ""
    fields: dict[str, FieldDef] = field(default_factory=dict)
    methods: list[str] = field(default_factory=list)
    method_defs: dict[str, MethodDef] = field(default_factory=dict)
    source_file: str = ""


@dataclass
class ArchElement:
    """A significant element in a view arch."""

    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    xpath: str = ""  # XPath to this element from root
    children_count: int = 0
    text: str = ""


@dataclass
class ViewDef:
    """An Odoo view definition."""

    xml_id: str
    model: str
    view_type: str
    arch: str
    inherit_id: str = ""
    priority: int = 16
    source_file: str = ""
    field_references: list[str] = field(default_factory=list)
    arch_elements: list[ArchElement] = field(default_factory=list)


@dataclass
class SecurityRule:
    """An ir.model.access rule."""

    id: str
    model: str
    group: str
    perm_read: bool = True
    perm_write: bool = False
    perm_create: bool = False
    perm_unlink: bool = False


@dataclass
class ManifestData:
    """Parsed __manifest__.py data."""

    name: str = ""
    version: str = ""
    depends: list[str] = field(default_factory=list)
    data: list[str] = field(default_factory=list)
    demo: list[str] = field(default_factory=list)
    installable: bool = True
    auto_install: bool = False
    license: str = "LGPL-3"
    author: str = ""
    website: str = ""
    category: str = ""
    summary: str = ""
    description: str = ""


@dataclass
class RouteDef:
    """An http.route method."""

    name: str  # method name
    route: list[str] = field(default_factory=list)  # URL patterns
    methods: list[str] = field(default_factory=list)  # GET, POST
    auth: str = "user"
    website: bool = False
    csrf: bool = True
    parameters: list[ParameterDef] = field(default_factory=list)
    decorators: list[DecoratorDef] = field(default_factory=list)
    source: str = ""


@dataclass
class ControllerDef:
    """An Odoo controller class."""

    name: str  # class name
    inherit: str = ""  # _inherit value
    routes: dict[str, RouteDef] = field(default_factory=dict)
    source_file: str = ""


@dataclass
class DataRecordDef:
    """A parsed XML data record (ir.cron, ir.actions.*, mail.template, etc.)."""

    xml_id: str
    model: str
    fields: dict[str, str] = field(default_factory=dict)  # field name -> value
    noupdate: bool = False
    source_file: str = ""


@dataclass
class ModuleInfo:
    """Complete parsed module information."""

    name: str
    path: Path
    manifest: ManifestData = field(default_factory=ManifestData)
    models: dict[str, ModelDef] = field(default_factory=dict)
    views: list[ViewDef] = field(default_factory=list)
    security_rules: list[SecurityRule] = field(default_factory=list)
    migration_scripts: list[Path] = field(default_factory=list)
    controllers: dict[str, ControllerDef] = field(default_factory=dict)
    data_records: list[DataRecordDef] = field(default_factory=list)
    module_type: str = "full"  # "full" or "saas"


# ---------------------------------------------------------------------------
# Manifest parsing
# ---------------------------------------------------------------------------


def parse_manifest(module_path: Path) -> ManifestData:
    """Parse __manifest__.py from a module directory."""
    manifest_file = module_path / "__manifest__.py"
    if not manifest_file.is_file():
        manifest_file = module_path / "__openerp__.py"
    if not manifest_file.is_file():
        raise SudooError(f"No manifest found in {module_path}")

    source = manifest_file.read_text()
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        raise SudooError(f"Failed to parse manifest: {e}") from e

    # The manifest is a single dict expression
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Dict):
            return _dict_node_to_manifest(node.value)

    raise SudooError(f"Could not extract manifest dict from {manifest_file}")


def _dict_node_to_manifest(node: ast.Dict) -> ManifestData:
    """Convert an AST Dict node to ManifestData."""
    manifest = ManifestData()

    for key, value in zip(node.keys, node.values):
        if not isinstance(key, (ast.Constant, ast.Str)):
            continue
        key_str = key.value if isinstance(key, ast.Constant) else key.s

        if isinstance(value, (ast.Constant, ast.Str)):
            val = value.value if isinstance(value, ast.Constant) else value.s
            if key_str == "name":
                manifest.name = str(val)
            elif key_str == "version":
                manifest.version = str(val)
            elif key_str == "license":
                manifest.license = str(val)
            elif key_str == "author":
                manifest.author = str(val)
            elif key_str == "website":
                manifest.website = str(val)
            elif key_str == "category":
                manifest.category = str(val)
            elif key_str == "summary":
                manifest.summary = str(val)
            elif key_str == "description":
                manifest.description = str(val)
            elif key_str == "installable":
                manifest.installable = bool(val)
            elif key_str == "auto_install":
                manifest.auto_install = bool(val)

        elif isinstance(value, ast.List):
            items = []
            for elt in value.elts:
                if isinstance(elt, (ast.Constant, ast.Str)):
                    items.append(elt.value if isinstance(elt, ast.Constant) else elt.s)
            if key_str == "depends":
                manifest.depends = items
            elif key_str == "data":
                manifest.data = items
            elif key_str == "demo":
                manifest.demo = items

        elif isinstance(value, ast.NameConstant if hasattr(ast, "NameConstant") else ast.Constant):
            val = value.value
            if key_str == "installable":
                manifest.installable = bool(val)
            elif key_str == "auto_install":
                manifest.auto_install = bool(val)

    return manifest


# ---------------------------------------------------------------------------
# Model parsing
# ---------------------------------------------------------------------------


def parse_models(module_path: Path) -> dict[str, ModelDef]:
    """Parse all model definitions from a module's models/ directory."""
    models_dir = module_path / "models"
    if not models_dir.is_dir():
        return {}

    models: dict[str, ModelDef] = {}

    for py_file in sorted(models_dir.glob("**/*.py")):
        if py_file.name == "__init__.py":
            continue
        try:
            source = py_file.read_text(errors="replace")
            tree = ast.parse(source)
        except (SyntaxError, UnicodeDecodeError):
            continue

        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue

            model_def = _parse_class_as_model(node, str(py_file.relative_to(module_path)))
            if model_def:
                if model_def.name in models:
                    # Merge fields and methods
                    models[model_def.name].fields.update(model_def.fields)
                    models[model_def.name].methods.extend(model_def.methods)
                    models[model_def.name].inherits.update(model_def.inherits)
                else:
                    models[model_def.name] = model_def

    return models


def _parse_class_as_model(node: ast.ClassDef, source_file: str) -> ModelDef | None:
    """Parse a class definition as an Odoo model."""
    model_name = None
    inherit: list[str] = []
    inherits: dict[str, str] = {}
    fields: dict[str, FieldDef] = {}
    methods: list[str] = []
    description = ""

    for item in node.body:
        if isinstance(item, ast.Assign):
            for target in item.targets:
                if not isinstance(target, ast.Name):
                    continue

                if target.id == "_name" and isinstance(item.value, (ast.Constant, ast.Str)):
                    model_name = item.value.value if isinstance(item.value, ast.Constant) else item.value.s

                elif target.id == "_description" and isinstance(item.value, (ast.Constant, ast.Str)):
                    description = item.value.value if isinstance(item.value, ast.Constant) else item.value.s

                elif target.id == "_inherit":
                    if isinstance(item.value, (ast.Constant, ast.Str)):
                        val = item.value.value if isinstance(item.value, ast.Constant) else item.value.s
                        inherit = [val]
                    elif isinstance(item.value, ast.List):
                        for elt in item.value.elts:
                            if isinstance(elt, (ast.Constant, ast.Str)):
                                inherit.append(elt.value if isinstance(elt, ast.Constant) else elt.s)

                elif target.id == "_inherits" and isinstance(item.value, ast.Dict):
                    inherits = _parse_inherits_dict(item.value)

                elif isinstance(item.value, ast.Call):
                    field_def = _parse_field_call(target.id, item.value)
                    if field_def:
                        fields[target.id] = field_def

        elif isinstance(item, ast.FunctionDef):
            methods.append(item.name)

    effective_name = model_name or (inherit[0] if inherit else None)
    if not effective_name:
        return None

    return ModelDef(
        name=effective_name,
        inherit=inherit,
        inherits=inherits,
        description=description,
        fields=fields,
        methods=methods,
        source_file=source_file,
    )


# ---------------------------------------------------------------------------
# Field parsing
# ---------------------------------------------------------------------------


def _parse_field_call(field_name: str, call: ast.Call) -> FieldDef | None:
    """Parse a fields.XXX() call into a FieldDef."""
    if not isinstance(call.func, ast.Attribute):
        return None
    if not isinstance(call.func.value, ast.Name) or call.func.value.id != "fields":
        return None

    field_type = call.func.attr
    attrs: dict = {}

    for kw in call.keywords:
        if kw.arg and isinstance(kw.value, (ast.Constant, ast.Str)):
            attrs[kw.arg] = kw.value.value if isinstance(kw.value, ast.Constant) else kw.value.s
        elif kw.arg and isinstance(kw.value, (ast.NameConstant if hasattr(ast, "NameConstant") else ast.Constant)):
            attrs[kw.arg] = kw.value.value
        elif kw.arg in ("compute", "inverse", "domain"):
            attrs[kw.arg] = ast.unparse(kw.value)  # not a text but code: `domain=[("type", "=", "bank")]`

    # First positional arg: comodel_name for relational fields, string label for others
    comodel_name = attrs.get("comodel_name", "")
    string = ""
    selection_keys: list[str] = []
    relational_types = {"Many2one", "One2many", "Many2many"}
    if call.args and isinstance(call.args[0], (ast.Constant, ast.Str)):
        first_arg = call.args[0].value if isinstance(call.args[0], ast.Constant) else call.args[0].s
        if field_type in relational_types:
            comodel_name = comodel_name or first_arg
        elif field_type != "Selection":
            string = first_arg
    if field_type == "One2many" and len(call.args) > 1 and isinstance(call.args[1], ast.Constant):
        attrs.setdefault("inverse_name", call.args[1].value)

    # Extract selection keys for Selection fields
    if field_type == "Selection":
        given = {kw.arg: kw.value for kw in call.keywords}
        base, added = call.args[0] if call.args else given.get("selection"), given.get("selection_add")
        if base is not None:
            attrs["selection"] = _read_selection(base)
            selection_keys = attrs["selection"] if isinstance(attrs["selection"], list) else []
        attrs["selection_add"] = [] if added is None else _read_selection(added)

    # Extract store value
    store = None
    if "store" in attrs:
        store = bool(attrs["store"])

    return FieldDef(
        name=field_name,
        field_type=field_type,
        string=string or attrs.get("string", ""),
        comodel_name=comodel_name,
        related=attrs.get("related", ""),
        compute=attrs.get("compute", ""),
        required=bool(attrs.get("required", False)),
        readonly=bool(attrs.get("readonly", False)),
        store=store,
        selection_keys=selection_keys,
        inverse_name=attrs.get("inverse_name", ""),
        domain=attrs.get("domain", ""),
        attrs=attrs,
    )


def _read_selection(node: ast.expr) -> list[str] | str:
    """The values of a selection when every one of them is written there, else the code that sets them."""
    if isinstance(node, (ast.List, ast.Tuple)):
        values = [option.elts[0] for option in node.elts if isinstance(option, (ast.Tuple, ast.List)) and option.elts]
        keys = [v.value for v in values if isinstance(v, ast.Constant) and isinstance(v.value, str)]
        if len(keys) == len(node.elts):
            return keys
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value  # the name of a method
    return " ".join(ast.unparse(node).split())[:100]


def _parse_inherits_dict(node: ast.Dict) -> dict[str, str]:
    """Parse _inherits = {"res.partner": "partner_id"} into {model: field} dict."""
    result: dict[str, str] = {}
    for key, value in zip(node.keys, node.values):
        if isinstance(key, (ast.Constant, ast.Str)) and isinstance(value, (ast.Constant, ast.Str)):
            k = key.value if isinstance(key, ast.Constant) else key.s
            v = value.value if isinstance(value, ast.Constant) else value.s
            if isinstance(k, str) and isinstance(v, str):
                result[k] = v
    return result


# ---------------------------------------------------------------------------
# Method enrichment helpers
# ---------------------------------------------------------------------------


def _extract_decorator_args(func_node: ast.FunctionDef, decorator_name: str) -> list[str]:
    """Extract string arguments from a decorator like @api.depends('field1', 'field2')."""
    args: list[str] = []
    for dec in func_node.decorator_list:
        if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
            if dec.func.attr == decorator_name:
                for arg in dec.args:
                    if isinstance(arg, (ast.Constant, ast.Str)):
                        val = arg.value if isinstance(arg, ast.Constant) else arg.s
                        if isinstance(val, str):
                            args.append(val)
    return args


def _extract_self_field_refs(func_node: ast.FunctionDef) -> list[str]:
    """Extract field names referenced via self.xxx in a method body."""
    refs: list[str] = []
    for node in ast.walk(func_node):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id == "self" and not node.attr.startswith("_"):
                if node.attr not in refs:
                    refs.append(node.attr)
    return refs


def _get_method_source(func_node: ast.FunctionDef, source_lines: list[str]) -> str:
    """Extract the source code of a method from source lines."""
    if not hasattr(func_node, "lineno") or not hasattr(func_node, "end_lineno"):
        return ""
    start = func_node.lineno - 1
    end = func_node.end_lineno or func_node.lineno
    method_lines = source_lines[start:end]
    if not method_lines:
        return ""
    return textwrap.dedent("\n".join(method_lines))


def _parse_parameters(func_node: ast.FunctionDef) -> list[ParameterDef]:
    """Extract all parameters with annotations and defaults."""
    params: list[ParameterDef] = []
    args = func_node.args

    # Compute default offsets: defaults align to the END of the positional args
    num_positional = len(args.args)
    num_defaults = len(args.defaults)
    default_offset = num_positional - num_defaults

    for i, arg in enumerate(args.args):
        annotation = _ast_to_str(arg.annotation) if arg.annotation else ""
        default = ""
        if i >= default_offset:
            default = _ast_to_str(args.defaults[i - default_offset])
        params.append(
            ParameterDef(
                name=arg.arg,
                annotation=annotation,
                default=default,
                kind="positional",
            )
        )

    if args.vararg:
        annotation = _ast_to_str(args.vararg.annotation) if args.vararg.annotation else ""
        params.append(
            ParameterDef(
                name=args.vararg.arg,
                annotation=annotation,
                kind="var_positional",
            )
        )

    for i, arg in enumerate(args.kwonlyargs):
        annotation = _ast_to_str(arg.annotation) if arg.annotation else ""
        default = ""
        if i < len(args.kw_defaults) and args.kw_defaults[i] is not None:
            default = _ast_to_str(args.kw_defaults[i])
        params.append(
            ParameterDef(
                name=arg.arg,
                annotation=annotation,
                default=default,
                kind="keyword",
            )
        )

    if args.kwarg:
        annotation = _ast_to_str(args.kwarg.annotation) if args.kwarg.annotation else ""
        params.append(
            ParameterDef(
                name=args.kwarg.arg,
                annotation=annotation,
                kind="var_keyword",
            )
        )

    return params


def _parse_all_decorators(func_node: ast.FunctionDef) -> list[DecoratorDef]:
    """Extract all decorators with their arguments."""
    decorators: list[DecoratorDef] = []
    for dec in func_node.decorator_list:
        if isinstance(dec, ast.Call):
            name = _ast_to_str(dec.func)
            str_args = []
            for arg in dec.args:
                str_args.append(_ast_to_str(arg))
            kwargs = {}
            for kw in dec.keywords:
                if kw.arg:
                    kwargs[kw.arg] = _ast_to_str(kw.value)
            decorators.append(
                DecoratorDef(
                    name=name,
                    args=str_args,
                    kwargs=kwargs,
                    raw=_ast_to_str(dec),
                )
            )
        elif isinstance(dec, ast.Attribute):
            name = _ast_to_str(dec)
            decorators.append(DecoratorDef(name=name, raw=name))
        elif isinstance(dec, ast.Name):
            decorators.append(DecoratorDef(name=dec.id, raw=dec.id))
    return decorators


def _detect_super_calls(func_node: ast.FunctionDef) -> bool:
    """Check if method contains super() calls."""
    for node in ast.walk(func_node):
        if isinstance(node, ast.Call):
            func = node.func
            # super().method_name()
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Call):
                if isinstance(func.value.func, ast.Name) and func.value.func.id == "super":
                    return True
            # super(ClassName, self).method_name()
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Call):
                if isinstance(func.value.func, ast.Name) and func.value.func.id == "super":
                    return True
            # Bare super() call (less common but possible)
            if isinstance(func, ast.Name) and func.id == "super":
                return True
    return False


def _extract_method_calls(func_node: ast.FunctionDef) -> list[str]:
    """Extract self.method_name() calls from method body."""
    calls: list[str] = []
    for node in ast.walk(func_node):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                if func.value.id == "self" and func.attr not in calls:
                    calls.append(func.attr)
    return calls


def _ast_to_str(node) -> str:
    """Convert an AST node to a string representation."""
    if node is None:
        return ""
    if isinstance(node, ast.Constant):
        return repr(node.value)
    if isinstance(node, ast.Str):
        return repr(node.s)
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        value = _ast_to_str(node.value)
        return f"{value}.{node.attr}" if value else node.attr
    if isinstance(node, ast.Subscript):
        value = _ast_to_str(node.value)
        sl = _ast_to_str(node.slice)
        return f"{value}[{sl}]"
    if isinstance(node, ast.List):
        elts = ", ".join(_ast_to_str(e) for e in node.elts)
        return f"[{elts}]"
    if isinstance(node, ast.Tuple):
        elts = ", ".join(_ast_to_str(e) for e in node.elts)
        return f"({elts})"
    if isinstance(node, ast.Call):
        func = _ast_to_str(node.func)
        args = ", ".join(_ast_to_str(a) for a in node.args)
        kwargs = ", ".join(f"{kw.arg}={_ast_to_str(kw.value)}" for kw in node.keywords if kw.arg)
        all_args = ", ".join(filter(None, [args, kwargs]))
        return f"{func}({all_args})"
    if isinstance(node, ast.BoolOp):
        op = "and" if isinstance(node.op, ast.And) else "or"
        return f" {op} ".join(_ast_to_str(v) for v in node.values)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return f"not {_ast_to_str(node.operand)}"
    # Fallback: try ast.dump for anything else
    try:
        return ast.unparse(node)
    except (AttributeError, TypeError):
        return ""


# ---------------------------------------------------------------------------
# Enriched model parsing
# ---------------------------------------------------------------------------


def parse_models_enriched(module_path: Path) -> dict[str, ModelDef]:
    """Parse model definitions with enriched method context (decorator args, self refs, source)."""
    models_dir = module_path / "models"
    if not models_dir.is_dir():
        return {}

    models: dict[str, ModelDef] = {}

    for py_file in sorted(models_dir.glob("**/*.py")):
        if py_file.name == "__init__.py":
            continue
        try:
            source = py_file.read_text(errors="replace")
            source_lines = source.splitlines()
            tree = ast.parse(source)
        except (SyntaxError, UnicodeDecodeError):
            continue

        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue

            model_def = _parse_class_as_model(node, str(py_file.relative_to(module_path)))
            if not model_def:
                continue

            # Enrich with method_defs
            for item in node.body:
                if isinstance(item, ast.FunctionDef):
                    # Legacy decorator_args dict (for compat with fingerprint/reference_tracer)
                    decorator_args: dict[str, list[str]] = {}
                    for dec_name in ("depends", "onchange", "constrains"):
                        dec_args = _extract_decorator_args(item, dec_name)
                        if dec_args:
                            decorator_args[dec_name] = dec_args

                    self_refs = _extract_self_field_refs(item)
                    method_source = _get_method_source(item, source_lines)

                    # New enriched fields
                    parameters = _parse_parameters(item)
                    all_decorators = _parse_all_decorators(item)
                    calls_super = _detect_super_calls(item)
                    method_calls = _extract_method_calls(item)
                    return_annotation = _ast_to_str(item.returns) if item.returns else ""

                    model_def.method_defs[item.name] = MethodDef(
                        name=item.name,
                        parameters=parameters,
                        decorators=all_decorators,
                        decorator_args=decorator_args,
                        self_field_refs=self_refs,
                        calls_super=calls_super,
                        method_calls=method_calls,
                        source=method_source,
                        return_annotation=return_annotation,
                    )

            if model_def.name in models:
                models[model_def.name].fields.update(model_def.fields)
                models[model_def.name].methods.extend(model_def.methods)
                models[model_def.name].method_defs.update(model_def.method_defs)
                models[model_def.name].inherits.update(model_def.inherits)
            else:
                models[model_def.name] = model_def

    return models


# ---------------------------------------------------------------------------
# View parsing
# ---------------------------------------------------------------------------


def _extract_arch_elements(arch_str: str) -> tuple[list[str], list[ArchElement]]:
    """Extract field references and significant arch elements from a view arch string."""
    field_refs: list[str] = []
    elements: list[ArchElement] = []

    try:
        root = etree.fromstring(arch_str.encode() if isinstance(arch_str, str) else arch_str)
    except etree.XMLSyntaxError:
        try:
            root = etree.fromstring(f"<data>{arch_str}</data>".encode())
        except etree.XMLSyntaxError:
            return field_refs, elements

    def _walk(elem, parent_xpath=""):
        tag = elem.tag if isinstance(elem.tag, str) else ""
        if not tag:
            return

        # Build xpath
        if parent_xpath:
            xpath = f"{parent_xpath}/{tag}"
        else:
            xpath = f"/{tag}"

        # Collect field references
        if tag == "field":
            name = elem.get("name", "")
            if name and name not in field_refs:
                field_refs.append(name)

        # Record significant elements
        attrs = dict(elem.attrib)
        children_count = len(list(elem))
        text = (elem.text or "").strip()
        elements.append(
            ArchElement(
                tag=tag,
                attrs=attrs,
                xpath=xpath,
                children_count=children_count,
                text=text[:200] if text else "",
            )
        )

        for child in elem:
            _walk(child, xpath)

    _walk(root)
    return field_refs, elements


def parse_views(module_path: Path) -> list[ViewDef]:
    """Parse view definitions from XML files."""
    views: list[ViewDef] = []

    for xml_dir in ["views", "view", "data"]:
        views_dir = module_path / xml_dir
        if not views_dir.is_dir():
            continue

        for xml_file in sorted(views_dir.glob("**/*.xml")):
            try:
                tree = etree.parse(str(xml_file))
            except etree.XMLSyntaxError:
                continue

            root = tree.getroot()
            source_file = str(xml_file.relative_to(module_path))

            for record in root.iter("record"):
                model = record.get("model", "")
                if model != "ir.ui.view":
                    continue

                xml_id = record.get("id", "")
                view_model = ""
                view_type = ""
                arch = ""
                inherit_id = ""
                priority = 16

                for field_elem in record.findall("field"):
                    fname = field_elem.get("name", "")
                    if fname == "model":
                        view_model = (field_elem.text or "").strip()
                    elif fname == "type":
                        view_type = (field_elem.text or "").strip()
                    elif fname == "arch":
                        # Get the arch content
                        arch = etree.tostring(field_elem, encoding="unicode", pretty_print=True)
                    elif fname == "inherit_id":
                        inherit_id = field_elem.get("ref", "")
                    elif fname == "priority":
                        import contextlib

                        with contextlib.suppress(ValueError):
                            priority = int((field_elem.text or "16").strip())

                if not view_type and arch:
                    # Detect type from arch content
                    for vtype in ["form", "list", "tree", "kanban", "search", "calendar", "pivot", "graph"]:
                        if f"<{vtype}" in arch:
                            view_type = vtype
                            break

                if xml_id:
                    # Extract arch elements and field references
                    field_references, arch_elements = _extract_arch_elements(arch) if arch else ([], [])

                    views.append(
                        ViewDef(
                            xml_id=xml_id,
                            model=view_model,
                            view_type=view_type,
                            arch=arch,
                            inherit_id=inherit_id,
                            priority=priority,
                            source_file=source_file,
                            field_references=field_references,
                            arch_elements=arch_elements,
                        )
                    )

    return views


# ---------------------------------------------------------------------------
# Security parsing
# ---------------------------------------------------------------------------


def parse_security(module_path: Path) -> list[SecurityRule]:
    """Parse ir.model.access.csv security rules."""
    csv_file = module_path / "security" / "ir.model.access.csv"
    if not csv_file.is_file():
        return []

    rules: list[SecurityRule] = []
    lines = csv_file.read_text().strip().split("\n")

    for line in lines[1:]:  # Skip header
        parts = line.split(",")
        if len(parts) >= 7:
            # CSV format: id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink
            rules.append(
                SecurityRule(
                    id=parts[0].strip(),
                    model=parts[2].strip().replace("model_", "").replace("_", "."),
                    group=parts[3].strip(),
                    perm_read=parts[4].strip() == "1",
                    perm_write=parts[5].strip() == "1",
                    perm_create=parts[6].strip() == "1" if len(parts) > 6 else False,
                    perm_unlink=parts[7].strip() == "1" if len(parts) > 7 else False,
                )
            )

    return rules


# ---------------------------------------------------------------------------
# Controller parsing
# ---------------------------------------------------------------------------


def parse_controllers(module_path: Path) -> dict[str, ControllerDef]:
    """Parse controllers/ directory for http.route definitions."""
    controllers_dir = module_path / "controllers"
    if not controllers_dir.is_dir():
        return {}

    controllers: dict[str, ControllerDef] = {}

    for py_file in sorted(controllers_dir.glob("**/*.py")):
        if py_file.name == "__init__.py":
            continue
        try:
            source = py_file.read_text(errors="replace")
            source_lines = source.splitlines()
            tree = ast.parse(source)
        except (SyntaxError, UnicodeDecodeError):
            continue

        source_file = str(py_file.relative_to(module_path))

        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue

            # Check if class inherits from http.Controller or Controller
            is_controller = False
            for base in node.bases:
                base_str = _ast_to_str(base)
                if "Controller" in base_str:
                    is_controller = True
                    break

            if not is_controller:
                continue

            # Extract _inherit if present
            inherit = ""
            for item in node.body:
                if isinstance(item, ast.Assign):
                    for target in item.targets:
                        if isinstance(target, ast.Name) and target.id == "_inherit":
                            if isinstance(item.value, (ast.Constant, ast.Str)):
                                inherit = item.value.value if isinstance(item.value, ast.Constant) else item.value.s

            routes: dict[str, RouteDef] = {}

            for item in node.body:
                if not isinstance(item, ast.FunctionDef):
                    continue

                # Check if method has @http.route or @route decorator
                route_dec = _find_route_decorator(item)
                if not route_dec:
                    continue

                # Parse the route decorator
                route_patterns = _extract_route_patterns(route_dec)
                route_kwargs = _extract_route_kwargs(route_dec)

                method_source = _get_method_source(item, source_lines)
                parameters = _parse_parameters(item)
                all_decorators = _parse_all_decorators(item)

                routes[item.name] = RouteDef(
                    name=item.name,
                    route=route_patterns,
                    methods=route_kwargs.get("methods", []),
                    auth=route_kwargs.get("auth", "user"),
                    website=route_kwargs.get("website", False),
                    csrf=route_kwargs.get("csrf", True),
                    parameters=parameters,
                    decorators=all_decorators,
                    source=method_source,
                )

            if routes:
                controllers[node.name] = ControllerDef(
                    name=node.name,
                    inherit=inherit,
                    routes=routes,
                    source_file=source_file,
                )

    return controllers


def _find_route_decorator(func_node: ast.FunctionDef) -> ast.Call | None:
    """Find @http.route or @route decorator on a function."""
    for dec in func_node.decorator_list:
        if isinstance(dec, ast.Call):
            if isinstance(dec.func, ast.Attribute):
                if dec.func.attr == "route":
                    return dec
            elif isinstance(dec.func, ast.Name) and dec.func.id == "route":
                return dec
    return None


def _extract_route_patterns(route_call: ast.Call) -> list[str]:
    """Extract URL patterns from @http.route('/path', ...)."""
    patterns: list[str] = []
    for arg in route_call.args:
        if isinstance(arg, (ast.Constant, ast.Str)):
            val = arg.value if isinstance(arg, ast.Constant) else arg.s
            if isinstance(val, str):
                patterns.append(val)
        elif isinstance(arg, ast.List):
            for elt in arg.elts:
                if isinstance(elt, (ast.Constant, ast.Str)):
                    val = elt.value if isinstance(elt, ast.Constant) else elt.s
                    if isinstance(val, str):
                        patterns.append(val)
    # Also check 'route' keyword arg
    for kw in route_call.keywords:
        if kw.arg == "route":
            if isinstance(kw.value, (ast.Constant, ast.Str)):
                val = kw.value.value if isinstance(kw.value, ast.Constant) else kw.value.s
                if isinstance(val, str):
                    patterns.append(val)
            elif isinstance(kw.value, ast.List):
                for elt in kw.value.elts:
                    if isinstance(elt, (ast.Constant, ast.Str)):
                        val = elt.value if isinstance(elt, ast.Constant) else elt.s
                        if isinstance(val, str):
                            patterns.append(val)
    return patterns


def _extract_route_kwargs(route_call: ast.Call) -> dict:
    """Extract keyword arguments from @http.route(auth='public', methods=['POST'], ...)."""
    result: dict = {}
    for kw in route_call.keywords:
        if not kw.arg:
            continue
        if kw.arg == "auth" and isinstance(kw.value, (ast.Constant, ast.Str)):
            result["auth"] = kw.value.value if isinstance(kw.value, ast.Constant) else kw.value.s
        elif kw.arg == "methods" and isinstance(kw.value, ast.List):
            methods = []
            for elt in kw.value.elts:
                if isinstance(elt, (ast.Constant, ast.Str)):
                    val = elt.value if isinstance(elt, ast.Constant) else elt.s
                    if isinstance(val, str):
                        methods.append(val)
            result["methods"] = methods
        elif kw.arg == "website":
            if isinstance(kw.value, (ast.Constant, ast.NameConstant if hasattr(ast, "NameConstant") else ast.Constant)):
                result["website"] = bool(kw.value.value)
        elif kw.arg == "csrf":
            if isinstance(kw.value, (ast.Constant, ast.NameConstant if hasattr(ast, "NameConstant") else ast.Constant)):
                result["csrf"] = bool(kw.value.value)
    return result


# ---------------------------------------------------------------------------
# XML data record parsing
# ---------------------------------------------------------------------------


def parse_data_records(module_path: Path) -> list[DataRecordDef]:
    """Parse XML data records (ir.cron, ir.actions.*, mail.template, etc.).

    Scans data/, views/, and root XML files for <record> elements that are NOT ir.ui.view.
    """
    records: list[DataRecordDef] = []

    # Gather XML files from standard directories
    xml_files: list[Path] = []
    for xml_dir in ["data", "views", "view", "demo"]:
        d = module_path / xml_dir
        if d.is_dir():
            xml_files.extend(sorted(d.glob("**/*.xml")))

    # Also check root-level XML files referenced in manifest
    for xml_file in sorted(module_path.glob("*.xml")):
        if xml_file not in xml_files:
            xml_files.append(xml_file)

    for xml_file in xml_files:
        try:
            tree = etree.parse(str(xml_file))
        except etree.XMLSyntaxError:
            continue

        root = tree.getroot()
        source_file = str(xml_file.relative_to(module_path))

        # Track noupdate context from parent <data> or <odoo> elements
        # Process <data> blocks and top-level <record> elements separately
        def _extract_records(parent, noupdate: bool):
            """Yield (record_element, noupdate) tuples from a parent element."""
            for child in parent:
                if child.tag == "data":
                    child_noupdate = child.get("noupdate", "0") == "1"
                    yield from _extract_records(child, child_noupdate)
                elif child.tag == "record":
                    yield child, noupdate

        for record, noupdate in _extract_records(root, False):
            record_model = record.get("model", "")
            if not record_model or record_model == "ir.ui.view":
                continue

            xml_id = record.get("id", "")
            if not xml_id:
                continue

            field_values: dict[str, str] = {}
            for field_elem in record.findall("field"):
                fname = field_elem.get("name", "")
                if not fname:
                    continue
                # Value can be text, ref attribute, or eval attribute
                ref = field_elem.get("ref", "")
                eval_val = field_elem.get("eval", "")
                text = (field_elem.text or "").strip()
                if ref:
                    field_values[fname] = f"ref({ref})"
                elif eval_val:
                    field_values[fname] = f"eval({eval_val})"
                elif text:
                    field_values[fname] = text
                else:
                    # Check for nested content (e.g. HTML)
                    inner = etree.tostring(field_elem, encoding="unicode", method="html")
                    if inner:
                        field_values[fname] = inner

            records.append(
                DataRecordDef(
                    xml_id=xml_id,
                    model=record_model,
                    fields=field_values,
                    noupdate=noupdate,
                    source_file=source_file,
                )
            )

    return records


# ---------------------------------------------------------------------------
# Module type detection
# ---------------------------------------------------------------------------


def _has_python_code(py_file: Path) -> bool:
    """Check if a Python file contains actual code (not just empty or imports)."""
    try:
        source = py_file.read_text(errors="replace").strip()
    except (OSError, UnicodeDecodeError):
        return False
    if not source:
        return False
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    for node in ast.iter_child_nodes(tree):
        # Skip module docstrings, comments (captured as Expr(Constant(str))), and imports
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        # Any other top-level statement means real code
        return True
    return False


def detect_module_type(module_path: Path) -> str:
    """Detect whether an Odoo module is 'full' or 'saas'.

    A SaaS module is meant for Odoo's SaaS/cloud environment where clients
    have no infrastructure access. Only static content is allowed: XML views,
    CSV data, and frontend assets. No Python business logic.

    Returns "saas" if the module contains no Python code beyond empty
    __init__.py files, "full" otherwise.
    """
    for py_file in module_path.rglob("*.py"):
        if py_file.name == "__init__.py":
            # __init__.py is allowed but must be empty (no real code)
            if _has_python_code(py_file):
                return "full"
            continue
        if py_file.name == "__manifest__.py" or py_file.name == "__openerp__.py":
            continue
        # Any other .py file with real code → full module
        if _has_python_code(py_file):
            return "full"
    return "saas"


# ---------------------------------------------------------------------------
# Complete module parsing
# ---------------------------------------------------------------------------


def parse_module(module_path: Path) -> ModuleInfo:
    """Parse a complete Odoo module."""
    module_path = module_path.resolve()
    name = module_path.name

    manifest = parse_manifest(module_path)
    models = parse_models(module_path)
    views = parse_views(module_path)
    security_rules = parse_security(module_path)

    # Find migration scripts
    migration_scripts: list[Path] = []
    migrations_dir = module_path / "migrations"
    if migrations_dir.is_dir():
        migration_scripts = sorted(migrations_dir.glob("**/*.py"))

    # Parse controllers and data records
    controllers = parse_controllers(module_path)
    data_records = parse_data_records(module_path)

    module_type = detect_module_type(module_path)

    return ModuleInfo(
        name=name,
        path=module_path,
        manifest=manifest,
        models=models,
        views=views,
        security_rules=security_rules,
        migration_scripts=migration_scripts,
        controllers=controllers,
        data_records=data_records,
        module_type=module_type,
    )
