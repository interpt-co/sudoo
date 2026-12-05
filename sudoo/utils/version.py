"""Odoo version parsing utilities."""

import re
from dataclasses import dataclass
from functools import total_ordering

from sudoo.exceptions import InvalidVersion, UnsupportedVersion

# Minimum supported Odoo version
MIN_SUPPORTED_VERSION = (16, 0)

# Python version mapping for Odoo versions
ODOO_PYTHON_VERSIONS: dict[int, str] = {
    19: "3.12",
    18: "3.11",
    17: "3.10",
    16: "3.10",
}


@total_ordering
@dataclass
class OdooVersion:
    """Represents a parsed Odoo version."""

    major: int
    minor: int
    is_saas: bool = False

    def __str__(self) -> str:
        if self.is_saas:
            return f"saas~{self.major}.{self.minor}"
        if self.minor == 0:
            return f"{self.major}.0"
        return f"{self.major}.{self.minor}"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, OdooVersion):
            return NotImplemented
        return (self.major, self.minor) == (other.major, other.minor)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, OdooVersion):
            return NotImplemented
        return (self.major, self.minor) < (other.major, other.minor)

    def __hash__(self) -> int:
        return hash((self.major, self.minor, self.is_saas))

    @property
    def branch(self) -> str:
        """Get the git branch name for this version."""
        if self.is_saas:
            return f"saas-{self.major}.{self.minor}"
        return f"{self.major}.0"

    @property
    def python_version(self) -> str:
        """Get the recommended Python version for this Odoo version."""
        py_version = ODOO_PYTHON_VERSIONS.get(self.major)
        if py_version is None:
            if self.major > max(ODOO_PYTHON_VERSIONS.keys()):
                # Future versions: use latest known Python
                return ODOO_PYTHON_VERSIONS[max(ODOO_PYTHON_VERSIONS.keys())]
            raise InvalidVersion(f"No Python version mapping for Odoo {self.major}")
        return py_version

    def is_supported(self) -> bool:
        """Check if this version is supported by sudoo."""
        return (self.major, self.minor) >= MIN_SUPPORTED_VERSION


def parse_version(version_str: str) -> OdooVersion:
    """
    Parse a version string into an OdooVersion object.

    Supports formats:
    - "16.0", "17.0" - Standard versions
    - "saas~16.1", "saas-16.1" - SaaS versions
    - "16", "17" - Short form (assumes .0)
    """
    version_str = version_str.strip().lower()

    # Handle master
    if version_str == "master":
        # Master is the latest version + 1
        latest = max(ODOO_PYTHON_VERSIONS.keys())
        return OdooVersion(major=latest + 1, minor=0)

    # Check for saas prefix
    is_saas = False
    if version_str.startswith("saas"):
        is_saas = True
        # Remove saas prefix (handles saas~, saas-, saas+)
        version_str = re.sub(r"^saas[-~+]?", "", version_str)

    # Parse major.minor
    match = re.match(r"^(\d+)(?:\.(\d+))?$", version_str)
    if not match:
        raise InvalidVersion(f"Invalid version format: {version_str}")

    major = int(match.group(1))
    minor = int(match.group(2)) if match.group(2) else 0

    return OdooVersion(major=major, minor=minor, is_saas=is_saas)


def validate_version(version_str: str) -> OdooVersion:
    """Parse and validate that the version is supported."""
    version = parse_version(version_str)
    if not version.is_supported():
        raise UnsupportedVersion(
            f"Odoo {version} is not supported. "
            f"Minimum supported version is {MIN_SUPPORTED_VERSION[0]}.{MIN_SUPPORTED_VERSION[1]}"
        )
    return version


def get_python_version(version_str: str) -> str:
    """Get the Python version for an Odoo version string."""
    version = parse_version(version_str)
    return version.python_version


def version_to_branch(version_str: str) -> str:
    """Convert a version string to a git branch name."""
    version = parse_version(version_str)
    return version.branch


def branch_to_version(branch: str) -> str:
    """Convert a git branch name to a version string."""
    if branch == "master":
        return "master"

    # Handle saas-X.Y format
    if branch.startswith("saas-"):
        return "saas~" + branch[5:]

    # Handle X.0 format
    return branch
