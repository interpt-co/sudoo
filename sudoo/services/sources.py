"""Source and knowledge base dependency resolution."""

from pathlib import Path

from sudoo.config import get_config
from sudoo.utils.paths import get_version_path
from sudoo.utils.terminal import info


def sources_exist(version: str) -> bool:
    """Check if Odoo source repos exist for a version."""
    return (get_version_path(version) / "odoo").is_dir()


def ensure_sources(version: str, repos: list[str] | None = None) -> Path:
    """Ensure Odoo sources exist, auto-pulling if missing.

    Returns the version path.
    """
    version_path = get_version_path(version)
    if sources_exist(version):
        return version_path

    info(f"Odoo {version} sources not found, pulling...")
    from sudoo.services.git import pull_odoo_repos

    pull_odoo_repos(version, repos=repos)
    return version_path


def ensure_knowledge_base(from_version: str, to_version: str) -> Path:
    """Ensure KB file exists for a version pair, auto-generating if missing.

    Returns the KB file path.
    """
    config = get_config()
    kb_file = config.kb_path / f"{from_version}_to_{to_version}.yaml"
    if kb_file.is_file():
        return kb_file

    ensure_sources(from_version)
    ensure_sources(to_version)

    info(f"Knowledge base not found, generating {from_version} -> {to_version}...")
    from sudoo.knowledge.generator import KnowledgeGenerator

    generator = KnowledgeGenerator(config.odoo_source_path)
    generator.generate(from_version, to_version)
    return kb_file
