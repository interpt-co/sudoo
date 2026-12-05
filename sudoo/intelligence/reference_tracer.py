"""Reference-tracing rename detection.

Discovers renames by observing how stable reference sites (fields, methods, views
that exist in both versions) change their targets between versions. No name
similarity is used.

Core insight: If field sale.order.partner_id was Many2one to res.partner in v17,
and the same field still exists in v18 pointing to res.contact, that's evidence
of res.partner -> res.contact. Aggregate evidence from all reference sites.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sudoo.intelligence.model_registry import EnrichedModelRegistry


@dataclass
class ReferenceEvidence:
    """A single piece of evidence from a reference site."""

    site_type: str  # "comodel", "inherit", "inherits", "depends", "related", "self_ref", "view"
    site_key: str  # Identifies the specific reference site (e.g., "model.field", "method_name")
    old_target: str
    new_target: str


@dataclass
class ModelRenameCandidate:
    """A candidate model rename with supporting evidence."""

    old_model: str
    new_model: str
    evidence: list[ReferenceEvidence] = field(default_factory=list)
    vote_count: int = 0
    confidence: str = "none"  # "high", "medium", "none"


@dataclass
class FieldRenameEvidence:
    """Evidence for a field rename within a model."""

    model: str
    old_field: str
    new_field: str
    evidence: list[ReferenceEvidence] = field(default_factory=list)
    vote_count: int = 0
    confidence: str = "none"  # "high", "medium", "none"


def _extract_field_names_from_arch(arch: str) -> set[str]:
    """Extract field names from XML view arch via regex.

    Matches patterns like <field name="xxx"/> or <field name="xxx" ...>.
    """
    return set(re.findall(r'<field\s+name=["\']([^"\']+)["\']', arch))


def _split_model_field_key(key: str) -> tuple[str, str]:
    """Split a 'model.name.field_name' key into (model_name, field_name).

    Splits on the last dot, since model names contain dots but field names don't.
    """
    last_dot = key.rfind(".")
    if last_dot < 0:
        return ("", key)
    return (key[:last_dot], key[last_dot + 1 :])


class ReferenceTracer:
    """Trace renames by analyzing how stable reference sites change targets."""

    def __init__(
        self,
        from_registry: EnrichedModelRegistry,
        to_registry: EnrichedModelRegistry,
    ) -> None:
        self._from = from_registry
        self._to = to_registry

        # Build model reference indexes
        self._from_model_refs = self._build_model_reference_index(from_registry)
        self._to_model_refs = self._build_model_reference_index(to_registry)

    def _build_model_reference_index(self, registry: EnrichedModelRegistry) -> dict[str, list[tuple[str, str]]]:
        """Build index: model_name -> [(site_type, site_key), ...].

        Indexes which reference sites point to each model.
        """
        index: dict[str, list[tuple[str, str]]] = {}

        for model_name, reg_model in registry.models.items():
            # comodel_name references on relational fields
            for field_name, field_def in reg_model.fields.items():
                if field_def.comodel_name:
                    index.setdefault(field_def.comodel_name, []).append(("comodel", f"{model_name}.{field_name}"))

            # _inherit references
            for inherited in reg_model.inherit_chain:
                if inherited != model_name:  # Skip self-inherit
                    index.setdefault(inherited, []).append(("inherit", f"{model_name}._inherit"))

            # _inherits references
            for inherits_model in reg_model.inherits_map:
                index.setdefault(inherits_model, []).append(("inherits", f"{model_name}._inherits"))

        return index

    def trace_model_renames(self) -> list[ModelRenameCandidate]:
        """Trace model renames by analyzing stable reference site changes.

        For each removed model, find all reference sites pointing to it in old version.
        Filter to stable sites (exist in both versions). Check what those same sites
        point to in the new version. Aggregate votes.
        """
        from_names = set(self._from.models.keys())
        to_names = set(self._to.models.keys())

        removed = from_names - to_names
        added = to_names - from_names

        if not removed or not added:
            return []

        # Collect evidence: (old_model, new_model) -> [evidence]
        evidence_map: dict[tuple[str, str], list[ReferenceEvidence]] = {}

        for old_model in removed:
            old_refs = self._from_model_refs.get(old_model, [])

            for site_type, site_key in old_refs:
                # Check if this site is stable (exists in both versions)
                new_target = self._find_new_target_for_site(site_type, site_key)
                if new_target is None:
                    continue  # Site doesn't exist in new version

                if new_target == old_model:
                    continue  # Site still points to same model (shouldn't happen for removed)

                if new_target not in added:
                    continue  # New target isn't a newly added model

                key = (old_model, new_target)
                ev = ReferenceEvidence(
                    site_type=site_type,
                    site_key=site_key,
                    old_target=old_model,
                    new_target=new_target,
                )
                evidence_map.setdefault(key, []).append(ev)

        # Build candidates and classify confidence
        candidates: list[ModelRenameCandidate] = []
        for (old_model, new_model), evidence in evidence_map.items():
            vote_count = len(evidence)
            if vote_count >= 2:
                confidence = "high"
            elif vote_count == 1:
                confidence = "medium"
            else:
                confidence = "none"

            candidates.append(
                ModelRenameCandidate(
                    old_model=old_model,
                    new_model=new_model,
                    evidence=evidence,
                    vote_count=vote_count,
                    confidence=confidence,
                )
            )

        # Greedy 1:1 matching by vote count (highest first)
        candidates.sort(key=lambda c: -c.vote_count)
        matched_old: set[str] = set()
        matched_new: set[str] = set()
        result: list[ModelRenameCandidate] = []

        for candidate in candidates:
            if candidate.old_model in matched_old or candidate.new_model in matched_new:
                continue
            if candidate.confidence == "none":
                continue
            result.append(candidate)
            matched_old.add(candidate.old_model)
            matched_new.add(candidate.new_model)

        return result

    def _find_new_target_for_site(self, site_type: str, site_key: str) -> str | None:
        """Find what a reference site points to in the new version.

        Returns the target model name, or None if the site doesn't exist in new version.
        """
        if site_type == "comodel":
            model_name, field_name = _split_model_field_key(site_key)
            new_model = self._to.get_model(model_name)
            if not new_model or field_name not in new_model.fields:
                return None
            return new_model.fields[field_name].comodel_name or None

        elif site_type == "inherit":
            model_name = site_key.replace("._inherit", "")
            new_model = self._to.get_model(model_name)
            if not new_model:
                return None
            # Find what this model inherits in new version that differs
            for inherited in new_model.inherit_chain:
                if inherited != model_name:
                    return inherited
            return None

        elif site_type == "inherits":
            model_name = site_key.replace("._inherits", "")
            new_model = self._to.get_model(model_name)
            if not new_model:
                return None
            for inherits_model in new_model.inherits_map:
                return inherits_model  # Return first inherits target
            return None

        return None

    def trace_field_renames(
        self,
        model_name: str,
        removed_fields: set[str],
        added_fields: set[str],
    ) -> dict[str, FieldRenameEvidence]:
        """Trace field renames by analyzing stable reference site changes.

        For each removed field, find stable reference sites that pointed to it
        and now point to an added field. Only record evidence when exactly 1
        departed and 1 arrived at a reference site (conservative).

        Returns dict mapping old_field -> FieldRenameEvidence.
        """
        if not removed_fields or not added_fields:
            return {}

        # Collect evidence from multiple site types
        evidence_map: dict[tuple[str, str], list[ReferenceEvidence]] = {}

        # 1. @api.depends changes in stable methods
        self._trace_depends_evidence(model_name, removed_fields, added_fields, evidence_map)

        # 2. related= path changes in stable fields
        self._trace_related_evidence(model_name, removed_fields, added_fields, evidence_map)

        # 3. self.xxx changes in stable methods
        self._trace_self_ref_evidence(model_name, removed_fields, added_fields, evidence_map)

        # 4. View arch field reference changes
        self._trace_view_evidence(model_name, removed_fields, added_fields, evidence_map)

        # Build results
        result: dict[str, FieldRenameEvidence] = {}
        for (old_field, new_field), evidence in evidence_map.items():
            vote_count = len(evidence)
            if vote_count >= 2:
                confidence = "high"
            elif vote_count == 1:
                confidence = "medium"
            else:
                confidence = "none"

            result[old_field] = FieldRenameEvidence(
                model=model_name,
                old_field=old_field,
                new_field=new_field,
                evidence=evidence,
                vote_count=vote_count,
                confidence=confidence,
            )

        # Greedy 1:1 matching — if multiple old fields map to same new, keep highest vote
        matched_new: set[str] = set()
        sorted_entries = sorted(result.items(), key=lambda x: -x[1].vote_count)
        final: dict[str, FieldRenameEvidence] = {}
        for old_field, ev in sorted_entries:
            if ev.new_field in matched_new:
                continue
            final[old_field] = ev
            matched_new.add(ev.new_field)

        return final

    def _trace_depends_evidence(
        self,
        model_name: str,
        removed_fields: set[str],
        added_fields: set[str],
        evidence_map: dict[tuple[str, str], list[ReferenceEvidence]],
    ) -> None:
        """Find @api.depends changes in stable methods."""
        from sudoo.intelligence.model_registry import EnrichedRegisteredModel

        old_model = self._from.get_model(model_name)
        new_model = self._to.get_model(model_name)
        if not old_model or not new_model:
            return
        if not isinstance(old_model, EnrichedRegisteredModel) or not isinstance(new_model, EnrichedRegisteredModel):
            return

        # Find stable methods (exist in both versions)
        stable_methods = set(old_model.method_defs.keys()) & set(new_model.method_defs.keys())

        for method_name in stable_methods:
            old_mdef = old_model.method_defs[method_name]
            new_mdef = new_model.method_defs[method_name]

            old_deps = set(old_mdef.decorator_args.get("depends", []))
            new_deps = set(new_mdef.decorator_args.get("depends", []))

            departed = old_deps & removed_fields - new_deps
            arrived = new_deps & added_fields - old_deps

            if len(departed) == 1 and len(arrived) == 1:
                old_f = departed.pop()
                new_f = arrived.pop()
                key = (old_f, new_f)
                evidence_map.setdefault(key, []).append(
                    ReferenceEvidence(
                        site_type="depends",
                        site_key=f"{model_name}.{method_name}",
                        old_target=old_f,
                        new_target=new_f,
                    )
                )

    def _trace_related_evidence(
        self,
        model_name: str,
        removed_fields: set[str],
        added_fields: set[str],
        evidence_map: dict[tuple[str, str], list[ReferenceEvidence]],
    ) -> None:
        """Find related= path changes in stable fields."""
        old_model = self._from.get_model(model_name)
        new_model = self._to.get_model(model_name)
        if not old_model or not new_model:
            return

        stable_fields = set(old_model.fields.keys()) & set(new_model.fields.keys())

        for field_name in stable_fields:
            old_related = old_model.fields[field_name].related
            new_related = new_model.fields[field_name].related
            if not old_related or not new_related:
                continue

            old_segments = set(old_related.split("."))
            new_segments = set(new_related.split("."))

            departed = old_segments & removed_fields - new_segments
            arrived = new_segments & added_fields - old_segments

            if len(departed) == 1 and len(arrived) == 1:
                old_f = departed.pop()
                new_f = arrived.pop()
                key = (old_f, new_f)
                evidence_map.setdefault(key, []).append(
                    ReferenceEvidence(
                        site_type="related",
                        site_key=f"{model_name}.{field_name}",
                        old_target=old_f,
                        new_target=new_f,
                    )
                )

    def _trace_self_ref_evidence(
        self,
        model_name: str,
        removed_fields: set[str],
        added_fields: set[str],
        evidence_map: dict[tuple[str, str], list[ReferenceEvidence]],
    ) -> None:
        """Find self.xxx reference changes in stable methods."""
        from sudoo.intelligence.model_registry import EnrichedRegisteredModel

        old_model = self._from.get_model(model_name)
        new_model = self._to.get_model(model_name)
        if not old_model or not new_model:
            return
        if not isinstance(old_model, EnrichedRegisteredModel) or not isinstance(new_model, EnrichedRegisteredModel):
            return

        stable_methods = set(old_model.method_defs.keys()) & set(new_model.method_defs.keys())

        for method_name in stable_methods:
            old_mdef = old_model.method_defs[method_name]
            new_mdef = new_model.method_defs[method_name]

            old_refs = set(old_mdef.self_field_refs)
            new_refs = set(new_mdef.self_field_refs)

            departed = old_refs & removed_fields - new_refs
            arrived = new_refs & added_fields - old_refs

            if len(departed) == 1 and len(arrived) == 1:
                old_f = departed.pop()
                new_f = arrived.pop()
                key = (old_f, new_f)
                evidence_map.setdefault(key, []).append(
                    ReferenceEvidence(
                        site_type="self_ref",
                        site_key=f"{model_name}.{method_name}",
                        old_target=old_f,
                        new_target=new_f,
                    )
                )

    def _trace_view_evidence(
        self,
        model_name: str,
        removed_fields: set[str],
        added_fields: set[str],
        evidence_map: dict[tuple[str, str], list[ReferenceEvidence]],
    ) -> None:
        """Find field reference changes in stable views (same xml_id)."""
        old_views = self._from.views_by_model.get(model_name, [])
        new_views = self._to.views_by_model.get(model_name, [])

        if not old_views or not new_views:
            return

        # Index new views by xml_id
        new_by_id: dict[str, object] = {}
        for v in new_views:
            if v.xml_id:
                new_by_id[v.xml_id] = v

        for old_view in old_views:
            if not old_view.xml_id or old_view.xml_id not in new_by_id:
                continue

            new_view = new_by_id[old_view.xml_id]

            old_fields = _extract_field_names_from_arch(old_view.arch)
            new_fields = _extract_field_names_from_arch(new_view.arch)

            departed = old_fields & removed_fields - new_fields
            arrived = new_fields & added_fields - old_fields

            if len(departed) == 1 and len(arrived) == 1:
                old_f = departed.pop()
                new_f = arrived.pop()
                key = (old_f, new_f)
                evidence_map.setdefault(key, []).append(
                    ReferenceEvidence(
                        site_type="view",
                        site_key=old_view.xml_id,
                        old_target=old_f,
                        new_target=new_f,
                    )
                )
