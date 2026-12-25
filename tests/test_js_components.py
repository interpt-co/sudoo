"""What the index knows about OWL components, in the three ways in which Odoo versions write them."""

from __future__ import annotations

import textwrap

from sudoo.intelligence.js_components import Component, read_components


def components(code: str) -> dict[str, Component]:
    return {component.name: component for component in read_components(textwrap.dedent(code))}


def test_all_settings_of_a_component_and_none_of_its_neighbour():
    found = components(
        """
        export class Many2OneField extends Component {
            static template = "web.Many2OneField";
            static props = {
                ...standardFieldProps, // from another file: { not a brace
                canCreate: { type: Boolean, optional: true },
                "context": { type: Object, shape: { a: String, optional: true } },
                domain: [Array, Function],
                pattern: { validate: (value) => /[{"]/.test(value) },
            };
            setup() { this.text = "}"; }
        }

        class Neighbour extends Component {
            static template = "web.Neighbour";
            static props = ["size?", "slots", "*"];
            setup() { this.orm = useService("orm"); }
        }
        class Silent extends Many2OneField {}
        """
    )
    field = found["Many2OneField"]
    assert field.props == ["...standardFieldProps", "canCreate?", "context?", "domain", "pattern"]
    assert (field.template, field.services) == ("web.Many2OneField", [])
    neighbour = found["Neighbour"]
    assert (neighbour.props, neighbour.services) == (["size?", "slots", "*"], ["orm"])
    assert (found["Silent"].props, found["Silent"].template) == (None, "")


def test_settings_written_after_the_class():
    found = components(
        """
        class Pager extends Component { setup() { useState({}); } }
        Pager.template = "web.Pager";
        Pager.props = { offset: Number, "limit": Number, updateTotal: { type: Function, optional: true } };
        class Dialog extends Component {}
        Dialog.props = Pager.props;
        """
    )
    assert found["Pager"].props == ["offset", "limit", "updateTotal?"]
    assert (found["Pager"].template, found["Pager"].hooks) == ("web.Pager", ["useState"])
    assert found["Dialog"].props == ["...Pager.props"]


def test_settings_of_odoo_20():
    found = components(
        """
        export const fieldProps = {
            ...standardFieldProps,
            canOpen: t.boolean().optional(),
            domain: t.or([t.array(), t.function()]).optional(),
            name: t.string(),
        };
        class Field extends Component { props = useProps(fieldProps); }
        class Badge extends Component { props = useProps({ color: t.string(), size: t.number().optional(3) }); }
        class Other extends Component { props = useProps(standardFieldProps); }
        class Any extends Component { props = useProps(); }
        class Shaped extends Component { static shape = { a: t.string() }; props = useProps(this.constructor.shape); }
        """
    )
    assert found["Field"].props == ["...standardFieldProps", "canOpen?", "domain?", "name"]
    assert found["Badge"].props == ["color", "size?"]
    assert found["Other"].props == ["...standardFieldProps"]
    assert found["Any"].props == ["*"]
    assert found["Shaped"].props == ["a"]
