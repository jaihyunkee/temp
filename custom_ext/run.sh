#!/bin/bash
#
# Launcher for the closed-network pgvector deployment.
#
# The repo ships launch.sh, but it starts `ollama serve` alongside the app,
# which has nothing to run against here. This one just sets the bind address
# gradio needs and checks the things that fail silently if left unset.
#
#   ./custom_ext/run.sh            run in the foreground (Ctrl-C to stop)
#   ./custom_ext/run.sh --daemon   detach, log to ktem_app_data/kotaemon.log
#
set -euo pipefail

# Work from the repo root no matter where this is invoked from.
cd "$(dirname "$0")/.."

: "${GRADIO_SERVER_NAME:=0.0.0.0}"
: "${GRADIO_SERVER_PORT:=7860}"
export GRADIO_SERVER_NAME GRADIO_SERVER_PORT

PYTHON=".venv/bin/python"
if [ ! -x "$PYTHON" ]; then
    echo "error: $PYTHON not found or not executable." >&2
    echo "       The venv symlink breaks when the uv-managed interpreter is" >&2
    echo "       missing; 'uv python install 3.10' usually restores it." >&2
    exit 1
fi

if [ ! -f .env ]; then
    echo "error: .env missing. Copy it in and fill the PGVECTOR_/INTERNAL_ keys." >&2
    exit 1
fi

# --- preflight ----------------------------------------------------------
# These all fail quietly at runtime rather than at startup, so surface them here.

env_val() {
    # Read a key from .env without sourcing it (values may contain spaces or #).
    sed -n "s/^$1=//p" .env | tail -1 | tr -d "\"' \r"
}

# The master switch. Without it flowsettings falls back to stock kotaemon -
# upload tab, File Collection, no pgvector - which looks like a working app.
if [ "$(env_val USE_PGVECTOR)" != "true" ]; then
    echo "warn: USE_PGVECTOR is not 'true' - starting as STOCK kotaemon."
    echo "      The pgvector index and the custom reasoning are both inactive."
fi

if ! "$PYTHON" -c "import psycopg2" 2>/dev/null; then
    echo "warn: psycopg2 is not installed - pgvector queries will fail."
    echo "      Carry in the psycopg2-binary wheel and pip install it."
fi

if [ -z "$(env_val PGVECTOR_DSN)" ]; then
    echo "warn: PGVECTOR_DSN is empty - starting in MOCK mode."
    echo "      Retrieval returns five fabricated documents, not your data."
fi

if [ -z "$(env_val INTERNAL_EMB_URL)" ]; then
    echo "warn: INTERNAL_EMB_URL is empty - no embedding model for the query vector."
fi

if [ -z "$(env_val INTERNAL_LLM_URL)" ]; then
    echo "warn: INTERNAL_LLM_URL is empty - falling back to whatever LLM is default."
fi

# --- launch -------------------------------------------------------------

if [ "${1:-}" = "--daemon" ]; then
    LOG="ktem_app_data/kotaemon.log"
    PIDFILE="ktem_app_data/kotaemon.pid"
    mkdir -p "$(dirname "$LOG")"
    # setsid detaches from the terminal so the app survives logout.
    setsid nohup "$PYTHON" app.py > "$LOG" 2>&1 < /dev/null &
    echo $! > "$PIDFILE"
    echo "started (pid $!) on $GRADIO_SERVER_NAME:$GRADIO_SERVER_PORT"
    echo "log: $LOG"
    # Deliberately not pkill -f: that pattern also matches the shell running
    # the command, so it kills the caller's own session.
    echo "stop: kill \$(cat $PIDFILE)"
else
    echo "starting on $GRADIO_SERVER_NAME:$GRADIO_SERVER_PORT"
    exec "$PYTHON" app.py
fi
