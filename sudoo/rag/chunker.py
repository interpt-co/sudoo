"""Chunker to convert Odoo snapshots and modules into RAG-indexable chunks."""

from __future__ import annotations

from sudoo.intelligence.module_parser import ViewDef
from sudoo.intelligence.snapshot import ModelSnapshot, VersionSnapshot
from sudoo.rag.models import Chunk


class OdooChunker:
    def __init__(self, version: str):
        self.version = version

    def chunk_model_snapshot(self, snap: ModelSnapshot, module: str) -> list[Chunk]:
        chunks = []
        source_file = ""
        if snap.source_modules:
            source_file = f"addons/{snap.source_modules[0]}/models/"

        # Model overview chunk
        field_names = sorted(snap.fields.keys())
        method_names = sorted(snap.methods.keys()) if snap.methods else []
        inherit_str = " → ".join(snap.inherit_chain) if snap.inherit_chain else "none"
        content = (
            f"Model: {snap.name}\n"
            f"Inherit chain: {inherit_str}\n"
            f"Source modules: {', '.join(snap.source_modules)}\n"
            f"Fields ({len(field_names)}): {', '.join(field_names)}\n"
            f"Methods ({len(method_names)}): {', '.join(method_names)}"
        )
        if snap.inherits_map:
            content += f"\nInherits (delegation): {snap.inherits_map}"
        chunks.append(
            Chunk(
                version=self.version,
                module=module,
                model=snap.name,
                chunk_type="model_snapshot",
                source_file=source_file,
                name=snap.name,
                content=content,
            )
        )

        # Field detail chunks
        for fname, fdef in snap.fields.items():
            parts = [f"Field: {snap.name}.{fname}", f"Type: {fdef.field_type}"]
            if fdef.comodel_name:
                parts.append(f"Comodel: {fdef.comodel_name}")
            if fdef.compute:
                parts.append(f"Compute: {fdef.compute}")
                parts.append(f"Stored: {fdef.store}")
            if fdef.related:
                parts.append(f"Related: {fdef.related}")
            if fdef.required:
                parts.append("Required: True")
            if fdef.readonly:
                parts.append("Readonly: True")
            if fdef.selection_keys:
                parts.append(f"Selection: {fdef.selection_keys}")
            if fdef.string:
                parts.append(f"Label: {fdef.string}")
            if fdef.inverse_name:
                parts.append(f"Inverse: {fdef.inverse_name}")
            if fdef.domain:
                parts.append(f"Domain: {fdef.domain}")
            chunks.append(
                Chunk(
                    version=self.version,
                    module=module,
                    model=snap.name,
                    chunk_type="field_detail",
                    source_file=source_file,
                    name=fname,
                    content="\n".join(parts),
                )
            )

        # Method chunks
        if snap.methods:
            for mname, mdef in snap.methods.items():
                # Method summary
                parts = [f"Method: {snap.name}.{mname}"]
                if mdef.parameters:
                    param_str = ", ".join(p.name for p in mdef.parameters)
                    parts.append(f"Parameters: {param_str}")
                if mdef.decorators:
                    dec_str = ", ".join(d.name for d in mdef.decorators)
                    parts.append(f"Decorators: {dec_str}")
                if mdef.calls_super:
                    parts.append("Calls super: True")
                chunks.append(
                    Chunk(
                        version=self.version,
                        module=module,
                        model=snap.name,
                        chunk_type="method_summary",
                        source_file=source_file,
                        name=mname,
                        content="\n".join(parts),
                    )
                )

                # Method source (if available and not too long)
                if mdef.source and len(mdef.source) < 8000:
                    chunks.append(
                        Chunk(
                            version=self.version,
                            module=module,
                            model=snap.name,
                            chunk_type="method_source",
                            source_file=source_file,
                            name=mname,
                            content=f"Source of {snap.name}.{mname}:\n{mdef.source}",
                        )
                    )

        return chunks

    def chunk_view(self, view: ViewDef, full_id: str) -> list[Chunk]:
        """``full_id`` has the module in front, because two modules can use the same short id."""
        module = full_id.split(".")[0]
        parts = [f"View: {full_id}"]
        if view.model:
            parts.append(f"Model: {view.model}")
        if view.view_type:
            parts.append(f"Type: {view.view_type}")
        if view.inherit_id:
            parts.append(f"Inherits: {view.inherit_id}")
        if view.field_references:
            parts.append(f"Fields referenced: {', '.join(view.field_references)}")
        if view.arch:
            arch_preview = view.arch[:2000] if len(view.arch) > 2000 else view.arch
            parts.append(f"Arch:\n{arch_preview}")
        return [
            Chunk(
                version=self.version,
                module=module,
                model=view.model,
                chunk_type="view_structure",
                source_file=view.source_file or f"addons/{module}/views/",
                name=full_id,
                content="\n".join(parts),
            )
        ]

    def chunk_version_snapshot(self, snapshot: VersionSnapshot) -> list[Chunk]:
        all_chunks = []

        # Module manifests from snapshot modules (ModuleManifest has: name, version, depends)
        for mod_name, mod_manifest in (snapshot.modules or {}).items():
            parts = [f"Module: {mod_name}"]
            if mod_manifest.name:
                parts.append(f"Name: {mod_manifest.name}")
            if mod_manifest.depends:
                parts.append(f"Depends: {', '.join(mod_manifest.depends)}")
            all_chunks.append(
                Chunk(
                    version=self.version,
                    module=mod_name,
                    model=None,
                    chunk_type="module_manifest",
                    source_file=f"addons/{mod_name}/__manifest__.py",
                    name=mod_name,
                    content="\n".join(parts),
                )
            )

        # Models from snapshot
        for _model_name, model_snap in (snapshot.models or {}).items():
            module = model_snap.source_modules[0] if model_snap.source_modules else "unknown"
            all_chunks.extend(self.chunk_model_snapshot(model_snap, module=module))

        # Views from snapshot
        for full_id, view in (snapshot.views or {}).items():
            all_chunks.extend(self.chunk_view(view, full_id))

        return all_chunks
