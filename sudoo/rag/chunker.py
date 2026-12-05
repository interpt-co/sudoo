"""Chunker to convert Odoo snapshots and modules into RAG-indexable chunks."""

from __future__ import annotations

from sudoo.intelligence.call_graph import CallGraphData
from sudoo.intelligence.data_flow import DataFlowData
from sudoo.intelligence.module_parser import ModuleInfo, ViewDef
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

    def chunk_module(self, info: ModuleInfo) -> list[Chunk]:
        chunks = []
        if info.manifest:
            m = info.manifest
            parts = [f"Module: {info.name}"]
            if m.name:
                parts.append(f"Name: {m.name}")
            if m.summary:
                parts.append(f"Summary: {m.summary}")
            if m.category:
                parts.append(f"Category: {m.category}")
            if m.depends:
                parts.append(f"Depends: {', '.join(m.depends)}")
            if m.version:
                parts.append(f"Version: {m.version}")
            chunks.append(
                Chunk(
                    version=self.version,
                    module=info.name,
                    model=None,
                    chunk_type="module_manifest",
                    source_file=f"addons/{info.name}/__manifest__.py",
                    name=info.name,
                    content="\n".join(parts),
                )
            )
        return chunks

    def chunk_view(self, view: ViewDef, module: str) -> list[Chunk]:
        parts = [f"View: {view.xml_id}"]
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
                name=view.xml_id or f"{module}_view",
                content="\n".join(parts),
            )
        ]

    def chunk_call_graph(self, data: CallGraphData, module: str, model: str | None = None) -> list[Chunk]:
        chunks = []
        for method_name, callees in data.calls.items():
            if not callees and method_name not in data.orm_calls:
                continue
            parts = [f"Call graph for {model + '.' if model else ''}{method_name}"]
            if callees:
                parts.append(f"Calls: {', '.join(callees)}")
            orm = data.orm_calls.get(method_name, [])
            if orm:
                parts.append(f"ORM calls: {', '.join(str(o) for o in orm)}")
            callers = data.called_by.get(method_name, [])
            if callers:
                parts.append(f"Called by: {', '.join(callers)}")
            chunks.append(
                Chunk(
                    version=self.version,
                    module=module,
                    model=model,
                    chunk_type="call_graph",
                    source_file=data.source_file,
                    name=method_name,
                    content="\n".join(parts),
                )
            )
        return chunks

    def chunk_data_flow(self, data: DataFlowData, module: str, model: str | None = None) -> list[Chunk]:
        chunks = []

        # Compute chains
        for fname, chain in data.compute_chains.items():
            parts = [
                f"Data flow for {model + '.' if model else ''}{fname}",
                f"Computed by: {chain.compute_method}",
                f"Depends on: {', '.join(chain.depends)}",
                f"Stored: {chain.stored}",
            ]
            writers = data.field_writes.get(fname, [])
            if writers:
                parts.append(f"Also written by: {', '.join(writers)}")
            chunks.append(
                Chunk(
                    version=self.version,
                    module=module,
                    model=model,
                    chunk_type="data_flow",
                    source_file=data.source_file,
                    name=fname,
                    content="\n".join(parts),
                )
            )

        # Fields with writes but no compute chain
        for fname, writers in data.field_writes.items():
            if fname not in data.compute_chains:
                parts = [f"Data flow for {model + '.' if model else ''}{fname}"]
                parts.append(f"Written by: {', '.join(writers)}")
                readers = data.field_reads.get(fname, [])
                if readers:
                    parts.append(f"Read by: {', '.join(readers)}")
                onchanges = data.onchange_triggers.get(fname, [])
                if onchanges:
                    parts.append(f"Triggers onchange: {', '.join(onchanges)}")
                chunks.append(
                    Chunk(
                        version=self.version,
                        module=module,
                        model=model,
                        chunk_type="data_flow",
                        source_file=data.source_file,
                        name=fname,
                        content="\n".join(parts),
                    )
                )

        # Onchange-only fields not covered above
        for fname, methods in data.onchange_triggers.items():
            if fname not in data.compute_chains and fname not in data.field_writes:
                parts = [
                    f"Data flow for {model + '.' if model else ''}{fname}",
                    f"Triggers onchange: {', '.join(methods)}",
                ]
                chunks.append(
                    Chunk(
                        version=self.version,
                        module=module,
                        model=model,
                        chunk_type="data_flow",
                        source_file=data.source_file,
                        name=fname,
                        content="\n".join(parts),
                    )
                )

        return chunks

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

        # Views from snapshot — snapshot.views is a dict[str, ViewDef], not a list!
        for _xml_id, view in (snapshot.views or {}).items():
            module = (view.source_file or "").split("/")[0] if view.source_file else "unknown"
            all_chunks.extend(self.chunk_view(view, module=module))

        return all_chunks
