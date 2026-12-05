"""Persistent Odoo shell service — preamble generator.

This module generates the Python preamble script that gets piped to
`odoo shell --no-http` stdin. The preamble:

1. Adds the sudoo venv's site-packages to sys.path
2. Loads all version snapshots from JSON files
3. Loads knowledge base pairs for adjacent versions
4. Disables cr.commit() for safety
5. Defines helper functions (model_info, count, sample, sql, etc.)
6. Starts an embedded IPython kernel for the MCP tool to connect to

The `odoo shell` process injects `env` (and sometimes `self`, `cr`) as globals
before executing stdin, so this script has direct Odoo environment access.
In Odoo 19.0+, `cr` is no longer injected standalone — use `env.cr` instead.
"""

from __future__ import annotations


def generate_preamble(
    snapshot_dir: str = "/opt/snapshots",
    connection_file: str = "/tmp/sudoo-shell-kernel.json",
    venv_path: str = "/opt/sudoo-venv",
    skills_dir: str = "/opt/skills",
) -> str:
    """Generate the Python preamble for the persistent Odoo shell.

    Args:
        snapshot_dir: Directory containing pre-built snapshot JSON files.
        connection_file: Path where the IPython kernel writes its connection info.
        venv_path: Path to the sudoo virtualenv (for importing ipykernel/sudoo).
        skills_dir: Directory containing skill YAML definition files.

    Returns:
        Complete Python script as a string.
    """
    return f'''\
import sys
import os
import glob
import json
import re
import inspect
from pathlib import Path

# ── Step 1: Add sudoo venv site-packages to sys.path ──
# Odoo's system Python doesn't have ipykernel/sudoo installed.
# We add the venv's site-packages so those packages are importable.
_venv_site = glob.glob("{venv_path}/lib/python3.*/site-packages")
if _venv_site:
    sys.path.insert(0, _venv_site[0])

# ── Step 2: Load version snapshots ──
snapshots = {{}}
_snapshot_dir = "{snapshot_dir}"
if os.path.isdir(_snapshot_dir):
    from sudoo.intelligence.snapshot import SnapshotStore
    _store = SnapshotStore()
    for _f in sorted(glob.glob(os.path.join(_snapshot_dir, "*.json"))):
        try:
            _snap = _store.load(Path(_f))
            if _snap.version:
                snapshots[_snap.version] = _snap
                print(f"  Loaded snapshot: {{_snap.version}}")
        except Exception as _e:
            print(f"  WARNING: Failed to load snapshot {{_f}}: {{_e}}")

# ── Step 3: Load knowledge base pairs ──
kb = {{}}
if len(snapshots) >= 2:
    try:
        from sudoo.knowledge.loader import KnowledgeLoader
        _loader = KnowledgeLoader()
        _versions = sorted(snapshots.keys(), key=lambda v: int(v.split(".")[0]))
        for _i in range(len(_versions) - 1):
            _from_v, _to_v = _versions[_i], _versions[_i + 1]
            _key = f"{{_from_v}}_to_{{_to_v}}"
            try:
                kb[_key] = _loader.load(_from_v, _to_v)
                print(f"  Loaded KB: {{_key}}")
            except Exception as _e:
                print(f"  WARNING: Failed to load KB {{_key}}: {{_e}}")
    except Exception as _e:
        print(f"  WARNING: Could not load knowledge base: {{_e}}")

# ── Step 4: Disable cr.commit() ──
env.cr.commit = lambda: None
print("  Read-only mode: cr.commit() disabled")

# ── Step 5: Define helper functions ──

def model_info(model_name):
    """Get structured info about an Odoo model from live registry."""
    model = env[model_name]
    info = {{
        'name': model._name,
        'description': model._description or '',
        'inherit': list(model._inherit) if model._inherit else [],
        'field_count': len(model._fields),
        'fields': {{}},
    }}
    for fname, fobj in sorted(model._fields.items()):
        info['fields'][fname] = {{
            'type': fobj.type,
            'string': fobj.string or '',
            'required': fobj.required,
            'readonly': fobj.readonly,
            'store': fobj.store,
        }}
        if hasattr(fobj, 'comodel_name') and fobj.comodel_name:
            info['fields'][fname]['comodel'] = fobj.comodel_name
        if hasattr(fobj, 'compute') and fobj.compute:
            info['fields'][fname]['compute'] = fobj.compute
    return info


def count(model_name, domain=None):
    """Count records matching domain."""
    return env[model_name].search_count(domain or [])


def sample(model_name, domain=None, limit=5, fields=None):
    """Read sample records. Returns list of dicts."""
    records = env[model_name].search(domain or [], limit=limit)
    if fields:
        return records.read(fields)
    return records.read()


def sql(query, params=None):
    """Execute raw SQL SELECT query (read-only). Returns rows as dicts."""
    if not query.strip().upper().startswith('SELECT'):
        return 'ERROR: Only SELECT queries allowed'
    env.cr.execute(query, params or ())
    columns = [d[0] for d in env.cr.description]
    return [dict(zip(columns, row)) for row in env.cr.fetchall()]


def installed_modules():
    """List installed modules."""
    return env['ir.module.module'].search([('state', '=', 'installed')]).mapped('name')


def field_info(model_name, field_name):
    """Get detailed info about a specific field from live registry."""
    model = env[model_name]
    f = model._fields.get(field_name)
    if not f:
        return f'Field {{field_name}} not found on {{model_name}}'
    info = {{
        'name': f.name, 'type': f.type, 'string': f.string,
        'required': f.required, 'readonly': f.readonly, 'store': f.store,
    }}
    for attr in ('comodel_name', 'compute', 'related', 'inverse_name', 'domain', 'selection'):
        val = getattr(f, attr, None)
        if val:
            info[attr] = str(val) if callable(val) else val
    return info


def method_source(model_name, method_name):
    """Get the Python source code of a method on an Odoo model."""
    model = env[model_name]
    method = getattr(type(model), method_name, None)
    if method is None:
        return f'Method {{method_name}} not found on {{model_name}}'
    try:
        func = method
        while hasattr(func, '__wrapped__'):
            func = func.__wrapped__
        source = inspect.getsource(func)
        return source
    except (TypeError, OSError) as e:
        return f'Could not get source for {{method_name}}: {{e}}'


def list_methods(model_name):
    """List all methods defined on an Odoo model (excluding dunder)."""
    model = env[model_name]
    cls = type(model)
    methods = []
    for name in sorted(dir(cls)):
        if name.startswith('__'):
            continue
        attr = getattr(cls, name, None)
        if callable(attr) and not isinstance(attr, property):
            methods.append(name)
    return methods


# ── Step 5b: Load skills into REPL namespace ──
skills = None
_skills_dir = "{skills_dir}"
if os.path.isdir(_skills_dir):
    try:
        from sudoo.workspace.agent.skills import SkillRegistry
        skills = SkillRegistry()
        skills.load_directory(_skills_dir)
        _skill_names = skills.list()
        if _skill_names:
            print(f"  Loaded skills: {{', '.join(_skill_names)}}")
        else:
            print("  No skill YAML files found")
    except Exception as _e:
        print(f"  WARNING: Could not load skills: {{_e}}")
else:
    print(f"  Skills directory not found: {{_skills_dir}}")

# ── Step 6: Start IPython kernel ──
print("  Starting IPython kernel...")
_namespace = {{
    'env': env,
    'self': self if 'self' in dir() else env,
    'cr': env.cr,
    'snapshots': snapshots,
    'kb': kb,
    'skills': skills,
    'model_info': model_info,
    'count': count,
    'sample': sample,
    'sql': sql,
    'installed_modules': installed_modules,
    'field_info': field_info,
    'method_source': method_source,
    'list_methods': list_methods,
}}

from ipykernel.embed import embed_kernel
embed_kernel(local_ns=_namespace, connection_file="{connection_file}")
'''
