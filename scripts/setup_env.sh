#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

echo "[1/4] Installing system dependencies (Ghostscript, Tesseract DE/EN, OCRmyPDF, qpdf)..."
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
    ghostscript \
    tesseract-ocr \
    tesseract-ocr-deu \
    tesseract-ocr-eng \
    ocrmypdf \
    qpdf \
    icc-profiles-free

echo "[2/4] Downloading and verifying Mustang-CLI-2.26.0.jar..."
mkdir -p "$PROJECT_DIR/tools"
MUSTANG_JAR="$PROJECT_DIR/tools/Mustang-CLI-2.26.0.jar"
MUSTANG_SHA256="42d7868cb68264874a7b8cab4c3587b03b23ccc7cd72373da917f66758bb9736"

if [ ! -f "$MUSTANG_JAR" ]; then
    curl -fsSL "https://www.mustangproject.org/deploy/Mustang-CLI-2.26.0.jar" -o "$MUSTANG_JAR"
fi
echo "${MUSTANG_SHA256}  ${MUSTANG_JAR}" | sha256sum -c -

echo "[3/4] Creating Python virtual environment and installing dependencies..."
mkdir -p "$PROJECT_DIR/src/zugferd_mapper"
touch "$PROJECT_DIR/src/zugferd_mapper/__init__.py"
touch "$PROJECT_DIR/README.md"

if [ ! -d "$PROJECT_DIR/.venv" ]; then
    python3 -m venv "$PROJECT_DIR/.venv"
fi
"$PROJECT_DIR/.venv/bin/pip" install --upgrade pip -q
"$PROJECT_DIR/.venv/bin/pip" install -e ".[dev]" -q

echo "[4/4] Setup complete!"
