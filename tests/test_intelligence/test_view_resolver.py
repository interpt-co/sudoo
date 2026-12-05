"""Tests for view inheritance resolution."""

import pytest

from sudoo.intelligence.module_parser import ViewDef
from sudoo.intelligence.view_resolver import ViewResolver


@pytest.fixture
def base_form_view():
    """A base form view."""
    return ViewDef(
        xml_id="base.view_partner_form",
        model="res.partner",
        view_type="form",
        arch="""<form string="Partner">
    <sheet>
        <group>
            <field name="name"/>
            <field name="email"/>
        </group>
    </sheet>
</form>""",
    )


@pytest.fixture
def inherit_view_xpath():
    """An inherit view using xpath."""
    return ViewDef(
        xml_id="custom.view_partner_form_inherit",
        model="res.partner",
        view_type="form",
        arch="""<data>
    <xpath expr="//field[@name='email']" position="after">
        <field name="phone"/>
    </xpath>
</data>""",
        inherit_id="base.view_partner_form",
        priority=20,
    )


@pytest.fixture
def inherit_view_field():
    """An inherit view using field matching."""
    return ViewDef(
        xml_id="custom.view_partner_form_inherit_field",
        model="res.partner",
        view_type="form",
        arch="""<data>
    <field name="name" position="before">
        <field name="ref"/>
    </field>
</data>""",
        inherit_id="base.view_partner_form",
        priority=25,
    )


@pytest.fixture
def inherit_view_replace():
    """An inherit view using replace position."""
    return ViewDef(
        xml_id="custom.view_partner_form_replace",
        model="res.partner",
        view_type="form",
        arch="""<data>
    <xpath expr="//field[@name='email']" position="replace">
        <field name="work_email"/>
    </xpath>
</data>""",
        inherit_id="base.view_partner_form",
        priority=30,
    )


@pytest.fixture
def inherit_view_attributes():
    """An inherit view using attributes position."""
    return ViewDef(
        xml_id="custom.view_partner_form_attrs",
        model="res.partner",
        view_type="form",
        arch="""<data>
    <xpath expr="//field[@name='name']" position="attributes">
        <attribute name="required">1</attribute>
        <attribute name="placeholder">Enter name</attribute>
    </xpath>
</data>""",
        inherit_id="base.view_partner_form",
        priority=15,
    )


@pytest.fixture
def base_list_view():
    """A base list view (no inheritors)."""
    return ViewDef(
        xml_id="base.view_partner_list",
        model="res.partner",
        view_type="list",
        arch="""<list>
    <field name="name"/>
    <field name="email"/>
</list>""",
    )


class TestViewResolverInit:
    def test_build_index(self, base_form_view, inherit_view_xpath):
        resolver = ViewResolver([base_form_view, inherit_view_xpath])
        assert resolver.get_view("base.view_partner_form") is base_form_view
        assert resolver.get_view("custom.view_partner_form_inherit") is inherit_view_xpath

    def test_get_view_not_found(self, base_form_view):
        resolver = ViewResolver([base_form_view])
        assert resolver.get_view("nonexistent") is None

    def test_get_all_base_views(self, base_form_view, base_list_view, inherit_view_xpath):
        resolver = ViewResolver([base_form_view, base_list_view, inherit_view_xpath])
        bases = resolver.get_all_base_views()
        base_ids = {v.xml_id for v in bases}
        assert "base.view_partner_form" in base_ids
        assert "base.view_partner_list" in base_ids
        assert "custom.view_partner_form_inherit" not in base_ids


class TestViewResolverResolve:
    def test_resolve_base_only(self, base_form_view):
        """Resolving a base view with no inheritors returns the original arch."""
        resolver = ViewResolver([base_form_view])
        result = resolver.resolve("base.view_partner_form")
        assert "<field" in result
        assert 'name="name"' in result
        assert 'name="email"' in result

    def test_resolve_with_xpath_after(self, base_form_view, inherit_view_xpath):
        """Resolve applies xpath position=after correctly."""
        resolver = ViewResolver([base_form_view, inherit_view_xpath])
        result = resolver.resolve("base.view_partner_form")
        assert 'name="phone"' in result
        # phone should appear after email
        email_pos = result.index('name="email"')
        phone_pos = result.index('name="phone"')
        assert phone_pos > email_pos

    def test_resolve_with_field_before(self, base_form_view, inherit_view_field):
        """Resolve applies field position=before correctly."""
        resolver = ViewResolver([base_form_view, inherit_view_field])
        result = resolver.resolve("base.view_partner_form")
        assert 'name="ref"' in result
        # ref should appear before name
        ref_pos = result.index('name="ref"')
        name_pos = result.index('name="name"')
        assert ref_pos < name_pos

    def test_resolve_with_replace(self, base_form_view, inherit_view_replace):
        """Resolve applies xpath position=replace correctly."""
        resolver = ViewResolver([base_form_view, inherit_view_replace])
        result = resolver.resolve("base.view_partner_form")
        assert 'name="work_email"' in result
        assert 'name="email"' not in result

    def test_resolve_with_attributes(self, base_form_view, inherit_view_attributes):
        """Resolve applies xpath position=attributes correctly."""
        resolver = ViewResolver([base_form_view, inherit_view_attributes])
        result = resolver.resolve("base.view_partner_form")
        assert 'required="1"' in result
        assert 'placeholder="Enter name"' in result

    def test_resolve_multiple_inherits(self, base_form_view, inherit_view_xpath, inherit_view_field):
        """Resolve applies multiple inherit views in priority order."""
        resolver = ViewResolver([base_form_view, inherit_view_xpath, inherit_view_field])
        result = resolver.resolve("base.view_partner_form")
        assert 'name="phone"' in result
        assert 'name="ref"' in result

    def test_resolve_not_found(self, base_form_view):
        resolver = ViewResolver([base_form_view])
        assert resolver.resolve("nonexistent") == ""

    def test_resolve_inside_position(self):
        """Resolve applies position=inside (append to target)."""
        base = ViewDef(
            xml_id="test.base",
            model="test.model",
            view_type="form",
            arch='<form><group name="main"></group></form>',
        )
        inherit = ViewDef(
            xml_id="test.inherit",
            model="test.model",
            view_type="form",
            arch="""<data>
    <xpath expr="//group[@name='main']" position="inside">
        <field name="added_field"/>
    </xpath>
</data>""",
            inherit_id="test.base",
        )
        resolver = ViewResolver([base, inherit])
        result = resolver.resolve("test.base")
        assert 'name="added_field"' in result


class TestViewResolverInheritanceChain:
    def test_simple_chain(self, base_form_view, inherit_view_xpath):
        resolver = ViewResolver([base_form_view, inherit_view_xpath])
        chain = resolver.get_inheritance_chain("base.view_partner_form")
        assert chain == ["base.view_partner_form", "custom.view_partner_form_inherit"]

    def test_no_children(self, base_list_view):
        resolver = ViewResolver([base_list_view])
        chain = resolver.get_inheritance_chain("base.view_partner_list")
        assert chain == ["base.view_partner_list"]

    def test_multi_level_chain(self):
        """Test three-level inheritance chain."""
        base = ViewDef(
            xml_id="base.view",
            model="res.partner",
            view_type="form",
            arch="<form><field name='name'/></form>",
        )
        child1 = ViewDef(
            xml_id="mod1.view",
            model="res.partner",
            view_type="form",
            arch="""<xpath expr="//field[@name='name']" position="after">
                <field name="phone"/>
            </xpath>""",
            inherit_id="base.view",
            priority=10,
        )
        child2 = ViewDef(
            xml_id="mod2.view",
            model="res.partner",
            view_type="form",
            arch="""<xpath expr="//field[@name='phone']" position="after">
                <field name="fax"/>
            </xpath>""",
            inherit_id="mod1.view",
            priority=10,
        )
        resolver = ViewResolver([base, child1, child2])
        chain = resolver.get_inheritance_chain("base.view")
        assert "base.view" in chain
        assert "mod1.view" in chain
        assert "mod2.view" in chain

    def test_not_found_chain(self, base_form_view):
        resolver = ViewResolver([base_form_view])
        assert resolver.get_inheritance_chain("nonexistent") == []


class TestViewResolverGetChildren:
    def test_get_children(self, base_form_view, inherit_view_xpath, inherit_view_field):
        resolver = ViewResolver([base_form_view, inherit_view_xpath, inherit_view_field])
        children = resolver.get_children("base.view_partner_form")
        child_ids = {v.xml_id for v in children}
        assert "custom.view_partner_form_inherit" in child_ids
        assert "custom.view_partner_form_inherit_field" in child_ids

    def test_get_children_none(self, base_list_view):
        resolver = ViewResolver([base_list_view])
        assert resolver.get_children("base.view_partner_list") == []

    def test_children_sorted_by_priority(self, base_form_view, inherit_view_xpath, inherit_view_attributes):
        """Children should be sorted by priority."""
        resolver = ViewResolver([base_form_view, inherit_view_xpath, inherit_view_attributes])
        children = resolver.get_children("base.view_partner_form")
        priorities = [c.priority for c in children]
        assert priorities == sorted(priorities)


class TestViewResolverXmlIdFallback:
    """Tests for bare vs. prefixed xml_id fallback resolution."""

    def test_resolve_with_bare_xml_id(self):
        """A view with bare xml_id can be resolved by bare AND prefixed key."""
        view = ViewDef(
            xml_id="view_partner_form",
            model="res.partner",
            view_type="form",
            arch="<form><field name='name'/></form>",
        )
        resolver = ViewResolver([view])
        # Bare lookup must work
        result_bare = resolver.resolve("view_partner_form")
        assert 'name="name"' in result_bare
        # Prefixed lookup must also work via fallback
        result_prefixed = resolver.resolve("base.view_partner_form")
        assert 'name="name"' in result_prefixed

    def test_inheritance_with_mixed_prefixes(self):
        """Base view with prefixed xml_id; child with prefixed inherit_id — resolves correctly."""
        base = ViewDef(
            xml_id="base.view_partner_form",
            model="res.partner",
            view_type="form",
            arch="<form><field name='name'/></form>",
        )
        child = ViewDef(
            xml_id="custom.view_partner_form_inherit",
            model="res.partner",
            view_type="form",
            arch="""<data>
    <xpath expr="//field[@name='name']" position="after">
        <field name="phone"/>
    </xpath>
</data>""",
            inherit_id="base.view_partner_form",
            priority=20,
        )
        resolver = ViewResolver([base, child])
        result = resolver.resolve("base.view_partner_form")
        assert 'name="name"' in result
        assert 'name="phone"' in result

    def test_inheritance_with_bare_inherit_id(self):
        """Child uses bare inherit_id but base has prefixed xml_id — resolves correctly."""
        base = ViewDef(
            xml_id="base.view_partner_form",
            model="res.partner",
            view_type="form",
            arch="<form><field name='name'/></form>",
        )
        child = ViewDef(
            xml_id="custom.view_partner_form_inherit",
            model="res.partner",
            view_type="form",
            arch="""<data>
    <xpath expr="//field[@name='name']" position="after">
        <field name="phone"/>
    </xpath>
</data>""",
            inherit_id="view_partner_form",  # bare — no module prefix
            priority=20,
        )
        resolver = ViewResolver([base, child])
        result = resolver.resolve("base.view_partner_form")
        assert 'name="name"' in result
        assert 'name="phone"' in result

    def test_get_inheritance_chain_with_mixed_ids(self):
        """get_inheritance_chain includes both base and child when ids are mixed."""
        base = ViewDef(
            xml_id="base.view_partner_form",
            model="res.partner",
            view_type="form",
            arch="<form><field name='name'/></form>",
        )
        child = ViewDef(
            xml_id="custom.view_partner_form_inherit",
            model="res.partner",
            view_type="form",
            arch='<data><xpath expr="//field[@name=\'name\']" position="after"><field name="phone"/></xpath></data>',
            inherit_id="view_partner_form",  # bare inherit_id
            priority=20,
        )
        resolver = ViewResolver([base, child])
        chain = resolver.get_inheritance_chain("base.view_partner_form")
        assert "base.view_partner_form" in chain
        assert "custom.view_partner_form_inherit" in chain
