"""Search in the Odoo code by meaning. Optional: needs the packages of sudoo[rag]."""

from importlib.util import find_spec


def is_installed() -> bool:
    """Only looks for the packages. Importing them takes seconds."""
    return all(find_spec(name) for name in ("lancedb", "sentence_transformers"))
