"""Model code generator - conjuring Python models from the void."""

from sudoo.exceptions import ScaffoldError

# Mapping of simplified type names to Odoo field types
FIELD_TYPE_MAP = {
    "string": "Char",
    "text": "Text",
    "html": "Html",
    "integer": "Integer",
    "float": "Float",
    "monetary": "Monetary",
    "boolean": "Boolean",
    "date": "Date",
    "datetime": "Datetime",
    "binary": "Binary",
    "selection": "Selection",
    "many2one": "Many2one",
    "one2many": "One2many",
    "many2many": "Many2many",
    "char": "Char",
    "int": "Integer",
    "bool": "Boolean",
    "reference": "Reference",
}


class ModelGenerator:
    """Generate Odoo model Python code."""

    def __init__(self, version: str = "19.0"):
        self.version = version

    def generate_model(self, spec: dict) -> str:
        """Generate a complete model Python file from a spec.

        spec should contain:
            name: technical model name (e.g., "delivery.zone")
            description: human-readable name
            fields: list of field definitions
            inherit: optional list of models to inherit
        """
        model_name = spec.get("name", "")
        if not model_name:
            raise ScaffoldError("Model spec missing 'name'")

        description = spec.get("description", model_name.replace(".", " ").title())
        inherit = spec.get("inherit", [])
        fields = spec.get("fields", [])

        lines = []

        # Imports
        lines.append("from odoo import api, fields, models")
        if any(f.get("type") == "selection" for f in fields):
            lines.append("from odoo import _")
        lines.append("")
        lines.append("")

        # Class definition
        class_name = "".join(part.capitalize() for part in model_name.split("."))
        lines.append(f"class {class_name}(models.Model):")
        lines.append(f'    _name = "{model_name}"')
        lines.append(f'    _description = "{description}"')

        if inherit:
            if len(inherit) == 1:
                lines.append(f'    _inherit = "{inherit[0]}"')
            else:
                inherit_str = ", ".join(f'"{i}"' for i in inherit)
                lines.append(f"    _inherit = [{inherit_str}]")

        # Check for rec_name candidate
        rec_name = None
        for f in fields:
            fname = f.get("name", "")
            if fname == "name":
                rec_name = "name"
                break
        if not rec_name:
            for f in fields:
                fname = f.get("name", "")
                ftype = f.get("type", "").lower()
                if ftype in ("char", "string") and fname != "name":
                    rec_name = fname
                    break
        if rec_name and rec_name != "name":
            lines.append(f'    _rec_name = "{rec_name}"')

        lines.append("")

        # Fields
        for field_spec in fields:
            field_line = self._render_field(field_spec)
            if field_line:
                lines.append(f"    {field_line}")

        # If no fields were generated, add a pass
        if not fields:
            lines.append("    pass")

        lines.append("")
        return "\n".join(lines)

    def add_from_description(self, module_path, description: str) -> None:
        """Add a model to an existing module from a natural language description."""
        try:
            from sudoo.services.llm import LLMService

            llm = LLMService()

            result = llm.generate_model_code(
                {"description": description, "module_path": str(module_path)},
                self.version,
            )
            # If LLM returns raw Python code, write it directly
            model_name = description.lower().replace(" ", "_").replace("'", "")[:30]
            models_dir = module_path / "models"
            models_dir.mkdir(exist_ok=True)
            model_file = models_dir / f"{model_name}.py"
            model_file.write_text(result)
        except Exception as e:
            raise ScaffoldError(f"Failed to generate model: {e}") from e

    def _render_field(self, field_spec: dict) -> str:
        """Render a single field definition line."""
        name = field_spec.get("name", "")
        if not name:
            return ""

        raw_type = field_spec.get("type", "char").lower()
        field_type = FIELD_TYPE_MAP.get(raw_type, raw_type.capitalize())

        attrs: list[str] = []

        # String label
        string = field_spec.get("string", "")
        if string:
            attrs.append(f'string="{string}"')

        # Required
        if field_spec.get("required"):
            attrs.append("required=True")

        # Readonly
        if field_spec.get("readonly"):
            attrs.append("readonly=True")

        # Default
        default = field_spec.get("default")
        if default is not None:
            if isinstance(default, str):
                attrs.append(f'default="{default}"')
            elif isinstance(default, bool):
                attrs.append(f"default={'True' if default else 'False'}")
            else:
                attrs.append(f"default={default}")

        # Relational fields
        comodel = field_spec.get("comodel_name", "") or field_spec.get("comodel", "")
        if comodel and field_type in ("Many2one", "One2many", "Many2many"):
            attrs.insert(0, f'"{comodel}"')

        # Inverse name for One2many
        inverse = field_spec.get("inverse_name", "")
        if inverse and field_type == "One2many":
            attrs.append(f'inverse_name="{inverse}"')

        # Selection options
        if field_type == "Selection":
            selection = field_spec.get("selection", [])
            if selection:
                sel_str = ", ".join(f'("{k}", "{v}")' for k, v in selection)
                attrs.insert(0, f"[{sel_str}]")

        # Help text
        help_text = field_spec.get("help", "")
        if help_text:
            attrs.append(f'help="{help_text}"')

        attrs_str = ", ".join(attrs)
        return f"{name} = fields.{field_type}({attrs_str})"
