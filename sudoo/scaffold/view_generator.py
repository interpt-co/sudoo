"""View XML generator."""


class ViewGenerator:
    """Generate Odoo view XML definitions."""

    def __init__(self, version: str = "19.0"):
        self.version = version
        self._major = int(version.split(".")[0])

    def generate_views(self, module_path, model_name: str, view_types: list[str]) -> None:
        """Generate view files for a model within an existing module."""
        from sudoo.intelligence.module_parser import parse_models

        models = parse_models(module_path)
        model = models.get(model_name)
        if not model:
            field_specs = []
        else:
            field_specs = [
                {"name": fname, "type": fdef.field_type, "string": fdef.string} for fname, fdef in model.fields.items()
            ]

        module_name = module_path.name
        xml_content = self.generate_views_xml(module_name, model_name, field_specs, view_types)

        if xml_content:
            views_dir = module_path / "views"
            views_dir.mkdir(exist_ok=True)
            model_technical = model_name.replace(".", "_")
            view_file = views_dir / f"{model_technical}_views.xml"
            view_file.write_text(xml_content)

    def generate_views_xml(
        self,
        module_name: str,
        model_name: str,
        fields: list[dict],
        view_types: list[str],
    ) -> str:
        """Generate XML content with view definitions.

        fields: list of dicts with name, type, string keys
        """
        model_technical = model_name.replace(".", "_")
        parts = ['<?xml version="1.0" encoding="utf-8"?>', "<odoo>", ""]

        for vtype in view_types:
            if vtype == "form":
                parts.append(self._render_form(module_name, model_name, model_technical, fields))
            elif vtype in ("list", "tree"):
                parts.append(self._render_list(module_name, model_name, model_technical, fields))
            elif vtype == "search":
                parts.append(self._render_search(module_name, model_name, model_technical, fields))
            elif vtype == "kanban":
                parts.append(self._render_kanban(module_name, model_name, model_technical, fields))
            parts.append("")

        # Action and menu
        parts.append(self._render_action(module_name, model_name, model_technical))
        parts.append("")
        parts.append(self._render_menu(module_name, model_technical))
        parts.append("")
        parts.append("</odoo>")
        parts.append("")

        return "\n".join(parts)

    def _render_form(self, module: str, model: str, technical: str, fields: list[dict]) -> str:
        """Render a form view."""
        xml_id = f"{module}.view_{technical}_form"
        field_lines = []
        for f in fields:
            fname = f.get("name", "")
            if fname:
                field_lines.append(f'                        <field name="{fname}"/>')

        field_block = "\n".join(field_lines) if field_lines else '                        <field name="name"/>'

        return f"""    <record id="{xml_id}" model="ir.ui.view">
        <field name="name">{technical}.form</field>
        <field name="model">{model}</field>
        <field name="arch" type="xml">
            <form string="{model.replace(".", " ").title()}">
                <sheet>
                    <group>
                        <group>
{field_block}
                        </group>
                    </group>
                </sheet>
            </form>
        </field>
    </record>"""

    def _render_list(self, module: str, model: str, technical: str, fields: list[dict]) -> str:
        """Render a list/tree view."""
        xml_id = f"{module}.view_{technical}_list"
        # Use <list> for >= 17.0, <tree> for older
        tag = "list" if self._major >= 17 else "tree"

        field_lines = []
        for f in fields:
            fname = f.get("name", "")
            if fname:
                field_lines.append(f'            <field name="{fname}"/>')

        field_block = "\n".join(field_lines) if field_lines else '            <field name="name"/>'

        return f"""    <record id="{xml_id}" model="ir.ui.view">
        <field name="name">{technical}.list</field>
        <field name="model">{model}</field>
        <field name="arch" type="xml">
            <{tag}>
{field_block}
            </{tag}>
        </field>
    </record>"""

    def _render_search(self, module: str, model: str, technical: str, fields: list[dict]) -> str:
        """Render a search view."""
        xml_id = f"{module}.view_{technical}_search"

        field_lines = []
        filter_lines = []
        for f in fields:
            fname = f.get("name", "")
            ftype = f.get("type", "").lower()
            if fname:
                field_lines.append(f'            <field name="{fname}"/>')
                if ftype in ("many2one", "selection"):
                    filter_lines.append(
                        f'            <filter string="By {fname.replace("_", " ").title()}" '
                        f"name=\"group_{fname}\" context=\"{{'group_by': '{fname}'}}\" />"
                    )

        field_block = "\n".join(field_lines) if field_lines else '            <field name="name"/>'
        group_block = ""
        if filter_lines:
            group_block = (
                '\n            <group expand="0" string="Group By">\n'
                + "\n".join(filter_lines)
                + "\n            </group>"
            )

        return f"""    <record id="{xml_id}" model="ir.ui.view">
        <field name="name">{technical}.search</field>
        <field name="model">{model}</field>
        <field name="arch" type="xml">
            <search>
{field_block}{group_block}
            </search>
        </field>
    </record>"""

    def _render_kanban(self, module: str, model: str, technical: str, fields: list[dict]) -> str:
        """Render a kanban view."""
        xml_id = f"{module}.view_{technical}_kanban"

        field_defs = []
        for f in fields[:5]:
            fname = f.get("name", "")
            if fname:
                field_defs.append(f'            <field name="{fname}"/>')

        field_block = "\n".join(field_defs) if field_defs else '            <field name="name"/>'

        # Get first field name for display
        first_field = fields[0]["name"] if fields else "name"

        return f"""    <record id="{xml_id}" model="ir.ui.view">
        <field name="name">{technical}.kanban</field>
        <field name="model">{model}</field>
        <field name="arch" type="xml">
            <kanban>
{field_block}
                <templates>
                    <t t-name="card">
                        <field name="{first_field}"/>
                    </t>
                </templates>
            </kanban>
        </field>
    </record>"""

    def _render_action(self, module: str, model: str, technical: str) -> str:
        """Render the window action."""
        return f"""    <record id="{module}.action_{technical}" model="ir.actions.act_window">
        <field name="name">{model.replace(".", " ").title()}</field>
        <field name="res_model">{model}</field>
        <field name="view_mode">list,form</field>
    </record>"""

    def _render_menu(self, module: str, technical: str) -> str:
        """Render menu items."""
        return f"""    <menuitem id="{module}.menu_{technical}_root"
              name="{technical.replace("_", " ").title()}"
              sequence="10"/>
    <menuitem id="{module}.menu_{technical}"
              name="{technical.replace("_", " ").title()}"
              parent="{module}.menu_{technical}_root"
              action="{module}.action_{technical}"
              sequence="10"/>"""
