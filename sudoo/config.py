"""Configuration management for sudoo."""

import os
from configparser import ConfigParser
from dataclasses import dataclass, field
from pathlib import Path

from sudoo.exceptions import ConfigError

# Default config directory
SUDOO_CONFIG_DIR = Path(os.environ.get("SUDOO_CONFIG_DIR", "~/.config/sudoo")).expanduser()

# Legacy config fallback
_LEGACY_CONFIG_DIR = Path(os.environ.get("ODEV_CONFIG_DIR", "~/.config/odev")).expanduser()


@dataclass
class SudooConfig:
    """Main sudoo configuration."""

    # Paths
    repos_path: Path = field(default_factory=lambda: Path("~/odoo").expanduser())
    dump_path: Path = field(default_factory=lambda: Path("~/odoo/dumps").expanduser())
    dev_path: Path = field(default_factory=lambda: Path("~/dev").expanduser())

    # Virtualenv settings
    use_pyenv: bool = False

    # Database settings
    pg_host: str = "localhost"
    pg_port: int = 5432
    pg_user: str = ""
    pg_password: str = ""

    # Odoo settings
    default_port: int = 8069
    system_odoo: bool = False  # Use system-installed odoo binary (no repos/venv)
    system_addons_path: str = ""  # Comma-separated addons paths for system mode

    # Knowledge base
    kb_path: Path = field(default_factory=lambda: SUDOO_CONFIG_DIR / "knowledge")
    odoo_source_path: Path = field(default_factory=lambda: Path("~/odoo").expanduser())

    @classmethod
    def _find_config_file(cls) -> Path | None:
        """Find the config file, checking sudoo first, then legacy fallback."""
        sudoo_cfg = SUDOO_CONFIG_DIR / "sudoo.cfg"
        if sudoo_cfg.exists():
            return sudoo_cfg

        legacy_cfg = _LEGACY_CONFIG_DIR / "odev.cfg"
        if legacy_cfg.exists():
            return legacy_cfg

        return None

    @classmethod
    def load(cls) -> "SudooConfig":
        """Load configuration from the config file."""
        config_file = cls._find_config_file()

        if config_file is None:
            return cls()

        parser = ConfigParser()
        parser.read(config_file)

        return cls(
            repos_path=Path(parser.get("paths", "odoo", fallback="~/odoo")).expanduser(),
            dump_path=Path(parser.get("paths", "dumps", fallback="~/odoo/dumps")).expanduser(),
            dev_path=Path(parser.get("paths", "dev", fallback="~/dev")).expanduser(),
            use_pyenv=parser.getboolean("venv", "use_pyenv", fallback=False),
            pg_host=parser.get("database", "host", fallback="localhost"),
            pg_port=parser.getint("database", "port", fallback=5432),
            pg_user=parser.get("database", "user", fallback=""),
            pg_password=parser.get("database", "password", fallback=""),
            default_port=parser.getint("odoo", "port", fallback=8069),
            system_odoo=parser.getboolean("odoo", "system_odoo", fallback=False),
            system_addons_path=parser.get("odoo", "addons_path", fallback=""),
            kb_path=Path(parser.get("knowledge", "path", fallback=str(SUDOO_CONFIG_DIR / "knowledge"))).expanduser(),
            odoo_source_path=Path(parser.get("knowledge", "odoo_source", fallback="~/odoo")).expanduser(),
        )


# Global config instance (lazy loaded)
_config: SudooConfig | None = None


def get_config() -> SudooConfig:
    """Get the global configuration instance."""
    global _config
    if _config is None:
        try:
            _config = SudooConfig.load()
        except Exception as e:
            raise ConfigError(f"Failed to load configuration: {e}") from e
    return _config
