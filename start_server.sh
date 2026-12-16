#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"
OPEN_BROWSER=0
GENERATE_SAMPLES=0

usage() {
    cat <<EOF
Usage: ./start_server.sh [OPTIONS]

Launch the local ZUGFeRD Forge (EN 16931) Web UI Studio.
Automatically bootstraps .venv and Mustang-CLI if not yet installed.

Options:
  --host <addr>   Bind address (default: ${HOST}, or env HOST)
  --port <port>   Bind port (default: ${PORT}, or env PORT)
  --open          Open http://<host>:<port> in the default desktop browser
  --samples       Generate synthetic sample fixtures in samples/ before starting
  -h, --help      Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --host)
            HOST="$2"
            shift 2
            ;;
        --port)
            PORT="$2"
            shift 2
            ;;
        --open)
            OPEN_BROWSER=1
            shift
            ;;
        --samples)
            GENERATE_SAMPLES=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

# 1. Bootstrap Python virtual environment if missing
if [[ ! -x "$PROJECT_DIR/.venv/bin/zugferd-map" ]]; then
    echo "[setup] Initializing Python virtual environment in .venv..."
    python3 -m venv "$PROJECT_DIR/.venv"
    "$PROJECT_DIR/.venv/bin/pip" install --upgrade pip -q
    "$PROJECT_DIR/.venv/bin/pip" install -e "$PROJECT_DIR" -q
fi

# 2. Download & verify Mustang-CLI validator JAR if missing
MUSTANG_JAR="$PROJECT_DIR/tools/Mustang-CLI-2.26.0.jar"
MUSTANG_SHA256="42d7868cb68264874a7b8cab4c3587b03b23ccc7cd72373da917f66758bb9736"
if [[ ! -f "$MUSTANG_JAR" ]] && command -v curl >/dev/null 2>&1; then
    echo "[setup] Downloading Mustang-CLI-2.26.0.jar for offline EN 16931 + veraPDF validation..."
    mkdir -p "$PROJECT_DIR/tools"
    curl -fsSL "https://www.mustangproject.org/deploy/Mustang-CLI-2.26.0.jar" -o "$MUSTANG_JAR"
    if command -v sha256sum >/dev/null 2>&1; then
        echo "${MUSTANG_SHA256}  ${MUSTANG_JAR}" | sha256sum -c -
    elif command -v shasum >/dev/null 2>&1; then
        echo "${MUSTANG_SHA256}  ${MUSTANG_JAR}" | shasum -a 256 -c -
    fi
fi

# 3. Warn (non-blocking) if external CLI tools are missing on this machine
for tool in tesseract gs java; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "[warn] '$tool' is not on PATH. Run ./scripts/setup_env.sh (Ubuntu/Debian) or install Ghostscript, Tesseract (deu+eng), and Java." >&2
    fi
done

# 4. Optionally generate synthetic demo fixtures
if [[ "$GENERATE_SAMPLES" -eq 1 ]]; then
    "$PROJECT_DIR/.venv/bin/python" "$PROJECT_DIR/scripts/generate_sample_fixtures.py"
fi

URL="http://${HOST}:${PORT}"
echo "Starting ZUGFeRD Forge Studio at ${URL} (Press Ctrl+C to stop)..."

if [[ "$OPEN_BROWSER" -eq 1 ]]; then
    (
        sleep 1.2
        if command -v xdg-open >/dev/null 2>&1; then
            xdg-open "$URL" >/dev/null 2>&1 || true
        elif command -v open >/dev/null 2>&1; then
            open "$URL" >/dev/null 2>&1 || true
        fi
    ) &
fi

exec "$PROJECT_DIR/.venv/bin/zugferd-map" serve --host "$HOST" --port "$PORT"
