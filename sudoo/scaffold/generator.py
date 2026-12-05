"""Module structure generator."""

import json
from pathlib import Path

from sudoo.exceptions import ScaffoldError
from sudoo.scaffold.model_generator import ModelGenerator
from sudoo.scaffold.security_generator import SecurityGenerator
from sudoo.scaffold.view_generator import ViewGenerator


class ModuleGenerator:
    """Generate complete Odoo modules from specifications."""

    def __init__(self, version: str = "19.0"):
        self.version = version
        self._use_llm = True

    def create_from_description(self, description: str, output_path: Path) -> Path:
        """Create a new module from a natural language description.

        Uses Claude API to generate a module specification, then renders
        it into a complete Odoo module structure.
        """
        spec = self._get_spec_from_description(description)
        return self.create_from_spec(spec, output_path)

    def create_from_spec(self, spec: dict, output_path: Path) -> Path:
        """Create a new module from a structured specification.

        spec should contain:
            module_name, display_name, summary, depends,
            models (list), views (list), security_groups, access_rules
        """
        module_name = spec.get("module_name", "custom_module")
        module_path = output_path / module_name

        if module_path.exists():
            raise ScaffoldError(f"Module directory already exists: {module_path}")

        module_path.mkdir(parents=True)

        files = self._generate_module_files(spec, module_path)

        for file_path, content in files.items():
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content)

        return module_path

    def modify_from_description(self, module_path: Path, description: str) -> None:
        """Modify an existing module based on a description."""
        from sudoo.services.llm import LLMService

        llm = LLMService()

        from sudoo.intelligence.module_parser import parse_module

        module_info = parse_module(module_path)

        module_data = {
            "name": module_info.name,
            "manifest": {
                "name": module_info.manifest.name,
                "version": module_info.manifest.version,
                "depends": module_info.manifest.depends,
            },
            "models": {
                name: {
                    "fields": list(m.fields.keys()),
                    "methods": m.methods,
                }
                for name, m in module_info.models.items()
            },
        }

        prompt = f"""Given this existing module structure:
{json.dumps(module_data, indent=2)}

The user wants to: {description}

Return a JSON specification for the changes needed:
- new_models: list of new model definitions to add
- modified_models: list of models to modify with new fields/methods
- new_views: list of new views to add
- new_security: new access rules

Return ONLY valid JSON."""

        result = llm._call(llm._model, prompt)
        changes = json.loads(result)
        self._apply_changes(module_path, changes)

    def add_report(self, module_path: Path, description: str) -> None:
        """Add a QWeb report to a module."""
        from sudoo.services.llm import LLMService

        llm = LLMService()

        from sudoo.intelligence.module_parser import parse_module

        module_info = parse_module(module_path)

        models = list(module_info.models.keys())
        result = llm.generate_view_xml(
            {"models": models, "report_description": description},
            "qweb_report",
            self.version,
        )

        reports_dir = module_path / "report"
        reports_dir.mkdir(exist_ok=True)

        report_name = module_info.name + "_report"
        report_file = reports_dir / f"{report_name}.xml"
        report_file.write_text(result)

    def _get_spec_from_description(self, description: str) -> dict:
        """Get a module spec from a natural language description."""
        try:
            from sudoo.services.llm import LLMService

            llm = LLMService()
            result = llm.generate_module_spec(description, self.version)
            return json.loads(result)
        except Exception:
            if not self._use_llm:
                raise
            return self._fallback_spec(description)

    def _fallback_spec(self, description: str) -> dict:
        """Generate a basic spec without LLM."""
        words = description.lower().split()
        name_words = [w for w in words[:3] if w.isalnum()]
        module_name = "_".join(name_words) or "custom_module"

        return {
            "module_name": module_name,
            "display_name": " ".join(w.capitalize() for w in name_words),
            "summary": description[:80],
            "depends": ["base"],
            "models": [],
            "views": [],
            "security_groups": [],
            "access_rules": [],
        }

    def _generate_module_files(self, spec: dict, module_path: Path) -> dict[Path, str]:
        """Generate all files for a module."""
        files: dict[Path, str] = {}
        module_name = spec.get("module_name", module_path.name)

        # __manifest__.py
        files[module_path / "__manifest__.py"] = self._render_manifest(spec)

        # __init__.py
        files[module_path / "__init__.py"] = "from . import models\n"

        # models/__init__.py
        model_imports = []
        models = spec.get("models", [])
        for model_spec in models:
            model_technical = model_spec.get("name", "").replace(".", "_")
            if model_technical:
                model_imports.append(f"from . import {model_technical}")

        files[module_path / "models" / "__init__.py"] = "\n".join(model_imports) + "\n" if model_imports else ""

        # Model files
        model_gen = ModelGenerator(version=self.version)
        for model_spec in models:
            model_technical = model_spec.get("name", "").replace(".", "_")
            if model_technical:
                files[module_path / "models" / f"{model_technical}.py"] = model_gen.generate_model(model_spec)

        # View files
        view_gen = ViewGenerator(version=self.version)
        for model_spec in models:
            model_name = model_spec.get("name", "")
            model_technical = model_name.replace(".", "_")
            view_types = spec.get("views", {}).get(model_name, ["form", "list", "search"])
            if isinstance(view_types, list) and model_name:
                xml_content = view_gen.generate_views_xml(
                    module_name, model_name, model_spec.get("fields", []), view_types
                )
                if xml_content:
                    files[module_path / "views" / f"{model_technical}_views.xml"] = xml_content

        # Security
        sec_gen = SecurityGenerator()
        access_rules = spec.get("access_rules", [])
        if not access_rules and models:
            access_rules = sec_gen.generate_default_rules(
                module_name, [m.get("name", "") for m in models if m.get("name")]
            )
        if access_rules:
            files[module_path / "security" / "ir.model.access.csv"] = sec_gen.render_csv(access_rules)

        return files

    def _render_manifest(self, spec: dict) -> str:
        """Render __manifest__.py content."""
        version_prefix = self.version.split(".")[0]
        module_name = spec.get("module_name", "custom_module")
        display_name = spec.get("display_name", module_name.replace("_", " ").title())
        summary = spec.get("summary", "")
        depends = spec.get("depends", ["base"])
        models = spec.get("models", [])

        data_files = []
        data_files.append("security/ir.model.access.csv")
        for model_spec in models:
            model_technical = model_spec.get("name", "").replace(".", "_")
            if model_technical:
                data_files.append(f"views/{model_technical}_views.xml")

        data_str = ",\n        ".join(f'"{f}"' for f in data_files)
        depends_str = ",\n        ".join(f'"{d}"' for d in depends)

        return f"""{{\n    "name": "{display_name}",\n    "version": "{version_prefix}.0.1.0.0",\n    "summary": "{summary}",\n    "depends": [\n        {depends_str},\n    ],\n    "data": [\n        {data_str},\n    ],\n    "installable": True,\n    "license": "LGPL-3",\n}}\n"""

    def _apply_changes(self, module_path: Path, changes: dict) -> None:
        """Apply modification changes to an existing module."""
        model_gen = ModelGenerator(version=self.version)

        for model_spec in changes.get("new_models", []):
            model_technical = model_spec.get("name", "").replace(".", "_")
            if model_technical:
                models_dir = module_path / "models"
                models_dir.mkdir(exist_ok=True)
                model_file = models_dir / f"{model_technical}.py"
                model_file.write_text(model_gen.generate_model(model_spec))

                # Update models/__init__.py
                init_file = models_dir / "__init__.py"
                content = init_file.read_text() if init_file.exists() else ""
                import_line = f"from . import {model_technical}\n"
                if import_line not in content:
                    init_file.write_text(content + import_line)
