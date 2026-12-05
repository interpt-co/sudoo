"""Business logic summarization using LLM-generated summaries.

Generates human-readable summaries that capture the goal, details, and rationale
behind Odoo code elements (methods, fields, views, models). Summaries compound
along inheritance/super() chains to produce narratives explaining how multiple
code layers work together.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sudoo.intelligence.module_parser import DataRecordDef, FieldDef, MethodDef, ModelDef, ViewDef
    from sudoo.intelligence.snapshot import ModelSnapshot
    from sudoo.services.llm import LLMService

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------


@dataclass
class BusinessSummary:
    """Business logic summary for a single code element."""

    target_type: str  # "method", "field", "view", "data_record", "model"
    target_key: str  # e.g. "sale.order.action_confirm"
    goal: str  # What this code achieves (1-2 sentences)
    details: list[str] = field(default_factory=list)  # Important implementation details
    rationale: str = ""  # Why this code exists / business need
    odoo_patterns: list[str] = field(default_factory=list)  # Recognized patterns
    content_hash: str = ""  # SHA-256 of source content -> cache key
    source_version: str = ""  # Version context ("18.0" or "custom")


@dataclass
class ChainLink:
    """A single link in a compound summary chain."""

    summary: BusinessSummary
    relation: str  # "base", "super_override", "view_inherit", "delegation"
    source_module: str = ""


@dataclass
class CompoundSummary:
    """Composed summary across an inheritance/override chain."""

    target_type: str
    target_key: str
    chain: list[ChainLink] = field(default_factory=list)
    composed_goal: str = ""
    composed_details: list[str] = field(default_factory=list)
    composed_rationale: str = ""
    chain_narrative: str = ""


# ---------------------------------------------------------------------------
# LLM Prompts
# ---------------------------------------------------------------------------


SUMMARY_SYSTEM_PROMPT = """You are an expert Odoo developer analyzing code to extract business logic.

You have deep knowledge of Odoo's ORM, workflow patterns, view system, security model,
and common module patterns (sale, purchase, stock, account, etc.).

For each code element, provide:
1. GOAL: What business outcome this code achieves, in 1-2 sentences
2. DETAILS: 2-5 bullet points covering dependencies, side effects, constraints, security implications
3. RATIONALE: Why this code exists - what business need or Odoo pattern it serves
4. PATTERNS: Recognized Odoo patterns (e.g. "workflow state machine", "computed monetary field",
   "onchange validation", "multi-company security", "mail thread integration")

Respond with ONLY valid JSON (no markdown, no code blocks):
{"goal": "...", "details": ["..."], "rationale": "...", "patterns": ["..."]}"""


COMPOUND_SYSTEM_PROMPT = """You are composing a narrative of how multiple Odoo code layers work together through inheritance.

Given ordered summaries from base to most-derived, produce:
1. COMPOSED_GOAL: The final combined behavior of all layers together (1-2 sentences)
2. COMPOSED_DETAILS: What each layer contributes, as bullet points
3. COMPOSED_RATIONALE: The overall business justification for the full chain
4. CHAIN_NARRATIVE: A flowing paragraph explaining how the chain works, from base to most-derived,
   highlighting what each layer adds/modifies and why

Respond with ONLY valid JSON (no markdown, no code blocks):
{"composed_goal": "...", "composed_details": ["..."], "composed_rationale": "...", "chain_narrative": "..."}"""


# Field types that get template summaries without LLM calls
_TRIVIAL_FIELD_TYPES = frozenset(
    {
        "Char",
        "Text",
        "Html",
        "Integer",
        "Float",
        "Boolean",
        "Date",
        "Datetime",
        "Binary",
        "Image",
    }
)


# ---------------------------------------------------------------------------
# BusinessSummarizer
# ---------------------------------------------------------------------------


class BusinessSummarizer:
    """Generate and cache business logic summaries for Odoo code elements."""

    def __init__(self, llm_service: LLMService | None = None, cache_dir: Path | None = None):
        self._llm = llm_service
        self._cache_dir = cache_dir
        self._memory_cache: dict[str, BusinessSummary] = {}
        self._compound_cache: dict[str, CompoundSummary] = {}

    # ------------------------------------------------------------------
    # Content hashing
    # ------------------------------------------------------------------

    @staticmethod
    def _build_content_hash(content: str) -> str:
        """Build a deterministic SHA-256 hash of normalized content."""
        normalized = content.strip().replace("\r\n", "\n")
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    # ------------------------------------------------------------------
    # Cache operations
    # ------------------------------------------------------------------

    def _cache_get(self, content_hash: str) -> BusinessSummary | None:
        """Look up a summary in memory cache, then disk cache."""
        # Memory
        if content_hash in self._memory_cache:
            return self._memory_cache[content_hash]

        # Disk
        if self._cache_dir:
            cache_file = self._cache_dir / content_hash[:2] / f"{content_hash}.json"
            if cache_file.is_file():
                try:
                    data = json.loads(cache_file.read_text())
                    summary = BusinessSummary(**data)
                    self._memory_cache[content_hash] = summary
                    return summary
                except (json.JSONDecodeError, TypeError, KeyError):
                    logger.debug("Corrupt cache file %s, ignoring", cache_file)

        return None

    def _cache_put(self, summary: BusinessSummary) -> None:
        """Store a summary in memory and disk cache."""
        self._memory_cache[summary.content_hash] = summary

        if self._cache_dir and summary.content_hash:
            cache_file = self._cache_dir / summary.content_hash[:2] / f"{summary.content_hash}.json"
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            try:
                cache_file.write_text(json.dumps(asdict(summary), indent=2))
            except OSError:
                logger.debug("Failed to write cache file %s", cache_file)

    # ------------------------------------------------------------------
    # Empty / placeholder summaries
    # ------------------------------------------------------------------

    @staticmethod
    def _empty_summary(target_type: str, target_key: str, version: str, content_hash: str = "") -> BusinessSummary:
        """Create a placeholder summary when LLM is unavailable."""
        return BusinessSummary(
            target_type=target_type,
            target_key=target_key,
            goal="(LLM not available)",
            details=[],
            rationale="",
            odoo_patterns=[],
            content_hash=content_hash,
            source_version=version,
        )

    @staticmethod
    def _template_field_summary(
        field_def: FieldDef,
        model_name: str,
        version: str,
        content_hash: str,
    ) -> BusinessSummary:
        """Create a template summary for trivial fields (no LLM call needed)."""
        target_key = f"{model_name}.{field_def.name}"
        string_label = field_def.string or field_def.name.replace("_", " ").title()
        goal = f"Standard {field_def.field_type} field storing the {string_label.lower()}."
        details = []
        if field_def.required:
            details.append("Required field - must be set before saving")
        if field_def.readonly:
            details.append("Read-only field - cannot be modified by the user")
        return BusinessSummary(
            target_type="field",
            target_key=target_key,
            goal=goal,
            details=details,
            rationale=f"Stores {string_label.lower()} data on the {model_name} model.",
            odoo_patterns=[],
            content_hash=content_hash,
            source_version=version,
        )

    # ------------------------------------------------------------------
    # Core LLM interaction
    # ------------------------------------------------------------------

    def _generate_summary(
        self,
        target_type: str,
        target_key: str,
        content: str,
        version: str,
    ) -> BusinessSummary:
        """Generate a summary: cache check -> LLM call -> cache store."""
        content_hash = self._build_content_hash(content)

        # Cache check
        cached = self._cache_get(content_hash)
        if cached is not None:
            return cached

        # No LLM available
        if self._llm is None:
            summary = self._empty_summary(target_type, target_key, version, content_hash)
            self._cache_put(summary)
            return summary

        # LLM call
        try:
            response = self._llm._call(SUMMARY_SYSTEM_PROMPT, content, max_tokens=2048)
            parsed = _parse_json_response(response)
            summary = BusinessSummary(
                target_type=target_type,
                target_key=target_key,
                goal=parsed.get("goal", ""),
                details=parsed.get("details", []),
                rationale=parsed.get("rationale", ""),
                odoo_patterns=parsed.get("patterns", []),
                content_hash=content_hash,
                source_version=version,
            )
        except Exception:
            logger.debug("LLM summary generation failed for %s", target_key, exc_info=True)
            summary = self._empty_summary(target_type, target_key, version, content_hash)

        self._cache_put(summary)
        return summary

    # ------------------------------------------------------------------
    # Individual summary methods
    # ------------------------------------------------------------------

    def summarize_method(
        self,
        method: MethodDef,
        model_name: str,
        model_context: ModelSnapshot | None = None,
        version: str = "",
    ) -> BusinessSummary:
        """Summarize a single method's business logic."""
        target_key = f"{model_name}.{method.name}"

        # Build content for hashing and LLM
        parts = [f"Model: {model_name}", f"Method: {method.name}"]
        if method.decorators:
            decs = ", ".join(f"@{d.name}" for d in method.decorators)
            parts.append(f"Decorators: {decs}")
        if method.parameters:
            params = ", ".join(p.name + (f"={p.default}" if p.default else "") for p in method.parameters)
            parts.append(f"Parameters: {params}")
        if method.calls_super:
            parts.append("Calls super(): yes")
        if method.source:
            parts.append(f"Source:\n{method.source}")

        content = "\n".join(parts)
        return self._generate_summary("method", target_key, content, version)

    def summarize_field(
        self,
        field_def: FieldDef,
        model_name: str,
        compute_method: MethodDef | None = None,
        version: str = "",
    ) -> BusinessSummary:
        """Summarize a field's business logic."""
        target_key = f"{model_name}.{field_def.name}"

        # Build content for hashing
        parts = [
            f"Model: {model_name}",
            f"Field: {field_def.name}",
            f"Type: {field_def.field_type}",
        ]
        if field_def.comodel_name:
            parts.append(f"Comodel: {field_def.comodel_name}")
        if field_def.compute:
            parts.append(f"Compute: {field_def.compute}")
        if field_def.related:
            parts.append(f"Related: {field_def.related}")
        if field_def.domain:
            parts.append(f"Domain: {field_def.domain}")
        if field_def.selection_keys:
            parts.append(f"Selection: {field_def.selection_keys}")
        if field_def.string:
            parts.append(f"String: {field_def.string}")
        if field_def.required:
            parts.append("Required: True")
        if field_def.readonly:
            parts.append("Readonly: True")
        if compute_method and compute_method.source:
            parts.append(f"Compute method source:\n{compute_method.source}")

        content = "\n".join(parts)
        content_hash = self._build_content_hash(content)

        # Trivial field detection: skip LLM for plain fields
        is_trivial = (
            field_def.field_type in _TRIVIAL_FIELD_TYPES
            and not field_def.compute
            and not field_def.related
            and not field_def.domain
            and not field_def.comodel_name
            and not field_def.selection_keys
        )
        if is_trivial:
            summary = self._template_field_summary(field_def, model_name, version, content_hash)
            self._cache_put(summary)
            return summary

        return self._generate_summary("field", target_key, content, version)

    def summarize_view(
        self,
        view: ViewDef,
        model_snapshot: ModelSnapshot | None = None,
        version: str = "",
    ) -> BusinessSummary:
        """Summarize a view's business logic."""
        target_key = view.xml_id

        parts = [
            f"View: {view.xml_id}",
            f"Model: {view.model}",
            f"Type: {view.view_type}",
        ]
        if view.inherit_id:
            parts.append(f"Inherits: {view.inherit_id}")
        if view.field_references:
            parts.append(f"Fields: {', '.join(view.field_references)}")
        if view.arch:
            # Truncate large archs
            arch = view.arch if len(view.arch) <= 4000 else view.arch[:4000] + "\n... (truncated)"
            parts.append(f"Arch:\n{arch}")

        content = "\n".join(parts)
        return self._generate_summary("view", target_key, content, version)

    def summarize_data_record(
        self,
        record: DataRecordDef,
        version: str = "",
    ) -> BusinessSummary:
        """Summarize a data record's business logic."""
        target_key = record.xml_id

        parts = [
            f"Record: {record.xml_id}",
            f"Model: {record.model}",
        ]
        if record.noupdate:
            parts.append("Noupdate: True")
        if record.fields:
            for fname, fval in record.fields.items():
                parts.append(f"  {fname} = {fval}")

        content = "\n".join(parts)
        return self._generate_summary("data_record", target_key, content, version)

    def summarize_model(
        self,
        model: ModelSnapshot,
        version: str = "",
    ) -> BusinessSummary:
        """Summarize a model's overall business logic."""
        target_key = model.name

        parts = [f"Model: {model.name}"]
        if model.inherit_chain:
            parts.append(f"Inherits: {', '.join(model.inherit_chain)}")
        if model.inherits_map:
            items = [f"{m} via {f}" for m, f in model.inherits_map.items()]
            parts.append(f"Delegation: {', '.join(items)}")
        if model.source_modules:
            parts.append(f"Defined in: {', '.join(model.source_modules)}")

        # Fields summary
        field_names = sorted(model.fields.keys())
        if field_names:
            field_lines = []
            for fname in field_names[:50]:  # Cap at 50 fields
                fd = model.fields[fname]
                attrs = [fd.field_type]
                if fd.comodel_name:
                    attrs.append(f"-> {fd.comodel_name}")
                if fd.compute:
                    attrs.append(f"compute={fd.compute}")
                if fd.related:
                    attrs.append(f"related={fd.related}")
                field_lines.append(f"  {fname}: {', '.join(attrs)}")
            parts.append(f"Fields ({len(field_names)}):")
            parts.extend(field_lines)

        # Methods summary
        method_names = sorted(model.methods.keys())
        if method_names:
            method_lines = []
            for mname in method_names[:50]:
                md = model.methods[mname]
                decs = ", ".join(f"@{d.name}" for d in md.decorators) if md.decorators else ""
                dec_str = f" [{decs}]" if decs else ""
                method_lines.append(f"  {mname}(){dec_str}")
            parts.append(f"Methods ({len(method_names)}):")
            parts.extend(method_lines)

        content = "\n".join(parts)
        return self._generate_summary("model", target_key, content, version)

    # ------------------------------------------------------------------
    # Compound summary methods
    # ------------------------------------------------------------------

    def _compose_chain(
        self,
        target_type: str,
        target_key: str,
        chain: list[ChainLink],
    ) -> CompoundSummary:
        """Compose individual summaries into a compound summary via LLM."""
        # Build compound cache key from all content hashes
        combined = "|".join(link.summary.content_hash for link in chain)
        compound_hash = self._build_content_hash(combined)

        # Check compound cache
        if compound_hash in self._compound_cache:
            return self._compound_cache[compound_hash]

        compound = CompoundSummary(
            target_type=target_type,
            target_key=target_key,
            chain=chain,
        )

        if not chain:
            return compound

        # If only one link, just use its summary directly
        if len(chain) == 1:
            s = chain[0].summary
            compound.composed_goal = s.goal
            compound.composed_details = s.details
            compound.composed_rationale = s.rationale
            compound.chain_narrative = s.goal
            self._compound_cache[compound_hash] = compound
            return compound

        # No LLM available
        if self._llm is None:
            compound.composed_goal = "(LLM not available)"
            compound.chain_narrative = "(LLM not available)"
            self._compound_cache[compound_hash] = compound
            return compound

        # Build prompt with all individual summaries
        parts = []
        for i, link in enumerate(chain):
            label = link.relation
            module = f" (module: {link.source_module})" if link.source_module else ""
            parts.append(f"--- Layer {i + 1}: {label}{module} ---")
            parts.append(f"Goal: {link.summary.goal}")
            if link.summary.details:
                parts.append(f"Details: {'; '.join(link.summary.details)}")
            if link.summary.rationale:
                parts.append(f"Rationale: {link.summary.rationale}")
            parts.append("")

        prompt = f"Target: {target_key}\n\n" + "\n".join(parts)

        try:
            response = self._llm._call(COMPOUND_SYSTEM_PROMPT, prompt, max_tokens=2048)
            parsed = _parse_json_response(response)
            compound.composed_goal = parsed.get("composed_goal", "")
            compound.composed_details = parsed.get("composed_details", [])
            compound.composed_rationale = parsed.get("composed_rationale", "")
            compound.chain_narrative = parsed.get("chain_narrative", "")
        except Exception:
            logger.debug("LLM compound summary failed for %s", target_key, exc_info=True)
            compound.composed_goal = "(LLM composition failed)"

        self._compound_cache[compound_hash] = compound
        return compound

    def summarize_method_chain(
        self,
        model_name: str,
        method_name: str,
        snapshots_by_module: dict[str, ModelDef],
        version: str = "",
    ) -> CompoundSummary:
        """Summarize a method across all modules that define it.

        Args:
            model_name: The model technical name.
            method_name: The method name to trace.
            snapshots_by_module: {module_name: ModelDef} for modules that define this method.
            version: Odoo version string.
        """
        target_key = f"{model_name}.{method_name}"
        chain: list[ChainLink] = []

        for i, (module_name, model_def) in enumerate(snapshots_by_module.items()):
            method = model_def.method_defs.get(method_name)
            if not method:
                continue
            summary = self.summarize_method(method, model_name, version=version)
            relation = "base" if i == 0 else "super_override"
            chain.append(ChainLink(summary=summary, relation=relation, source_module=module_name))

        return self._compose_chain("method", target_key, chain)

    def summarize_view_chain(
        self,
        xml_id: str,
        chain_views: list[tuple[str, ViewDef]],
        model_snapshot: ModelSnapshot | None = None,
        version: str = "",
    ) -> CompoundSummary:
        """Summarize a view across its inheritance chain.

        Args:
            xml_id: The base view xml_id.
            chain_views: [(module_name, ViewDef), ...] ordered base -> most-derived.
            model_snapshot: Optional model context.
            version: Odoo version string.
        """
        chain: list[ChainLink] = []

        for i, (module_name, view_def) in enumerate(chain_views):
            summary = self.summarize_view(view_def, model_snapshot, version)
            relation = "base" if i == 0 else "view_inherit"
            chain.append(ChainLink(summary=summary, relation=relation, source_module=module_name))

        return self._compose_chain("view", xml_id, chain)

    def summarize_model_inheritance(
        self,
        model: ModelSnapshot,
        base_models: dict[str, ModelSnapshot],
        version: str = "",
    ) -> CompoundSummary:
        """Summarize a model across its inheritance chain.

        Args:
            model: The final model snapshot.
            base_models: {model_name: ModelSnapshot} for parent models.
            version: Odoo version string.
        """
        target_key = model.name
        chain: list[ChainLink] = []

        # Add base models first
        for base_name, base_snap in base_models.items():
            summary = self.summarize_model(base_snap, version)
            chain.append(ChainLink(summary=summary, relation="base", source_module=base_name))

        # Add the model itself
        summary = self.summarize_model(model, version)
        chain.append(ChainLink(summary=summary, relation="delegation" if base_models else "base"))

        return self._compose_chain("model", target_key, chain)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse_json_response(text: str) -> dict:
    """Parse a JSON response from the LLM, handling markdown code blocks."""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text
        text = text.rsplit("```", 1)[0]
        text = text.strip()
    return json.loads(text)
