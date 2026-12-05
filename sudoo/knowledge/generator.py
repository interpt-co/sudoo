"""Generate knowledge base from Odoo source code.

Uses a three-phase pipeline:
  Phase 1 - ENRICH: AST extraction with enriched method/decorator context
  Phase 2 - MATCH: Multi-dimensional fingerprint scoring
  Phase 3 - ADJUDICATE: LLM for ambiguous (medium-confidence) cases
"""

from __future__ import annotations

import logging
from pathlib import Path

import yaml

from sudoo.config import get_config
from sudoo.exceptions import KnowledgeError
from sudoo.intelligence.fingerprint import (
    FieldFingerprint,
    FingerprintBuilder,
    RenameCandidate,
    batch_for_llm,
    find_rename_candidates,
)
from sudoo.intelligence.model_registry import EnrichedModelRegistry
from sudoo.intelligence.reference_tracer import ReferenceTracer
from sudoo.utils.terminal import info

logger = logging.getLogger(__name__)


class KnowledgeGenerator:
    """Generate knowledge base YAML files from Odoo source code.

    Uses a three-phase pipeline: enrich → fingerprint → LLM adjudicate.
    """

    def __init__(self, source_path: Path | None = None, use_llm: bool = True):
        if source_path is None:
            source_path = get_config().odoo_source_path
        self.source_path = source_path
        self.use_llm = use_llm

    def _get_version_path(self, version: str) -> Path:
        """Get the path to a specific Odoo version's source."""
        version_path = self.source_path / version
        if version_path.is_dir():
            return version_path

        major = version.split(".")[0]
        version_path = self.source_path / major
        if version_path.is_dir():
            return version_path

        raise KnowledgeError(f"Odoo source not found for version {version} at {self.source_path}")

    def generate(self, from_version: str, to_version: str) -> Path:
        """Generate a knowledge YAML file by comparing two versions."""
        # Phase 1: ENRICH — scan with enriched model/view extraction
        info(f"Scanning {from_version} source (enriched)...")
        from_path = self._get_version_path(from_version)
        from_registry = self._scan_enriched(from_path)

        info(f"Scanning {to_version} source (enriched)...")
        to_path = self._get_version_path(to_version)
        to_registry = self._scan_enriched(to_path)

        # Phase 2 & 3: MATCH + ADJUDICATE
        info("Comparing versions (semantic fingerprinting)...")
        knowledge = self._compare_enriched(from_version, to_version, from_registry, to_registry)

        # Write output
        config = get_config()
        output_dir = config.kb_path
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{from_version}_to_{to_version}.yaml"
        output_path.write_text(yaml.dump(knowledge, default_flow_style=False, sort_keys=False, allow_unicode=True))

        return output_path

    def _scan_enriched(self, base_path: Path) -> EnrichedModelRegistry:
        """Scan addons with enriched extraction (models + views + method defs)."""
        registry = EnrichedModelRegistry()

        if not base_path.is_dir():
            return registry

        addons_path = base_path / "addons"
        if not addons_path.is_dir():
            addons_path = base_path / "odoo" / "addons"
        if not addons_path.is_dir():
            return registry

        registry.scan_addons_path_enriched(addons_path)
        return registry

    def _compare_enriched(
        self,
        from_version: str,
        to_version: str,
        from_registry: EnrichedModelRegistry,
        to_registry: EnrichedModelRegistry,
    ) -> dict:
        """Compare two enriched registries using fingerprint-based matching."""
        knowledge: dict = {
            "version": {"from": from_version, "to": to_version},
            "field_renames": [],
            "field_removals": [],
            "model_renames": [],
            "method_renames": [],
        }

        from_model_names = set(from_registry.models.keys())
        to_model_names = set(to_registry.models.keys())

        # Create reference tracer for both model and field rename detection
        tracer = ReferenceTracer(from_registry, to_registry)

        # Model renames via reference tracing
        model_rename_candidates = tracer.trace_model_renames()
        medium_model_renames = []
        for mc in model_rename_candidates:
            if mc.confidence == "high":
                knowledge["model_renames"].append({"old": mc.old_model, "new": mc.new_model})
            elif mc.confidence == "medium":
                medium_model_renames.append(mc)

        # LLM adjudication for medium-confidence model renames
        if medium_model_renames and self.use_llm:
            info(f"Adjudicating {len(medium_model_renames)} ambiguous model renames with LLM...")
            llm_approved_models = self._adjudicate_model_renames_with_llm(medium_model_renames)
            for mc in llm_approved_models:
                knowledge["model_renames"].append(
                    {
                        "old": mc.old_model,
                        "new": mc.new_model,
                        "note": "llm-adjudicated",
                    }
                )
        elif medium_model_renames:
            # No LLM available — include medium confidence with note
            for mc in medium_model_renames:
                knowledge["model_renames"].append(
                    {
                        "old": mc.old_model,
                        "new": mc.new_model,
                        "note": "medium-confidence",
                    }
                )

        # Field renames via fingerprinting + reference tracing
        common_models = from_model_names & to_model_names
        all_medium_candidates: list[RenameCandidate] = []

        for model_name in sorted(common_models):
            from_model = from_registry.get_model(model_name)
            to_model = to_registry.get_model(model_name)
            if not from_model or not to_model:
                continue

            from_field_names = set(from_model.fields.keys())
            to_field_names = set(to_model.fields.keys())

            removed_field_names = from_field_names - to_field_names
            added_field_names = to_field_names - from_field_names

            if not removed_field_names or not added_field_names:
                # No candidates for rename — only removals
                for field_name in sorted(removed_field_names):
                    if not field_name.startswith("_"):
                        knowledge["field_removals"].append({"model": model_name, "field": field_name})

                # Still check method renames
                self._detect_method_renames(model_name, from_model.methods, to_model.methods, knowledge)
                continue

            # Reference tracing for field renames
            field_evidence = tracer.trace_field_renames(model_name, removed_field_names, added_field_names)

            # Build reference_scores dict for fingerprinting
            # Fields with evidence get high/medium scores; fields without get 0.0 (anti-signal)
            reference_scores: dict[str, float] = {}
            for old_field in removed_field_names:
                if old_field in field_evidence:
                    ev = field_evidence[old_field]
                    reference_scores[old_field] = 1.0 if ev.confidence == "high" else 0.7
                else:
                    reference_scores[old_field] = 0.0  # No evidence = anti-signal

            # Build fingerprints for removed and added fields
            from_model_def = from_registry.get_model_def(model_name)
            to_model_def = to_registry.get_model_def(model_name)
            if not from_model_def or not to_model_def:
                continue

            from_builder = FingerprintBuilder({model_name: from_model_def}, from_registry.views_by_model)
            to_builder = FingerprintBuilder({model_name: to_model_def}, to_registry.views_by_model)

            removed_fps: dict[str, FieldFingerprint] = {}
            for fname in removed_field_names:
                try:
                    removed_fps[fname] = from_builder.build(model_name, fname)
                except ValueError:
                    continue

            added_fps: dict[str, FieldFingerprint] = {}
            for fname in added_field_names:
                try:
                    added_fps[fname] = to_builder.build(model_name, fname)
                except ValueError:
                    continue

            # Phase 2: Structural matching with reference scores
            high, medium, low = find_rename_candidates(
                model_name, removed_fps, added_fps, reference_scores=reference_scores
            )

            # Auto-accept high confidence renames
            matched_old: set[str] = set()
            matched_new: set[str] = set()
            for candidate in high:
                rename_entry: dict = {
                    "model": model_name,
                    "old": candidate.old_field,
                    "new": candidate.new_field,
                }
                rename_entry["confidence"] = round(candidate.composite_score, 2)
                knowledge["field_renames"].append(rename_entry)
                matched_old.add(candidate.old_field)
                matched_new.add(candidate.new_field)

            # Collect medium for LLM adjudication
            all_medium_candidates.extend(medium)

            # Remaining removals
            for field_name in sorted(removed_field_names - matched_old):
                if not field_name.startswith("_"):
                    knowledge["field_removals"].append({"model": model_name, "field": field_name})

            # Method renames
            self._detect_method_renames(model_name, from_model.methods, to_model.methods, knowledge)

        # Phase 3: LLM adjudication for medium-confidence field candidates
        if all_medium_candidates and self.use_llm:
            info(f"Adjudicating {len(all_medium_candidates)} ambiguous field renames with LLM...")
            llm_approved = self._adjudicate_with_llm(all_medium_candidates)
            for candidate in llm_approved:
                rename_entry = {
                    "model": candidate.model,
                    "old": candidate.old_field,
                    "new": candidate.new_field,
                    "confidence": round(candidate.composite_score, 2),
                    "note": "llm-adjudicated",
                }
                knowledge["field_renames"].append(rename_entry)
                # Remove from field_removals if it was added there
                knowledge["field_removals"] = [
                    r
                    for r in knowledge["field_removals"]
                    if not (r["model"] == candidate.model and r["field"] == candidate.old_field)
                ]

        # Clean up empty lists
        return {k: v for k, v in knowledge.items() if v}

    def _detect_method_renames(
        self,
        model_name: str,
        from_methods: set[str] | list[str],
        to_methods: set[str] | list[str],
        knowledge: dict,
    ) -> None:
        """Detect method renames using name similarity."""
        from_set = set(from_methods)
        to_set = set(to_methods)
        removed = from_set - to_set
        added = to_set - from_set

        for old_method in sorted(removed):
            if old_method.startswith("_"):
                for new_method in sorted(added):
                    if _similar_names(old_method, new_method):
                        knowledge["method_renames"].append({"model": model_name, "old": old_method, "new": new_method})
                        break

    def _adjudicate_model_renames_with_llm(self, candidates: list) -> list:
        """Send medium-confidence model rename candidates to LLM for adjudication."""
        try:
            from sudoo.services.llm import LLMService

            llm = LLMService()
        except Exception as e:
            logger.warning("LLM not available for model rename adjudication: %s", e)
            return []

        try:
            results = llm.analyze_model_rename_candidates(candidates)
            approved = []
            verdict_map = {(r.get("old", ""), r.get("new", "")): r for r in results}
            for candidate in candidates:
                key = (candidate.old_model, candidate.new_model)
                result = verdict_map.get(key, {})
                if result.get("verdict") == "rename":
                    approved.append(candidate)
            return approved
        except Exception as e:
            logger.warning("LLM model rename adjudication failed: %s", e)
            return []

    def _adjudicate_with_llm(self, candidates: list[RenameCandidate]) -> list[RenameCandidate]:
        """Send medium-confidence candidates to LLM for adjudication."""
        try:
            from sudoo.services.llm import LLMService

            llm = LLMService()
        except Exception as e:
            logger.warning("LLM not available for adjudication: %s", e)
            return []

        approved: list[RenameCandidate] = []
        batches = batch_for_llm(candidates)

        for batch in batches:
            try:
                results = llm.analyze_rename_candidates(batch)
                # Map results back to candidates
                verdict_map = {(r.get("old", ""), r.get("new", "")): r for r in results}
                for candidate in batch:
                    key = (candidate.old_field, candidate.new_field)
                    result = verdict_map.get(key, {})
                    if result.get("verdict") == "rename":
                        approved.append(candidate)
            except Exception as e:
                logger.warning("LLM adjudication failed for batch: %s", e)

        return approved


def _similar_names(name1: str, name2: str) -> bool:
    """Check if two names are similar enough to be a rename.

    Uses token-based (split on '_') Jaccard similarity with a high threshold,
    plus Levenshtein ratio as a secondary check. This avoids false positives
    like 'private_country_id' matching 'current_version_id'.
    """
    if name1 == name2:
        return True

    tokens1 = set(name1.lower().split("_"))
    tokens2 = set(name2.lower().split("_"))

    noise = {"id", "ids", ""}
    meaningful1 = tokens1 - noise
    meaningful2 = tokens2 - noise

    if not meaningful1 or not meaningful2:
        meaningful1 = tokens1 - {""}
        meaningful2 = tokens2 - {""}

    if not meaningful1 or not meaningful2:
        return False

    intersection = meaningful1 & meaningful2
    union = meaningful1 | meaningful2
    jaccard = len(intersection) / len(union) if union else 0

    if jaccard >= 0.5:
        return True

    ratio = _levenshtein_ratio(name1.lower(), name2.lower())
    return ratio >= 0.75


def _levenshtein_ratio(s1: str, s2: str) -> float:
    """Compute normalized Levenshtein similarity ratio (0.0 to 1.0)."""
    if not s1 and not s2:
        return 1.0
    max_len = max(len(s1), len(s2))
    if max_len == 0:
        return 1.0

    rows = len(s1) + 1
    cols = len(s2) + 1
    prev = list(range(cols))

    for i in range(1, rows):
        curr = [i] + [0] * (cols - 1)
        for j in range(1, cols):
            cost = 0 if s1[i - 1] == s2[j - 1] else 1
            curr[j] = min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost)
        prev = curr

    distance = prev[-1]
    return 1.0 - (distance / max_len)
