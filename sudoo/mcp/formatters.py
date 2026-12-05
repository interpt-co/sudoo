"""Convert sudoo dataclass results into concise markdown for LLM consumption."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sudoo.intelligence.db_introspect import StudioCustomizations
    from sudoo.intelligence.deep_diff import (
        FieldAttrDiff,
        ModelDiff,
        ViewDiff,
    )
    from sudoo.intelligence.module_parser import FieldDef, MethodDef, ModuleInfo
    from sudoo.intelligence.runtime_checker import RuntimeCheckReport
    from sudoo.intelligence.snapshot import ModelSnapshot
    from sudoo.intelligence.studio_analyzer import StudioAnalysisReport
    from sudoo.intelligence.summarizer import BusinessSummary, CompoundSummary
    from sudoo.migration.analyzer import MigrationReport

# ORM fields that every model has — omit from output to reduce noise
TRIVIAL_FIELDS = frozenset(
    {
        "id",
        "create_uid",
        "create_date",
        "write_uid",
        "write_date",
        "__last_update",
        "display_name",
    }
)

# Cap long lists to keep output concise
MAX_LIST_ITEMS = 30


def _cap_list(items: list[str], limit: int = MAX_LIST_ITEMS) -> list[str]:
    """Return items capped at limit, with a summary suffix if truncated."""
    if len(items) <= limit:
        return items
    return items[:limit] + [f"... and {len(items) - limit} more"]


def _non_trivial(names: list[str] | set[str]) -> list[str]:
    """Filter out trivial ORM fields and sort."""
    return sorted(n for n in names if n not in TRIVIAL_FIELDS)


# ---------------------------------------------------------------------------
# Migration report
# ---------------------------------------------------------------------------


def format_migration_report(report: MigrationReport) -> str:
    """Format a MigrationReport as concise markdown."""
    lines = [
        f"# Migration Analysis: {report.module_name}",
        f"**{report.from_version} → {report.to_version}**",
        "",
    ]

    if not report.impacts:
        lines.append("No migration impacts detected.")
        return "\n".join(lines)

    # Group by severity
    by_severity: dict[str, list] = {"high": [], "medium": [], "low": []}
    for impact in report.impacts:
        by_severity.setdefault(impact.severity, []).append(impact)

    for severity in ("high", "medium", "low"):
        impacts = by_severity.get(severity, [])
        if not impacts:
            continue

        label = {"high": "HIGH", "medium": "MEDIUM", "low": "LOW"}[severity]
        lines.append(f"## {label} ({len(impacts)})")
        lines.append("")
        for imp in impacts:
            prefix = "[auto-fix]" if imp.auto_fixable else "[manual]"
            loc = f" `{imp.file}:{imp.line}`" if imp.file else ""
            lines.append(f"- {prefix} **{imp.category}**: {imp.description}{loc}")
            if imp.fix_description:
                lines.append(f"  - Fix: {imp.fix_description}")
        lines.append("")

    auto = sum(1 for i in report.impacts if i.auto_fixable)
    lines.append(f"**Total: {len(report.impacts)} impacts ({auto} auto-fixable)**")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Model diff
# ---------------------------------------------------------------------------


def format_model_diff(
    model_name: str,
    diff: ModelDiff,
    old: ModelSnapshot | None = None,
    new: ModelSnapshot | None = None,
) -> str:
    """Format a ModelDiff as concise markdown."""
    lines = [f"# Model Diff: `{model_name}`", ""]

    # Field changes
    fd = diff.field_diffs
    added = _non_trivial(fd.added)
    removed = _non_trivial(fd.removed)
    modified_keys = _non_trivial(fd.modified.keys())

    if added or removed or fd.renamed or modified_keys:
        lines.append("## Fields")
        lines.append("")
        if added:
            lines.append(f"**Added** ({len(added)}): " + ", ".join(_cap_list([f"`{f}`" for f in added])))
        if removed:
            lines.append(f"**Removed** ({len(removed)}): " + ", ".join(_cap_list([f"`{f}`" for f in removed])))
        if fd.renamed:
            for r in fd.renamed:
                lines.append(f"**Renamed**: `{r.old}` → `{r.new}` (confidence: {r.confidence:.0%})")
        if modified_keys:
            lines.append("")
            lines.append("**Modified:**")
            for fname in _cap_list(modified_keys):
                if fname.startswith("..."):
                    lines.append(f"- {fname}")
                    continue
                attr_diff = fd.modified[fname]
                changes = _format_field_attr_changes(attr_diff)
                lines.append(f"- `{fname}`: {changes}")
        lines.append("")

    # Method changes
    md = diff.method_diffs
    m_added = sorted(md.added)
    m_removed = sorted(md.removed)
    m_modified = sorted(md.modified.keys())

    if m_added or m_removed or md.renamed or m_modified:
        lines.append("## Methods")
        lines.append("")
        if m_added:
            lines.append(f"**Added** ({len(m_added)}): " + ", ".join(_cap_list([f"`{m}()`" for m in m_added])))
        if m_removed:
            lines.append(f"**Removed** ({len(m_removed)}): " + ", ".join(_cap_list([f"`{m}()`" for m in m_removed])))
        if md.renamed:
            for r in md.renamed:
                lines.append(f"**Renamed**: `{r.old}()` → `{r.new}()`")
        if m_modified:
            lines.append("")
            lines.append("**Modified:**")
            for mname in _cap_list(m_modified):
                if mname.startswith("..."):
                    lines.append(f"- {mname}")
                    continue
                mdiff = md.modified[mname]
                parts = []
                if mdiff.signature_changed:
                    sig_parts = []
                    if mdiff.params_added:
                        sig_parts.append(f"+params: {mdiff.params_added}")
                    if mdiff.params_removed:
                        sig_parts.append(f"-params: {mdiff.params_removed}")
                    if mdiff.params_reordered:
                        sig_parts.append("params reordered")
                    parts.append("signature(" + ", ".join(sig_parts) + ")" if sig_parts else "signature changed")
                if mdiff.decorators_changed:
                    dec_parts = []
                    if mdiff.decorators_added:
                        dec_parts.append(f"+{mdiff.decorators_added}")
                    if mdiff.decorators_removed:
                        dec_parts.append(f"-{mdiff.decorators_removed}")
                    parts.append("decorators(" + ", ".join(dec_parts) + ")" if dec_parts else "decorators changed")
                if mdiff.super_call_added:
                    parts.append("+super()")
                if mdiff.super_call_removed:
                    parts.append("-super()")
                if mdiff.depends_changed:
                    parts.append("depends changed")
                if mdiff.body_changed:
                    parts.append("body changed")
                lines.append(f"- `{mname}()`: {', '.join(parts)}")
        lines.append("")

    # Inheritance changes
    if diff.inherit_changed:
        old_inh, new_inh = diff.inherit_changed
        lines.append(f"## Inheritance\n`_inherit` changed: {old_inh} → {new_inh}\n")

    if diff.inherits_changed:
        old_inh, new_inh = diff.inherits_changed
        lines.append(f"## Delegation Inheritance\n`_inherits` changed: {old_inh} → {new_inh}\n")

    return "\n".join(lines)


def _format_field_attr_changes(diff: FieldAttrDiff) -> str:
    """Format changed attributes for a single field into a compact string."""
    parts = []
    if diff.type_changed:
        parts.append(f"type: {diff.type_changed[0]} → {diff.type_changed[1]}")
    if diff.comodel_changed:
        parts.append(f"comodel: {diff.comodel_changed[0]} → {diff.comodel_changed[1]}")
    if diff.string_changed:
        parts.append(f"string: '{diff.string_changed[0]}' → '{diff.string_changed[1]}'")
    if diff.required_changed:
        parts.append(f"required: {diff.required_changed[0]} → {diff.required_changed[1]}")
    if diff.readonly_changed:
        parts.append(f"readonly: {diff.readonly_changed[0]} → {diff.readonly_changed[1]}")
    if diff.store_changed:
        parts.append(f"store: {diff.store_changed[0]} → {diff.store_changed[1]}")
    if diff.compute_changed:
        parts.append(f"compute: '{diff.compute_changed[0]}' → '{diff.compute_changed[1]}'")
    if diff.related_changed:
        parts.append(f"related: '{diff.related_changed[0]}' → '{diff.related_changed[1]}'")
    if diff.domain_changed:
        parts.append("domain changed")
    if diff.inverse_name_changed:
        parts.append(f"inverse_name: '{diff.inverse_name_changed[0]}' → '{diff.inverse_name_changed[1]}'")
    if diff.selection_keys_changed:
        sel = diff.selection_keys_changed
        if sel.added_keys:
            parts.append(f"selection +{sel.added_keys}")
        if sel.removed_keys:
            parts.append(f"selection -{sel.removed_keys}")
    if diff.depends_changed:
        parts.append(f"depends: {diff.depends_changed[0]} → {diff.depends_changed[1]}")
    if diff.other_attrs_changed:
        for attr, (old_v, new_v) in diff.other_attrs_changed.items():
            parts.append(f"{attr}: {old_v} → {new_v}")
    return "; ".join(parts) if parts else "no visible changes"


# ---------------------------------------------------------------------------
# Field diff
# ---------------------------------------------------------------------------


def format_field_diff(
    model: str,
    field: str,
    old_field: FieldDef | None,
    new_field: FieldDef | None,
    attr_diff: FieldAttrDiff | None = None,
) -> str:
    """Format a single field comparison."""
    lines = [f"# Field: `{model}.{field}`", ""]

    if old_field is None and new_field is not None:
        lines.append("**Status**: Added in target version")
        lines.append("")
        lines.append(_format_field_def(new_field))
        return "\n".join(lines)

    if old_field is not None and new_field is None:
        lines.append("**Status**: Removed in target version")
        lines.append("")
        lines.append(_format_field_def(old_field))
        return "\n".join(lines)

    if old_field is None and new_field is None:
        return "\n".join(lines + ["Field not found in either version."])

    # Both exist — show diff
    lines.append(
        f"**Type**: `{old_field.field_type}`"
        + (f" → `{new_field.field_type}`" if old_field.field_type != new_field.field_type else "")
    )

    if attr_diff and attr_diff.has_changes:
        lines.append("")
        lines.append("## Changes")
        lines.append(_format_field_attr_changes(attr_diff))
    else:
        lines.append("")
        lines.append("No attribute changes detected.")

    return "\n".join(lines)


def _format_field_def(field_def: FieldDef) -> str:
    """Format a FieldDef for display."""
    parts = [f"- **type**: `{field_def.field_type}`"]
    if field_def.comodel_name:
        parts.append(f"- **comodel**: `{field_def.comodel_name}`")
    if field_def.string:
        parts.append(f"- **string**: '{field_def.string}'")
    if field_def.required:
        parts.append("- **required**: True")
    if field_def.readonly:
        parts.append("- **readonly**: True")
    if field_def.store is not None:
        parts.append(f"- **store**: {field_def.store}")
    if field_def.compute:
        parts.append(f"- **compute**: `{field_def.compute}`")
    if field_def.related:
        parts.append(f"- **related**: `{field_def.related}`")
    if field_def.inverse_name:
        parts.append(f"- **inverse_name**: `{field_def.inverse_name}`")
    if field_def.selection_keys:
        parts.append(f"- **selection**: {field_def.selection_keys}")
    if field_def.domain:
        parts.append(f"- **domain**: `{field_def.domain}`")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# View diff
# ---------------------------------------------------------------------------


def format_view_diff(xml_id: str, diff: ViewDiff) -> str:
    """Format a ViewDiff as concise markdown."""
    lines = [f"# View Diff: `{xml_id}`", ""]

    if diff.model_changed:
        lines.append(f"**Model**: `{diff.model_changed[0]}` → `{diff.model_changed[1]}`")
    if diff.type_changed:
        lines.append(f"**Type**: `{diff.type_changed[0]}` → `{diff.type_changed[1]}`")
    if diff.inherit_id_changed:
        lines.append(f"**inherit_id**: `{diff.inherit_id_changed[0]}` → `{diff.inherit_id_changed[1]}`")

    if diff.fields_added:
        lines.append(f"**Fields added**: {', '.join(f'`{f}`' for f in diff.fields_added)}")
    if diff.fields_removed:
        lines.append(f"**Fields removed**: {', '.join(f'`{f}`' for f in diff.fields_removed)}")

    if diff.arch_structural_changes:
        lines.append("")
        lines.append("## Structural Changes")
        for change in _cap_list(diff.arch_structural_changes, limit=20):
            if isinstance(change, str):
                lines.append(f"- {change}")
                continue
            if change.change_type == "element_added":
                lines.append(f"- **+** `{change.xpath}` {change.new_value}")
            elif change.change_type == "element_removed":
                lines.append(f"- **-** `{change.xpath}` {change.old_value}")
            elif change.change_type == "attr_changed":
                lines.append(f"- **~** `{change.xpath}` {change.old_value} → {change.new_value}")
            elif change.change_type == "text_changed":
                lines.append(f"- **~** `{change.xpath}` text changed")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Resolved view
# ---------------------------------------------------------------------------


def format_resolved_view(xml_id: str, arch: str, chain: list[str]) -> str:
    """Format a resolved view arch with its inheritance chain."""
    lines = [f"# Resolved View: `{xml_id}`", ""]

    if chain:
        lines.append("## Inheritance Chain")
        for i, view_id in enumerate(chain):
            prefix = "base" if i == 0 else f"inherit #{i}"
            lines.append(f"{i + 1}. `{view_id}` ({prefix})")
        lines.append("")

    lines.append("## Final Arch")
    lines.append("```xml")
    lines.append(arch.strip() if arch else "(empty)")
    lines.append("```")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Model snapshot
# ---------------------------------------------------------------------------


def format_model_snapshot(model: ModelSnapshot) -> str:
    """Format a ModelSnapshot as concise markdown."""
    lines = [f"# Model: `{model.name}`", ""]

    if model.inherit_chain:
        lines.append(f"**Inherits**: {', '.join(f'`{i}`' for i in model.inherit_chain)}")
    if model.inherits_map:
        items = [f"`{m}` via `{f}`" for m, f in model.inherits_map.items()]
        lines.append(f"**Delegation**: {', '.join(items)}")
    if model.source_modules:
        lines.append(f"**Defined in**: {', '.join(model.source_modules)}")
    lines.append("")

    # Fields (excluding trivial)
    fields = _non_trivial(model.fields.keys())
    if fields:
        lines.append(f"## Fields ({len(fields)})")
        lines.append("")
        lines.append("| Field | Type | Attrs |")
        lines.append("|-------|------|-------|")
        for fname in _cap_list(fields):
            if fname.startswith("..."):
                lines.append(f"| {fname} | | |")
                continue
            fd = model.fields[fname]
            attrs = []
            if fd.comodel_name:
                attrs.append(f"→ {fd.comodel_name}")
            if fd.required:
                attrs.append("required")
            if fd.readonly:
                attrs.append("readonly")
            if fd.compute:
                attrs.append(f"compute={fd.compute}")
            if fd.related:
                attrs.append(f"related={fd.related}")
            if fd.store is not None and not fd.store:
                attrs.append("store=False")
            lines.append(f"| `{fname}` | {fd.field_type} | {', '.join(attrs)} |")
        lines.append("")

    # Methods (signature + decorators only, no body)
    methods = sorted(model.methods.keys())
    if methods:
        lines.append(f"## Methods ({len(methods)})")
        lines.append("")
        for mname in _cap_list(methods):
            if mname.startswith("..."):
                lines.append(f"- {mname}")
                continue
            mdef = model.methods[mname]
            decs = ", ".join(f"@{d.name}" for d in mdef.decorators) if mdef.decorators else ""
            params = ", ".join(p.name + (f"={p.default}" if p.default else "") for p in mdef.parameters)
            dec_str = f" [{decs}]" if decs else ""
            lines.append(f"- `{mname}({params})`{dec_str}")
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Module info
# ---------------------------------------------------------------------------


def format_module_info(info: ModuleInfo) -> str:
    """Format a ModuleInfo as concise markdown."""
    lines = [f"# Module: `{info.name}`", ""]

    # Module type — critical context for what's allowed
    if info.module_type == "saas":
        lines.append("**Type**: SaaS module")
        lines.append(
            "> This is a **SaaS module** intended for Odoo's cloud/SaaS environment. "
            "Clients have no infrastructure access, so **no Python code is allowed** — "
            "only static content stored in the database: XML views, CSV data, and "
            "frontend static assets (JS, CSS, SCSS, images). "
            "The module still requires an empty `__init__.py` to be recognized as a Python package."
        )
    else:
        lines.append("**Type**: Full module")
    lines.append("")

    m = info.manifest
    if m.summary:
        lines.append(f"**Summary**: {m.summary}")
    if m.version:
        lines.append(f"**Version**: {m.version}")
    if m.depends:
        lines.append(f"**Depends**: {', '.join(m.depends)}")
    if m.license:
        lines.append(f"**License**: {m.license}")
    lines.append("")

    # Models
    if info.models:
        lines.append(f"## Models ({len(info.models)})")
        for name, model_def in sorted(info.models.items()):
            field_count = len(model_def.fields)
            method_count = len(model_def.methods)
            inherit = f" (inherits: {', '.join(model_def.inherit)})" if model_def.inherit else ""
            lines.append(f"- `{name}`: {field_count} fields, {method_count} methods{inherit}")
        lines.append("")

    # Views
    if info.views:
        lines.append(f"## Views ({len(info.views)})")
        for view in info.views:
            inh = f" (inherits: {view.inherit_id})" if view.inherit_id else ""
            lines.append(f"- `{view.xml_id}`: {view.view_type} for `{view.model}`{inh}")
        lines.append("")

    # Controllers
    if info.controllers:
        lines.append(f"## Controllers ({len(info.controllers)})")
        for name, ctrl in sorted(info.controllers.items()):
            routes = ", ".join(f"`{r}`" for r in ctrl.routes)
            lines.append(f"- `{name}`: {routes}")
        lines.append("")

    # Security rules
    if info.security_rules:
        lines.append(f"## Security Rules ({len(info.security_rules)})")
        for rule in info.security_rules:
            perms = []
            if rule.perm_read:
                perms.append("R")
            if rule.perm_write:
                perms.append("W")
            if rule.perm_create:
                perms.append("C")
            if rule.perm_unlink:
                perms.append("D")
            lines.append(f"- `{rule.id}`: {rule.model} [{'/'.join(perms)}] group={rule.group}")
        lines.append("")

    # Data records
    if info.data_records:
        lines.append(f"## Data Records ({len(info.data_records)})")
        for rec in info.data_records[:MAX_LIST_ITEMS]:
            lines.append(f"- `{rec.xml_id}` ({rec.model})")
        if len(info.data_records) > MAX_LIST_ITEMS:
            lines.append(f"- ... and {len(info.data_records) - MAX_LIST_ITEMS} more")
        lines.append("")

    # Migration scripts
    if info.migration_scripts:
        lines.append(f"## Migration Scripts ({len(info.migration_scripts)})")
        for script in info.migration_scripts:
            lines.append(f"- `{script.name}`")
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Studio introspection
# ---------------------------------------------------------------------------


def format_studio_introspection(studio: StudioCustomizations) -> str:
    """Format StudioCustomizations as concise markdown."""
    lines = [
        f"# Studio Customizations: `{studio.database}`",
        f"**Odoo Version**: {studio.odoo_version or 'unknown'}",
        f"**Total Records**: {studio.total_records}",
        "",
    ]

    if not studio.total_records:
        lines.append("No Studio customizations found.")
        return "\n".join(lines)

    # Custom models
    if studio.custom_models:
        lines.append(f"## Custom Models ({len(studio.custom_models)})")
        for m in _cap_list([f"`{cm.model}` ({cm.name})" for cm in studio.custom_models]):
            lines.append(f"- {m}")
        lines.append("")

    # Fields by model
    if studio.fields:
        lines.append(f"## Studio Fields ({len(studio.fields)})")
        fields_by_model = studio.fields_by_model
        for model_name in sorted(fields_by_model.keys()):
            model_fields = fields_by_model[model_name]
            field_summary = ", ".join(f"`{f.name}` ({f.field_type})" for f in model_fields[:5])
            if len(model_fields) > 5:
                field_summary += f", ... +{len(model_fields) - 5} more"
            lines.append(f"- **{model_name}**: {field_summary}")
        lines.append("")

    # Views
    if studio.views:
        lines.append(f"## Studio Views ({len(studio.views)})")
        for v in studio.views[:MAX_LIST_ITEMS]:
            active = "" if v.active else " [INACTIVE]"
            inherit = f" (inherits: `{v.inherit_xml_id}`)" if v.inherit_xml_id else ""
            ident = v.xml_id or f"view#{v.db_id}"
            lines.append(f"- `{ident}`: {v.view_type} for `{v.model}`{inherit}{active}")
        if len(studio.views) > MAX_LIST_ITEMS:
            lines.append(f"- ... and {len(studio.views) - MAX_LIST_ITEMS} more")
        lines.append("")

    # Server actions
    if studio.server_actions:
        lines.append(f"## Server Actions ({len(studio.server_actions)})")
        for sa in studio.server_actions[:MAX_LIST_ITEMS]:
            ident = sa.xml_id or f"action#{sa.db_id}"
            lines.append(f"- `{ident}`: {sa.name} ({sa.state}) on `{sa.model_name}`")
        if len(studio.server_actions) > MAX_LIST_ITEMS:
            lines.append(f"- ... and {len(studio.server_actions) - MAX_LIST_ITEMS} more")
        lines.append("")

    # Automations
    if studio.automations:
        lines.append(f"## Automations ({len(studio.automations)})")
        for auto in studio.automations[:MAX_LIST_ITEMS]:
            ident = auto.xml_id or f"automation#{auto.db_id}"
            active = "" if auto.active else " [INACTIVE]"
            triggers = ", ".join(auto.trigger_field_names) if auto.trigger_field_names else auto.trigger
            lines.append(f"- `{ident}`: {auto.name} on `{auto.model_name}` (trigger: {triggers}){active}")
        if len(studio.automations) > MAX_LIST_ITEMS:
            lines.append(f"- ... and {len(studio.automations) - MAX_LIST_ITEMS} more")
        lines.append("")

    # Window actions
    if studio.window_actions:
        lines.append(f"## Window Actions ({len(studio.window_actions)})")
        for wa in studio.window_actions[:MAX_LIST_ITEMS]:
            ident = wa.xml_id or f"action#{wa.db_id}"
            lines.append(f"- `{ident}`: {wa.name} → `{wa.res_model}`")
        if len(studio.window_actions) > MAX_LIST_ITEMS:
            lines.append(f"- ... and {len(studio.window_actions) - MAX_LIST_ITEMS} more")
        lines.append("")

    # Record rules
    if studio.record_rules:
        lines.append(f"## Record Rules ({len(studio.record_rules)})")
        for rule in studio.record_rules[:MAX_LIST_ITEMS]:
            ident = rule.xml_id or f"rule#{rule.db_id}"
            active = "" if rule.active else " [INACTIVE]"
            lines.append(f"- `{ident}`: {rule.name} on `{rule.model_name}`{active}")
        if len(studio.record_rules) > MAX_LIST_ITEMS:
            lines.append(f"- ... and {len(studio.record_rules) - MAX_LIST_ITEMS} more")
        lines.append("")

    # Filters
    if studio.filters:
        lines.append(f"## Filters ({len(studio.filters)})")
        for f in studio.filters[:MAX_LIST_ITEMS]:
            ident = f.xml_id or f"filter#{f.db_id}"
            lines.append(f"- `{ident}`: {f.name} on `{f.model_id}`")
        if len(studio.filters) > MAX_LIST_ITEMS:
            lines.append(f"- ... and {len(studio.filters) - MAX_LIST_ITEMS} more")
        lines.append("")

    # Mail templates
    if studio.mail_templates:
        lines.append(f"## Mail Templates ({len(studio.mail_templates)})")
        for mt in studio.mail_templates[:MAX_LIST_ITEMS]:
            ident = mt.xml_id or f"template#{mt.db_id}"
            lines.append(f"- `{ident}`: {mt.name} for `{mt.model}`")
        if len(studio.mail_templates) > MAX_LIST_ITEMS:
            lines.append(f"- ... and {len(studio.mail_templates) - MAX_LIST_ITEMS} more")
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Studio analysis report
# ---------------------------------------------------------------------------


def format_studio_analysis(report: StudioAnalysisReport) -> str:
    """Format a StudioAnalysisReport as concise markdown."""
    lines = [
        f"# Studio Migration Analysis: `{report.database}`",
        f"**{report.from_version} → {report.to_version}**",
        f"**Studio records analyzed**: {report.total_studio_records}",
        "",
    ]

    if not report.impacts:
        lines.append("No migration impacts detected. All Studio records appear compatible.")
        return "\n".join(lines)

    # Summary
    lines.append("## Summary")
    lines.append(f"- **Critical**: {report.critical_count}")
    lines.append(f"- **High**: {report.high_count}")
    lines.append(f"- **Medium**: {report.medium_count}")
    lines.append(f"- **Low**: {report.low_count}")
    if report.handled_count:
        lines.append(f"- **Handled by upgrade**: {report.handled_count}")
    lines.append("")

    # Group by severity
    by_severity: dict[str, list] = {}
    for impact in report.impacts:
        by_severity.setdefault(impact.severity, []).append(impact)

    for severity in ("critical", "high", "medium", "low"):
        impacts = by_severity.get(severity, [])
        if not impacts:
            continue

        label = severity.upper()
        lines.append(f"## {label} ({len(impacts)})")
        lines.append("")
        for imp in _cap_list_items(impacts, MAX_LIST_ITEMS):
            handled = " [handled by upgrade]" if imp.handled_by_upgrade else ""
            lines.append(f"- **[{imp.category}]** `{imp.record_id}` ({imp.record_type}): {imp.description}{handled}")
            if imp.fix_suggestion:
                lines.append(f"  - Fix: {imp.fix_suggestion}")
            if imp.root_cause:
                lines.append(f"  - Cause: {imp.root_cause}")
        lines.append("")

    total = len(report.impacts)
    lines.append(f"**Total: {total} impacts**")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Runtime check report
# ---------------------------------------------------------------------------


def format_runtime_check(report: RuntimeCheckReport) -> str:
    """Format a RuntimeCheckReport as concise markdown."""
    lines = [
        f"# Runtime Check: `{report.database}`",
        f"**Odoo Version**: {report.odoo_version or 'unknown'}",
        "",
        f"- Views checked: {report.views_checked}",
        f"- Rules checked: {report.rules_checked}",
        f"- Actions checked: {report.actions_checked}",
        "",
    ]

    if not report.issues:
        lines.append("No runtime issues detected.")
        return "\n".join(lines)

    # Group by category
    by_category: dict[str, list] = {}
    for issue in report.issues:
        by_category.setdefault(issue.category, []).append(issue)

    for category, issues in sorted(by_category.items()):
        label = category.replace("_", " ").title()
        lines.append(f"## {label} ({len(issues)})")
        lines.append("")
        for issue in _cap_list_items(issues, MAX_LIST_ITEMS):
            sev = f"[{issue.severity}]"
            lines.append(f"- {sev} `{issue.record_identifier}`: {issue.description}")
            if issue.fix_suggestion:
                lines.append(f"  - Fix: {issue.fix_suggestion}")
        lines.append("")

    total = len(report.issues)
    by_sev = {}
    for issue in report.issues:
        by_sev[issue.severity] = by_sev.get(issue.severity, 0) + 1
    sev_summary = ", ".join(f"{count} {sev}" for sev, count in sorted(by_sev.items()))
    lines.append(f"**Total: {total} issues ({sev_summary})**")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Studio simplifications
# ---------------------------------------------------------------------------


def format_studio_simplifications(report: StudioAnalysisReport) -> str:
    """Format view simplification recommendations as markdown."""
    lines = [
        f"# Studio View Simplifications: `{report.database}`",
        "",
    ]

    if not report.simplifications:
        lines.append("No simplification opportunities found.")
        return "\n".join(lines)

    # Group by type
    by_type: dict[str, list] = {}
    for s in report.simplifications:
        by_type.setdefault(s.simplification_type, []).append(s)

    for stype, items in sorted(by_type.items()):
        label = stype.replace("_", " ").title()
        lines.append(f"## {label} ({len(items)})")
        lines.append("")
        for item in _cap_list_items(items, MAX_LIST_ITEMS):
            auto = " [auto-fixable]" if item.can_auto_fix else ""
            lines.append(f"- `{item.view_id}` ({item.view_model}): {item.description}{auto}")
            if item.current_fragment:
                lines.append(f"  - Current: `{item.current_fragment}`")
            if item.suggested_fragment:
                lines.append(f"  - Suggested: `{item.suggested_fragment}`")
        lines.append("")

    total = len(report.simplifications)
    auto = sum(1 for s in report.simplifications if s.can_auto_fix)
    lines.append(f"**Total: {total} opportunities ({auto} auto-fixable)**")

    return "\n".join(lines)


def _cap_list_items(items: list, limit: int = MAX_LIST_ITEMS) -> list:
    """Return items capped at limit."""
    return items[:limit]


# ---------------------------------------------------------------------------
# Business summary
# ---------------------------------------------------------------------------


def format_business_summary(summary: BusinessSummary) -> str:
    """Format a BusinessSummary as concise markdown."""
    lines = [f"# Summary: `{summary.target_key}`", ""]

    lines.append(f"**Type**: {summary.target_type}")
    if summary.source_version:
        lines.append(f"**Version**: {summary.source_version}")
    lines.append("")

    lines.append("## Goal")
    lines.append(summary.goal)
    lines.append("")

    if summary.details:
        lines.append("## Details")
        for detail in summary.details:
            lines.append(f"- {detail}")
        lines.append("")

    if summary.rationale:
        lines.append("## Rationale")
        lines.append(summary.rationale)
        lines.append("")

    if summary.odoo_patterns:
        lines.append("## Odoo Patterns")
        for pattern in summary.odoo_patterns:
            lines.append(f"- {pattern}")
        lines.append("")

    return "\n".join(lines)


def format_compound_summary(compound: CompoundSummary) -> str:
    """Format a CompoundSummary as concise markdown."""
    lines = [f"# Compound Summary: `{compound.target_key}`", ""]

    lines.append(f"**Type**: {compound.target_type}")
    lines.append("")

    if compound.composed_goal:
        lines.append("## Goal")
        lines.append(compound.composed_goal)
        lines.append("")

    if compound.composed_details:
        lines.append("## Details")
        for detail in compound.composed_details:
            lines.append(f"- {detail}")
        lines.append("")

    if compound.composed_rationale:
        lines.append("## Rationale")
        lines.append(compound.composed_rationale)
        lines.append("")

    if compound.chain:
        lines.append("## Chain")
        for i, link in enumerate(compound.chain):
            module = f" ({link.source_module})" if link.source_module else ""
            lines.append(f"{i + 1}. **{link.relation}**{module}: {link.summary.goal}")
        lines.append("")

    if compound.chain_narrative:
        lines.append("## Narrative")
        lines.append(compound.chain_narrative)
        lines.append("")

    return "\n".join(lines)


def format_module_summaries(
    module_name: str,
    summaries: list[BusinessSummary],
) -> str:
    """Format batch summaries for a module as concise markdown."""
    lines = [f"# Module Summary: `{module_name}`", ""]

    if not summaries:
        lines.append("No summaries generated.")
        return "\n".join(lines)

    # Group by target_type
    by_type: dict[str, list[BusinessSummary]] = {}
    for s in summaries:
        by_type.setdefault(s.target_type, []).append(s)

    type_labels = {
        "model": "Models",
        "method": "Methods",
        "field": "Fields",
        "view": "Views",
        "data_record": "Data Records",
    }

    for ttype in ("model", "method", "field", "view", "data_record"):
        items = by_type.get(ttype, [])
        if not items:
            continue
        label = type_labels.get(ttype, ttype.title())
        lines.append(f"## {label} ({len(items)})")
        lines.append("")
        for s in items:
            lines.append(f"### `{s.target_key}`")
            lines.append(s.goal)
            if s.details:
                for detail in s.details:
                    lines.append(f"- {detail}")
            lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Search results
# ---------------------------------------------------------------------------


def format_search_results(
    query: str,
    search_by: str,
    version: str,
    results: list[ModelSnapshot],
    total: int,
) -> str:
    """Format model search results."""
    lines = [f"# Search: `{query}` (by {search_by}) in {version}", ""]

    if total > len(results):
        lines.append(f"Showing {len(results)} of {total} matches.")
        lines.append("")

    for model in results:
        inherit = f" (inherits: {', '.join(model.inherit_chain)})" if model.inherit_chain else ""
        lines.append(f"- `{model.name}`: {len(model.fields)} fields, {len(model.methods)} methods{inherit}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Model list
# ---------------------------------------------------------------------------


def format_model_list(
    version: str,
    by_module: dict[str, list[str]],
    filter_module: str = "",
) -> str:
    """Format model list grouped by module."""
    title = f"Models in {version}" + (f" (module: {filter_module})" if filter_module else "")
    lines = [f"# {title}", ""]

    total = sum(len(models) for models in by_module.values())
    lines.append(f"**Total: {total} models across {len(by_module)} modules**")
    lines.append("")

    for mod_name in sorted(by_module.keys()):
        models = sorted(by_module[mod_name])
        lines.append(f"## {mod_name} ({len(models)})")
        for m in _cap_list(models, 50):
            lines.append(f"- `{m}`")
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Related models
# ---------------------------------------------------------------------------


def format_related_models(
    target: ModelSnapshot,
    related: list[ModelSnapshot],
    version: str,
    total_related: int,
) -> str:
    """Format a model and its relational neighbors."""
    lines = [f"# Related Models: `{target.name}` in {version}", ""]

    lines.append("## Target Model")
    lines.append(format_model_snapshot(target))
    lines.append("")

    if related:
        lines.append(
            f"## Related Models ({len(related)}"
            + (f" of {total_related}" if total_related > len(related) else "")
            + ")"
        )
        lines.append("")
        for model in related:
            inherit = f" inherits: {', '.join(model.inherit_chain)}" if model.inherit_chain else ""
            lines.append(f"### `{model.name}`{inherit}")
            lines.append(f"  {len(model.fields)} fields, {len(model.methods)} methods")
            # Show relational fields pointing to/from target
            for fname, fdef in sorted(model.fields.items()):
                if fdef.comodel_name == target.name:
                    lines.append(f"  - `{fname}` ({fdef.field_type}) → `{target.name}`")
            lines.append("")
    else:
        lines.append("No relational neighbors found.")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Method chain
# ---------------------------------------------------------------------------


def format_method_chain(
    model: str,
    method: str,
    chain: list[tuple[str, str, MethodDef]],
    version: str,
) -> str:
    """Format method override chain."""
    lines = [f"# Method Chain: `{model}.{method}()` in {version}", ""]

    if not chain:
        lines.append("No inheritance chain found for this method.")
        return "\n".join(lines)

    for i, (base_model, src_module, mdef) in enumerate(chain):
        label = "Base" if i == 0 else f"Override #{i}"
        lines.append(f"## {label}: `{base_model}` (module: {src_module})")
        lines.append("")

        # Parameters
        params = ", ".join(p.name + (f"={p.default}" if p.default else "") for p in mdef.parameters)
        lines.append(f"**Signature**: `{method}({params})`")

        # Decorators
        if mdef.decorators:
            decs = ", ".join(f"@{d.name}" for d in mdef.decorators)
            lines.append(f"**Decorators**: {decs}")

        # Super
        lines.append(f"**Calls super()**: {'Yes' if mdef.calls_super else 'No'}")

        # Source snippet (truncated)
        if mdef.source:
            source = mdef.source
            if len(source) > 500:
                source = source[:500] + "\n# ... (truncated)"
            lines.append("")
            lines.append("```python")
            lines.append(source.strip())
            lines.append("```")

        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Field usage
# ---------------------------------------------------------------------------


def format_field_usage(
    model: str,
    field: str,
    references: dict[str, list[str]],
    version: str,
) -> str:
    """Format field usage references."""
    lines = [f"# Field Usage: `{model}.{field}` in {version}", ""]

    total = sum(len(refs) for refs in references.values())
    if total == 0:
        lines.append("No references found for this field.")
        return "\n".join(lines)

    labels = {
        "depends": "@api.depends References",
        "related": "Related Field References",
        "views": "View References",
        "domains": "Domain References",
        "method_refs": "Method Body References (self.field)",
    }

    for key, label in labels.items():
        refs = references.get(key, [])
        if refs:
            lines.append(f"## {label} ({len(refs)})")
            for ref in _cap_list(refs, 20):
                lines.append(f"- {ref}")
            lines.append("")

    lines.append(f"**Total: {total} references**")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Module dependencies
# ---------------------------------------------------------------------------


def format_module_deps(
    module: str,
    direction: str,
    deps: dict[str, list[str]],
    version: str,
) -> str:
    """Format module dependency tree."""
    dir_label = "Dependencies" if direction == "forward" else "Reverse Dependencies"
    lines = [f"# {dir_label}: `{module}` in {version}", ""]

    if direction == "forward":
        # Show as tree
        visited: set[str] = set()

        def _tree(mod: str, indent: int = 0) -> None:
            prefix = "  " * indent + ("- " if indent > 0 else "")
            direct = deps.get(mod, [])
            count = f" ({len(direct)} deps)" if direct else ""
            lines.append(f"{prefix}`{mod}`{count}")
            visited.add(mod)
            for d in sorted(direct):
                if d not in visited:
                    _tree(d, indent + 1)

        _tree(module)
    else:
        # Flat list for reverse
        reverse = deps.get(module, [])
        if reverse:
            lines.append(f"**{len(reverse)} modules depend on `{module}`:**")
            lines.append("")
            for mod in sorted(reverse):
                lines.append(f"- `{mod}`")
        else:
            lines.append(f"No modules depend on `{module}`.")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Version changes (knowledge base)
# ---------------------------------------------------------------------------


def format_version_changes(knowledge, from_version: str, to_version: str, model: str = "", category: str = "") -> str:
    """Format knowledge base version changes."""
    lines = [f"# Known Changes: {from_version} → {to_version}", ""]

    if model:
        lines.append(f"**Filtered for model:** `{model}`")
        lines.append("")

    if category:
        lines.append(f"**Filtered by category:** {category}")
        lines.append("")

    sections = []

    def _add_section(name: str, cat_name: str, items: list, formatter) -> None:
        if category and cat_name != category:
            return
        filtered = items
        if model:
            filtered = [i for i in items if hasattr(i, "model") and model in getattr(i, "model", "")]
        if filtered:
            sections.append((name, [formatter(i) for i in filtered]))

    _add_section("Model Renames", "model_renames", knowledge.model_renames, lambda r: f"`{r.old}` → `{r.new}`")
    _add_section(
        "Field Renames",
        "field_renames",
        knowledge.field_renames,
        lambda r: f"`{r.model}.{r.old}` → `{r.new}`" + (f" ({r.note})" if r.note else ""),
    )
    _add_section(
        "Field Removals",
        "field_removals",
        knowledge.field_removals,
        lambda r: f"`{r.model}.{r.field}`" + (f" ({r.note})" if r.note else ""),
    )
    _add_section(
        "Field Value Changes",
        "field_value_changes",
        knowledge.field_value_changes,
        lambda r: f"`{r.model}.{r.field}`: '{r.old_value}' → '{r.new_value}'",
    )
    _add_section(
        "Field Attribute Changes",
        "field_attribute_changes",
        knowledge.field_attribute_changes,
        lambda r: f"`{r.model}.{r.field}.{r.attribute}`: '{r.old_value}' → '{r.new_value}'",
    )
    _add_section(
        "Selection Changes",
        "selection_changes",
        knowledge.selection_changes,
        lambda r: f"`{r.model}.{r.field}`: +{r.added_keys} -{r.removed_keys}",
    )
    _add_section(
        "Method Renames", "method_renames", knowledge.method_renames, lambda r: f"`{r.model}.{r.old}()` → `{r.new}()`"
    )
    _add_section(
        "Method Signature Changes",
        "method_signature_changes",
        knowledge.method_signature_changes,
        lambda r: f"`{r.model}.{r.method}()`: +params={r.params_added} -params={r.params_removed}",
    )
    _add_section(
        "View Changes",
        "view_changes",
        knowledge.view_changes,
        lambda r: f"[{r.type}] {r.old} → {r.new}" if r.old else f"[{r.type}] {r.element}: {r.attribute}",
    )
    _add_section(
        "View Arch Changes",
        "view_arch_changes",
        knowledge.view_arch_changes,
        lambda r: f"[{r.change_type}] `{r.xml_id}`: {r.description}",
    )
    _add_section(
        "Controller Changes",
        "controller_changes",
        knowledge.controller_changes,
        lambda r: f"`{r.controller}.{r.method}`",
    )
    _add_section(
        "JS/OWL Changes",
        "js_changes",
        knowledge.js_changes,
        lambda r: f"[{r.type}] {r.old} → {r.new}" if r.old else f"[{r.type}] {r.module}",
    )

    if not sections:
        lines.append("No known changes found" + (f" for model `{model}`" if model else "") + ".")
        return "\n".join(lines)

    for name, items in sections:
        lines.append(f"## {name} ({len(items)})")
        for item in _cap_list(items, 50):
            lines.append(f"- {item}")
        lines.append("")

    total = sum(len(items) for _, items in sections)
    lines.append(f"**Total: {total} known changes**")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Version conventions
# ---------------------------------------------------------------------------


def format_version_conventions(version: str, knowledge=None) -> str:
    """Format version-specific conventions."""
    lines = [f"# Conventions for Odoo {version}", ""]

    if knowledge is None:
        lines.append("No convention data available for this version.")
        return "\n".join(lines)

    # Extract deprecated patterns from the knowledge base
    if knowledge.view_changes:
        lines.append("## View Changes")
        for vc in knowledge.view_changes:
            if vc.old and vc.new:
                lines.append(f"- **{vc.type}**: `{vc.old}` → `{vc.new}`")
            elif vc.element:
                lines.append(f"- **{vc.type}**: `{vc.element}` — attribute `{vc.attribute}` removed")
        lines.append("")

    if knowledge.field_renames:
        lines.append("## Renamed Fields (use new names)")
        for fr in knowledge.field_renames[:30]:
            lines.append(f"- `{fr.model}.{fr.old}` → `{fr.new}`")
        lines.append("")

    if knowledge.method_renames:
        lines.append("## Renamed Methods (use new names)")
        for mr in knowledge.method_renames:
            lines.append(f"- `{mr.model}.{mr.old}()` → `{mr.new}()`")
        lines.append("")

    if knowledge.method_signature_changes:
        lines.append("## Changed Method Signatures")
        for msc in knowledge.method_signature_changes:
            parts = []
            if msc.params_added:
                parts.append(f"new params: {msc.params_added}")
            if msc.params_removed:
                parts.append(f"removed params: {msc.params_removed}")
            lines.append(f"- `{msc.model}.{msc.method}()`: {', '.join(parts)}")
        lines.append("")

    if knowledge.model_renames:
        lines.append("## Renamed Models")
        for mr in knowledge.model_renames:
            lines.append(f"- `{mr.old}` → `{mr.new}`")
        lines.append("")

    if knowledge.js_changes:
        lines.append("## JS/OWL Changes")
        for jc in knowledge.js_changes:
            if jc.type == "asset_bundle_move":
                lines.append(f"- **{jc.module}**: moved from `{jc.from_bundle}` to `{jc.to_bundle}`")
            elif jc.old and jc.new:
                lines.append(f"- [{jc.type}] `{jc.old}` → `{jc.new}`")
        lines.append("")

    if len(lines) <= 2:
        lines.append("No specific conventions extracted for this version transition.")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Business summary
# ---------------------------------------------------------------------------


def format_diff_summaries(
    model: str,
    from_version: str,
    to_version: str,
    changes: list[tuple[str, BusinessSummary | None, BusinessSummary | None]],
) -> str:
    """Format business logic diff summaries as concise markdown.

    Args:
        model: Model technical name.
        from_version: Source version.
        to_version: Target version.
        changes: List of (element_key, old_summary, new_summary) tuples.
    """
    lines = [
        f"# Business Logic Changes: `{model}`",
        f"**{from_version} -> {to_version}**",
        "",
    ]

    if not changes:
        lines.append("No business logic changes detected.")
        return "\n".join(lines)

    for key, old_sum, new_sum in changes:
        lines.append(f"## `{key}`")
        if old_sum is None and new_sum is not None:
            lines.append(f"**Added** in {to_version}: {new_sum.goal}")
        elif old_sum is not None and new_sum is None:
            lines.append(f"**Removed** in {to_version}: {old_sum.goal}")
        elif old_sum is not None and new_sum is not None:
            lines.append(f"**Before** ({from_version}): {old_sum.goal}")
            lines.append(f"**After** ({to_version}): {new_sum.goal}")
        lines.append("")

    return "\n".join(lines)


def format_snapshot_health(
    version: str,
    cache_file: Path | None,
    format_version: int | None,
    file_age_days: float | None,
    file_size_mb: float | None,
    model_count: int,
    total_fields: int,
    view_count: int,
    controller_count: int,
    data_record_count: int,
    module_count: int,
    empty_models: list[str],
    top_models: list[tuple[str, int]],
    empty_arch_views: int,
    orphaned_inherits: int,
    source_available: bool,
    source_path: str,
) -> str:
    """Format a snapshot health report as markdown."""
    lines = [f"# Snapshot Health: {version}", ""]

    # Cache file section
    lines.append("## Cache File")
    if cache_file is None:
        lines.append("**No cache file found.** Snapshot has not been built yet.")
    else:
        lines.append(f"- **Path:** `{cache_file}`")
        if format_version is None or format_version == 1:
            lines.append("- **Format version:** v1 (legacy)")
        else:
            lines.append(f"- **Format version:** v{format_version}")
        if file_age_days is not None:
            lines.append(f"- **Age:** {file_age_days:.1f} days")
        if file_size_mb is not None:
            lines.append(f"- **Size:** {file_size_mb:.1f} MB")
    lines.append("")

    # Counts table
    lines.append("## Data Counts")
    lines.append("| Metric | Count |")
    lines.append("|--------|-------|")
    lines.append(f"| Models | {model_count} |")
    lines.append(f"| Total fields | {total_fields} |")
    lines.append(f"| Views | {view_count} |")
    lines.append(f"| Controllers | {controller_count} |")
    lines.append(f"| Data records | {data_record_count} |")
    lines.append(f"| Modules | {module_count} |")
    lines.append("")

    # Health checks
    lines.append("## Health Checks")

    # Empty models
    if not empty_models:
        lines.append("- **Empty models:** All models have fields")
    else:
        lines.append(f"- **Empty models:** {len(empty_models)} models with 0 fields")
        shown = empty_models[:10]
        for m in shown:
            lines.append(f"  - `{m}`")
        if len(empty_models) > 10:
            lines.append(f"  - ... and {len(empty_models) - 10} more")

    # Empty arch views
    if empty_arch_views == 0:
        lines.append("- **Views with empty arch:** None")
    else:
        lines.append(f"- **Views with empty arch:** {empty_arch_views} views with empty arch")

    # Orphaned inherits
    if orphaned_inherits == 0:
        lines.append("- **Orphaned inherit views:** None")
    else:
        lines.append(f"- **Orphaned inherit views:** {orphaned_inherits} orphaned inherit views")
    lines.append("")

    # Top models
    if top_models:
        lines.append("## Top 5 Models by Field Count")
        lines.append("| Model | Fields |")
        lines.append("|-------|--------|")
        for name, count in top_models:
            lines.append(f"| `{name}` | {count} |")
        lines.append("")

    # Rebuild capability
    lines.append("## Rebuild Capability")
    if source_available:
        lines.append(f"- **Source available:** Yes (`{source_path}`)")
    else:
        if source_path:
            lines.append(f"- **Source available:** No (path `{source_path}` not found)")
        else:
            lines.append("- **Source available:** No (no source path configured)")
    lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Migration plan
# ---------------------------------------------------------------------------


def format_migration_plan(
    module_name: str,
    from_version: str,
    to_version: str,
    actions: list[dict],
) -> str:
    """Format migration action plan as markdown.

    Each action dict: severity, category, summary, locations (list[str]), action, script_hint
    """
    lines = [f"# Migration Plan: `{module_name}` ({from_version} → {to_version})", ""]

    by_severity: dict[str, list[dict]] = {"critical": [], "warning": [], "info": []}
    for a in actions:
        by_severity.setdefault(a.get("severity", "info"), []).append(a)

    idx = 0
    for sev, label in [
        ("critical", "Critical (will break on upgrade)"),
        ("warning", "Warning (may break)"),
        ("info", "Info (conventions)"),
    ]:
        items = by_severity.get(sev, [])
        if not items:
            continue
        lines.append(f"### {label}")
        lines.append("")
        for a in items:
            idx += 1
            lines.append(f"{idx}. **{a['category']}** — {a['summary']}")
            if a.get("locations"):
                for loc in a["locations"]:
                    lines.append(f"   - Found in: `{loc}`")
            lines.append(f"   - **Action:** {a['action']}")
            if a.get("script_hint") and a["script_hint"] != "none":
                lines.append(f"   - Migration script: {a['script_hint']}")
            lines.append("")

    if idx == 0:
        lines.append("No migration actions detected. The module appears compatible.")
        lines.append("")

    lines.append("---")
    lines.append(
        f"**Total: {idx} actions** ({len(by_severity.get('critical', []))} critical, "
        f"{len(by_severity.get('warning', []))} warning, {len(by_severity.get('info', []))} info)"
    )
    lines.append("")
    lines.append(
        "**Next steps:** Use `generate_migration_script` to create migration scripts, "
        "or `diff_model` to drill into specific model changes."
    )
    return "\n".join(lines)
