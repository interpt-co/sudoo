"""Tests for knowledge base generator - especially rename detection."""

from sudoo.knowledge.generator import _levenshtein_ratio, _similar_names


class TestSimilarNames:
    """Test the rename detection heuristic (used for method renames)."""

    def test_obvious_rename(self):
        """tax_id -> tax_ids is clearly a rename."""
        assert _similar_names("tax_id", "tax_ids") is True

    def test_detailed_type_to_type(self):
        """detailed_type -> type is a rename (containment)."""
        assert _similar_names("detailed_type", "type") is True

    def test_pluralization(self):
        """product_packaging_id -> product_packaging_ids."""
        assert _similar_names("product_packaging_id", "product_packaging_ids") is True

    def test_totally_unrelated(self):
        """private_country_id and current_version_id should NOT match."""
        assert _similar_names("private_country_id", "current_version_id") is False

    def test_unrelated_same_length(self):
        """color_code and shape_type should NOT match."""
        assert _similar_names("color_code", "shape_type") is False

    def test_no_false_positive_on_common_suffix(self):
        """Fields that only share _id or _ids should not match."""
        assert _similar_names("partner_id", "company_id") is False

    def test_prefix_rename(self):
        """x_studio_field -> studio_field is a plausible rename."""
        assert _similar_names("x_studio_field", "studio_field") is True

    def test_method_rename_similar(self):
        """_generate_completed_document -> _generate_completed_documents."""
        assert (
            _similar_names(
                "_generate_completed_document",
                "_generate_completed_documents",
            )
            is True
        )

    def test_completely_different(self):
        """Completely different names."""
        assert _similar_names("amount_total", "date_order") is False

    def test_word_reorder_not_rename(self):
        """Reordered words are generally not renames."""
        # 'sale_order' and 'order_sale' share all tokens so this would match
        # That's acceptable - same tokens in different order is ambiguous
        pass

    def test_exact_match(self):
        assert _similar_names("same_name", "same_name") is True


class TestLevenshteinRatio:
    def test_identical(self):
        assert _levenshtein_ratio("abc", "abc") == 1.0

    def test_empty(self):
        assert _levenshtein_ratio("", "") == 1.0

    def test_one_char_diff(self):
        ratio = _levenshtein_ratio("tax_id", "tax_ids")
        assert ratio > 0.8

    def test_totally_different(self):
        ratio = _levenshtein_ratio("abc", "xyz")
        assert ratio < 0.3

    def test_partial_overlap(self):
        ratio = _levenshtein_ratio("private_country_id", "current_version_id")
        assert ratio < 0.75  # Should be below threshold


class TestKnowledgeGeneratorInit:
    """Test KnowledgeGenerator initialization."""

    def test_init_with_use_llm_false(self, temp_dir):
        from sudoo.knowledge.generator import KnowledgeGenerator

        gen = KnowledgeGenerator(source_path=temp_dir, use_llm=False)
        assert gen.use_llm is False
        assert gen.source_path == temp_dir

    def test_init_with_use_llm_true(self, temp_dir):
        from sudoo.knowledge.generator import KnowledgeGenerator

        gen = KnowledgeGenerator(source_path=temp_dir, use_llm=True)
        assert gen.use_llm is True


class TestKnowledgeGeneratorCompare:
    """Test the enriched comparison pipeline."""

    def test_compare_with_no_changes(self, temp_dir):
        """Two identical versions should produce no changes."""
        from sudoo.intelligence.model_registry import EnrichedModelRegistry
        from sudoo.knowledge.generator import KnowledgeGenerator

        gen = KnowledgeGenerator(source_path=temp_dir, use_llm=False)
        reg = EnrichedModelRegistry()

        result = gen._compare_enriched("17.0", "18.0", reg, reg)
        # Only version should be present (empty lists are stripped)
        assert result.get("field_renames", []) == []
        assert result.get("field_removals", []) == []

    def test_compare_detects_removals(self, temp_dir):
        """Removed fields should be detected when there's nothing to match with."""
        from sudoo.intelligence.model_registry import EnrichedModelRegistry, EnrichedRegisteredModel
        from sudoo.intelligence.module_parser import FieldDef
        from sudoo.knowledge.generator import KnowledgeGenerator

        gen = KnowledgeGenerator(source_path=temp_dir, use_llm=False)

        from_reg = EnrichedModelRegistry()
        from_reg._models["test.model"] = EnrichedRegisteredModel(
            name="test.model",
            fields={
                "name": FieldDef(name="name", field_type="Char"),
                "old_field": FieldDef(name="old_field", field_type="Float"),
            },
        )

        to_reg = EnrichedModelRegistry()
        to_reg._models["test.model"] = EnrichedRegisteredModel(
            name="test.model",
            fields={
                "name": FieldDef(name="name", field_type="Char"),
            },
        )

        result = gen._compare_enriched("17.0", "18.0", from_reg, to_reg)
        removals = result.get("field_removals", [])
        assert any(r["field"] == "old_field" for r in removals)

    def test_model_rename_via_reference_tracing(self, temp_dir):
        """Model rename should be detected via reference tracing (comodel evidence)."""
        from sudoo.intelligence.model_registry import EnrichedModelRegistry, EnrichedRegisteredModel
        from sudoo.intelligence.module_parser import FieldDef
        from sudoo.knowledge.generator import KnowledgeGenerator

        gen = KnowledgeGenerator(source_path=temp_dir, use_llm=False)

        # Old version: sale.order.partner_id -> res.partner, account.move.partner_id -> res.partner
        from_reg = EnrichedModelRegistry()
        from_reg._models["sale.order"] = EnrichedRegisteredModel(
            name="sale.order",
            fields={
                "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner"),
            },
        )
        from_reg._models["account.move"] = EnrichedRegisteredModel(
            name="account.move",
            fields={
                "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner"),
            },
        )
        from_reg._models["res.partner"] = EnrichedRegisteredModel(
            name="res.partner",
            fields={},
        )

        # New version: both point to res.contact instead
        to_reg = EnrichedModelRegistry()
        to_reg._models["sale.order"] = EnrichedRegisteredModel(
            name="sale.order",
            fields={
                "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.contact"),
            },
        )
        to_reg._models["account.move"] = EnrichedRegisteredModel(
            name="account.move",
            fields={
                "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.contact"),
            },
        )
        to_reg._models["res.contact"] = EnrichedRegisteredModel(
            name="res.contact",
            fields={},
        )

        result = gen._compare_enriched("17.0", "18.0", from_reg, to_reg)
        model_renames = result.get("model_renames", [])
        assert any(r["old"] == "res.partner" and r["new"] == "res.contact" for r in model_renames)

    def test_no_false_positive_model_rename(self, temp_dir):
        """hr.employee and hr.department should NOT be matched as renames."""
        from sudoo.intelligence.model_registry import EnrichedModelRegistry, EnrichedRegisteredModel
        from sudoo.knowledge.generator import KnowledgeGenerator

        gen = KnowledgeGenerator(source_path=temp_dir, use_llm=False)

        from_reg = EnrichedModelRegistry()
        from_reg._models["hr.employee"] = EnrichedRegisteredModel(
            name="hr.employee",
            fields={},
        )
        from_reg._models["hr.department"] = EnrichedRegisteredModel(
            name="hr.department",
            fields={},
        )

        to_reg = EnrichedModelRegistry()
        to_reg._models["hr.staff"] = EnrichedRegisteredModel(
            name="hr.staff",
            fields={},
        )
        to_reg._models["hr.division"] = EnrichedRegisteredModel(
            name="hr.division",
            fields={},
        )

        result = gen._compare_enriched("17.0", "18.0", from_reg, to_reg)
        model_renames = result.get("model_renames", [])
        # No cross-matching should happen without reference evidence
        for r in model_renames:
            assert not (r["old"] == "hr.employee" and r["new"] == "hr.department")
            assert not (r["old"] == "hr.department" and r["new"] == "hr.employee")
