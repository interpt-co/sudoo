"""Snapshot-backed static, RelaxNG, XPath, OWL/JS, Security & Migration validator for custom Odoo modules."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from lxml import etree

from sudoo.intelligence.check_report import ModuleCheckReport
from sudoo.intelligence.data_file_checks import check_access, check_manifest
from sudoo.intelligence.module_scope import ModuleScope
from sudoo.intelligence.module_source import (
    UNREADABLE,
    ModelClass,
    ModuleSource,
    SourceFile,
    class_values,
    read_model_classes,
    statements,
)
from sudoo.intelligence.v4_store import V4SnapshotDB
from sudoo.intelligence.xml_checks import check_xml_files
from sudoo.knowledge.playbooks import _ver_num

_RE_THREE_ARG_PATCH = re.compile(r"\bpatch\(\s*[^,]+,\s*['\"][^'\"]+['\"]\s*,")
_RE_FIELD_REG_ADD = re.compile(
    r"registry\s*\.\s*category\(\s*['\"]fields['\"]\s*\)\s*\.\s*add\(\s*['\"]([^'\"]+)['\"]\s*,\s*([A-Z]\w+)\s*\)"
)
# Odoo runs only these files. Everything else in the folder is there for the scripts to use.
_RE_MIGRATION_SCRIPT = re.compile(r"(migrations|upgrades)/[^/]+/(pre|post|end)-[^/]*\.py")
_CODE_FOLDERS = ("models", "controllers", "wizard", "wizards", "report", "reports")


def check_custom_module(
    module_path: Path,
    db: V4SnapshotDB,
    *,
    from_version: str | None = None,
) -> ModuleCheckReport:
    """Run deep static + snapshot-backed validation on a custom Odoo module."""
    module = ModuleSource(module_path.expanduser().resolve())
    scope = ModuleScope(module, db)
    vnum = _ver_num(db.version)
    report = ModuleCheckReport(module_name=module.name, target_version=db.version, unseen_modules=scope.unseen)

    if module.manifest_error:
        report.add("critical", "manifest", "__manifest__.py", 1, module.manifest_error)
    else:
        check_manifest(module, scope, report)
    _check_package_inits(module, report)
    _check_python_files(module, scope, vnum, report)
    check_xml_files(module, scope, vnum, report)
    check_access(module, scope, vnum, report)
    _check_frontend_files(module.path, vnum, report)
    _check_migration_scripts(module, report)
    return report


def _imported_files(module: ModuleSource) -> set[str]:
    """Every file and folder of the module that some file of it imports, without `.py`."""
    imported: set[str] = set()
    for src in module.python_files:
        for node in statements(src.tree) if src.tree is not None else ():
            if not isinstance(node, ast.ImportFrom):
                continue
            target = (node.module or "").split(".") if node.module else []
            if node.level:
                folder = src.rel.split("/")[:-1]
                base = [*folder[: len(folder) - node.level + 1], *target]
            elif target[:3] == ["odoo", "addons", module.name]:
                base = target[3:]
            else:
                continue
            for path in (base, *([*base, alias.name] for alias in node.names)):
                imported.update("/".join(path[:end]) for end in range(1, len(path) + 1))
    return imported


def _has_odoo_classes(src: SourceFile) -> bool:
    """Whether Odoo misses something when this file is not imported: a model or a web page handler."""
    if src.tree is None:
        return True
    classes = [node for node in src.tree.body if isinstance(node, ast.ClassDef)]
    return bool(read_model_classes(src.tree)) or any(
        "route(" in ast.unparse(decorator)
        for cls in classes
        for item in cls.body
        if isinstance(item, ast.FunctionDef)
        for decorator in item.decorator_list
    )


def _check_package_inits(module: ModuleSource, report: ModuleCheckReport) -> None:
    """Verify root __init__.py and Python subpackage imports so Odoo actually loads models & controllers."""
    folders: dict[str, list[str]] = {}
    for src in module.python_files:
        folder, _, name = src.rel.rpartition("/")
        if folder in _CODE_FOLDERS and name != "__init__.py" and _has_odoo_classes(src):
            folders.setdefault(folder, []).append(name.removesuffix(".py"))
    imported = _imported_files(module)

    if folders and not (module.path / "__init__.py").is_file():
        report.add(
            "critical",
            "python",
            "__init__.py",
            1,
            "Missing root __init__.py; Odoo will NOT import Python models, controllers, or tests without it.",
            f"Create {module.name}/__init__.py with:\n" + "\n".join(f"from . import {d}" for d in folders),
        )
        return
    for folder, names in folders.items():
        if folder not in imported:
            report.add(
                "critical",
                "python",
                "__init__.py",
                1,
                f"Root __init__.py does not import '{folder}' (contains Python files that Odoo will silently skip).",
                f"Add `from . import {folder}` to {module.name}/__init__.py.",
            )
        missing = [name for name in names if f"{folder}/{name}" not in imported]
        if not missing:
            continue
        init = f"{folder}/__init__.py"
        if (module.path / init).is_file():
            text, fix = (
                f"{init} does not import: {', '.join(missing)}.",
                f"Add `from . import {', '.join(missing)}` to {init}.",
            )
        else:
            text = f"Missing {init}; Odoo will NOT import {folder}/*.py files."
            fix = f"Create {init} with:\n" + "\n".join(f"from . import {name}" for name in missing)
        report.add("critical", "python", init, 1, text, fix)


def _check_python_files(module: ModuleSource, scope: ModuleScope, vnum: float, report: ModuleCheckReport) -> None:
    imported = _imported_files(module)
    own_field = any("groups_id" in cls.fields for cls in module.model_classes)
    for src in module.python_files:
        rel = src.rel
        if src.tree is None:
            report.add("critical", "python", rel, src.line, src.error)
            continue
        if vnum >= 19.0:
            _check_osv_imports(src.tree, rel, vnum, report)

        is_controller_file = "controllers/" in rel
        is_test_file = "tests/" in rel
        # Code that Odoo never loads may name anything. Forgotten imports in the usual folders are reported above.
        is_loaded = not is_test_file and (
            rel.removesuffix(".py") in imported or rel.rpartition("/")[0] in _CODE_FOLDERS
        )
        models = {cls.node: cls for cls in read_model_classes(src.tree)}

        # Class-level checks
        for node in src.tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            cls = models.get(node)
            if cls is not None:
                _check_sql_constraints(node, rel, vnum, report)
                if is_loaded:
                    _check_model_names(cls, rel, scope, report)

            # Check methods
            for item in node.body:
                if not isinstance(item, ast.FunctionDef):
                    continue
                dec_strs = [ast.unparse(d) for d in item.decorator_list]

                if item.name == "create" and cls:
                    _check_create(item, dec_strs, cls.name, rel, vnum, report)

                # Controller route type='json' in 19.0+
                if is_controller_file and vnum >= 19.0:
                    for d in dec_strs:
                        if "route(" in d and ("type='json'" in d or 'type="json"' in d):
                            report.add(
                                "warning",
                                "python",
                                rel,
                                item.lineno,
                                "Controller `@http.route` uses deprecated `type='json'` in Odoo 19.0+.",
                                "Use `type='jsonrpc'`.",
                            )

                # Inspect AST calls inside method
                parts = list(ast.walk(item))
                for sub in parts:
                    if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                        if sub.func.attr == "read_group" and vnum >= 17.0:
                            report.add(
                                "warning",
                                "python",
                                rel,
                                sub.lineno,
                                "Call to deprecated `.read_group()`.",
                                "Use `._read_group(domain, groupby=[...], aggregates=[...])` (returns tuples).",
                            )
                        if sub.func.attr == "sudo" and is_controller_file:
                            report.add(
                                "warning",
                                "security",
                                rel,
                                sub.lineno,
                                "`.sudo()` used inside an HTTP controller: it bypasses access rights and record rules.",
                                "Remove `.sudo()` or verify explicit `check_access()` / record ownership.",
                            )

                # N+1 detection: search() / search_count() inside `for ... in self:`
                for sub in parts:
                    if isinstance(sub, ast.For) and isinstance(sub.iter, ast.Name) and sub.iter.id == "self":
                        for inner in ast.walk(sub):
                            if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute):
                                if inner.func.attr in ("search", "search_count"):
                                    report.add(
                                        "warning",
                                        "python",
                                        rel,
                                        inner.lineno,
                                        f"Potential N+1 query: `.{inner.func.attr}()` called inside `for ... in self:` loop.",
                                        "Batch outside the loop with `_read_group(..., groupby=[...], aggregates=[...])`.",
                                    )

        # Cross-cutting 19.0+ test/model pitfall: res.users groups_id -> group_ids
        if vnum >= 19.0 and ("'groups_id'" in src.text or '"groups_id"' in src.text):
            if ("res.users" in src.text or is_test_file) and not own_field:
                report.add(
                    "critical",
                    "security",
                    rel,
                    1,
                    "`groups_id` on `res.users` was REMOVED in Odoo 19.0+.",
                    "Use `group_ids` instead of `groups_id`.",
                )


def _check_osv_imports(tree: ast.Module, rel: str, vnum: float, report: ModuleCheckReport) -> None:
    """`odoo.osv` is the normal import up to 18.0, where `odoo.fields.Domain` does not exist yet."""
    for node in statements(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        for name in names:
            if name == "odoo.osv" or name.startswith("odoo.osv."):
                removed = vnum >= 20.0
                report.add(
                    "critical" if removed else "warning",
                    "python",
                    rel,
                    node.lineno,
                    f"Import of '{name}': {'REMOVED in Odoo 20.0' if removed else 'deprecated since Odoo 19.0'}.",
                    "Use `from odoo.fields import Domain` (Domain.AND, Domain.OR, ~Domain(...)).",
                )


def _check_create(
    method: ast.FunctionDef, decorators: list[str], model: str, rel: str, vnum: float, report: ModuleCheckReport
) -> None:
    """Odoo hands create() a list of values. How bad a create() without the decorator is depends on what it does."""
    if any("model_create_multi" in decorator for decorator in decorators):
        return
    on_model = any(decorator.endswith("api.model") for decorator in decorators)
    one_record = _reads_one_record(method)
    if on_model and vnum >= 19.0 and not one_record:
        return  # The two decorators do the same there.
    if on_model and vnum < 19.0:
        severity, effect = "warning", "it works, but creates the records of a batch one by one"
    elif one_record:
        severity, effect = "critical", "it treats the list of values that Odoo hands it as one record"
    elif vnum < 17.0:
        severity, effect = "critical", "the browser cannot save a new record"
    else:
        severity, effect = "warning", "creating a record over the API fails"
    report.add(
        severity,
        "python",
        rel,
        method.lineno,
        f"`{model}.create()` is missing `@api.model_create_multi`: {effect}.",
        "Decorate with `@api.model_create_multi` and iterate `for vals in vals_list:`.",
    )


def _reads_one_record(method: ast.FunctionDef) -> bool:
    """Whether create() looks up names directly in what it is given, as in `vals["name"]` or `vals.get("name")`."""
    given = method.args.args[1].arg if len(method.args.args) > 1 else ""
    for node in ast.walk(method):
        if isinstance(node, ast.Attribute) and node.attr in ("get", "pop", "setdefault", "update"):
            looked_in = node.value
        elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
            looked_in = node.value if isinstance(node.slice.value, str) else None
        elif isinstance(node, ast.Compare) and isinstance(node.left, ast.Constant):
            looked_in = node.comparators[0]
        else:
            continue
        if isinstance(looked_in, ast.Name) and looked_in.id == given:
            return True
    return False


def _check_sql_constraints(node: ast.ClassDef, rel: str, vnum: float, report: ModuleCheckReport) -> None:
    if vnum < 19.0:
        return
    for item in node.body:
        if isinstance(item, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "_sql_constraints" for t in item.targets
        ):
            report.add(
                "critical",
                "python",
                rel,
                item.lineno,
                "`_sql_constraints` is no longer supported since Odoo 19.0: Odoo ignores it, the constraint is not "
                "created and duplicate or invalid records are accepted.",
                "Use `_my_uniq = models.Constraint('unique (...)', 'Message')`.",
            )


def _check_model_names(cls: ModelClass, rel: str, scope: ModuleScope, report: ModuleCheckReport) -> None:
    """Check the models a class builds on or points to, and the fields its decorators name."""
    for parent in dict.fromkeys([*cls.inherit, *cls.inherits]) if cls.complete else ():
        if scope.model(parent) is None:
            missing = scope.missing_model(parent)
            report.add(
                missing.severity,
                "python",
                rel,
                cls.node.lineno,
                f"Class `{cls.node.name}` inherits from the model `{parent}`: {missing.reason}.",
                missing.fix or f"Check the name with `odoo_search('{parent}', '{scope.db.version}', kind='model')`.",
            )

    for name, _, line in class_values(cls.node):
        comodel = cls.fields.get(name) or UNREADABLE
        if comodel != UNREADABLE and scope.model(comodel) is None:
            missing = scope.missing_model(comodel)
            report.add(
                missing.severity,
                "python",
                rel,
                line,
                f"The field `{name}` points to the model `{comodel}`: {missing.reason}.",
                missing.fix or f"Check the name with `odoo_search('{comodel}', '{scope.db.version}', kind='model')`.",
            )

    if cls.kind == "AbstractModel" or not cls.named:
        return  # it can name fields that the models using it bring along
    for item in cls.node.body:
        # When a method has two decorators of the same kind, Odoo only sees the upper one.
        decorators = {
            dec.func.attr: dec
            for dec in reversed(item.decorator_list if isinstance(item, ast.FunctionDef) else ())
            if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
        }
        for kind, dec in decorators.items():
            if kind not in ("depends", "constrains", "onchange"):
                continue
            for arg in dec.args:
                if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str) or not arg.value:
                    continue
                path = arg.value.split(".")
                # Odoo follows a path only for @api.depends, and in a wizard only up to the first normal model.
                if kind != "depends" or cls.kind == "TransientModel":
                    path = path[:1]
                found = scope.first_missing_field(cls.name, path)
                if found is None:
                    continue
                model, name = found
                missing = scope.missing_field(model, name)
                # Odoo reads @api.depends only on a method that computes a field, and refuses to start then.
                unused = kind == "depends" and item.name not in scope.model(cls.name).computes
                report.add(
                    "warning" if unused else missing.severity,
                    "python",
                    rel,
                    dec.lineno,
                    f"Field `{name}` of `{model}` in `@api.{kind}('{arg.value}')`: {missing.reason}.",
                    missing.fix or f"Call `odoo_model('{model}', '{scope.db.version}')` to verify exact field names.",
                )


def _check_frontend_files(module_path: Path, vnum: float, report: ModuleCheckReport) -> None:
    static_src = module_path / "static" / "src"
    if not static_src.is_dir():
        return

    for js_file in sorted(static_src.glob("**/*.js")):
        rel = str(js_file.relative_to(module_path))
        txt = js_file.read_text(encoding="utf-8", errors="replace")
        if vnum >= 17.0:
            for m in _RE_THREE_ARG_PATCH.finditer(txt):
                ln = txt[: m.start()].count("\n") + 1
                report.add(
                    "critical",
                    "owl_js",
                    rel,
                    ln,
                    "Legacy 3-argument `patch(target, 'name', {...})` used (removed in Odoo 17.0+).",
                    "Use 2-argument `patch(Target.prototype, { ... })` with `super.method(...)`.",
                )
            for m in _RE_FIELD_REG_ADD.finditer(txt):
                ln = txt[: m.start()].count("\n") + 1
                report.add(
                    "warning",
                    "owl_js",
                    rel,
                    ln,
                    f"Field widget `{m.group(1)}` registers class `{m.group(2)}` directly instead of a descriptor object.",
                    "Pass `{ component: MyWidget, supportedTypes: [...] }` to `registry.category('fields').add(...)`.",
                )

    for xml_file in sorted(static_src.glob("**/*.xml")):
        rel = str(xml_file.relative_to(module_path))
        try:
            tree = etree.parse(str(xml_file))
            if tree.getroot().tag != "templates":
                report.add(
                    "warning",
                    "owl_js",
                    rel,
                    1,
                    f'Static QWeb template root tag is `<{tree.getroot().tag}>`, expected `<templates xml:space="preserve">`.',
                )
        except etree.XMLSyntaxError as exc:
            # Odoo 16.0 guesses what was meant, later versions show an error in place of the whole client.
            severity = "critical" if vnum >= 17.0 else "warning"
            report.add(severity, "owl_js", rel, exc.lineno or 1, f"Invalid static QWeb XML: {exc}")


def _check_migration_scripts(module: ModuleSource, report: ModuleCheckReport) -> None:
    for src in module.python_files:
        if src.tree is None or not _RE_MIGRATION_SCRIPT.fullmatch(src.rel):
            continue
        if not _defines_migrate(src.tree):
            text = "Migration script missing `def migrate(cr, version):`."
            report.add("critical", "migration", src.rel, 1, text)
        if "RENAME COLUMN" in src.text.upper() and not any(
            k in src.text for k in ("information_schema", "column_exists", "pg_attribute")
        ):
            report.add(
                "warning",
                "migration",
                src.rel,
                1,
                "Migration runs `RENAME COLUMN` without an existence guard (not idempotent!).",
                "Check `information_schema.columns` or `util.column_exists(cr, table, col)` before renaming.",
            )


def _defines_migrate(tree: ast.Module) -> bool:
    """Whether a script has something called `migrate`, written there, assigned or imported."""
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "migrate":
            return True
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node.id == "migrate":
            return True
        if isinstance(node, ast.alias) and (node.asname or node.name) in ("migrate", "*"):
            return True
    return False
