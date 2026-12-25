"""Checks on the manifest, on the files it loads, and on the access rights they bring."""

from __future__ import annotations

import glob
from dataclasses import dataclass
from pathlib import Path

from sudoo.intelligence.check_report import ModuleCheckReport
from sudoo.intelligence.data_records import access_of
from sudoo.intelligence.module_scope import ModuleScope
from sudoo.intelligence.module_source import (
    DATA_ROOT_TAGS,
    ModuleSource,
    csv_model,
    model_of_ref,
    qualify,
    read_csv,
    stays_inside,
)
from sudoo.knowledge.playbooks import _ver_num, changed_by
from sudoo.knowledge.renamed_fields import gone_module

_ACCESS_FILES = ("ir.model.access", "ir.access")


@dataclass
class AccessRow:
    line: int
    model: str  # with underscores, see model_of_ref
    group: str  # complete external id, or "" for everybody


def check_manifest(module: ModuleSource, scope: ModuleScope, report: ModuleCheckReport) -> None:
    def add(severity: str, message: str, fix: str = "", category: str = "manifest") -> None:
        report.add(severity, category, "__manifest__.py", 1, message, fix)

    db = scope.db
    version = str(module.manifest.get("version", ""))
    # Odoo puts its own version in front of a short one such as 1.0. A long one has to start with it.
    if version.count(".") > 2 and not version.startswith(f"{db.version}.") and _ver_num(db.version) >= 17.0:
        add(
            "critical",
            f"The version '{version}' is for another Odoo, so Odoo {db.version} does not install this module.",
            f"When the code is ready for {db.version}, write '{db.version}.1.0.0'. Odoo then also runs the scripts in "
            f"migrations/{db.version}.1.0.0/, when there are any.",
        )
    for dep in module.depends:
        if dep in scope.unseen and (gone := gone_module(dep, _ver_num(db.version))):
            text = f"The module '{dep}' in 'depends' {gone.what}, so {db.label} does not have it."
            add(gone.severity, text, gone.instead)
        elif dep in scope.unseen:
            add(
                "warning",
                f"Dependency '{dep}' is not part of {db.label}, so nothing it adds could be checked.",
                "Fine for an Enterprise module or another custom module (a custom one is read when it stands in the "
                "same folder as this module). Otherwise correct the name.",
            )

    templates = {src.rel for src in module.xml_files if src.tree is not None and src.tree.tag == "templates"}
    for rel in module.loaded_files:
        model = csv_model(Path(rel))
        if not stays_inside(rel):
            add("warning", f"'{rel}' is outside of the module, so it was not checked.", "Keep the file in the module.")
        elif module.file(rel) is None:
            add("critical", f"Manifest data file missing on disk: '{rel}'")
        elif rel in templates:
            add(
                "critical",
                f"'{rel}' holds templates for the browser, but the manifest lists it in 'data', so Odoo refuses it.",
                "List it in 'assets' instead: {'web.assets_backend': [...]}.",
            )
        elif model and model not in _ACCESS_FILES and scope.model(model) is None:
            missing = scope.missing_model(model)
            add(missing.severity, f"'{rel}' holds records of the model `{model}`: {missing.reason}.", missing.fix)

    _check_unlisted_files(module, scope, report)

    # Check assets globs match real files
    assets = module.manifest.get("assets")
    for bundle, entries in assets.items() if isinstance(assets, dict) else ():
        for entry in entries if isinstance(entries, list) else ():
            pattern = entry[-1] if isinstance(entry, (list, tuple)) else entry
            prefix = f"{module.name}/"
            if not isinstance(pattern, str) or not pattern.startswith(prefix):
                continue
            inside = pattern[len(prefix) :]
            if not stays_inside(inside):
                add("warning", f"Asset entry '{pattern}' in bundle '{bundle}' is outside of the module.")
            elif not any(glob.iglob(inside, root_dir=module.path, recursive=True)):
                add("warning", f"Asset entry '{pattern}' in bundle '{bundle}' matches 0 files.")


def _check_unlisted_files(module: ModuleSource, scope: ModuleScope, report: ModuleCheckReport) -> None:
    """Odoo loads only the files the manifest names: a forgotten view or access file does nothing."""
    listed = {Path(rel).as_posix() for rel in module.loaded_files}
    code = "\n".join(src.text for src in module.python_files)
    data_files = [src.rel for src in module.xml_files if src.tree is not None and src.tree.tag in DATA_ROOT_TAGS]
    # A CSV file is data when it is named after a model. Chart of accounts templates are loaded by code.
    data_files += [
        path.relative_to(module.path).as_posix()
        for path in sorted(module.path.glob("**/*.csv"))
        if "template" not in path.parts and (csv_model(path) in _ACCESS_FILES or scope.model(csv_model(path)))
    ]
    for rel in data_files:
        if rel in listed or rel.startswith(("static/", "tests/")) or Path(rel).name in code:
            continue
        is_access = csv_model(Path(rel)) in _ACCESS_FILES
        report.add(
            "critical" if is_access else "warning",
            "manifest",
            rel,
            1,
            f"'{rel}' is not listed in the manifest, so Odoo never loads it"
            + (": nobody but the administrator gets the access rights in it." if is_access else "."),
            f"Add '{rel}' to 'data' in __manifest__.py, or delete the file.",
        )


def _read_access_csv(path: Path, module: str) -> list[AccessRow]:
    rows = []
    for line, row in enumerate(read_csv(path), start=2):
        model = row.get("model_id") or row.get("model_id/id") or row.get("model_id:id") or ""
        group = row.get("group_id/id") or row.get("group_id:id") or ""
        if model.strip():
            rows.append(AccessRow(line, model_of_ref(model.strip()).replace(".", "_"), qualify(group.strip(), module)))
    return rows


def check_access(module: ModuleSource, scope: ModuleScope, vnum: float, report: ModuleCheckReport) -> None:
    """Check that the access files load, and that every new model has a row in one of them."""
    data_files = [Path(rel).as_posix() for rel in module.data_files]
    one_list = changed_by("sec_ir_access_20", vnum)
    covered: set[str] = set()
    needs_group = vnum >= 20.0  # a row without one limits everyone there and lets nobody in
    for position, rel in enumerate(data_files):
        path = module.file(rel)
        if path is None or csv_model(path) not in _ACCESS_FILES:
            continue
        if one_list and csv_model(path) == "ir.model.access":
            report.add(
                "critical",
                "security",
                rel,
                1,
                f"This file stops the install, because Odoo {one_list.min_version} removed the model `ir.model.access`.",
                one_list.do,
            )
        try:
            rows = _read_access_csv(path, module.name)
        except Exception as exc:
            report.add("critical", "security", rel, 1, f"Invalid CSV: {exc}")
            continue
        covered.update(row.model for row in rows if row.group or not needs_group)
        _check_access_groups(module, scope, rows, rel, data_files[position + 1 :], report)

    for src in module.xml_files:
        for rec in src.tree.iter("record") if src.tree is not None else ():
            model, group = access_of(rec, module.name) if rec.get("model") in _ACCESS_FILES else ("", "")
            if group or not needs_group:
                covered.add(model.replace(".", "_"))

    expected = "security/ir.access.csv" if one_list else "security/ir.model.access.csv"
    for name in sorted({c.name for c in module.model_classes if c.defines_model and c.kind != "AbstractModel"}):
        if name.replace(".", "_") not in covered:
            report.add(
                "warning",
                "security",
                expected,
                1,
                f"New model `{name}` has no access rule in `{expected}`, so only the administrator can use it.",
                f"Add a row for it to `{expected}` and list that file in 'data' in __manifest__.py. "
                "Pop-up wizards need one too.",
            )


def _check_access_groups(
    module: ModuleSource,
    scope: ModuleScope,
    rows: list[AccessRow],
    rel: str,
    later_files: list[str],
    report: ModuleCheckReport,
) -> None:
    """A row can only name a group that exists at the moment Odoo reads the file."""
    reported: set[str] = set()
    for row in rows:
        if not row.group or row.group in reported:
            continue
        reported.add(row.group)
        group_file = module.group_files.get(row.group)
        if group_file in later_files:
            report.add(
                "critical",
                "security",
                "__manifest__.py",
                1,
                f"'{rel}' uses the group `{row.group}`, which '{group_file}' creates, but the manifest loads "
                f"'{rel}' first.",
                f"List '{group_file}' before '{rel}' in 'data'.",
            )
        elif group_file is None and (missing := scope.missing_group(row.group)):
            report.add(
                missing.severity, "security", rel, row.line, f"Group `{row.group}`: {missing.reason}.", missing.fix
            )
