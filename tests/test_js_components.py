"""What the index knows about the settings of OWL components, in all the ways in which Odoo versions write them."""

from __future__ import annotations

from textwrap import dedent

import pytest

from sudoo.intelligence.js_components import read_components

# The code, and the settings of each component. None: it has none of its own.
WAYS = {
    "static": (
        """
        export class Field extends Component {
            static template = "web.Field";
            static props = {
                ...standardFieldProps, // from another file: { not a brace
                canCreate: { type: Boolean, optional: true },
                shape: { type: Object, shape: { a: { type: String, optional: true } } },
                pattern: { validate: (value) => /[{"]/.test(value) },
            };
            setup() { this.text = "}"; }
        }
        // class Forgotten extends Component { static props = ["old"]; }
        class Neighbour extends Component { static props = ["size?", "slots", "*"]; }
        class Silent extends Field {}
        """,
        {
            "Field": ["...standardFieldProps", "canCreate?", "shape", "pattern"],
            "Neighbour": ["size?", "slots", "*"],
            "Silent": None,
        },
    ),
    "after the class": (
        """
        class Pager extends Component {}
        Pager.props = { offset: Number, updateTotal: { type: Function, optional: true } };
        class Dialog extends Component {}
        Dialog.props = Pager.props;
        class Line extends Dialog {}
        Line.props = Object.assign({}, Dialog.props, { index: { type: Number, optional: true } });
        class Record extends Dialog { static props = Dialog.props.concat(["depth", "is_readonly?"]); }
        """,
        {
            "Pager": ["offset", "updateTotal?"],
            "Dialog": ["...Pager.props"],
            "Line": ["...Dialog.props", "index?"],
            "Record": ["...Dialog.props", "depth", "is_readonly?"],
        },
    ),
    "Odoo 20": (
        """
        const fieldProps = {
            ...standardFieldProps,
            domain: t.or([t.array(), t.function()]).optional(),
            sources: t.array(t.object({ label: t.string().optional() })),
        };
        class Field extends Component { props = useProps(fieldProps); }
        class Any extends Component { props = useProps(); }
        class Dialog extends Component {
            static propsSchema = { size: t.string().optional(), slots: t.any() };
            props = useProps(this.constructor.propsSchema);
            modalRef = useProps.static("modalRef", t.signal(t.ref()).optional(() => signal.ref()));
        }
        class ActionDialog extends Dialog { static propsSchema = { ...dialogProps, action: t.any() }; }
        class HtmlDialog extends Dialog { html = useProps({ html: t.string() }); }
        class Notification extends Component { props = applyDefaults(useProps(Schema.toShape()), Schema); }
        """,
        {
            "Field": ["...standardFieldProps", "domain?", "sources"],
            "Any": ["*"],
            "Dialog": ["size?", "slots", "modalRef?"],
            "ActionDialog": ["...dialogProps", "action", "...Dialog"],  # the class it extends counts as well
            "HtmlDialog": ["html", "...Dialog"],
            "Notification": ["...Schema"],
        },
    ),
}


@pytest.mark.parametrize("way", WAYS)
def test_the_settings_of_a_component_and_none_of_its_neighbour(way):
    code, expected = WAYS[way]
    assert {component.name: component.props for component in read_components(dedent(code))} == expected
