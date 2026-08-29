#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PY_DIR="$SCRIPT_DIR/py"
PID_FILE="$SCRIPT_DIR/.qoder-server.pid"
LOG_FILE="$SCRIPT_DIR/test-run/logs/server.log"
CONFIG_PATH="${QODER_CONFIG_PATH:-$SCRIPT_DIR/test-run/config/config.yaml}"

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

    echo "Starting QoderServer..."
    cd "$PY_DIR"
    QODER_CONFIG_PATH="$CONFIG_PATH" nohup python3 main.py >> "$LOG_FILE" 2>&1 &
    local pid=$!
    echo "$pid" > "$PID_FILE"
    cd "$SCRIPT_DIR"

    sleep 2
    if kill -0 "$pid" 2>/dev/null; then
        echo "Started (PID $pid)"
        echo "  Config: $CONFIG_PATH"
        echo "  Log:    $LOG_FILE"
        echo "  URL:    http://127.0.0.1:8080/healthz"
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
    if _is_running; then
        local pid
        pid=$(cat "$PID_FILE")
        echo "QoderServer is running (PID $pid)"

        if command -v curl &>/dev/null; then
            local health
            health=$(curl -s -m 3 http://127.0.0.1:8080/healthz 2>/dev/null || echo "unreachable")
            echo "  Health: $health"

            local ready
            ready=$(curl -s -m 3 http://127.0.0.1:8080/readyz 2>/dev/null || echo "unreachable")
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

usage() {
    cat <<EOF
Usage: $(basename "$0") <command>

Commands:
  start       Start the server
  stop        Stop the server
  restart     Restart the server
  status      Check if the server is running
  logs [N]    Show last N lines of log (default: 50)
  help        Show this help

Environment:
  QODER_CONFIG_PATH   Config file path (default: test-run/config/config.yaml)
EOF
}

case "${1:-help}" in
    start)   _do_start ;;
    stop)    _do_stop ;;
    restart) _do_restart ;;
    status)  _do_status ;;
    logs)    _do_logs "${2:-50}" ;;
    help|*)  usage ;;
esac
