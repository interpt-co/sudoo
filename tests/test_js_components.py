"""What the index knows about OWL components, in all the ways in which Odoo versions write them."""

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
                "context": { type: Object, optional: true },
                shape: { type: Object, shape: { a: { type: String, optional: true } } },
                domain: [Array, Function],
                pattern: { validate: (value) => /[{"]/.test(value) },
            };
            setup() { this.text = "}"; }
        }
        // class Forgotten extends Component { static props = ["old"]; }

        class Neighbour extends Component {
            static template = "web.Neighbour";
            static props = ["size?", "slots", "*"];
            setup() { this.orm = useService("orm"); }
        }
        class Silent extends Many2OneField {}
        """
    )
    field = found["Many2OneField"]
    assert field.props == ["...standardFieldProps", "canCreate?", "context?", "shape", "domain", "pattern"]
    assert (field.template, field.services) == ("web.Many2OneField", [])
    neighbour = found["Neighbour"]
    assert (neighbour.props, neighbour.services) == (["size?", "slots", "*"], ["orm"])
    assert (found["Silent"].props, found["Silent"].template) == (None, "")
    assert "Forgotten" not in found


def test_settings_written_after_the_class():
    found = components(
        """
        class Pager extends Component { setup() { useState({}); } }
        Pager.template = "web.Pager";
        Pager.props = { offset: Number, "limit": Number, updateTotal: { type: Function, optional: true } };
        class Dialog extends Component {}
        Dialog.props = Pager.props;
        class Line extends Dialog {}
        Line.props = Object.assign({}, Dialog.props, { index: { type: Number, optional: true } });
        class Record extends Dialog { static props = Dialog.props.concat(["depth", "is_readonly?"]); }
        """
    )
    assert found["Pager"].props == ["offset", "limit", "updateTotal?"]
    assert (found["Pager"].template, found["Pager"].hooks) == ("web.Pager", ["useState"])
    assert found["Dialog"].props == ["...Pager.props"]
    assert found["Line"].props == ["...Dialog.props", "index?"]
    assert found["Record"].props == ["...Dialog.props", "depth", "is_readonly?"]


def test_settings_of_odoo_20():
    found = components(
        """
        export const fieldProps = {
            ...standardFieldProps,
            canOpen: t.boolean().optional(),
            domain: t.or([t.array(), t.function()]).optional(),
            name: t.string(),
            sources: t.array(t.object({ label: t.string().optional() })),
        };
        class Field extends Component { props = useProps(fieldProps); }
        class Badge extends Component { props = useProps({ color: t.string(), size: t.number().optional(3) }); }
        class Other extends Component { props = useProps(standardFieldProps); }
        class Any extends Component { props = useProps(); }
        class Shaped extends Component { static shape = { a: t.string() }; props = useProps(this.constructor.shape); }
        """
    )
    assert found["Field"].props == ["...standardFieldProps", "canOpen?", "domain?", "name", "sources"]
    assert found["Badge"].props == ["color", "size?"]
    assert found["Other"].props == ["...standardFieldProps"]
    assert found["Any"].props == ["*"]
    assert found["Shaped"].props == ["a"]


def test_every_way_in_which_a_component_of_odoo_20_declares_settings():
    found = components(
        """
        const dialogProps = { size: t.string().optional(), slots: t.any() };
        class Dialog extends Component {
            static propsSchema = dialogProps;
            static colorType = t.number().optional(0);
            props = useProps(this.constructor.propsSchema);
            color = useProps({ color: this.constructor.colorType });
            // The element is owned by the parent or local.
            modalRef = useProps.static(
                "modalRef",
                t.signal(t.ref()).optional(() => signal.ref())
            );
            root = useProps.static("root", t.object({ size: t.number().optional() }));
        }
        class ActionDialog extends Dialog { static propsSchema = { ...dialogProps, action: t.any() }; }
        class HtmlDialog extends Dialog { html = useProps({ html: t.string() }); }
        class SilentDialog extends Dialog { static defaultProps = { size: "xl" }; }
        class Selection extends Component { props = props({ ...standardFieldProps, propertyName: String }); }
        class Notification extends Component { props = applyDefaults(useProps(Schema.toShape()), Schema); }
        """
    )
    assert found["Dialog"].props == ["size?", "slots", "color?", "modalRef?", "root"]
    # The calls in the class it extends count as well.
    assert found["ActionDialog"].props == ["...dialogProps", "action", "...Dialog"]
    assert found["HtmlDialog"].props == ["html", "...Dialog"]
    assert found["SilentDialog"].props is None
    assert found["Selection"].props == ["...standardFieldProps", "propertyName"]
    assert found["Notification"].props == ["...Schema"]
