"""Tests for semantic field fingerprinting and rename candidate scoring."""

import pytest

from sudoo.intelligence.fingerprint import (
    HIGH_CONFIDENCE,
    MEDIUM_CONFIDENCE,
    FieldContext,
    FieldFingerprint,
    FingerprintBuilder,
    RenameCandidate,
    batch_for_llm,
    classify_confidence,
    compute_composite_score,
    find_rename_candidates,
    score_candidate,
)
from sudoo.intelligence.module_parser import FieldDef, MethodDef, ModelDef


def _make_fp(
    model: str = "test.model",
    name: str = "test_field",
    field_type: str = "Char",
    comodel: str = "",
    string: str = "",
    depends_on: list[str] | None = None,
    depended_by: list[str] | None = None,
    compute_body_refs: list[str] | None = None,
    selection_keys: list[str] | None = None,
    view_refs: list[str] | None = None,
    compute_source: str = "",
    has_compute: bool = False,
    store: bool | None = None,
) -> FieldFingerprint:
    """Helper to create a FieldFingerprint for testing."""
    field_def = FieldDef(
        name=name,
        field_type=field_type,
        comodel_name=comodel,
        string=string,
        selection_keys=selection_keys or [],
    )
    context = FieldContext(
        depends_on=depends_on or [],
        depended_by=depended_by or [],
        compute_body_refs=compute_body_refs or [],
        selection_keys=selection_keys or [],
        view_refs=view_refs or [],
        compute_source=compute_source,
        has_compute=has_compute,
        store=store,
    )
    return FieldFingerprint(
        model_name=model,
        field_name=name,
        field_def=field_def,
        context=context,
    )


class TestTypeScoring:
    """Test the type dimension scoring."""

    def test_same_type(self):
        old = _make_fp(name="amount", field_type="Float")
        new = _make_fp(name="total", field_type="Float")
        scores = score_candidate(old, new)
        assert scores["type"] == 1.0

    def test_different_type(self):
        old = _make_fp(name="amount", field_type="Float")
        new = _make_fp(name="total", field_type="Char")
        scores = score_candidate(old, new)
        assert scores["type"] == 0.0

    def test_same_relational_same_comodel(self):
        old = _make_fp(name="partner_id", field_type="Many2one", comodel="res.partner")
        new = _make_fp(name="contact_id", field_type="Many2one", comodel="res.partner")
        scores = score_candidate(old, new)
        assert scores["type"] == 1.0

    def test_same_relational_different_comodel(self):
        old = _make_fp(name="partner_id", field_type="Many2one", comodel="res.partner")
        new = _make_fp(name="company_id", field_type="Many2one", comodel="res.company")
        scores = score_candidate(old, new)
        assert scores["type"] == 0.1


class TestDependencyScoring:
    """Test the dependency dimension scoring."""

    def test_same_depends(self):
        old = _make_fp(name="total", depends_on=["quantity", "price_unit"])
        new = _make_fp(name="amount_total", depends_on=["quantity", "price_unit"])
        scores = score_candidate(old, new)
        assert scores["dependency"] == 1.0

    def test_overlapping_depends(self):
        old = _make_fp(name="total", depends_on=["quantity", "price_unit", "discount"])
        new = _make_fp(name="amount_total", depends_on=["quantity", "price_unit"])
        scores = score_candidate(old, new)
        assert 0.5 < scores["dependency"] < 1.0

    def test_no_depends(self):
        old = _make_fp(name="name")
        new = _make_fp(name="display_name")
        scores = score_candidate(old, new)
        assert scores["dependency"] == 0.5  # Neutral

    def test_completely_different_depends(self):
        old = _make_fp(name="total", depends_on=["quantity", "price_unit"])
        new = _make_fp(name="amount", depends_on=["date_order", "partner_id"])
        scores = score_candidate(old, new)
        assert scores["dependency"] == 0.0


class TestComputeScoring:
    """Test the compute dimension scoring."""

    def test_same_compute_refs(self):
        old = _make_fp(name="total", compute_body_refs=["quantity", "price_unit"], has_compute=True)
        new = _make_fp(name="amount", compute_body_refs=["quantity", "price_unit"], has_compute=True)
        scores = score_candidate(old, new)
        assert scores["compute"] == 1.0

    def test_no_compute(self):
        old = _make_fp(name="name")
        new = _make_fp(name="display_name")
        scores = score_candidate(old, new)
        assert scores["compute"] == 0.5  # Neutral

    def test_one_computed_one_not(self):
        old = _make_fp(name="total", has_compute=True)
        new = _make_fp(name="amount", has_compute=False)
        scores = score_candidate(old, new)
        assert scores["compute"] == 0.0


class TestViewScoring:
    def test_same_views(self):
        old = _make_fp(name="name", view_refs=["form", "list"])
        new = _make_fp(name="display_name", view_refs=["form", "list"])
        scores = score_candidate(old, new)
        assert scores["view"] == 1.0

    def test_no_views(self):
        old = _make_fp(name="name")
        new = _make_fp(name="display_name")
        scores = score_candidate(old, new)
        assert scores["view"] == 0.5  # Neutral


class TestSelectionScoring:
    def test_same_selection_keys(self):
        old = _make_fp(name="state", field_type="Selection", selection_keys=["draft", "done"])
        new = _make_fp(name="status", field_type="Selection", selection_keys=["draft", "done"])
        scores = score_candidate(old, new)
        assert scores["selection"] == 1.0

    def test_different_selection_keys(self):
        old = _make_fp(name="state", field_type="Selection", selection_keys=["draft", "done"])
        new = _make_fp(name="priority", field_type="Selection", selection_keys=["low", "high"])
        scores = score_candidate(old, new)
        assert scores["selection"] == 0.0


class TestStringScoring:
    def test_same_label(self):
        old = _make_fp(name="partner_id", string="Customer")
        new = _make_fp(name="contact_id", string="Customer")
        scores = score_candidate(old, new)
        assert scores["string"] == 1.0

    def test_no_labels(self):
        old = _make_fp(name="partner_id")
        new = _make_fp(name="contact_id")
        scores = score_candidate(old, new)
        assert scores["string"] == 0.5  # Neutral


class TestReferenceScoring:
    def test_high_reference_score(self):
        old = _make_fp(name="tax_id")
        new = _make_fp(name="tax_ids")
        scores = score_candidate(old, new, reference_score=1.0)
        assert scores["reference"] == 1.0

    def test_no_reference_evidence(self):
        old = _make_fp(name="private_country_id")
        new = _make_fp(name="current_version_id")
        scores = score_candidate(old, new, reference_score=0.0)
        assert scores["reference"] == 0.0

    def test_medium_reference_score(self):
        old = _make_fp(name="old_field")
        new = _make_fp(name="new_field")
        scores = score_candidate(old, new, reference_score=0.7)
        assert scores["reference"] == 0.7

    def test_default_neutral_reference(self):
        old = _make_fp(name="field_a")
        new = _make_fp(name="field_b")
        scores = score_candidate(old, new)
        assert scores["reference"] == 0.5  # Default neutral


class TestCompositeScore:
    def test_all_high(self):
        scores = dict.fromkeys(["type", "dependency", "compute", "view", "selection", "string", "reference"], 1.0)
        assert compute_composite_score(scores) == pytest.approx(1.0)

    def test_all_zero(self):
        scores = dict.fromkeys(["type", "dependency", "compute", "view", "selection", "string", "reference"], 0.0)
        assert compute_composite_score(scores) == 0.0


class TestConfidenceClassification:
    def test_high(self):
        assert classify_confidence(0.85) == "high"
        assert classify_confidence(0.75) == "high"

    def test_medium(self):
        assert classify_confidence(0.60) == "medium"
        assert classify_confidence(0.45) == "medium"

    def test_low(self):
        assert classify_confidence(0.30) == "low"
        assert classify_confidence(0.0) == "low"


class TestFalsePositivePrevention:
    """Test that the original failure case is prevented."""

    def test_private_country_id_vs_current_version_id(self):
        """These are unrelated fields that should NOT be detected as a rename."""
        old = _make_fp(
            name="private_country_id",
            field_type="Many2one",
            comodel="res.country",
            depends_on=["address_home_id"],
            view_refs=["form"],
        )
        new = _make_fp(
            name="current_version_id",
            field_type="Many2one",
            comodel="ir.module.module",  # Different comodel!
            depends_on=["module_id"],
            view_refs=["list"],
        )
        # No reference evidence (anti-signal)
        scores = score_candidate(old, new, reference_score=0.0)
        composite = compute_composite_score(scores)

        # Different comodel → type_score is 0.1
        assert scores["type"] == 0.1
        # Different depends → 0.0
        assert scores["dependency"] == 0.0
        # No reference evidence → 0.0
        assert scores["reference"] == 0.0
        # Composite should be well below threshold
        assert composite < MEDIUM_CONFIDENCE


class TestTaxIdRename:
    """Test that tax_id -> tax_ids is detected as a high-confidence rename."""

    def test_tax_id_to_tax_ids(self):
        old = _make_fp(
            name="tax_id",
            field_type="Many2many",
            comodel="account.tax",
            string="Taxes",
            depends_on=["product_id"],
            view_refs=["form", "list"],
        )
        new = _make_fp(
            name="tax_ids",
            field_type="Many2many",
            comodel="account.tax",
            string="Taxes",
            depends_on=["product_id"],
            view_refs=["form", "list"],
        )
        # With reference evidence (high confidence from reference tracing)
        scores = score_candidate(old, new, reference_score=1.0)
        composite = compute_composite_score(scores)

        assert scores["type"] == 1.0  # Same type + comodel
        assert scores["dependency"] == 1.0  # Same depends
        assert scores["string"] == 1.0  # Same label
        assert scores["view"] == 1.0  # Same view participation
        assert scores["reference"] == 1.0  # Reference tracing evidence
        assert composite >= HIGH_CONFIDENCE


class TestFindRenameCandidates:
    """Test the candidate generation and 1:1 matching."""

    def test_basic_candidate_generation(self):
        removed = {
            "tax_id": _make_fp(name="tax_id", field_type="Many2many", comodel="account.tax"),
            "obsolete_field": _make_fp(name="obsolete_field", field_type="Char"),
        }
        added = {
            "tax_ids": _make_fp(name="tax_ids", field_type="Many2many", comodel="account.tax"),
            "new_feature": _make_fp(name="new_feature", field_type="Boolean"),
        }

        high, medium, low = find_rename_candidates("test.model", removed, added)

        # tax_id -> tax_ids should be found (high or medium confidence)
        all_candidates = high + medium + low
        matching = [c for c in all_candidates if c.old_field == "tax_id" and c.new_field == "tax_ids"]
        assert len(matching) > 0

    def test_one_to_one_matching(self):
        """Each field should only be matched once."""
        removed = {
            "field_a": _make_fp(name="field_a", field_type="Char"),
            "field_b": _make_fp(name="field_b", field_type="Char"),
        }
        added = {
            "field_a_new": _make_fp(name="field_a_new", field_type="Char"),
        }

        high, medium, low = find_rename_candidates("test.model", removed, added)
        all_matched_new = set()
        for c in high + medium:
            assert c.new_field not in all_matched_new, "Same new field matched twice"
            all_matched_new.add(c.new_field)

    def test_type_mismatch_discarded(self):
        """Fields with different types should not be matched."""
        removed = {"amount": _make_fp(name="amount", field_type="Float")}
        added = {"amount_new": _make_fp(name="amount_new", field_type="Char")}

        high, medium, low = find_rename_candidates("test.model", removed, added)
        assert len(high) == 0
        assert len(medium) == 0


class TestBatchForLLM:
    def test_batching(self):
        candidates = []
        for i in range(25):
            c = RenameCandidate(
                model=f"model.{i // 10}",
                old_field=f"old_{i}",
                new_field=f"new_{i}",
                old_fingerprint=_make_fp(name=f"old_{i}"),
                new_fingerprint=_make_fp(name=f"new_{i}"),
                composite_score=0.60,
                confidence="medium",
            )
            candidates.append(c)

        batches = batch_for_llm(candidates, max_batch_size=15)
        assert len(batches) == 2
        assert len(batches[0]) == 15
        assert len(batches[1]) == 10

    def test_empty_candidates(self):
        batches = batch_for_llm([])
        assert batches == []

    def test_single_batch(self):
        candidates = [
            RenameCandidate(
                model="test.model",
                old_field="old",
                new_field="new",
                old_fingerprint=_make_fp(name="old"),
                new_fingerprint=_make_fp(name="new"),
                composite_score=0.60,
                confidence="medium",
            )
        ]
        batches = batch_for_llm(candidates)
        assert len(batches) == 1
        assert len(batches[0]) == 1


class TestFingerprintBuilder:
    """Test FingerprintBuilder with real ModelDef objects."""

    def test_build_simple_field(self):
        model = ModelDef(
            name="test.model",
            fields={
                "name": FieldDef(name="name", field_type="Char", string="Name"),
            },
        )
        builder = FingerprintBuilder({"test.model": model})
        fp = builder.build("test.model", "name")
        assert fp.field_name == "name"
        assert fp.field_def.field_type == "Char"
        assert fp.context.has_compute is False

    def test_build_computed_field(self):
        model = ModelDef(
            name="test.model",
            fields={
                "total": FieldDef(name="total", field_type="Float", compute="_compute_total"),
                "quantity": FieldDef(name="quantity", field_type="Float"),
                "price": FieldDef(name="price", field_type="Float"),
            },
            method_defs={
                "_compute_total": MethodDef(
                    name="_compute_total",
                    decorator_args={"depends": ["quantity", "price"]},
                    self_field_refs=["quantity", "price", "total"],
                    source="def _compute_total(self):\n    self.total = self.quantity * self.price",
                ),
            },
        )
        builder = FingerprintBuilder({"test.model": model})
        fp = builder.build("test.model", "total")

        assert fp.context.has_compute is True
        assert fp.context.depends_on == ["quantity", "price"]
        assert "quantity" in fp.context.compute_body_refs
        assert "price" in fp.context.compute_body_refs

    def test_build_nonexistent_field_raises(self):
        model = ModelDef(name="test.model", fields={})
        builder = FingerprintBuilder({"test.model": model})
        with pytest.raises(ValueError):
            builder.build("test.model", "nonexistent")
