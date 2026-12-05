"""Semantic field fingerprinting and rename candidate scoring.

Replaces naive name-based rename detection with multi-dimensional behavioral
fingerprints that consider dependency graphs, compute logic, view participation,
selection keys, and more. Name similarity is deliberately low-weighted.

Confidence tiers:
    HIGH (>= 0.75): Auto-accept as rename
    MEDIUM (0.45 - 0.75): Send to LLM for adjudication
    LOW (< 0.45): Discard
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sudoo.intelligence.module_parser import FieldDef, ModelDef, ViewDef

# Confidence tier thresholds
HIGH_CONFIDENCE = 0.75
MEDIUM_CONFIDENCE = 0.45

# Scoring dimension weights (must sum to 1.0)
WEIGHTS = {
    "type": 0.20,
    "dependency": 0.25,
    "compute": 0.15,
    "view": 0.10,
    "selection": 0.10,
    "string": 0.10,
    "reference": 0.10,
}

# Maximum number of candidates per LLM batch
MAX_LLM_BATCH_SIZE = 15


@dataclass
class FieldContext:
    """Rich behavioral context for a field."""

    depends_on: list[str] = field(default_factory=list)
    depended_by: list[str] = field(default_factory=list)
    compute_body_refs: list[str] = field(default_factory=list)
    selection_keys: list[str] = field(default_factory=list)
    inverse_name: str = ""
    domain: str = ""
    view_refs: list[str] = field(default_factory=list)  # view types where this field appears
    compute_source: str = ""
    has_compute: bool = False
    store: bool | None = None


@dataclass
class FieldFingerprint:
    """A field definition enriched with behavioral context."""

    model_name: str
    field_name: str
    field_def: FieldDef
    context: FieldContext


@dataclass
class RenameCandidate:
    """A scored candidate pair for rename detection."""

    model: str
    old_field: str
    new_field: str
    old_fingerprint: FieldFingerprint
    new_fingerprint: FieldFingerprint
    scores: dict[str, float] = field(default_factory=dict)
    composite_score: float = 0.0
    confidence: str = "low"  # "high", "medium", "low"

    @property
    def is_high_confidence(self) -> bool:
        return self.confidence == "high"

    @property
    def is_medium_confidence(self) -> bool:
        return self.confidence == "medium"


class FingerprintBuilder:
    """Builds fingerprints from enriched model registry and view data."""

    def __init__(
        self,
        models: dict[str, ModelDef],
        views_by_model: dict[str, list[ViewDef]] | None = None,
    ):
        self._models = models
        self._views_by_model = views_by_model or {}

    def build(self, model_name: str, field_name: str) -> FieldFingerprint:
        """Build a fingerprint for a specific field."""
        model = self._models.get(model_name)
        if not model or field_name not in model.fields:
            raise ValueError(f"Field {model_name}.{field_name} not found")

        field_def = model.fields[field_name]
        context = self._build_context(model, field_name, field_def)
        return FieldFingerprint(
            model_name=model_name,
            field_name=field_name,
            field_def=field_def,
            context=context,
        )

    def _build_context(self, model: ModelDef, field_name: str, field_def: FieldDef) -> FieldContext:
        """Build the behavioral context for a field."""
        depends_on: list[str] = []
        depended_by: list[str] = []
        compute_body_refs: list[str] = []
        compute_source = ""
        has_compute = bool(field_def.compute)

        # Scan method_defs for dependency information
        for method_name, method_def in model.method_defs.items():
            # If this method is the compute method for this field
            if field_def.compute and method_name == field_def.compute.lstrip("_"):
                compute_body_refs = method_def.self_field_refs
                compute_source = method_def.source
            # If this field appears in a method's @api.depends
            if "depends" in method_def.decorator_args:
                dep_fields = method_def.decorator_args["depends"]
                if field_name in dep_fields:
                    # This field is depended upon by other fields computed by this method
                    depended_by.append(method_name)
                # Find what this field depends on (if this method computes it)
                if field_def.compute and method_name == field_def.compute.lstrip("_"):
                    depends_on = list(dep_fields)

        # Also try matching compute method by convention: _compute_<field_name>
        compute_method_name = f"_compute_{field_name}"
        if compute_method_name in model.method_defs:
            mdef = model.method_defs[compute_method_name]
            if not compute_body_refs:
                compute_body_refs = mdef.self_field_refs
            if not compute_source:
                compute_source = mdef.source
            if not depends_on and "depends" in mdef.decorator_args:
                depends_on = list(mdef.decorator_args["depends"])
            has_compute = True

        # View participation
        view_refs: list[str] = []
        for view_def in self._views_by_model.get(model.name, []):
            if field_name in view_def.arch:
                if view_def.view_type and view_def.view_type not in view_refs:
                    view_refs.append(view_def.view_type)

        return FieldContext(
            depends_on=depends_on,
            depended_by=depended_by,
            compute_body_refs=compute_body_refs,
            selection_keys=field_def.selection_keys,
            inverse_name=field_def.inverse_name,
            domain=field_def.domain,
            view_refs=view_refs,
            compute_source=compute_source,
            has_compute=has_compute,
            store=field_def.store,
        )


def score_candidate(
    old_fp: FieldFingerprint, new_fp: FieldFingerprint, reference_score: float = 0.5
) -> dict[str, float]:
    """Score a candidate rename pair across multiple dimensions.

    Args:
        reference_score: Score from reference tracing (1.0 = high evidence,
            0.7 = medium evidence, 0.0 = no evidence / anti-signal).
            Default 0.5 (neutral) for backwards compatibility.

    Returns a dict of dimension_name -> score (0.0 to 1.0).
    """
    scores: dict[str, float] = {}

    # 1. Type match (hard gate for comodel mismatch)
    scores["type"] = _score_type(old_fp, new_fp)

    # 2. Dependency graph overlap (Jaccard on @api.depends)
    scores["dependency"] = _score_dependency(old_fp, new_fp)

    # 3. Compute body refs overlap
    scores["compute"] = _score_compute(old_fp, new_fp)

    # 4. View participation overlap
    scores["view"] = _score_view(old_fp, new_fp)

    # 5. Selection key overlap
    scores["selection"] = _score_selection(old_fp, new_fp)

    # 6. String label similarity
    scores["string"] = _score_string(old_fp, new_fp)

    # 7. Reference tracing evidence (replaces name similarity)
    scores["reference"] = _score_reference(reference_score)

    return scores


def compute_composite_score(scores: dict[str, float]) -> float:
    """Compute weighted composite score from dimension scores."""
    total = 0.0
    for dim, weight in WEIGHTS.items():
        total += scores.get(dim, 0.0) * weight
    return total


def classify_confidence(composite_score: float) -> str:
    """Classify a composite score into a confidence tier."""
    if composite_score >= HIGH_CONFIDENCE:
        return "high"
    elif composite_score >= MEDIUM_CONFIDENCE:
        return "medium"
    return "low"


def _score_type(old_fp: FieldFingerprint, new_fp: FieldFingerprint) -> float:
    """Score type compatibility. Acts as a hard gate."""
    old_type = old_fp.field_def.field_type
    new_type = new_fp.field_def.field_type

    if old_type != new_type:
        return 0.0

    # For relational fields, comodel must match
    relational = {"Many2one", "One2many", "Many2many"}
    if old_type in relational:
        old_comodel = old_fp.field_def.comodel_name
        new_comodel = new_fp.field_def.comodel_name
        if old_comodel and new_comodel and old_comodel != new_comodel:
            return 0.1  # Different comodel — very unlikely rename
        if old_comodel and new_comodel and old_comodel == new_comodel:
            return 1.0  # Same type + same comodel
        return 0.5  # One or both comodels unknown

    return 1.0  # Same non-relational type


def _score_dependency(old_fp: FieldFingerprint, new_fp: FieldFingerprint) -> float:
    """Score @api.depends graph overlap via Jaccard similarity."""
    old_deps = set(old_fp.context.depends_on)
    new_deps = set(new_fp.context.depends_on)

    if not old_deps and not new_deps:
        # Neither has depends — neutral, not discriminating
        # Check depended_by as fallback
        old_by = set(old_fp.context.depended_by)
        new_by = set(new_fp.context.depended_by)
        if not old_by and not new_by:
            return 0.5  # Neutral
        return _jaccard(old_by, new_by)

    return _jaccard(old_deps, new_deps)


def _score_compute(old_fp: FieldFingerprint, new_fp: FieldFingerprint) -> float:
    """Score self.field_name refs overlap in compute method bodies."""
    old_refs = set(old_fp.context.compute_body_refs)
    new_refs = set(new_fp.context.compute_body_refs)

    if not old_refs and not new_refs:
        # Both non-computed — check has_compute alignment
        if old_fp.context.has_compute == new_fp.context.has_compute:
            return 0.5  # Neutral
        return 0.0  # One computed, other not

    if bool(old_refs) != bool(new_refs):
        return 0.1  # One has compute refs, other doesn't

    return _jaccard(old_refs, new_refs)


def _score_view(old_fp: FieldFingerprint, new_fp: FieldFingerprint) -> float:
    """Score view type participation overlap."""
    old_views = set(old_fp.context.view_refs)
    new_views = set(new_fp.context.view_refs)

    if not old_views and not new_views:
        return 0.5  # Neutral — neither appears in views

    return _jaccard(old_views, new_views)


def _score_selection(old_fp: FieldFingerprint, new_fp: FieldFingerprint) -> float:
    """Score selection key overlap for Selection fields."""
    old_keys = set(old_fp.context.selection_keys)
    new_keys = set(new_fp.context.selection_keys)

    if not old_keys and not new_keys:
        return 0.5  # Neutral — neither is Selection

    if bool(old_keys) != bool(new_keys):
        return 0.0  # One is Selection, other isn't

    return _jaccard(old_keys, new_keys)


def _score_string(old_fp: FieldFingerprint, new_fp: FieldFingerprint) -> float:
    """Score human-readable label similarity."""
    old_str = old_fp.field_def.string.lower().strip()
    new_str = new_fp.field_def.string.lower().strip()

    if not old_str or not new_str:
        return 0.5  # Neutral — missing labels

    if old_str == new_str:
        return 1.0

    # Token overlap on label words
    old_tokens = set(old_str.split())
    new_tokens = set(new_str.split())
    return _jaccard(old_tokens, new_tokens)


def _score_reference(reference_score: float) -> float:
    """Pass-through for reference tracing evidence score.

    0.0 means no evidence found (anti-signal: actively penalizes).
    0.5 means neutral (no tracing performed).
    0.7 means medium evidence (single reference site).
    1.0 means high evidence (multiple reference sites agree).
    """
    return max(0.0, min(1.0, reference_score))


def _jaccard(a: set, b: set) -> float:
    """Jaccard similarity between two sets."""
    if not a and not b:
        return 0.0
    intersection = a & b
    union = a | b
    return len(intersection) / len(union) if union else 0.0


def find_rename_candidates(
    model_name: str,
    removed_fields: dict[str, FieldFingerprint],
    added_fields: dict[str, FieldFingerprint],
    reference_scores: dict[str, float] | None = None,
) -> tuple[list[RenameCandidate], list[RenameCandidate], list[RenameCandidate]]:
    """Find rename candidates for a model, partitioned by confidence tier.

    Args:
        reference_scores: Optional dict mapping old_field_name -> reference score
            from the ReferenceTracer. Fields not in this dict get 0.0 (anti-signal
            when tracing was performed) or 0.5 (neutral when not).

    Returns (high_confidence, medium_confidence, low_confidence).
    Uses structural signature grouping for efficiency:
    only compares fields within the same (type, comodel, has_compute) group.
    """

    # Group fields by structural signature for efficient comparison
    def _signature(fp: FieldFingerprint) -> tuple[str, str, bool]:
        return (
            fp.field_def.field_type,
            fp.field_def.comodel_name,
            fp.context.has_compute,
        )

    # Build groups
    old_groups: dict[tuple, list[FieldFingerprint]] = {}
    for fp in removed_fields.values():
        sig = _signature(fp)
        old_groups.setdefault(sig, []).append(fp)

    new_groups: dict[tuple, list[FieldFingerprint]] = {}
    for fp in added_fields.values():
        sig = _signature(fp)
        new_groups.setdefault(sig, []).append(fp)

    # Score candidates within matching groups
    all_candidates: list[RenameCandidate] = []
    for sig, old_fps in old_groups.items():
        new_fps = new_groups.get(sig, [])
        if not new_fps:
            # Also try relaxed matching (ignore has_compute)
            relaxed_sig = (sig[0], sig[1], not sig[2])
            new_fps = new_groups.get(relaxed_sig, [])
            if not new_fps:
                continue

        for old_fp in old_fps:
            for new_fp in new_fps:
                # Hard gate: type mismatch
                if old_fp.field_def.field_type != new_fp.field_def.field_type:
                    continue

                # Determine reference score for this pair
                ref_score = reference_scores.get(old_fp.field_name, 0.0) if reference_scores is not None else 0.5

                scores = score_candidate(old_fp, new_fp, reference_score=ref_score)
                composite = compute_composite_score(scores)

                # Hard gate: if type score is 0 (different type), skip
                if scores["type"] == 0.0:
                    continue

                # Hard gate: if type score is 0.1 (different comodel), cap composite
                if scores["type"] <= 0.1:
                    composite = min(composite, 0.30)

                confidence = classify_confidence(composite)

                all_candidates.append(
                    RenameCandidate(
                        model=model_name,
                        old_field=old_fp.field_name,
                        new_field=new_fp.field_name,
                        old_fingerprint=old_fp,
                        new_fingerprint=new_fp,
                        scores=scores,
                        composite_score=composite,
                        confidence=confidence,
                    )
                )

    # Greedy 1:1 matching by score (highest first)
    all_candidates.sort(key=lambda c: -c.composite_score)
    matched_old: set[str] = set()
    matched_new: set[str] = set()
    high: list[RenameCandidate] = []
    medium: list[RenameCandidate] = []
    low: list[RenameCandidate] = []

    for candidate in all_candidates:
        if candidate.old_field in matched_old or candidate.new_field in matched_new:
            continue

        if candidate.confidence == "high":
            high.append(candidate)
            matched_old.add(candidate.old_field)
            matched_new.add(candidate.new_field)
        elif candidate.confidence == "medium":
            medium.append(candidate)
            matched_old.add(candidate.old_field)
            matched_new.add(candidate.new_field)
        else:
            low.append(candidate)
            # Don't reserve low-confidence matches for exclusion

    return high, medium, low


def batch_for_llm(
    candidates: list[RenameCandidate],
    max_batch_size: int = MAX_LLM_BATCH_SIZE,
) -> list[list[RenameCandidate]]:
    """Group medium-confidence candidates into batches for LLM adjudication.

    Groups by model, then splits into batches of max_batch_size.
    """
    by_model: dict[str, list[RenameCandidate]] = {}
    for c in candidates:
        by_model.setdefault(c.model, []).append(c)

    batches: list[list[RenameCandidate]] = []
    current_batch: list[RenameCandidate] = []

    for model_name in sorted(by_model.keys()):
        model_candidates = by_model[model_name]
        for candidate in model_candidates:
            current_batch.append(candidate)
            if len(current_batch) >= max_batch_size:
                batches.append(current_batch)
                current_batch = []

    if current_batch:
        batches.append(current_batch)

    return batches
