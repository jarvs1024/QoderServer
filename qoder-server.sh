#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PY_DIR="$SCRIPT_DIR/py"
PID_FILE="$SCRIPT_DIR/.qoder-server.pid"
LOG_FILE="$SCRIPT_DIR/test-run/logs/server.log"
CONFIG_PATH="${QODER_CONFIG_PATH:-$SCRIPT_DIR/test-run/config/config.yaml}"
CONFIG_DIR="$(dirname "$CONFIG_PATH")"

# --- Python version detection (require >=3.10) ---
_find_python() {
    local candidates=(python3.12 python3.11 python3.10 python3)
    for c in "${candidates[@]}"; do
        if command -v "$c" &>/dev/null; then
            local ver
            ver=$("$c" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || echo "0.0")
            local major=${ver%%.*}
            local minor=${ver##*.}
            if (( major > 3 || (major == 3 && minor >= 10) )); then
                echo "$c"
                return 0
            fi
        fi
    done
    return 1
}
PYTHON="$(_find_python || echo python3)"

# --- Read port from config (fallback 8080) ---
_get_port() {
    if [ -f "$CONFIG_PATH" ] && command -v python3 &>/dev/null; then
        "$PYTHON" -c "import yaml; print(yaml.safe_load(open('$CONFIG_PATH')).get('server',{}).get('port',8080))" 2>/dev/null || echo 8080
    else
        echo 8080
    fi
}

mkdir -p "$(dirname "$LOG_FILE")"

_is_running() {
    if [ -f "$PID_FILE" ]; then
        local pid
        pid=$(cat "$PID_FILE")
        if kill -0 "$pid" 2>/dev/null; then
            return 0
        fi
        rm -f "$PID_FILE"
    fi
    return 1
}

_do_start() {
    if _is_running; then
        echo "Already running (PID $(cat "$PID_FILE"))"
        return 0
    fi

    if [ ! -f "$CONFIG_PATH" ]; then
        echo "Config not found: $CONFIG_PATH"
        echo "Run '$0 init' first to generate config."
        return 1
    fi

    local port
    port=$(_get_port)

    echo "Starting QoderServer..."
    cd "$PY_DIR"
    QODER_CONFIG_PATH="$CONFIG_PATH" nohup "$PYTHON" main.py >> "$LOG_FILE" 2>&1 &
    local pid=$!
    echo "$pid" > "$PID_FILE"
    cd "$SCRIPT_DIR"

    sleep 2
    if kill -0 "$pid" 2>/dev/null; then
        echo "Started (PID $pid)"
        echo "  Python: $PYTHON ($($PYTHON --version 2>&1))"
        echo "  Config: $CONFIG_PATH"
        echo "  Log:    $LOG_FILE"
        echo "  URL:    http://127.0.0.1:${port}/healthz"
    else
        echo "Failed to start. Check log: $LOG_FILE"
        rm -f "$PID_FILE"
        return 1
    fi
}

_do_stop() {
    if ! _is_running; then
        echo "Not running"
        return 0
    fi

    local pid
    pid=$(cat "$PID_FILE")
    echo "Stopping QoderServer (PID $pid)..."
    kill "$pid" 2>/dev/null || true

    local i=0
    while kill -0 "$pid" 2>/dev/null && [ $i -lt 10 ]; do
        sleep 1
        i=$((i + 1))
    done

    if kill -0 "$pid" 2>/dev/null; then
        echo "Force killing..."
        kill -9 "$pid" 2>/dev/null || true
        sleep 1
    fi

    rm -f "$PID_FILE"
    echo "Stopped"
}

_do_restart() {
    _do_stop
    sleep 1
    _do_start
}

_do_status() {
    local port
    port=$(_get_port)

    if _is_running; then
        local pid
        pid=$(cat "$PID_FILE")
        echo "QoderServer is running (PID $pid)"

        if command -v curl &>/dev/null; then
            local health
            health=$(curl -s -m 3 http://127.0.0.1:${port}/healthz 2>/dev/null || echo "unreachable")
            echo "  Health: $health"

            local ready
            ready=$(curl -s -m 3 http://127.0.0.1:${port}/readyz 2>/dev/null || echo "unreachable")
            echo "  Ready:  $ready"
        fi

        if [ -f "$LOG_FILE" ]; then
            echo "  Log size: $(du -h "$LOG_FILE" 2>/dev/null | cut -f1)"
            echo "  Last log:"
            tail -3 "$LOG_FILE" 2>/dev/null | sed 's/^/    /'
        fi
    else
        echo "QoderServer is not running"
    fi
}

_do_logs() {
    local lines="${1:-50}"
    if [ -f "$LOG_FILE" ]; then
        tail -n "$lines" "$LOG_FILE"
    else
        echo "No log file found at $LOG_FILE"
    fi
}

_do_init() {
    local token="${1:-}"

    echo "=== QoderServer Init ==="
    echo ""

    # 1. Python version
    echo "[1/4] Checking Python..."
    if ! _find_python &>/dev/null; then
        echo "  ERROR: No Python >=3.10 found. Install python3.10+ first."
        return 1
    fi
    echo "  Found: $PYTHON ($($PYTHON --version 2>&1))"

    # 2. Create directories
    echo "[2/4] Creating directories..."
    mkdir -p "$CONFIG_DIR"
    mkdir -p "$(dirname "$LOG_FILE")"

    local data_dirs=(
        "$SCRIPT_DIR/test-run/data/qoder"
        "$SCRIPT_DIR/test-run/data/workspaces"
        "$SCRIPT_DIR/test-run/logs"
    )
    for d in "${data_dirs[@]}"; do
        if [ -d "$d" ] || mkdir -p "$d" 2>/dev/null; then
            echo "  OK: $d"
        else
            echo "  SKIP: $d (permission denied, create manually if needed)"
        fi
    done

    # 3. Generate config
    echo "[3/4] Config: $CONFIG_PATH"
    if [ -f "$CONFIG_PATH" ]; then
        echo "  Already exists, skipping."
    else
        local token_val="${token:-YOUR_QODER_TOKEN_HERE}"
        cat > "$CONFIG_PATH" <<YAML
server:
  port: 8080
  host: '0.0.0.0'
  api_key: ''
  body_limit: '8mb'
  cors_origins:
    - 'http://localhost:3000'

qoder:
  token: '${token_val}'
  config_dir: '$SCRIPT_DIR/test-run/data/qoder'
  model: 'auto'
  profile: 'readonly'
  persist_session: true

session:
  max_concurrent: 8
  queue_max: 32
  idle_ttl: 600000
  max_lifetime: 7200000
  turn_timeout: 600000
  max_turns: 30
  event_buffer_size: 2000

warm_pool:
  size: 2
  idle_ttl: 300000

logging:
  level: 'info'
  dir: '$SCRIPT_DIR/test-run/logs'
  retention_days: 14
  log_tool_input: false

storage:
  workspace_root: '$SCRIPT_DIR/test-run/data/workspaces'
  workspace_ttl: 604800000
YAML
        echo "  Generated."
        if [ -z "$token" ]; then
            echo "  WARNING: token is placeholder. Edit config or re-run: $0 init <token>"
        fi
    fi

    # 4. Install dependencies
    echo "[4/4] Installing dependencies..."
    "$PYTHON" -m pip install -q -r "$PY_DIR/requirements.txt" 2>&1 | tail -3
    echo "  Done."

    echo ""
    echo "=== Init complete ==="
    echo "  Config: $CONFIG_PATH"
    echo "  Start:  $0 start"
}

usage() {
    cat <<EOF
Usage: $(basename "$0") <command>

Commands:
  init [token]  Initialize dirs, config, and install deps
  start         Start the server
  stop          Stop the server
  restart       Restart the server
  status        Check if the server is running
  logs [N]      Show last N lines of log (default: 50)
  help          Show this help

Environment:
  QODER_CONFIG_PATH   Config file path (default: test-run/config/config.yaml)
EOF
}

case "${1:-help}" in
    init)      _do_init "${2:-}" ;;
    start)   _do_start ;;
    stop)    _do_stop ;;
    restart) _do_restart ;;
    status)  _do_status ;;
    logs)    _do_logs "${2:-50}" ;;
    help|*)  usage ;;
esac
