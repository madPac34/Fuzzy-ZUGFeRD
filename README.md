# Fuzzy-ZUGFeRD (`zugferd-mapper`)

Strictly offline Python CLI & local Web UI Studio to generate validated **ZUGFeRD 2.x / Factur-X (`EN 16931` Comfort profile)** hybrid `PDF/A-3b` documents from:
1. **Legacy normal PDFs** (including very long 40–500+ page collective invoices and rasterized/scanned PDFs without embedded text).
2. **Arbitrary line-item exports (`XML`, `CSV`, or `JSON`)** mapped dynamically via declarative **YAML profiles**.

## Key Features
- **Targeted First & Last Page Offline Extraction:** Extracts invoice header, buyer address, bank/tax details, and printed summary totals strictly offline from Page 1 and the Last Page using `pdfplumber` with automatic **Tesseract DE/EN OCR** fallback and normalized `[x0, y0, x1, y1]` coordinate zones.
- **Missing-Field Raising & Interactive Resolution:** Detects missing mandatory `EN 16931` / § 14 UStG fields (`BT-1`, `BT-2`, `BT-72` or `BT-73..74`, `BT-31`/`BT-32`, `BT-84`, `BT-20`/`BT-9`, postal codes, etc.) and lets you **pick an OCR bounding box visually on the PDF** or **input overrides manually** in both the Web UI Studio and CLI (`--interactive` / `--set`).
- **Long-Invoice Line Handling:** Supports thousands of line items, German/English decimals (`1.234,56`, `123,45-`), UN/ECE Rec 20 unit lookup (`Stk -> H87`, `Std -> HUR`, `Psch -> LS`, etc.), subtotal row skipping, and comment/section-header folding into `BT-154`.
- **Totals Reconciliation:** Cross-checks EN 16931 tax-bucket sums (`BR-CO-10..16`) against the PDF's printed footer totals and flags penny/rounding drift.
- **Offline `PDF/A-3b` Upgrade & Mustang Validation:** Upgrades legacy PDFs via `ocrmypdf --skip-text --output-type pdfa-3` (or Ghostscript `gswin64c` / `gs` fallback), embeds XSD-checked `factur-x.xml` + XMP RDF metadata, and validates offline with `Mustang-CLI` (`veraPDF` + `EN 16931` Schematron).

## Privacy & Public-Repository Safeguards
- **100% Local Processing:** Zero outbound API calls during OCR, mapping, PDF/A conversion, or validation.
- **Gitignore Protection for Real Invoices & Company Profiles:** `.gitignore` automatically excludes `*.pdf`, `samples/`, `inbox/`, `outbox/`, `uploads/`, `.env*`, and profiles named `profiles/local_*.yaml`, `profiles/private_*.yaml`, or `profiles/custom_*.yaml` so real customer invoices, IBANs, and tax numbers are never accidentally committed.

---

## Installation & Quickstart

### Windows (10 / 11)
Run **`install_windows.bat`** once (double-click or run in `cmd` / PowerShell). Using `winget`, it automatically installs and configures everything needed if missing:
- Python 3.12 + `.venv` with all Python packages (`ocrmypdf`, `drafthorse`, `factur-x`, `fastapi`, `pikepdf`, etc.)
- Ghostscript (`gswin64c.exe`) & QPDF for `PDF/A-3b` conversion
- Tesseract OCR + **German (`deu`) & English (`eng`)** language models
- Java 21 JRE + SHA-256-verified `Mustang-CLI-2.26.0.jar`
- Synthetic demo invoices + `zugferd-map doctor` verification

```bat
REM 1. Full one-time Windows setup (system tools + Python .venv + German OCR + Mustang-CLI)
install_windows.bat

REM 2. Launch the Web UI Studio (opens http://127.0.0.1:8000 in your browser)
start_server.bat

REM Optional: check environment health at any time
.venv\Scripts\zugferd-map.exe doctor
```

### Linux / WSL (Ubuntu / Debian)
```bash
# 1. Install system tools (Ghostscript, Tesseract DE/EN, OCRmyPDF), Mustang-CLI, and Python .venv
./scripts/setup_env.sh

# 2. Generate synthetic sample fixtures (1,500-line collective PDF+XML & scanned OCR PDF+CSV)
.venv/bin/python scripts/generate_sample_fixtures.py

# 3. Verify all dependencies
.venv/bin/zugferd-map doctor

# 4. Launch the interactive local Web UI Studio
./start_server.sh
```

---

## CLI Usage

```bash
# Inspect an unknown XML/CSV/JSON export + PDF Page 1 & Last Page
.venv/bin/zugferd-map inspect \
  --pdf samples/long_collective_1500_lines.pdf \
  --data samples/long_collective_1500_lines.xml

# Convert & Mustang-validate a single invoice (add -i to resolve missing fields interactively)
.venv/bin/zugferd-map convert \
  --pdf samples/long_collective_1500_lines.pdf \
  --data samples/long_collective_1500_lines.xml \
  --profile profiles/example_legacy_xml.yaml \
  --out outbox/long_1500_zugferd.pdf

# Batch-convert a directory of <name>.pdf + <name>.xml|csv|json pairs
.venv/bin/zugferd-map batch \
  --input-dir samples \
  --profile profiles/example_legacy_xml.yaml \
  --out-dir outbox
```

## Running Tests

```bash
.venv/bin/pytest -v
```
