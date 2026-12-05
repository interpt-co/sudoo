import pytest

from sudoo.rag.models import Chunk
from sudoo.rag.store import OdooRAGStore


@pytest.fixture
def store(tmp_path):
    return OdooRAGStore(base_path=tmp_path)


@pytest.fixture
def sample_chunks():
    return [
        Chunk(
            version="18.0",
            module="account",
            model="account.move",
            chunk_type="model_snapshot",
            source_file="addons/account/models/account_move.py",
            name="account.move",
            content="Model account.move: Represents journal entries and invoices.",
        ),
        Chunk(
            version="18.0",
            module="account",
            model="account.move",
            chunk_type="field_detail",
            source_file="addons/account/models/account_move.py",
            name="amount_total",
            content="Field amount_total: Monetary field storing invoice total amount.",
        ),
        Chunk(
            version="18.0",
            module="sale",
            model="sale.order",
            chunk_type="model_snapshot",
            source_file="addons/sale/models/sale_order.py",
            name="sale.order",
            content="Model sale.order: Represents sales orders and quotations.",
        ),
    ]


def test_create_version_db(store):
    store.create_version("18.0")
    assert store.version_exists("18.0")
    assert not store.version_exists("17.0")


def test_upsert_and_search(store, sample_chunks):
    store.create_version("18.0")
    vectors = [[0.1] * 768, [0.2] * 768, [0.3] * 768]  # fake embeddings
    store.upsert_chunks("18.0", sample_chunks, vectors)
    results = store.search("18.0", [0.1] * 768, limit=2)
    assert len(results) == 2
    assert all(r.score is not None for r in results)


def test_search_with_filters(store, sample_chunks):
    store.create_version("18.0")
    vectors = [[0.1] * 768, [0.2] * 768, [0.9] * 768]
    store.upsert_chunks("18.0", sample_chunks, vectors)
    results = store.search("18.0", [0.9] * 768, limit=10, module="sale")
    assert all(r.chunk.module == "sale" for r in results)


def test_search_with_chunk_type_filter(store, sample_chunks):
    store.create_version("18.0")
    vectors = [[0.1] * 768, [0.2] * 768, [0.3] * 768]
    store.upsert_chunks("18.0", sample_chunks, vectors)
    results = store.search("18.0", [0.1] * 768, limit=10, chunk_types=["model_snapshot"])
    assert all(r.chunk.chunk_type == "model_snapshot" for r in results)


def test_delete_version(store, sample_chunks):
    store.create_version("18.0")
    vectors = [[0.1] * 768, [0.2] * 768, [0.3] * 768]
    store.upsert_chunks("18.0", sample_chunks, vectors)
    store.delete_version("18.0")
    assert not store.version_exists("18.0")


def test_get_stats(store, sample_chunks):
    store.create_version("18.0")
    vectors = [[0.1] * 768, [0.2] * 768, [0.3] * 768]
    store.upsert_chunks("18.0", sample_chunks, vectors)
    stats = store.get_stats("18.0")
    assert stats.version == "18.0"
    assert stats.num_chunks == 3
    assert stats.num_modules == 2
    assert stats.num_models == 2


def test_list_versions(store, sample_chunks):
    store.create_version("18.0")
    store.create_version("17.0")
    versions = store.list_versions()
    assert "18.0" in versions
    assert "17.0" in versions
