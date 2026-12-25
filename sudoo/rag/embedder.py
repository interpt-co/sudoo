"""Embedding wrapper for the Odoo RAG subsystem."""

from __future__ import annotations

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    SentenceTransformer = None

MODEL_NAME = "nomic-ai/nomic-embed-text-v1.5"
EMBEDDING_DIM = 768
BATCH_SIZE = 64
# nomic-embed-text requires task prefix for best results
SEARCH_PREFIX = "search_query: "
DOCUMENT_PREFIX = "search_document: "


class OdooEmbedder:
    """Wraps a SentenceTransformer model to produce embeddings for Odoo RAG chunks."""

    def __init__(self, model_name: str = MODEL_NAME) -> None:
        if SentenceTransformer is None:
            raise ImportError("sentence-transformers is required. `sudoo rag status` says how to install it.")
        self._model_name = model_name
        self._model: SentenceTransformer | None = None

    def _get_model(self) -> SentenceTransformer:
        """Return the loaded model, initialising it lazily on first call."""
        if self._model is None:
            self._model = SentenceTransformer(self._model_name, trust_remote_code=True)
        return self._model

    def embed(self, texts: list[str], is_query: bool = False) -> list[list[float]]:
        """Embed a list of texts and return a list of float vectors.

        Args:
            texts: Raw text strings to embed.
            is_query: When True, apply the query prefix instead of the document prefix.

        Returns:
            A list of embedding vectors, one per input text.
        """
        if not texts:
            return []
        prefix = SEARCH_PREFIX if is_query else DOCUMENT_PREFIX
        prefixed = [prefix + t for t in texts]
        model = self._get_model()
        embeddings = model.encode(prefixed, batch_size=BATCH_SIZE, show_progress_bar=False)
        return [emb.tolist() for emb in embeddings]

    def embed_query(self, query: str) -> list[float]:
        """Embed a single query string using the query task prefix.

        Args:
            query: The query string to embed.

        Returns:
            A single embedding vector.
        """
        return self.embed([query], is_query=True)[0]
