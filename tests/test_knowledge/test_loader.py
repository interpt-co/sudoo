"""Tests for knowledge base loader."""

import pytest
import yaml

from sudoo.exceptions import KnowledgeError
from sudoo.knowledge.loader import KnowledgeLoader, VersionChanges, _parse_yaml


class TestParseYaml:
    """Tests for YAML parsing."""

    def test_parse_basic(self):
        """Test parsing a basic knowledge YAML."""
        data = {
            "version": {"from": "17.0", "to": "18.0"},
            "field_renames": [{"model": "sale.order", "old": "tax_id", "new": "tax_ids", "note": "renamed"}],
            "field_removals": [{"model": "sale.order", "field": "old_field", "note": "removed"}],
            "model_renames": [{"old": "old.model", "new": "new.model"}],
        }
        changes = _parse_yaml(data)
        assert changes.from_version == "17.0"
        assert changes.to_version == "18.0"
        assert len(changes.field_renames) == 1
        assert changes.field_renames[0].old == "tax_id"
        assert len(changes.field_removals) == 1
        assert len(changes.model_renames) == 1

    def test_parse_empty(self):
        """Test parsing empty data."""
        changes = _parse_yaml({})
        assert changes.from_version == ""
        assert len(changes.field_renames) == 0


class TestVersionChanges:
    """Tests for VersionChanges."""

    def test_merge(self):
        """Test merging two VersionChanges."""
        a = VersionChanges(from_version="16.0", to_version="17.0")
        a.field_renames.append(type("FieldRename", (), {"model": "m", "old": "a", "new": "b", "note": ""})())

        b = VersionChanges(from_version="17.0", to_version="18.0")
        b.field_renames.append(type("FieldRename", (), {"model": "m2", "old": "c", "new": "d", "note": ""})())

        a.merge(b)
        assert len(a.field_renames) == 2


def test_parse_gotchas():
    from sudoo.knowledge.loader import _parse_yaml

    data = {
        "version": {"from": "17.0", "to": "18.0"},
        "gotchas": [
            {
                "severity": "critical",
                "area": "sale",
                "description": "payment_term_id removed from sale.order",
                "migration": "Redirect to invoice payment term",
                "models": ["sale.order"],
                "since": "18.0",
            },
        ],
    }
    changes = _parse_yaml(data)
    assert len(changes.gotchas) == 1
    assert changes.gotchas[0].severity == "critical"
    assert changes.gotchas[0].area == "sale"
    assert changes.gotchas[0].models == ["sale.order"]


def test_gotchas_merge():
    from sudoo.knowledge.loader import Gotcha, VersionChanges

    a = VersionChanges(gotchas=[Gotcha(severity="critical", area="sale", description="x", migration="y")])
    b = VersionChanges(gotchas=[Gotcha(severity="warning", area="stock", description="z", migration="w")])
    a.merge(b)
    assert len(a.gotchas) == 2


class TestKnowledgeLoader:
    """Tests for KnowledgeLoader."""

    def test_list_transitions(self):
        """Test listing bundled transitions."""
        loader = KnowledgeLoader()
        transitions = loader.list_transitions()
        assert len(transitions) >= 2  # At least 16->17, 17->18
        assert ("16.0", "17.0") in transitions
        assert ("17.0", "18.0") in transitions

    def test_load_single_step(self):
        """Test loading a single version step."""
        loader = KnowledgeLoader()
        changes = loader.load("17.0", "18.0")
        assert changes.from_version == "17.0"
        assert changes.to_version == "18.0"
        assert len(changes.field_renames) > 0

    def test_load_multi_step(self):
        """Test loading across multiple version steps."""
        loader = KnowledgeLoader()
        changes = loader.load("16.0", "18.0")
        assert changes.from_version == "16.0"
        assert changes.to_version == "18.0"
        assert {rule.min_version for rule in changes.rules} == {"17.0", "18.0"}

    def test_a_field_renamed_twice_leads_to_its_last_name(self):
        renames = KnowledgeLoader().load("18.0", "20.0").field_renames
        names = {r.old: r.new for r in renames if r.model == "purchase.order.line"}
        assert names["product_uom"] == names["product_uom_id"] == "uom_id"

    def test_there_is_no_upgrade_to_the_same_or_an_older_version(self):
        for old, new in (("19.0", "19.0"), ("19.0", "18.0"), ("19.0", "next")):
            with pytest.raises(KnowledgeError):
                KnowledgeLoader().load(old, new)

    def test_import_file(self, tmp_path):
        """Test importing a custom knowledge file."""
        # Create a custom YAML file
        data = {
            "version": {"from": "15.0", "to": "16.0"},
            "field_renames": [{"model": "test.model", "old": "old_f", "new": "new_f"}],
        }
        custom_file = tmp_path / "15.0_to_16.0.yaml"
        custom_file.write_text(yaml.dump(data))

        loader = KnowledgeLoader()
        loader._user_data_dir = tmp_path / "kb"
        assert loader.import_file(custom_file) == ("15.0", "16.0")

        changes = loader.load("15.0", "16.0")
        assert [(r.model, r.old, r.new) for r in changes.field_renames] == [("test.model", "old_f", "new_f")]
        assert changes.missing_steps == []

    def test_guessed_lists_of_older_versions_are_not_read(self, tmp_path):
        """sudoo used to write lists it had guessed into the folder of the user, under this name."""
        guess = {"version": {"from": "18.0", "to": "19.0"}, "field_removals": [{"model": "a", "field": "guessed"}]}
        (tmp_path / "18.0_to_19.0.yaml").write_text(yaml.dump(guess))
        loader = KnowledgeLoader()
        loader._user_data_dir = tmp_path
        assert "guessed" not in {r.field for r in loader.load("18.0", "19.0").field_removals}

    def test_a_list_with_a_wrong_entry_is_refused(self, tmp_path):
        for i, data in enumerate(({"field_rename": []}, {"field_renames": [{"model": "a", "new": "b"}]}, {})):
            file = tmp_path / f"{i}.yaml"
            file.write_text(yaml.dump(data))
            with pytest.raises(KnowledgeError):
                KnowledgeLoader().import_file(file)
