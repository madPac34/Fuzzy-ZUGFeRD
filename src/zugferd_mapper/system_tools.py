from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytesseract

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LOCAL_TESSDATA_DIR = PROJECT_ROOT / "tools" / "tessdata"
DEFAULT_MUSTANG_JAR = PROJECT_ROOT / "tools" / "Mustang-CLI-2.26.0.jar"

_BOOTSTRAPPED = False


def _prepend_to_path(directory: Path) -> None:
    dir_str = str(directory)
    current = os.environ.get("PATH", "")
    parts = current.split(os.pathsep) if current else []
    if all(os.path.normcase(p) != os.path.normcase(dir_str) for p in parts):
        os.environ["PATH"] = dir_str + (os.pathsep + current if current else "")


def _glob_first_existing(patterns: list[tuple[Path, str]]) -> Path | None:
    for base, pattern in patterns:
        if base.exists():
            matches = sorted(base.glob(pattern), reverse=True)
            for m in matches:
                if m.is_file():
                    return m
    return None


def bootstrap_external_tools() -> dict[str, str | None]:
    """Auto-discover Ghostscript, Tesseract, Java, and venv scripts across Windows, macOS, and Linux,
    adding standard Windows installation folders to PATH so ocrmypdf and pytesseract work out of the box."""
    global _BOOTSTRAPPED

    # 1. Ensure active Python's Scripts/bin directory is on PATH (so .venv/Scripts/ocrmypdf.exe is found)
    py_bin_dir = Path(sys.executable).resolve().parent
    if py_bin_dir.exists():
        _prepend_to_path(py_bin_dir)

    is_win = os.name == "nt"
    prog_files = [
        Path(p)
        for p in [
            os.environ.get("ProgramFiles"),
            os.environ.get("ProgramFiles(x86)"),
            os.environ.get("LOCALAPPDATA"),
        ]
        if p
    ]

    # 2. Ghostscript ('gs' on Unix, 'gswin64c.exe' / 'gswin32c.exe' on Windows)
    gs_bin = shutil.which("gs") or shutil.which("gswin64c") or shutil.which("gswin32c")
    if not gs_bin and is_win:
        gs_patterns = []
        for pf in prog_files:
            gs_patterns.append((pf / "gs", "gs*/bin/gswin64c.exe"))
            gs_patterns.append((pf / "gs", "gs*/bin/gswin32c.exe"))
        found_gs = _glob_first_existing(gs_patterns)
        if found_gs:
            _prepend_to_path(found_gs.parent)
            gs_bin = str(found_gs)

    # 3. Tesseract OCR ('tesseract' / 'tesseract.exe') + local tools/tessdata fallback
    tess_bin = shutil.which("tesseract")
    if not tess_bin and is_win:
        tess_candidates = [
            pf / sub / "tesseract.exe"
            for pf in prog_files
            for sub in ("Tesseract-OCR", "Programs/Tesseract-OCR")
        ]
        found_tess = next((c for c in tess_candidates if c.is_file()), None)
        if found_tess:
            _prepend_to_path(found_tess.parent)
            tess_bin = str(found_tess)

    if tess_bin:
        pytesseract.pytesseract.tesseract_cmd = tess_bin

    if (LOCAL_TESSDATA_DIR / "deu.traineddata").is_file():
        os.environ.setdefault("TESSDATA_PREFIX", str(LOCAL_TESSDATA_DIR))

    # 4. Java ('java' / 'java.exe') for Mustang-CLI
    java_bin = shutil.which("java")
    if not java_bin:
        java_home = os.environ.get("JAVA_HOME")
        if java_home:
            cand = Path(java_home) / "bin" / ("java.exe" if is_win else "java")
            if cand.is_file():
                _prepend_to_path(cand.parent)
                java_bin = str(cand)
    if not java_bin and is_win:
        java_patterns = []
        for pf in prog_files:
            java_patterns.append((pf / "Eclipse Adoptium", "j*/bin/java.exe"))
            java_patterns.append((pf / "Microsoft", "jdk*/bin/java.exe"))
            java_patterns.append((pf / "Java", "*/bin/java.exe"))
        found_java = _glob_first_existing(java_patterns)
        if found_java:
            _prepend_to_path(found_java.parent)
            java_bin = str(found_java)

    # 5. qpdf (needed by ocrmypdf on Windows if installed via winget/chocolatey)
    qpdf_bin = shutil.which("qpdf")
    if not qpdf_bin and is_win:
        qpdf_patterns = [(pf, "qpdf*/bin/qpdf.exe") for pf in prog_files]
        found_qpdf = _glob_first_existing(qpdf_patterns)
        if found_qpdf:
            _prepend_to_path(found_qpdf.parent)
            qpdf_bin = str(found_qpdf)

    ocrmypdf_bin = shutil.which("ocrmypdf")
    _BOOTSTRAPPED = True
    return {
        "python": sys.executable,
        "ghostscript": gs_bin,
        "tesseract": tess_bin,
        "ocrmypdf": ocrmypdf_bin,
        "qpdf": qpdf_bin,
        "java": java_bin,
        "mustang_jar": str(DEFAULT_MUSTANG_JAR) if DEFAULT_MUSTANG_JAR.is_file() else None,
    }


def check_tesseract_languages(tess_bin: str | None) -> list[str]:
    if not tess_bin:
        return []
    cmd = [tess_bin, "--list-langs"]
    if (LOCAL_TESSDATA_DIR / "deu.traineddata").is_file():
        cmd.extend(["--tessdata-dir", str(LOCAL_TESSDATA_DIR)])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        lines = (proc.stdout + "\n" + proc.stderr).splitlines()
        return [
            ln.strip()
            for ln in lines
            if ln.strip() and not ln.lower().startswith("list of available")
        ]
    except Exception:
        return []
