"""Configuration management for sudoo."""

import os
from configparser import ConfigParser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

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

    # Pull check settings
    pull_check_max_days: int = 1

    # Database settings
    pg_host: str = "localhost"
    pg_port: int = 5432
    pg_user: str = ""
    pg_password: str = ""

    # Odoo settings
    default_port: int = 8069
    system_odoo: bool = False  # Use system-installed odoo binary (no repos/venv)
    system_addons_path: str = ""  # Comma-separated addons paths for system mode

    # LLM settings
    anthropic_api_key: str = ""
    llm_model: str = "claude-sonnet-4-5-20250929"

    # Knowledge base
    kb_path: Path = field(default_factory=lambda: SUDOO_CONFIG_DIR / "knowledge")
    odoo_source_path: Path = field(default_factory=lambda: Path("~/odoo").expanduser())

    # Migration settings
    migration_util: str = "custom"  # "custom" or "standard" (upgrade utils)

    # Workspace settings
    workspace_db_port: int = 5433
    workspace_screencast_port: int = 6080
    workspace_ui_port: int = 6090
    workspace_odoo_port: int = 8069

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

        # Read anthropic API key from env var first, then config
        api_key = os.environ.get("ANTHROPIC_API_KEY", "")
        if not api_key:
            api_key = parser.get("llm", "anthropic_api_key", fallback="")

        return cls(
            repos_path=Path(parser.get("paths", "odoo", fallback="~/odoo")).expanduser(),
            dump_path=Path(parser.get("paths", "dumps", fallback="~/odoo/dumps")).expanduser(),
            dev_path=Path(parser.get("paths", "dev", fallback="~/dev")).expanduser(),
            use_pyenv=parser.getboolean("venv", "use_pyenv", fallback=False),
            pull_check_max_days=parser.getint("pull_check", "max_days", fallback=1),
            pg_host=parser.get("database", "host", fallback="localhost"),
            pg_port=parser.getint("database", "port", fallback=5432),
            pg_user=parser.get("database", "user", fallback=""),
            pg_password=parser.get("database", "password", fallback=""),
            default_port=parser.getint("odoo", "port", fallback=8069),
            system_odoo=parser.getboolean("odoo", "system_odoo", fallback=False),
            system_addons_path=parser.get("odoo", "addons_path", fallback=""),
            anthropic_api_key=api_key,
            llm_model=parser.get("llm", "model", fallback="claude-sonnet-4-5-20250929"),
            kb_path=Path(parser.get("knowledge", "path", fallback=str(SUDOO_CONFIG_DIR / "knowledge"))).expanduser(),
            odoo_source_path=Path(parser.get("knowledge", "odoo_source", fallback="~/odoo")).expanduser(),
            migration_util=parser.get("migration", "util", fallback="custom"),
        )

    def save(self) -> None:
        """Save configuration to the config file."""
        SUDOO_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        config_file = SUDOO_CONFIG_DIR / "sudoo.cfg"

        parser = ConfigParser()

        parser["paths"] = {
            "odoo": str(self.repos_path),
            "dumps": str(self.dump_path),
            "dev": str(self.dev_path),
        }

        parser["venv"] = {
            "use_pyenv": str(self.use_pyenv).lower(),
        }

        parser["pull_check"] = {
            "max_days": str(self.pull_check_max_days),
        }

        parser["database"] = {
            "host": self.pg_host,
            "port": str(self.pg_port),
            "user": self.pg_user,
            "password": self.pg_password,
        }

        odoo_section = {
            "port": str(self.default_port),
        }
        if self.system_odoo:
            odoo_section["system_odoo"] = "true"
        if self.system_addons_path:
            odoo_section["addons_path"] = self.system_addons_path
        parser["odoo"] = odoo_section

        parser["llm"] = {
            "anthropic_api_key": self.anthropic_api_key,
            "model": self.llm_model,
        }

        parser["knowledge"] = {
            "path": str(self.kb_path),
            "odoo_source": str(self.odoo_source_path),
        }

        parser["migration"] = {
            "util": self.migration_util,
        }

        with open(config_file, "w") as f:
            parser.write(f)


class ConfigManager:
    """
    Light wrapper around configparser to write and retrieve configuration
    saved on disk. Used for persistent state (databases, pull checks, etc.).
    """

    def __init__(self, name: str, auto_save: bool = True):
        self.name = name
        self.path = SUDOO_CONFIG_DIR / f"{name}.cfg"
        self.parser = ConfigParser()
        self.auto_save = auto_save

        SUDOO_CONFIG_DIR.mkdir(parents=True, exist_ok=True)

        if not self.path.exists():
            self.path.touch()

        self.load()

    def load(self) -> ConfigParser:
        """Load the content of an existing config file."""
        self.parser.read(self.path)
        return self.parser

    def save(self) -> None:
        """Save the configuration file."""
        with open(self.path, "w") as f:
            self.parser.write(f)

    def get(self, section: str, key: str, default: Any = None) -> Any:
        """Get a value for a given key in a specific section."""
        return self.parser.get(section, key, fallback=default)

    def set(self, section: str, key: str, value: Any) -> None:
        """Set the value for a given key in a specific section."""
        if section not in self.parser:
            self.parser.add_section(section)
        self.parser.set(section, key, str(value))
        if self.auto_save:
            self.save()

    def delete(self, section: str, key: str | None = None) -> None:
        """Remove an option or a section from the config file."""
        if section in self.parser:
            if key:
                self.parser.remove_option(section, key)
            else:
                self.parser.remove_section(section)

        if self.auto_save:
            self.save()

    def sections(self) -> list[str]:
        """Return a list of section names, excluding DEFAULT."""
        return self.parser.sections()

    def has_section(self, section: str) -> bool:
        """Check if a section exists."""
        return self.parser.has_section(section)

    def items(self, section: str) -> list[tuple[str, str]]:
        """Return items in a section."""
        if not self.has_section(section):
            return []
        return list(self.parser.items(section))

    def __enter__(self) -> "ConfigManager":
        self.auto_save = False
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if not any((exc_type, exc_val, exc_tb)):
            self.save()
        self.auto_save = True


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
