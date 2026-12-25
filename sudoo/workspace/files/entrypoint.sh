#!/bin/bash
set -e

echo "=== Sudoo Workspace Starting ==="

# ──────────────────────────────────────────────────────────────────────
# Phase 1: Root setup — fix bind-mount permissions and copy config files
# (Entrypoint runs as root; services drop to odoo)
# ──────────────────────────────────────────────────────────────────────

# Copy module source from staging mount (read-only bind mount → writable workspace copy)
if [ -d /opt/module-src ] && [ -n "${MODULE_NAME}" ]; then
    cp -a /opt/module-src "/workspace/${MODULE_NAME}"
fi

# Clone repository from GitHub if not already present (K8s path — Docker path pre-clones)
if [ -n "${GITHUB_REPO}" ] && [ ! -d "/workspace/src" ]; then
    echo "  Cloning ${GITHUB_REPO} (branch: ${GITHUB_BRANCH:-main})..."

    # Determine clone URL: prefer GIT_REPO_URL (HTTPS + App token), fall back to SSH
    if [ -n "${GIT_REPO_URL:-}" ]; then
        _clone_url="${GIT_REPO_URL}"
    elif [ -f /opt/ssh-key/id_rsa ]; then
        # Legacy SSH key path (Docker-based workspaces with deploy keys)
        mkdir -p /home/odoo/.ssh
        cp /opt/ssh-key/id_rsa /home/odoo/.ssh/id_rsa
        chmod 600 /home/odoo/.ssh/id_rsa
        chown odoo:odoo /home/odoo/.ssh/id_rsa
        cat > /home/odoo/.ssh/config << 'SSHEOF'
StrictHostKeyChecking no
UserKnownHostsFile /dev/null
LogLevel ERROR
SSHEOF
        chmod 600 /home/odoo/.ssh/config
        chown -R odoo:odoo /home/odoo/.ssh
        export GIT_SSH_COMMAND="ssh -i /home/odoo/.ssh/id_rsa -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR"
        _clone_url="git@github.com:${GITHUB_REPO}.git"
    else
        # No token and no SSH key — try public HTTPS as last resort
        _clone_url="https://github.com/${GITHUB_REPO}.git"
    fi

    git clone --branch "${GITHUB_BRANCH:-main}" \
        "${_clone_url}" /workspace/src 2>&1 || {
        echo "  WARNING: Git clone failed — workspace will have no source code"
    }

    # Create working branch if specified
    if [ -n "${WORKING_BRANCH}" ] && [ -d "/workspace/src" ]; then
        cd /workspace/src
        git checkout -b "${WORKING_BRANCH}" 2>&1 || true
        cd /workspace
    fi

    # Fix ownership
    if [ -d "/workspace/src" ]; then
        chown -R odoo:odoo /workspace/src
    fi
fi

# Render CLAUDE.md from Jinja2 template using environment variables.
# The template uses {{ task_type }}, {{ odoo_version }}, etc.
if [ -f /opt/CLAUDE.md.j2 ]; then
    /opt/sudoo-venv/bin/python3 - << 'RENDER_EOF'
import os
from jinja2 import Environment, BaseLoader
template_text = open("/opt/CLAUDE.md.j2").read()
env = Environment(loader=BaseLoader(), keep_trailing_newline=True, undefined=__import__("jinja2").Undefined)
t = env.from_string(template_text)
vars = {
    "task_type": os.environ.get("TASK_TYPE", ""),
    "task_description": os.environ.get("TASK_DESCRIPTION", ""),
    "odoo_version": os.environ.get("ODOO_VERSION", ""),
    "from_version": os.environ.get("FROM_VERSION", ""),
    "to_version": os.environ.get("TO_VERSION", ""),
    "db_name": os.environ.get("DB_NAME", "odoo"),
    "has_dump": bool(os.environ.get("DUMP_PATH", "")),
    "saas": os.environ.get("SAAS", "") == "true",
    "module_name": os.environ.get("MODULE_NAME", ""),
    "working_branch": os.environ.get("WORKING_BRANCH", ""),
}
open("/workspace/CLAUDE.md", "w").write(t.render(**vars))
RENDER_EOF
elif [ -f /opt/CLAUDE.md ]; then
    cp /opt/CLAUDE.md /workspace/CLAUDE.md
fi
cp /opt/odoo_conventions.md /workspace/odoo_conventions.md 2>/dev/null || true
cp /opt/odoo_development_process.md /workspace/odoo_development_process.md 2>/dev/null || true

# Ensure 'odoo' command is available.
# In k8s mode, Odoo source is cloned by init container to /odoo-source/.
# In Docker mode, it's bind-mounted from the host.
# We use a wrapper script (not symlink) to force /usr/bin/python3 (system Python
# with Odoo requirements) instead of the sudoo venv Python via #!/usr/bin/env.
ODOO_BIN="/odoo-source/${ODOO_VERSION}/odoo/odoo-bin"
if ! command -v odoo &>/dev/null && [ -f "$ODOO_BIN" ]; then
    cat > /usr/local/bin/odoo << ODOO_WRAPPER
#!/bin/bash
export PYTHONPATH="/odoo-source/${ODOO_VERSION}/odoo\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/python3 /odoo-source/${ODOO_VERSION}/odoo/odoo-bin "\$@"
ODOO_WRAPPER
    chmod +x /usr/local/bin/odoo
fi
# Also export PYTHONPATH for direct python3 imports of odoo package
if [ -d "/odoo-source/${ODOO_VERSION}/odoo/odoo" ]; then
    export PYTHONPATH="/odoo-source/${ODOO_VERSION}/odoo${PYTHONPATH:+:$PYTHONPATH}"
fi

# Build addons path — include /workspace/src (cloned repo) and /workspace
ODOO_ADDONS="/odoo-source/${ODOO_VERSION}/odoo/odoo/addons,/odoo-source/${ODOO_VERSION}/odoo/addons"
if [ -d "/odoo-source/${ODOO_VERSION}/enterprise" ]; then
    ODOO_ADDONS="${ODOO_ADDONS},/odoo-source/${ODOO_VERSION}/enterprise"
fi
if [ -d "/workspace/src" ]; then
    ODOO_ADDONS="${ODOO_ADDONS},/workspace/src"
fi
ODOO_ADDONS="${ODOO_ADDONS},/workspace"

# Generate odoo-ls config for the language server (official odoo/odoo-ls)
cat > /workspace/odools.toml << LSPEOF
[[config]]
odoo_path = "/odoo-source/${ODOO_VERSION}/odoo"
addons_paths = [
    "/odoo-source/${ODOO_VERSION}/enterprise",
    "/workspace"
]
LSPEOF

# Configure sudoo for the container environment
mkdir -p /home/odoo/.config/sudoo
cat > /home/odoo/.config/sudoo/sudoo.cfg << EOF
[database]
host = localhost
port = 5432
user = odoo
password = odoo

[odoo]
system_odoo = true
addons_path = ${ODOO_ADDONS}
port = 8069

[knowledge]
odoo_source = /odoo-source

[paths]
odoo = /odoo-source
dev = /workspace
EOF

# Fix workspace permissions — copied/mounted host dirs may have different UID
chown -R odoo:odoo /workspace

# Fix /odoo-source read access for odoo (bind-mounted host dirs may have restrictive permissions)
if [ -d /odoo-source ]; then
    # Try adding odoo to the source directory's owning group first
    SOURCE_GID=$(stat -c '%g' /odoo-source)
    if [ "$SOURCE_GID" != "0" ]; then
        groupadd -g "$SOURCE_GID" hostfiles 2>/dev/null || true
        usermod -aG "$SOURCE_GID" odoo 2>/dev/null || true
    fi
    # Ensure world-readable as fallback (safe for source code in a dev container)
    chmod -R a+rX /odoo-source 2>/dev/null || true
fi

chown -R odoo:odoo /home/odoo

# ──────────────────────────────────────────────────────────────────────
# Phase 1.5: Branch data integration (when session is linked to a hosting branch)
# ──────────────────────────────────────────────────────────────────────

BRANCH_DATA=""
if [ -d "/opt/branch-data/pgdata" ]; then
    echo "  Branch data detected — configuring PostgreSQL from branch PVC"
    BRANCH_DATA=true

    # Override DB_NAME unconditionally — the database inside pgdata
    # uses the branch's db name, not the session default
    DB_NAME="${BRANCH_DB_NAME:-odoo}"

    PG_VERSION=$(pg_lsclusters -h | awk '{print $1}' | head -1)

    # Stop the default cluster (keep Debian config in /etc/postgresql/ intact
    # so pg_ctlcluster / pg_lsclusters still work after the data swap)
    pg_ctlcluster "$PG_VERSION" main stop 2>/dev/null || true

    # Replace data directory with branch PVC pgdata (zero copy via symlink)
    rm -rf "/var/lib/postgresql/${PG_VERSION}/main"
    ln -sf /opt/branch-data/pgdata "/var/lib/postgresql/${PG_VERSION}/main"

    # Fix PG ownership — hosting PG runs as UID 1000, workspace as postgres
    chown -R postgres:postgres /opt/branch-data/pgdata

    # Overwrite Debian cluster auth config to match workspace (trust auth, localhost only)
    PG_CONF_DIR="/etc/postgresql/${PG_VERSION}/main"
    echo "local all all trust" > "${PG_CONF_DIR}/pg_hba.conf"
    echo "host all all 127.0.0.1/32 trust" >> "${PG_CONF_DIR}/pg_hba.conf"
    echo "host all all ::1/128 trust" >> "${PG_CONF_DIR}/pg_hba.conf"

    # Ensure listen_addresses and port match workspace defaults
    sed -i "s/^#\?listen_addresses.*/listen_addresses = 'localhost'/" "${PG_CONF_DIR}/postgresql.conf" 2>/dev/null || true
    sed -i "s/^#\?port.*/port = 5432/" "${PG_CONF_DIR}/postgresql.conf" 2>/dev/null || true

    # Symlink filestore (zero copy)
    if [ -d "/opt/branch-data/filestore" ]; then
        BRANCH_DB="${BRANCH_DB_NAME:-odoo}"
        if [ -d "/opt/branch-data/filestore/${BRANCH_DB}" ]; then
            mkdir -p /var/lib/odoo/filestore
            ln -sf "/opt/branch-data/filestore/${BRANCH_DB}" "/var/lib/odoo/filestore/${DB_NAME}"
            chown -R odoo:odoo /opt/branch-data/filestore
            echo "  Filestore linked from branch PVC"
        fi
    fi

    echo "  Branch data configured (DB: ${DB_NAME})"
fi

# ──────────────────────────────────────────────────────────────────────
# Phase 2: Start services (all as odoo, except PostgreSQL)
# ──────────────────────────────────────────────────────────────────────

# Environment shared by all services
export PGPASSWORD="${PGPASSWORD:-odoo}"
export PAGER=cat
export DISPLAY=:99
export PLAYWRIGHT_BROWSERS_PATH=/opt/playwright-browsers

# ODOO_ADDONS already set above from /odoo-source

# If pre-built snapshots are mounted, use them as the cache directory
if [ -d /opt/snapshots ] && ls /opt/snapshots/*.json 1>/dev/null 2>&1; then
    export SUDOO_CACHE_DIR=/opt/snapshots
    echo "  Using pre-built snapshots from /opt/snapshots"
fi

# Write workspace env vars to odoo's profile so Claude + MCP servers inherit them
cat >> /home/odoo/.zshrc << ENVEOF
export DB_NAME="${DB_NAME}"
export MODULE_NAME="${MODULE_NAME}"
export ODOO_VERSION="${ODOO_VERSION}"
export SUDOO_CONFIG_DIR="/home/odoo/.config/sudoo"
export ODOO_SOURCE_PATH="/odoo-source"
export MCP_TIMEOUT="30000"
export TASK_TYPE="${TASK_TYPE}"
export TASK_DESCRIPTION="${TASK_DESCRIPTION}"
${FROM_VERSION:+export FROM_VERSION="${FROM_VERSION}"}
${TO_VERSION:+export TO_VERSION="${TO_VERSION}"}
${HAS_DUMP:+export HAS_DUMP="${HAS_DUMP}"}
${SAAS:+export SAAS="${SAAS}"}
${PYTHONPATH:+export PYTHONPATH="${PYTHONPATH}"}
${ANTHROPIC_API_KEY:+export ANTHROPIC_API_KEY="${ANTHROPIC_API_KEY}"}
ENVEOF
chown odoo:odoo /home/odoo/.zshrc

# Helper: run command as odoo with full environment
run_as_odoo() {
    su -s /bin/bash -c "export DISPLAY=$DISPLAY PGPASSWORD=$PGPASSWORD PAGER=$PAGER PLAYWRIGHT_BROWSERS_PATH=$PLAYWRIGHT_BROWSERS_PATH PATH=$PATH PYTHONPATH=$PYTHONPATH ANTHROPIC_API_KEY=$ANTHROPIC_API_KEY DB_NAME=$DB_NAME MODULE_NAME=$MODULE_NAME ODOO_VERSION=$ODOO_VERSION SUDOO_CONFIG_DIR=/home/odoo/.config/sudoo MCP_TIMEOUT=30000; $*" odoo
}

# --- PostgreSQL (local, inside container) ---
echo "[1/10] Starting PostgreSQL..."
PG_VERSION=$(pg_lsclusters -h | awk '{print $1}' | head -1)
pg_ctlcluster "$PG_VERSION" main start

# Create the odoo superuser role (idempotent)
su - postgres -c "psql -c \"DO \\\$\\\$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'odoo') THEN CREATE ROLE odoo WITH LOGIN SUPERUSER PASSWORD 'odoo'; END IF; END \\\$\\\$;\"" 2>/dev/null

# --- Xvfb (virtual display for Chrome) ---
echo "[2/10] Starting virtual display..."
run_as_odoo "Xvfb :99 -screen 0 1920x1080x24 &"
sleep 1

# --- Chrome for Playwright ---
echo "[3/10] Starting Chrome..."
run_as_odoo "DISPLAY=:99 /home/odoo/.vnc/xstartup-browser &"
sleep 2

# --- Screencast relay ---
echo "[4/10] Starting screencast relay..."
run_as_odoo "node /opt/screencast-relay/screencast-relay.js &"

# --- Database Setup (using sudoo restore) ---
echo "[5/9] Setting up database..."

DB_EXISTS=$(su - postgres -c "psql -tAc \"SELECT 1 FROM pg_database WHERE datname='${DB_NAME}'\"" 2>/dev/null || echo "")

if [ "$BRANCH_DATA" = "true" ]; then
    echo "  Using database from branch PVC (${DB_NAME})"
    # Ensure odoo role exists (hosting PG may use a different superuser)
    su - postgres -c "psql -c \"DO \\\$\\\$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'odoo') THEN CREATE ROLE odoo WITH LOGIN SUPERUSER PASSWORD 'odoo'; END IF; END \\\$\\\$;\"" 2>/dev/null

    # Neutralize using sudoo's clean_database() — same function used by dump restore.
    export SUDOO_CONFIG_DIR=/home/odoo/.config/sudoo
    /opt/sudoo-venv/bin/python3 -c "
from sudoo.services.database import clean_database
clean_database('${DB_NAME}')
print('  Database neutralized via clean_database()')
" 2>/dev/null || echo "  WARNING: Database neutralization failed (non-fatal)"
elif [ "$DB_EXISTS" != "1" ]; then
    if [ "${HAS_DUMP}" = "true" ] && [ -f "/opt/dump_file" ]; then
        echo "  Restoring dump via sudoo..."
        export SUDOO_CONFIG_DIR=/home/odoo/.config/sudoo
        /opt/sudoo-venv/bin/python3 -c "
from sudoo.services.database import restore_database
restore_database('${DB_NAME}', '/opt/dump_file', neutralize=True)
print('  Database restored and neutralized.')
"
    else
        echo "  Creating fresh database..."
        su - postgres -c "createdb -O odoo '${DB_NAME}'" 2>/dev/null || true
        odoo \
            -d "$DB_NAME" \
            --db_host=localhost --db_port=5432 --db_user=odoo --db_password=odoo \
            --addons-path="$ODOO_ADDONS" \
            --init=base --stop-after-init --without-demo=all \
            2>&1 | tail -5
        echo "  Fresh database created."
    fi
else
    echo "  Database '${DB_NAME}' already exists, skipping setup."
fi

# Fix filestore ownership (may have been created by root during DB setup)
if [ -d "/var/lib/odoo/filestore/${DB_NAME}" ]; then
    chown -R odoo:odoo "/var/lib/odoo/filestore/${DB_NAME}"
fi

# --- Persistent Odoo Shell (IPython kernel for MCP odoo_shell tool) ---
echo "[6/9] Starting persistent Odoo shell..."

# Generate the shell preamble script from the installed sudoo module.
# shell_service.generate_preamble() returns a complete Python script that:
#   1. Adds sudoo venv site-packages to sys.path
#   2. Loads version snapshots + knowledge base
#   3. Disables cr.commit() for safety
#   4. Defines helper functions (model_info, count, sample, sql, etc.)
#   5. Starts an embedded IPython kernel for the MCP odoo_shell tool
/opt/sudoo-venv/bin/python3 -c "from sudoo.workspace.files.shell_service import generate_preamble; print(generate_preamble())" > /tmp/shell_preamble.py
chown odoo:odoo /tmp/shell_preamble.py

run_as_odoo "odoo shell \
    -d '$DB_NAME' \
    --db_host=localhost --db_port=5432 --db_user=odoo --db_password=odoo \
    --addons-path='$ODOO_ADDONS' \
    --no-http \
    < /tmp/shell_preamble.py &"

# Wait for kernel connection file (written by embed_kernel during init)
for i in $(seq 1 90); do
    if [ -f /tmp/sudoo-shell-kernel.json ]; then
        echo "  Persistent shell ready (took ${i}s)."
        break
    fi
    if [ "$i" -eq 90 ]; then
        echo "  WARNING: Persistent shell did not start within 90s — odoo_shell tool will be unavailable."
    fi
    sleep 1
done

# --- Start Odoo as a persistent background server (single instance for Playwright) ---
echo "[7/9] Starting Odoo server..."
mkdir -p /var/log/odoo && chown odoo:odoo /var/log/odoo
run_as_odoo "odoo \
    -d '$DB_NAME' \
    --db_host=localhost --db_port=5432 --db_user=odoo --db_password=odoo \
    --addons-path='$ODOO_ADDONS' \
    --http-port=8069 \
    --logfile=/var/log/odoo/odoo-server.log &"

# Wait for Odoo to be HTTP-ready (poll /web/login until 200)
echo "  Waiting for Odoo to be ready..."
for i in $(seq 1 60); do
    if curl -sf -o /dev/null http://localhost:8069/web/login 2>/dev/null; then
        echo "  Odoo is ready (took ${i}s)."
        break
    fi
    if [ "$i" -eq 60 ]; then
        echo "  WARNING: Odoo did not become ready within 60s — Sudoo may need to restart it."
    fi
    sleep 1
done

# --- Pre-flight: verify sudoo-mcp starts correctly ---
echo "[8/9] Verifying sudoo MCP server..."
MCP_OK=false
for attempt in 1 2 3; do
    if su -s /bin/bash -c "
        export DB_NAME=$DB_NAME MODULE_NAME=$MODULE_NAME ODOO_VERSION=$ODOO_VERSION \
               SUDOO_CONFIG_DIR=/home/odoo/.config/sudoo ODOO_SOURCE_PATH=/odoo-source \
               PATH=/opt/sudoo-venv/bin:\$PATH HOME=/home/odoo
        echo '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2024-11-05\",\"capabilities\":{},\"clientInfo\":{\"name\":\"test\",\"version\":\"1\"}}}' \
            | timeout 10 /opt/sudoo-venv/bin/sudoo-mcp 2>/dev/null \
            | grep -q '\"serverInfo\"'
    " odoo; then
        echo "  sudoo MCP server OK (attempt $attempt)"
        MCP_OK=true
        break
    else
        echo "  sudoo MCP server failed (attempt $attempt), retrying..."
        sleep 2
    fi
done
if [ "$MCP_OK" != "true" ]; then
    echo "  WARNING: sudoo MCP server could not be verified — Sudoo may not have workspace tools"
fi

# --- Sudoo Agent (replaces Claude CLI + tmux) ---
echo "[9/9] Starting sudoo-agent..."

# Pass env vars safely via Python shlex.quote
python3 - << 'PYEOF'
import os, pathlib, shlex
keys = [
    "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL",
    "PLATFORM_CALLBACK_URL", "SESSION_ID", "SESSION_TOKEN", "SESSION_BUDGET_USD",
    "TASK_TYPE", "TASK_DESCRIPTION", "FROM_VERSION", "TO_VERSION",
    "DB_NAME", "MODULE_NAME", "ODOO_VERSION", "SUDOO_CACHE_DIR",
    "WORKSPACE_TOKEN",
]
lines = [f"export {k}={shlex.quote(os.environ[k])}" for k in keys if os.environ.get(k)]
pathlib.Path("/tmp/sudoo-agent.env").write_text("\n".join(lines) + "\n")
pathlib.Path("/tmp/sudoo-agent.env").chmod(0o600)
PYEOF
chown odoo:odoo /tmp/sudoo-agent.env

run_as_odoo '
    mkdir -p /workspace/.sudoo
    . /tmp/sudoo-agent.env
    export SUDOO_CONFIG_DIR=/home/odoo/.config/sudoo ODOO_SOURCE_PATH=/odoo-source
    export DISPLAY=:99 PLAYWRIGHT_BROWSERS_PATH=/opt/playwright-browsers
    nohup /opt/sudoo-venv/bin/python -m sudoo.workspace.agent.server >>/workspace/.sudoo/agent.log 2>&1 &'

# Wait for sudoo-agent to be ready (up to 30s)
echo "  Waiting for sudoo-agent..."
for i in $(seq 1 30); do
    if curl -sf http://127.0.0.1:6090/api/health >/dev/null 2>&1; then
        echo "  sudoo-agent ready (${i}s)."
        break
    fi
    if [ "$i" -eq 30 ]; then
        echo "  WARNING: sudoo-agent did not become ready within 30s"
    fi
    sleep 1
done

echo ""
echo "=== Sudoo Workspace Ready ==="
echo "  Web UI:    http://localhost:6090"
echo "  Odoo:      http://localhost:8069"
echo ""

# Keep container running
exec "$@"
