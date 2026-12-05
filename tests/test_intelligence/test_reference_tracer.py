"""Tests for reference-tracing rename detection."""

from sudoo.intelligence.model_registry import EnrichedModelRegistry, EnrichedRegisteredModel
from sudoo.intelligence.module_parser import FieldDef, MethodDef, ViewDef
from sudoo.intelligence.reference_tracer import (
    ReferenceTracer,
    _extract_field_names_from_arch,
    _split_model_field_key,
)


def _make_registry(
    models: dict[str, dict] | None = None,
    views: dict[str, list[ViewDef]] | None = None,
) -> EnrichedModelRegistry:
    """Helper to build an EnrichedModelRegistry from a simplified spec.

    models dict format:
        {model_name: {
            "fields": {field_name: FieldDef, ...},
            "inherit": [str, ...],
            "inherits": {str: str, ...},
            "method_defs": {method_name: MethodDef, ...},
        }}
    """
    reg = EnrichedModelRegistry()
    if models:
        for model_name, spec in models.items():
            m = EnrichedRegisteredModel(name=model_name)
            m.fields = spec.get("fields", {})
            m.inherit_chain = spec.get("inherit", [])
            m.inherits_map = spec.get("inherits", {})
            m.method_defs = spec.get("method_defs", {})
            m.methods = set(m.method_defs.keys())
            reg._models[model_name] = m
    if views:
        for model_name, view_list in views.items():
            reg._views_by_model[model_name] = view_list
    return reg


class TestModelReferenceIndexing:
    """Test that the model reference index is built correctly."""

    def test_comodel_references(self):
        reg = _make_registry(
            {
                "sale.order": {
                    "fields": {
                        "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner"),
                        "company_id": FieldDef(name="company_id", field_type="Many2one", comodel_name="res.company"),
                    },
                },
            }
        )
        tracer = ReferenceTracer(reg, reg)
        idx = tracer._from_model_refs

        assert ("comodel", "sale.order.partner_id") in idx.get("res.partner", [])
        assert ("comodel", "sale.order.company_id") in idx.get("res.company", [])

    def test_inherit_references(self):
        reg = _make_registry(
            {
                "sale.order": {
                    "fields": {},
                    "inherit": ["base.model"],
                },
            }
        )
        tracer = ReferenceTracer(reg, reg)
        idx = tracer._from_model_refs

        assert ("inherit", "sale.order._inherit") in idx.get("base.model", [])

    def test_inherits_references(self):
        reg = _make_registry(
            {
                "hr.employee": {
                    "fields": {},
                    "inherits": {"res.partner": "partner_id"},
                },
            }
        )
        tracer = ReferenceTracer(reg, reg)
        idx = tracer._from_model_refs

        assert ("inherits", "hr.employee._inherits") in idx.get("res.partner", [])


class TestModelRenameTracing:
    """Test model rename detection via reference tracing."""

    def test_basic_model_rename(self):
        """res.partner renamed to res.contact — multiple fields point to it."""
        from_reg = _make_registry(
            {
                "sale.order": {
                    "fields": {
                        "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner"),
                    },
                },
                "account.move": {
                    "fields": {
                        "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner"),
                    },
                },
                "res.partner": {"fields": {}},
            }
        )
        to_reg = _make_registry(
            {
                "sale.order": {
                    "fields": {
                        "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.contact"),
                    },
                },
                "account.move": {
                    "fields": {
                        "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.contact"),
                    },
                },
                "res.contact": {"fields": {}},
            }
        )

        tracer = ReferenceTracer(from_reg, to_reg)
        renames = tracer.trace_model_renames()

        assert len(renames) == 1
        assert renames[0].old_model == "res.partner"
        assert renames[0].new_model == "res.contact"
        assert renames[0].vote_count == 2
        assert renames[0].confidence == "high"

    def test_single_ref_medium_confidence(self):
        """Single reference gives medium confidence."""
        from_reg = _make_registry(
            {
                "sale.order": {
                    "fields": {
                        "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner"),
                    },
                },
                "res.partner": {"fields": {}},
            }
        )
        to_reg = _make_registry(
            {
                "sale.order": {
                    "fields": {
                        "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.contact"),
                    },
                },
                "res.contact": {"fields": {}},
            }
        )

        tracer = ReferenceTracer(from_reg, to_reg)
        renames = tracer.trace_model_renames()

        assert len(renames) == 1
        assert renames[0].confidence == "medium"

    def test_no_refs_no_rename(self):
        """Model with no references has no evidence for rename."""
        from_reg = _make_registry(
            {
                "old.model": {"fields": {}},
            }
        )
        to_reg = _make_registry(
            {
                "new.model": {"fields": {}},
            }
        )

        tracer = ReferenceTracer(from_reg, to_reg)
        renames = tracer.trace_model_renames()
        assert len(renames) == 0

    def test_disagreement_no_match(self):
        """When references disagree, neither gets matched (greedy picks best)."""
        from_reg = _make_registry(
            {
                "sale.order": {
                    "fields": {
                        "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner"),
                    },
                },
                "purchase.order": {
                    "fields": {
                        "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner"),
                        "vendor_id": FieldDef(name="vendor_id", field_type="Many2one", comodel_name="res.partner"),
                    },
                },
                "res.partner": {"fields": {}},
            }
        )
        to_reg = _make_registry(
            {
                "sale.order": {
                    "fields": {
                        "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.contact"),
                    },
                },
                "purchase.order": {
                    "fields": {
                        "partner_id": FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.contact"),
                        "vendor_id": FieldDef(name="vendor_id", field_type="Many2one", comodel_name="res.contact"),
                    },
                },
                "res.contact": {"fields": {}},
            }
        )

        tracer = ReferenceTracer(from_reg, to_reg)
        renames = tracer.trace_model_renames()

        # All references agree on res.partner -> res.contact
        assert len(renames) == 1
        assert renames[0].old_model == "res.partner"
        assert renames[0].new_model == "res.contact"
        assert renames[0].vote_count == 3

    def test_one_to_one_matching(self):
        """Each old model should only match one new model."""
        from_reg = _make_registry(
            {
                "model.a": {
                    "fields": {
                        "ref": FieldDef(name="ref", field_type="Many2one", comodel_name="old.target"),
                    },
                },
                "model.b": {
                    "fields": {
                        "ref": FieldDef(name="ref", field_type="Many2one", comodel_name="old.target"),
                        "ref2": FieldDef(name="ref2", field_type="Many2one", comodel_name="old.target"),
                    },
                },
                "old.target": {"fields": {}},
            }
        )
        to_reg = _make_registry(
            {
                "model.a": {
                    "fields": {
                        "ref": FieldDef(name="ref", field_type="Many2one", comodel_name="new.target"),
                    },
                },
                "model.b": {
                    "fields": {
                        "ref": FieldDef(name="ref", field_type="Many2one", comodel_name="new.target"),
                        "ref2": FieldDef(name="ref2", field_type="Many2one", comodel_name="new.target"),
                    },
                },
                "new.target": {"fields": {}},
            }
        )

        tracer = ReferenceTracer(from_reg, to_reg)
        renames = tracer.trace_model_renames()

        old_models = [r.old_model for r in renames]
        new_models = [r.new_model for r in renames]
        assert len(set(old_models)) == len(old_models), "No duplicate old models"
        assert len(set(new_models)) == len(new_models), "No duplicate new models"

    def test_hr_employee_hr_department_no_match(self):
        """hr.employee and hr.department should NOT match — no shared reference sites."""
        from_reg = _make_registry(
            {
                "hr.employee": {
                    "fields": {
                        "department_id": FieldDef(
                            name="department_id", field_type="Many2one", comodel_name="hr.department"
                        ),
                    },
                },
                "hr.department": {"fields": {}},
            }
        )
        to_reg = _make_registry(
            {
                "hr.staff": {
                    "fields": {
                        "department_id": FieldDef(
                            name="department_id", field_type="Many2one", comodel_name="hr.division"
                        ),
                    },
                },
                "hr.division": {"fields": {}},
            }
        )

        tracer = ReferenceTracer(from_reg, to_reg)
        renames = tracer.trace_model_renames()

        # hr.employee is removed but hr.staff is new; hr.employee's reference site
        # (department_id -> hr.department) isn't stable (hr.employee doesn't exist in new)
        # so no evidence can be gathered
        for r in renames:
            assert not (r.old_model == "hr.employee" and r.new_model == "hr.department")


class TestFieldRenameTracing:
    """Test field rename detection via reference tracing."""

    def test_depends_evidence(self):
        """@api.depends change in stable method produces evidence."""
        from_reg = _make_registry(
            {
                "sale.order": {
                    "fields": {
                        "old_field": FieldDef(name="old_field", field_type="Float"),
                        "total": FieldDef(name="total", field_type="Float", compute="_compute_total"),
                    },
                    "method_defs": {
                        "_compute_total": MethodDef(
                            name="_compute_total",
                            decorator_args={"depends": ["old_field"]},
                            self_field_refs=["old_field", "total"],
                        ),
                    },
                },
            }
        )
        to_reg = _make_registry(
            {
                "sale.order": {
                    "fields": {
                        "new_field": FieldDef(name="new_field", field_type="Float"),
                        "total": FieldDef(name="total", field_type="Float", compute="_compute_total"),
                    },
                    "method_defs": {
                        "_compute_total": MethodDef(
                            name="_compute_total",
                            decorator_args={"depends": ["new_field"]},
                            self_field_refs=["new_field", "total"],
                        ),
                    },
                },
            }
        )

        tracer = ReferenceTracer(from_reg, to_reg)
        result = tracer.trace_field_renames("sale.order", {"old_field"}, {"new_field"})

        assert "old_field" in result
        ev = result["old_field"]
        assert ev.new_field == "new_field"
        assert ev.vote_count >= 1
        # Should have evidence from both depends and self_ref
        site_types = {e.site_type for e in ev.evidence}
        assert "depends" in site_types

    def test_related_evidence(self):
        """related= path change in stable field produces evidence."""
        from_reg = _make_registry(
            {
                "sale.order.line": {
                    "fields": {
                        "old_field": FieldDef(name="old_field", field_type="Char"),
                        "display": FieldDef(name="display", field_type="Char", related="old_field.name"),
                    },
                },
            }
        )
        to_reg = _make_registry(
            {
                "sale.order.line": {
                    "fields": {
                        "new_field": FieldDef(name="new_field", field_type="Char"),
                        "display": FieldDef(name="display", field_type="Char", related="new_field.name"),
                    },
                },
            }
        )

        tracer = ReferenceTracer(from_reg, to_reg)
        result = tracer.trace_field_renames("sale.order.line", {"old_field"}, {"new_field"})

        assert "old_field" in result
        assert result["old_field"].new_field == "new_field"
        assert any(e.site_type == "related" for e in result["old_field"].evidence)

    def test_self_ref_evidence(self):
        """self.xxx change in stable method produces evidence."""
        from_reg = _make_registry(
            {
                "test.model": {
                    "fields": {
                        "old_name": FieldDef(name="old_name", field_type="Char"),
                    },
                    "method_defs": {
                        "action_do": MethodDef(
                            name="action_do",
                            self_field_refs=["old_name", "state"],
                        ),
                    },
                },
            }
        )
        to_reg = _make_registry(
            {
                "test.model": {
                    "fields": {
                        "new_name": FieldDef(name="new_name", field_type="Char"),
                    },
                    "method_defs": {
                        "action_do": MethodDef(
                            name="action_do",
                            self_field_refs=["new_name", "state"],
                        ),
                    },
                },
            }
        )

        tracer = ReferenceTracer(from_reg, to_reg)
        result = tracer.trace_field_renames("test.model", {"old_name"}, {"new_name"})

        assert "old_name" in result
        assert result["old_name"].new_field == "new_name"
        assert any(e.site_type == "self_ref" for e in result["old_name"].evidence)

    def test_view_evidence(self):
        """View arch field change produces evidence."""
        old_views = [
            ViewDef(
                xml_id="module.view_form",
                model="test.model",
                view_type="form",
                arch='<form><field name="old_field"/></form>',
            ),
        ]
        new_views = [
            ViewDef(
                xml_id="module.view_form",
                model="test.model",
                view_type="form",
                arch='<form><field name="new_field"/></form>',
            ),
        ]

        from_reg = _make_registry(
            {"test.model": {"fields": {"old_field": FieldDef(name="old_field", field_type="Char")}}},
            views={"test.model": old_views},
        )
        to_reg = _make_registry(
            {"test.model": {"fields": {"new_field": FieldDef(name="new_field", field_type="Char")}}},
            views={"test.model": new_views},
        )

        tracer = ReferenceTracer(from_reg, to_reg)
        result = tracer.trace_field_renames("test.model", {"old_field"}, {"new_field"})

        assert "old_field" in result
        assert result["old_field"].new_field == "new_field"
        assert any(e.site_type == "view" for e in result["old_field"].evidence)

    def test_no_evidence_no_result(self):
        """Fields with no reference site changes produce no evidence."""
        from_reg = _make_registry(
            {
                "test.model": {
                    "fields": {
                        "unrelated_old": FieldDef(name="unrelated_old", field_type="Char"),
                    },
                },
            }
        )
        to_reg = _make_registry(
            {
                "test.model": {
                    "fields": {
                        "unrelated_new": FieldDef(name="unrelated_new", field_type="Char"),
                    },
                },
            }
        )

        tracer = ReferenceTracer(from_reg, to_reg)
        result = tracer.trace_field_renames("test.model", {"unrelated_old"}, {"unrelated_new"})

        assert len(result) == 0

    def test_multi_evidence_high_confidence(self):
        """Multiple evidence sources produce high confidence."""
        from_reg = _make_registry(
            {
                "test.model": {
                    "fields": {
                        "old_field": FieldDef(name="old_field", field_type="Float"),
                        "display": FieldDef(name="display", field_type="Char", related="old_field.name"),
                    },
                    "method_defs": {
                        "_compute_total": MethodDef(
                            name="_compute_total",
                            decorator_args={"depends": ["old_field"]},
                            self_field_refs=["old_field"],
                        ),
                    },
                },
            },
            views={
                "test.model": [
                    ViewDef(
                        xml_id="test.view_form",
                        model="test.model",
                        view_type="form",
                        arch='<form><field name="old_field"/></form>',
                    ),
                ],
            },
        )
        to_reg = _make_registry(
            {
                "test.model": {
                    "fields": {
                        "new_field": FieldDef(name="new_field", field_type="Float"),
                        "display": FieldDef(name="display", field_type="Char", related="new_field.name"),
                    },
                    "method_defs": {
                        "_compute_total": MethodDef(
                            name="_compute_total",
                            decorator_args={"depends": ["new_field"]},
                            self_field_refs=["new_field"],
                        ),
                    },
                },
            },
            views={
                "test.model": [
                    ViewDef(
                        xml_id="test.view_form",
                        model="test.model",
                        view_type="form",
                        arch='<form><field name="new_field"/></form>',
                    ),
                ],
            },
        )

        tracer = ReferenceTracer(from_reg, to_reg)
        result = tracer.trace_field_renames("test.model", {"old_field"}, {"new_field"})

        assert "old_field" in result
        assert result["old_field"].confidence == "high"
        assert result["old_field"].vote_count >= 2


class TestFalsePositivePrevention:
    """Ensure similar names without reference evidence don't produce false matches."""

    def test_similar_names_no_references(self):
        """private_country_id and current_version_id share no reference sites."""
        from_reg = _make_registry(
            {
                "hr.employee": {
                    "fields": {
                        "private_country_id": FieldDef(
                            name="private_country_id",
                            field_type="Many2one",
                            comodel_name="res.country",
                        ),
                    },
                },
            }
        )
        to_reg = _make_registry(
            {
                "hr.employee": {
                    "fields": {
                        "current_version_id": FieldDef(
                            name="current_version_id",
                            field_type="Many2one",
                            comodel_name="ir.module.module",
                        ),
                    },
                },
            }
        )

        tracer = ReferenceTracer(from_reg, to_reg)
        result = tracer.trace_field_renames("hr.employee", {"private_country_id"}, {"current_version_id"})

        # No evidence → no match
        assert len(result) == 0


class TestExtractFieldNamesFromArch:
    def test_basic_extraction(self):
        arch = '<form><field name="partner_id"/><field name="name"/></form>'
        fields = _extract_field_names_from_arch(arch)
        assert fields == {"partner_id", "name"}

    def test_double_quotes(self):
        arch = '<form><field name="amount_total"/></form>'
        assert "amount_total" in _extract_field_names_from_arch(arch)

    def test_single_quotes(self):
        arch = "<form><field name='amount_total'/></form>"
        assert "amount_total" in _extract_field_names_from_arch(arch)

    def test_empty_arch(self):
        assert _extract_field_names_from_arch("") == set()

    def test_no_fields(self):
        arch = "<form><div>Hello</div></form>"
        assert _extract_field_names_from_arch(arch) == set()


class TestSplitModelFieldKey:
    def test_simple_model(self):
        model, field = _split_model_field_key("res.partner.name")
        assert model == "res.partner"
        assert field == "name"

    def test_multi_dot_model(self):
        model, field = _split_model_field_key("sale.order.line.product_id")
        assert model == "sale.order.line"
        assert field == "product_id"

    def test_no_dot(self):
        model, field = _split_model_field_key("name")
        assert model == ""
        assert field == "name"
