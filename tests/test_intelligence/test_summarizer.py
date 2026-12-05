"""Unit tests for the business logic summarizer."""

import json
from unittest.mock import MagicMock

import pytest

from sudoo.intelligence.module_parser import (
    DataRecordDef,
    FieldDef,
    MethodDef,
    ModelDef,
    ParameterDef,
    ViewDef,
)
from sudoo.intelligence.snapshot import ModelSnapshot
from sudoo.intelligence.summarizer import (
    BusinessSummarizer,
    BusinessSummary,
    ChainLink,
    _parse_json_response,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_llm():
    """Create a mock LLM service that returns valid JSON."""
    llm = MagicMock()
    llm._call.return_value = json.dumps(
        {
            "goal": "Confirms a sale order by validating and marking it as sold.",
            "details": ["Validates required fields", "Triggers stock reservation", "Sends confirmation email"],
            "rationale": "Central workflow action in the sale module.",
            "patterns": ["workflow state machine", "mail thread notification"],
        }
    )
    return llm


@pytest.fixture
def summarizer(mock_llm, tmp_path):
    """Create a BusinessSummarizer with mock LLM and temp cache dir."""
    return BusinessSummarizer(llm_service=mock_llm, cache_dir=tmp_path / "summaries")


@pytest.fixture
def summarizer_no_llm(tmp_path):
    """Create a BusinessSummarizer without LLM service."""
    return BusinessSummarizer(llm_service=None, cache_dir=tmp_path / "summaries")


@pytest.fixture
def sample_method():
    """A sample MethodDef for testing."""
    return MethodDef(
        name="action_confirm",
        parameters=[
            ParameterDef(name="self", kind="positional"),
        ],
        decorators=[],
        calls_super=True,
        source="def action_confirm(self):\n    super().action_confirm()\n    self.state = 'sale'",
    )


@pytest.fixture
def sample_field():
    """A sample computed FieldDef for testing."""
    return FieldDef(
        name="amount_total",
        field_type="Monetary",
        compute="_compute_amounts",
        store=True,
        string="Total Amount",
    )


@pytest.fixture
def sample_trivial_field():
    """A plain Char field that should get a template summary."""
    return FieldDef(
        name="name",
        field_type="Char",
        string="Name",
        required=True,
    )


@pytest.fixture
def sample_view():
    """A sample ViewDef for testing."""
    return ViewDef(
        xml_id="sale.view_order_form",
        model="sale.order",
        view_type="form",
        arch='<form string="Sale Order"><sheet><field name="name"/></sheet></form>',
        field_references=["name"],
    )


@pytest.fixture
def sample_data_record():
    """A sample DataRecordDef for testing."""
    return DataRecordDef(
        xml_id="sale.cron_confirm_orders",
        model="ir.cron",
        fields={"name": "Auto-confirm Orders", "interval_type": "hours", "interval_number": "1"},
    )


@pytest.fixture
def sample_model_snapshot():
    """A sample ModelSnapshot for testing."""
    return ModelSnapshot(
        name="sale.order",
        fields={
            "name": FieldDef(name="name", field_type="Char", required=True),
            "state": FieldDef(name="state", field_type="Selection", selection_keys=["draft", "sale"]),
        },
        methods={
            "action_confirm": MethodDef(name="action_confirm", calls_super=True),
        },
        inherit_chain=["sale.order"],
        source_modules=["sale"],
    )


# ---------------------------------------------------------------------------
# Content hashing
# ---------------------------------------------------------------------------


class TestContentHash:
    def test_deterministic(self):
        h1 = BusinessSummarizer._build_content_hash("hello world")
        h2 = BusinessSummarizer._build_content_hash("hello world")
        assert h1 == h2

    def test_different_content_different_hash(self):
        h1 = BusinessSummarizer._build_content_hash("hello")
        h2 = BusinessSummarizer._build_content_hash("world")
        assert h1 != h2

    def test_normalized_whitespace(self):
        h1 = BusinessSummarizer._build_content_hash("hello world\n")
        h2 = BusinessSummarizer._build_content_hash("hello world\r\n")
        assert h1 == h2

    def test_strips_outer_whitespace(self):
        h1 = BusinessSummarizer._build_content_hash("  hello  ")
        h2 = BusinessSummarizer._build_content_hash("hello")
        assert h1 == h2


# ---------------------------------------------------------------------------
# Cache operations
# ---------------------------------------------------------------------------


class TestCache:
    def test_memory_cache_put_get(self, summarizer):
        summary = BusinessSummary(
            target_type="method",
            target_key="sale.order.action_confirm",
            goal="Test goal",
            content_hash="abc123",
            source_version="18.0",
        )
        summarizer._cache_put(summary)
        result = summarizer._cache_get("abc123")
        assert result is not None
        assert result.goal == "Test goal"

    def test_disk_cache_put_get(self, tmp_path):
        cache_dir = tmp_path / "summaries"
        s1 = BusinessSummarizer(cache_dir=cache_dir)
        summary = BusinessSummary(
            target_type="method",
            target_key="test.method",
            goal="Disk cached goal",
            content_hash="def456",
            source_version="18.0",
        )
        s1._cache_put(summary)

        # New summarizer instance (empty memory cache) should load from disk
        s2 = BusinessSummarizer(cache_dir=cache_dir)
        result = s2._cache_get("def456")
        assert result is not None
        assert result.goal == "Disk cached goal"

    def test_cache_miss(self, summarizer):
        result = summarizer._cache_get("nonexistent_hash")
        assert result is None

    def test_corrupt_cache_file(self, tmp_path):
        cache_dir = tmp_path / "summaries"
        subdir = cache_dir / "ba"
        subdir.mkdir(parents=True)
        (subdir / "bad_hash.json").write_text("not valid json {{{")

        s = BusinessSummarizer(cache_dir=cache_dir)
        result = s._cache_get("bad_hash")
        assert result is None


# ---------------------------------------------------------------------------
# Empty / placeholder summaries
# ---------------------------------------------------------------------------


class TestEmptySummary:
    def test_empty_summary(self):
        s = BusinessSummarizer._empty_summary("method", "test.method", "18.0", "hash123")
        assert s.goal == "(LLM not available)"
        assert s.target_type == "method"
        assert s.target_key == "test.method"
        assert s.content_hash == "hash123"
        assert s.source_version == "18.0"

    def test_template_field_summary(self):
        field = FieldDef(name="partner_name", field_type="Char", string="Partner Name", required=True)
        s = BusinessSummarizer._template_field_summary(field, "sale.order", "18.0", "hash_abc")
        assert "Char" in s.goal
        assert "partner name" in s.goal.lower()
        assert any("Required" in d for d in s.details)
        assert s.content_hash == "hash_abc"


# ---------------------------------------------------------------------------
# Graceful degradation (no LLM)
# ---------------------------------------------------------------------------


class TestGracefulDegradation:
    def test_summarize_method_no_llm(self, summarizer_no_llm, sample_method):
        result = summarizer_no_llm.summarize_method(sample_method, "sale.order", version="18.0")
        assert result.goal == "(LLM not available)"
        assert result.target_type == "method"
        assert result.target_key == "sale.order.action_confirm"

    def test_summarize_field_no_llm(self, summarizer_no_llm, sample_field):
        result = summarizer_no_llm.summarize_field(sample_field, "sale.order", version="18.0")
        assert result.goal == "(LLM not available)"

    def test_summarize_trivial_field_no_llm(self, summarizer_no_llm, sample_trivial_field):
        """Trivial fields should get template summaries even without LLM."""
        result = summarizer_no_llm.summarize_field(sample_trivial_field, "sale.order", version="18.0")
        assert "Char" in result.goal
        assert result.goal != "(LLM not available)"

    def test_summarize_view_no_llm(self, summarizer_no_llm, sample_view):
        result = summarizer_no_llm.summarize_view(sample_view, version="18.0")
        assert result.goal == "(LLM not available)"

    def test_summarize_model_no_llm(self, summarizer_no_llm, sample_model_snapshot):
        result = summarizer_no_llm.summarize_model(sample_model_snapshot, version="18.0")
        assert result.goal == "(LLM not available)"

    def test_compound_no_llm(self, summarizer_no_llm, sample_method):
        s1 = summarizer_no_llm.summarize_method(sample_method, "sale.order", version="18.0")
        chain = [ChainLink(summary=s1, relation="base", source_module="sale")]
        result = summarizer_no_llm._compose_chain("method", "sale.order.action_confirm", chain)
        # Single link chain returns the link's summary directly
        assert result.composed_goal == s1.goal

    def test_multi_chain_no_llm(self, summarizer_no_llm, sample_method):
        s1 = BusinessSummary(
            target_type="method",
            target_key="sale.order.action_confirm",
            goal="Base confirm",
            content_hash="h1",
            source_version="18.0",
        )
        s2 = BusinessSummary(
            target_type="method",
            target_key="sale.order.action_confirm",
            goal="Extended confirm",
            content_hash="h2",
            source_version="18.0",
        )
        chain = [
            ChainLink(summary=s1, relation="base", source_module="sale"),
            ChainLink(summary=s2, relation="super_override", source_module="sale_custom"),
        ]
        result = summarizer_no_llm._compose_chain("method", "sale.order.action_confirm", chain)
        assert result.composed_goal == "(LLM not available)"


# ---------------------------------------------------------------------------
# Individual summary generation (with mock LLM)
# ---------------------------------------------------------------------------


class TestSummarizeMethod:
    def test_basic(self, summarizer, sample_method, mock_llm):
        result = summarizer.summarize_method(sample_method, "sale.order", version="18.0")
        assert result.goal == "Confirms a sale order by validating and marking it as sold."
        assert len(result.details) == 3
        assert result.target_type == "method"
        assert result.target_key == "sale.order.action_confirm"
        mock_llm._call.assert_called_once()

    def test_cached_second_call(self, summarizer, sample_method, mock_llm):
        """Second call with same content should use cache."""
        r1 = summarizer.summarize_method(sample_method, "sale.order", version="18.0")
        r2 = summarizer.summarize_method(sample_method, "sale.order", version="18.0")
        assert r1.content_hash == r2.content_hash
        assert mock_llm._call.call_count == 1  # Only called once


class TestSummarizeField:
    def test_computed_field(self, summarizer, sample_field, mock_llm):
        """Computed fields should trigger LLM call."""
        result = summarizer.summarize_field(sample_field, "sale.order", version="18.0")
        assert result.target_key == "sale.order.amount_total"
        mock_llm._call.assert_called_once()

    def test_trivial_field_skips_llm(self, summarizer, sample_trivial_field, mock_llm):
        """Plain fields should get template summaries without LLM."""
        result = summarizer.summarize_field(sample_trivial_field, "sale.order", version="18.0")
        assert "Char" in result.goal
        mock_llm._call.assert_not_called()

    def test_relational_field_uses_llm(self, summarizer, mock_llm):
        """Relational fields should trigger LLM call."""
        field = FieldDef(name="partner_id", field_type="Many2one", comodel_name="res.partner")
        summarizer.summarize_field(field, "sale.order", version="18.0")
        mock_llm._call.assert_called_once()

    def test_selection_field_uses_llm(self, summarizer, mock_llm):
        """Selection fields should trigger LLM call."""
        field = FieldDef(name="state", field_type="Selection", selection_keys=["draft", "done"])
        summarizer.summarize_field(field, "sale.order", version="18.0")
        mock_llm._call.assert_called_once()


class TestSummarizeView:
    def test_basic(self, summarizer, sample_view, mock_llm):
        result = summarizer.summarize_view(sample_view, version="18.0")
        assert result.target_type == "view"
        assert result.target_key == "sale.view_order_form"
        mock_llm._call.assert_called_once()


class TestSummarizeDataRecord:
    def test_basic(self, summarizer, sample_data_record, mock_llm):
        result = summarizer.summarize_data_record(sample_data_record, version="18.0")
        assert result.target_type == "data_record"
        assert result.target_key == "sale.cron_confirm_orders"
        mock_llm._call.assert_called_once()


class TestSummarizeModel:
    def test_basic(self, summarizer, sample_model_snapshot, mock_llm):
        result = summarizer.summarize_model(sample_model_snapshot, version="18.0")
        assert result.target_type == "model"
        assert result.target_key == "sale.order"
        mock_llm._call.assert_called_once()


# ---------------------------------------------------------------------------
# Compound summaries
# ---------------------------------------------------------------------------


class TestCompoundSummary:
    def test_empty_chain(self, summarizer):
        result = summarizer._compose_chain("method", "test.method", [])
        assert result.target_key == "test.method"
        assert result.chain == []

    def test_single_link(self, summarizer, sample_method, mock_llm):
        summary = summarizer.summarize_method(sample_method, "sale.order", version="18.0")
        chain = [ChainLink(summary=summary, relation="base", source_module="sale")]
        result = summarizer._compose_chain("method", "sale.order.action_confirm", chain)
        # Single link: composed_goal = summary.goal, no second LLM call
        assert result.composed_goal == summary.goal

    def test_multi_link(self, summarizer, mock_llm):
        """Multi-link chain should make an additional LLM call for composition."""
        mock_llm._call.side_effect = [
            # First call: summarize method 1
            json.dumps({"goal": "Base confirm", "details": [], "rationale": "", "patterns": []}),
            # Second call: summarize method 2
            json.dumps({"goal": "Extended confirm", "details": [], "rationale": "", "patterns": []}),
            # Third call: compose chain
            json.dumps(
                {
                    "composed_goal": "Full confirm flow",
                    "composed_details": ["Base validates", "Extension adds approval"],
                    "composed_rationale": "Complete sale workflow",
                    "chain_narrative": "The base module confirms, then the extension adds approval.",
                }
            ),
        ]

        method1 = MethodDef(name="action_confirm", source="def action_confirm(self): pass")
        method2 = MethodDef(
            name="action_confirm", source="def action_confirm(self): super().action_confirm(); approve()"
        )

        s1 = summarizer.summarize_method(method1, "sale.order", version="18.0")
        s2 = summarizer.summarize_method(method2, "sale.order", version="18.0")

        chain = [
            ChainLink(summary=s1, relation="base", source_module="sale"),
            ChainLink(summary=s2, relation="super_override", source_module="sale_custom"),
        ]
        result = summarizer._compose_chain("method", "sale.order.action_confirm", chain)
        assert result.composed_goal == "Full confirm flow"
        assert result.chain_narrative == "The base module confirms, then the extension adds approval."
        assert mock_llm._call.call_count == 3

    def test_compound_cache(self, summarizer, mock_llm):
        """Compound summaries should be cached."""
        s1 = BusinessSummary(
            target_type="method",
            target_key="test",
            goal="Base",
            content_hash="aaa",
            source_version="18.0",
        )
        s2 = BusinessSummary(
            target_type="method",
            target_key="test",
            goal="Override",
            content_hash="bbb",
            source_version="18.0",
        )
        chain = [
            ChainLink(summary=s1, relation="base"),
            ChainLink(summary=s2, relation="super_override"),
        ]

        mock_llm._call.return_value = json.dumps(
            {
                "composed_goal": "Composed",
                "composed_details": [],
                "composed_rationale": "",
                "chain_narrative": "",
            }
        )

        r1 = summarizer._compose_chain("method", "test", chain)
        r2 = summarizer._compose_chain("method", "test", chain)
        # Second call should use cache
        assert r1.composed_goal == r2.composed_goal
        assert mock_llm._call.call_count == 1


class TestSummarizeMethodChain:
    def test_basic(self, summarizer, mock_llm):
        mock_llm._call.side_effect = [
            json.dumps({"goal": "Base", "details": [], "rationale": "", "patterns": []}),
            json.dumps({"goal": "Override", "details": [], "rationale": "", "patterns": []}),
            json.dumps(
                {
                    "composed_goal": "Full chain",
                    "composed_details": [],
                    "composed_rationale": "",
                    "chain_narrative": "Chain works",
                }
            ),
        ]

        m1 = ModelDef(
            name="sale.order",
            method_defs={"action_confirm": MethodDef(name="action_confirm", source="pass")},
        )
        m2 = ModelDef(
            name="sale.order",
            method_defs={"action_confirm": MethodDef(name="action_confirm", source="super()", calls_super=True)},
        )

        result = summarizer.summarize_method_chain(
            "sale.order",
            "action_confirm",
            {"sale": m1, "sale_custom": m2},
            version="18.0",
        )
        assert result.target_key == "sale.order.action_confirm"
        assert len(result.chain) == 2
        assert result.chain[0].relation == "base"
        assert result.chain[1].relation == "super_override"


class TestSummarizeViewChain:
    def test_basic(self, summarizer, mock_llm):
        mock_llm._call.side_effect = [
            json.dumps({"goal": "Base form", "details": [], "rationale": "", "patterns": []}),
            json.dumps({"goal": "Inherited form", "details": [], "rationale": "", "patterns": []}),
            json.dumps(
                {
                    "composed_goal": "Full form",
                    "composed_details": [],
                    "composed_rationale": "",
                    "chain_narrative": "Base defines form, inherit adds fields",
                }
            ),
        ]

        v1 = ViewDef(xml_id="sale.view_order_form", model="sale.order", view_type="form", arch="<form/>")
        v2 = ViewDef(
            xml_id="sale_custom.inherit_form",
            model="sale.order",
            view_type="form",
            arch="<xpath/>",
            inherit_id="sale.view_order_form",
        )

        result = summarizer.summarize_view_chain(
            "sale.view_order_form",
            [("sale", v1), ("sale_custom", v2)],
            version="18.0",
        )
        assert result.target_key == "sale.view_order_form"
        assert len(result.chain) == 2


class TestSummarizeModelInheritance:
    def test_basic(self, summarizer, mock_llm):
        mock_llm._call.side_effect = [
            json.dumps({"goal": "Base model", "details": [], "rationale": "", "patterns": []}),
            json.dumps({"goal": "Extended model", "details": [], "rationale": "", "patterns": []}),
            json.dumps(
                {
                    "composed_goal": "Full model",
                    "composed_details": [],
                    "composed_rationale": "",
                    "chain_narrative": "Base defines core, extension adds",
                }
            ),
        ]

        base = ModelSnapshot(name="mail.thread", source_modules=["mail"])
        model = ModelSnapshot(
            name="sale.order",
            inherit_chain=["mail.thread"],
            source_modules=["sale"],
        )

        result = summarizer.summarize_model_inheritance(
            model,
            {"mail.thread": base},
            version="18.0",
        )
        assert result.target_key == "sale.order"
        assert len(result.chain) == 2


# ---------------------------------------------------------------------------
# LLM error handling
# ---------------------------------------------------------------------------


class TestLLMErrorHandling:
    def test_llm_exception_fallback(self, tmp_path):
        """LLM exceptions should produce placeholder summaries."""
        mock_llm = MagicMock()
        mock_llm._call.side_effect = Exception("API error")
        s = BusinessSummarizer(llm_service=mock_llm, cache_dir=tmp_path)

        method = MethodDef(name="test", source="pass")
        result = s.summarize_method(method, "test.model", version="18.0")
        assert result.goal == "(LLM not available)"

    def test_llm_invalid_json(self, tmp_path):
        """Invalid JSON from LLM should produce placeholder summaries."""
        mock_llm = MagicMock()
        mock_llm._call.return_value = "not json at all"
        s = BusinessSummarizer(llm_service=mock_llm, cache_dir=tmp_path)

        method = MethodDef(name="test", source="pass")
        result = s.summarize_method(method, "test.model", version="18.0")
        assert result.goal == "(LLM not available)"


# ---------------------------------------------------------------------------
# JSON response parsing
# ---------------------------------------------------------------------------


class TestParseJsonResponse:
    def test_plain_json(self):
        result = _parse_json_response('{"goal": "test"}')
        assert result == {"goal": "test"}

    def test_markdown_code_block(self):
        result = _parse_json_response('```json\n{"goal": "test"}\n```')
        assert result == {"goal": "test"}

    def test_invalid_json(self):
        with pytest.raises(json.JSONDecodeError):
            _parse_json_response("not json")
