"""Tests for database service."""

import pytest

from sudoo.exceptions import InvalidDatabaseName
from sudoo.services.database import validate_database_name


class TestValidateDatabaseName:
    """Tests for validate_database_name function."""

    def test_valid_names(self):
        """Test that valid database names are accepted."""
        valid_names = [
            "mydb",
            "my_db",
            "my-db",
            "my.db",
            "MyDB",
            "mydb123",
            "123mydb",
            "a",
            "A1_b-c.d",
        ]
        for name in valid_names:
            # Should not raise
            validate_database_name(name)

    def test_invalid_names(self):
        """Test that invalid database names are rejected."""
        invalid_names = [
            "",
            "_mydb",  # starts with underscore
            "-mydb",  # starts with hyphen
            ".mydb",  # starts with dot
            "my db",  # contains space
            "my@db",  # contains special char
            "my/db",  # contains slash
        ]
        for name in invalid_names:
            with pytest.raises(InvalidDatabaseName):
                validate_database_name(name)
