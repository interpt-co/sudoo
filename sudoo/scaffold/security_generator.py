"""Security rules generator - setting the protective wards."""


class SecurityGenerator:
    """Generate Odoo security rules (ir.model.access.csv)."""

    def generate_default_rules(self, module_name: str, model_names: list[str]) -> list[dict]:
        """Generate default access rules for models.

        Creates user (read-only) and manager (full access) rules for each model.
        """
        rules = []
        for model_name in model_names:
            model_id = "model_" + model_name.replace(".", "_")
            rules.append(
                {
                    "id": f"access_{model_name.replace('.', '_')}_user",
                    "model_id": model_id,
                    "group_id": "base.group_user",
                    "perm_read": 1,
                    "perm_write": 1,
                    "perm_create": 1,
                    "perm_unlink": 0,
                }
            )
            rules.append(
                {
                    "id": f"access_{model_name.replace('.', '_')}_manager",
                    "model_id": model_id,
                    "group_id": "base.group_system",
                    "perm_read": 1,
                    "perm_write": 1,
                    "perm_create": 1,
                    "perm_unlink": 1,
                }
            )
        return rules

    def render_csv(self, rules: list[dict]) -> str:
        """Render a list of access rules into ir.model.access.csv format."""
        lines = ["id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink"]

        for rule in rules:
            rule_id = rule.get("id", "")
            model_id = rule.get("model_id", "")
            group_id = rule.get("group_id", "")
            perm_read = rule.get("perm_read", 1)
            perm_write = rule.get("perm_write", 0)
            perm_create = rule.get("perm_create", 0)
            perm_unlink = rule.get("perm_unlink", 0)

            # Generate a name from the id if not provided
            name = rule.get("name", rule_id.replace("_", " ").title())

            lines.append(f"{rule_id},{name},{model_id},{group_id},{perm_read},{perm_write},{perm_create},{perm_unlink}")

        return "\n".join(lines) + "\n"

    def generate_group_xml(self, module_name: str, groups: list[dict]) -> str:
        """Generate security group XML definitions.

        groups: list of dicts with name, implied_group, comment
        """
        if not groups:
            return ""

        parts = ['<?xml version="1.0" encoding="utf-8"?>', "<odoo>", ""]

        for group in groups:
            group_name = group.get("name", "")
            xml_id = f"{module_name}.group_{group_name.lower().replace(' ', '_')}"
            implied = group.get("implied_group", "")
            comment = group.get("comment", "")

            if comment:
                parts.append(f"    <!-- {comment} -->")

            parts.append(f'    <record id="{xml_id}" model="res.groups">')
            parts.append(f'        <field name="name">{group_name}</field>')
            if implied:
                parts.append(f'        <field name="implied_ids" eval="[(4, ref(\'{implied}\'))]"/>')
            parts.append("    </record>")
            parts.append("")

        parts.append("</odoo>")
        parts.append("")
        return "\n".join(parts)
