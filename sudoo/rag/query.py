"""Query expansion and search orchestration for the Odoo RAG subsystem."""

from __future__ import annotations

from sudoo.rag.embedder import OdooEmbedder
from sudoo.rag.models import SearchResult
from sudoo.rag.store import OdooRAGStore

# Odoo model name → common name mapping for query expansion
ODOO_SYNONYMS: dict[str, list[str]] = {
    "account.move": ["invoice", "bill", "journal entry", "credit note", "debit note", "refund"],
    "account.move.line": ["invoice line", "journal item", "move line"],
    "account.payment": ["payment", "pay"],
    "account.account": ["account", "chart of accounts", "COA"],
    "account.journal": ["journal"],
    "account.tax": ["tax", "VAT"],
    "sale.order": ["sale order", "SO", "quotation", "sales order"],
    "sale.order.line": ["sale order line", "SO line", "sale line"],
    "purchase.order": ["purchase order", "PO", "RFQ"],
    "purchase.order.line": ["purchase order line", "PO line"],
    "stock.picking": ["delivery", "receipt", "transfer", "picking", "shipment"],
    "stock.move": ["stock move", "inventory move"],
    "stock.quant": ["stock level", "inventory level", "quant"],
    "stock.warehouse": ["warehouse"],
    "stock.location": ["stock location", "location"],
    "product.product": ["product", "variant"],
    "product.template": ["product template"],
    "res.partner": ["partner", "customer", "vendor", "supplier", "contact"],
    "res.users": ["user", "users"],
    "res.company": ["company"],
    "res.currency": ["currency"],
    "hr.employee": ["employee"],
    "hr.leave": ["leave", "time off", "holiday"],
    "project.project": ["project"],
    "project.task": ["task"],
    "crm.lead": ["lead", "opportunity", "CRM"],
    "mail.message": ["message", "chatter"],
    "ir.model": ["model registry"],
    "ir.ui.view": ["view", "UI view"],
    "ir.actions.act_window": ["window action", "action"],
    "ir.cron": ["cron", "scheduled action"],
}

# Build reverse index: common name → model names
_REVERSE_SYNONYMS: dict[str, list[str]] = {}
for _model, _synonyms in ODOO_SYNONYMS.items():
    for _syn in _synonyms:
        _REVERSE_SYNONYMS.setdefault(_syn.lower(), []).append(_model)


class QueryExpander:
    """Expands a raw query string into a list of semantically equivalent queries.

    Uses a curated synonym table that maps Odoo technical model names to their
    common business names (and vice-versa), so that searches for "invoice" also
    retrieve chunks indexed under "account.move".
    """

    def expand(self, query: str) -> list[str]:
        """Return an ordered, deduplicated list of query variants for *query*.

        Args:
            query: The raw user query string.

        Returns:
            A list of query strings starting with the original query, followed
            by any expansions derived from the synonym table.
        """
        queries = [query]
        query_lower = query.lower().strip()

        # If query IS a model name, add its synonyms
        if query_lower in ODOO_SYNONYMS:
            queries.extend(ODOO_SYNONYMS[query_lower])
            queries.append(query_lower.replace(".", "_"))

        # If query matches a synonym, add the model name(s)
        if query_lower in _REVERSE_SYNONYMS:
            for model in _REVERSE_SYNONYMS[query_lower]:
                queries.append(model)
                queries.append(model.replace(".", "_"))

        # Check if any synonym appears as substring in query
        for synonym, models in _REVERSE_SYNONYMS.items():
            if synonym in query_lower and synonym != query_lower:
                for model in models:
                    queries.append(f"{model} {query}")

        # Dotted → underscore and vice versa
        if "." in query:
            queries.append(query.replace(".", "_"))
        if "_" in query and "." not in query:
            dotted = query.replace("_", ".")
            if dotted in ODOO_SYNONYMS:
                queries.append(dotted)
                queries.extend(ODOO_SYNONYMS[dotted])

        return list(dict.fromkeys(queries))  # deduplicate preserving order


class OdooRAGQuery:
    """High-level search interface that combines query expansion with vector search.

    Expands the user query into multiple variants, embeds each variant, and
    merges the results keeping the highest score per chunk.
    """

    def __init__(self, store: OdooRAGStore, embedder: OdooEmbedder) -> None:
        self._store = store
        self._embedder = embedder
        self._expander = QueryExpander()

    def search(
        self,
        query: str,
        version: str,
        limit: int = 10,
        module: str | None = None,
        chunk_types: list[str] | None = None,
        model: str | None = None,
    ) -> list[SearchResult]:
        """Search the RAG index for chunks relevant to *query*.

        Expands the query using :class:`QueryExpander`, embeds every variant,
        and merges results across all expanded queries, keeping only the best
        score per chunk.  Returns up to *limit* results sorted by score
        descending.

        Args:
            query: Raw user query string.
            version: Odoo version string identifying the target index.
            limit: Maximum number of results to return.
            module: Restrict results to a specific Odoo module name.
            chunk_types: Restrict results to these chunk type strings.
            model: Restrict results to a specific Odoo model name.

        Returns:
            A list of :class:`~sudoo.rag.models.SearchResult` objects sorted
            by relevance score descending.
        """
        expanded = self._expander.expand(query)

        # Embed all expanded queries and search with each
        all_results: dict[str, SearchResult] = {}
        for q in expanded:
            vector = self._embedder.embed_query(q)
            results = self._store.search(
                version,
                vector,
                limit=limit * 2,
                module=module,
                chunk_types=chunk_types,
                model=model,
            )
            for r in results:
                if r.chunk.id not in all_results or r.score > all_results[r.chunk.id].score:
                    all_results[r.chunk.id] = r

        # Sort by score descending, return top limit
        sorted_results = sorted(all_results.values(), key=lambda r: r.score, reverse=True)
        return sorted_results[:limit]
