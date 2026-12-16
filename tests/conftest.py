from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SAMPLES_DIR = ROOT / "samples"


@pytest.fixture(scope="session", autouse=True)
def ensure_synthetic_samples() -> None:
    """Automatically generate synthetic sample invoices before tests if samples/ is empty (gitignored)."""
    expected = [
        SAMPLES_DIR / "long_collective_1500_lines.pdf",
        SAMPLES_DIR / "long_collective_1500_lines.xml",
        SAMPLES_DIR / "scanned_legacy_invoice.pdf",
        SAMPLES_DIR / "scanned_legacy_invoice.csv",
    ]
    if not all(p.exists() for p in expected):
        script = ROOT / "scripts" / "generate_sample_fixtures.py"
        subprocess.run([sys.executable, str(script)], check=True)
