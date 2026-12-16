from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LOCAL_TESSDATA_DIR = PROJECT_ROOT / "tools" / "tessdata"
DEFAULT_MUSTANG_JAR = PROJECT_ROOT / "tools" / "Mustang-CLI-2.26.0.jar"

MIN_TRAINEDDATA_BYTES = 50_000


class TesseractOcrError(RuntimeError):
    pass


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


def _valid_traineddata_langs(directory: Path) -> set[str]:
    if not directory.is_dir():
        return set()
    langs: set[str] = set()
    for f in directory.glob("*.traineddata"):
        try:
            if f.is_file() and f.stat().st_size >= MIN_TRAINEDDATA_BYTES:
                langs.add(f.stem)
        except OSError:
            continue
    return langs


def resolve_tessdata_dir(tess_bin: str | None) -> Path | None:
    """Locate the best valid tessdata directory across Windows, macOS, and Linux,
    consolidating system eng/osd into local tools/tessdata when local German data is used."""
    candidates: list[Path] = [LOCAL_TESSDATA_DIR]

    # Check pre-existing TESSDATA_PREFIX (strip accidental quotes; check both dir and dir/tessdata)
    raw_prefix = os.environ.get("TESSDATA_PREFIX", "").strip().strip('"').strip("'")
    if raw_prefix:
        p_env = Path(raw_prefix)
        candidates.append(p_env)
        candidates.append(p_env / "tessdata")

    if tess_bin:
        tess_parent = Path(tess_bin).resolve().parent
        candidates.append(tess_parent / "tessdata")
        candidates.append(tess_parent.parent / "share" / "tessdata")

    if os.name == "nt":
        for env_k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(env_k)
            if base:
                candidates.append(Path(base) / "Tesseract-OCR" / "tessdata")
                candidates.append(Path(base) / "Programs" / "Tesseract-OCR" / "tessdata")
    else:
        candidates.extend(
            [
                Path("/usr/share/tesseract-ocr/5/tessdata"),
                Path("/usr/share/tesseract-ocr/4.00/tessdata"),
                Path("/usr/share/tessdata"),
                Path("/opt/homebrew/share/tessdata"),
                Path("/usr/local/share/tessdata"),
            ]
        )

    # Deduplicate while preserving order
    unique_dirs: list[Path] = []
    seen_norm: set[str] = set()
    for c in candidates:
        try:
            key = os.path.normcase(str(c.resolve())) if c.exists() else os.path.normcase(str(c))
        except OSError:
            continue
        if key not in seen_norm and c.is_dir():
            seen_norm.add(key)
            unique_dirs.append(c)

    # If LOCAL_TESSDATA_DIR has any valid traineddata (e.g. deu.traineddata on Windows),
    # copy missing eng.traineddata / osd.traineddata from system tessdata so one directory has all of them.
    local_langs = _valid_traineddata_langs(LOCAL_TESSDATA_DIR)
    if local_langs:
        for sys_dir in unique_dirs:
            if sys_dir == LOCAL_TESSDATA_DIR:
                continue
            for needed in ("eng", "deu", "osd"):
                if needed not in local_langs:
                    src_file = sys_dir / f"{needed}.traineddata"
                    if src_file.is_file() and src_file.stat().st_size >= MIN_TRAINEDDATA_BYTES:
                        try:
                            shutil.copy2(src_file, LOCAL_TESSDATA_DIR / f"{needed}.traineddata")
                            local_langs.add(needed)
                        except OSError:
                            pass

    # Score candidate directories: prioritize having both 'deu' and 'eng', then 'deu' or 'eng', then total count
    best_dir: Path | None = None
    best_score = (-1, -1, -1)
    for d in unique_dirs:
        langs = _valid_traineddata_langs(d)
        if not langs:
            continue
        has_both = 1 if ("deu" in langs and "eng" in langs) else 0
        has_either = (1 if "deu" in langs else 0) + (1 if "eng" in langs else 0)
        score = (has_both, has_either, len(langs))
        if score > best_score:
            best_score = score
            best_dir = d

    return best_dir


def negotiate_ocr_lang(requested_lang: str, tessdata_dir: Path | None) -> str:
    """Filter requested languages (e.g. 'deu+eng') against actually installed .traineddata files
    so a missing optional language pack falls back cleanly instead of failing Tesseract init."""
    if tessdata_dir is None:
        return requested_lang or "eng"
    available = _valid_traineddata_langs(tessdata_dir)
    if not available:
        return requested_lang or "eng"

    requested_parts = [p.strip() for p in (requested_lang or "deu+eng").split("+") if p.strip()]
    matched = [p for p in requested_parts if p in available]
    if matched:
        return "+".join(matched)
    if "eng" in available:
        return "eng"
    if "deu" in available:
        return "deu"
    non_aux = sorted(l for l in available if l not in {"osd", "equ", "snum"})
    return non_aux[0] if non_aux else next(iter(available))


def bootstrap_external_tools() -> dict[str, str | None]:
    """Auto-discover Ghostscript, Tesseract, tessdata, Java, and venv scripts across Windows, macOS, and Linux."""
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

    # 1. Ghostscript ('gs' on Unix, 'gswin64c.exe' / 'gswin32c.exe' on Windows)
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

    # 2. Tesseract OCR ('tesseract' / 'tesseract.exe') + verified tessdata directory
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

    tessdata_dir = resolve_tessdata_dir(tess_bin)
    if tessdata_dir is not None:
        # Overwrite (not setdefault!) so broken pre-existing TESSDATA_PREFIX env vars on Windows are healed
        os.environ["TESSDATA_PREFIX"] = str(tessdata_dir)

    # 3. Java ('java' / 'java.exe') for Mustang-CLI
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

    # 4. qpdf
    qpdf_bin = shutil.which("qpdf")
    if not qpdf_bin and is_win:
        qpdf_patterns = [(pf, "qpdf*/bin/qpdf.exe") for pf in prog_files]
        found_qpdf = _glob_first_existing(qpdf_patterns)
        if found_qpdf:
            _prepend_to_path(found_qpdf.parent)
            qpdf_bin = str(found_qpdf)

    ocrmypdf_bin = shutil.which("ocrmypdf")
    return {
        "python": sys.executable,
        "ghostscript": gs_bin,
        "tesseract": tess_bin,
        "tessdata_dir": str(tessdata_dir) if tessdata_dir else None,
        "ocrmypdf": ocrmypdf_bin,
        "qpdf": qpdf_bin,
        "java": java_bin,
        "mustang_jar": str(DEFAULT_MUSTANG_JAR) if DEFAULT_MUSTANG_JAR.is_file() else None,
    }


def check_tesseract_languages(tess_bin: str | None) -> list[str]:
    tessdata_dir = resolve_tessdata_dir(tess_bin)
    if tessdata_dir is not None:
        langs = sorted(_valid_traineddata_langs(tessdata_dir))
        if langs:
            return langs
    if not tess_bin:
        return []
    try:
        proc = subprocess.run([tess_bin, "--list-langs"], capture_output=True, text=True, timeout=10)
        lines = (proc.stdout + "\n" + proc.stderr).splitlines()
        return [
            ln.strip()
            for ln in lines
            if ln.strip() and not ln.lower().startswith("list of available")
        ]
    except Exception:
        return []


def run_tesseract_image(
    image: Image.Image,
    *,
    lang: str = "deu+eng",
    psm: str = "6",
    timeout_seconds: int = 60,
) -> str:
    """Invoke Tesseract directly via subprocess argv list, bypassing pytesseract's Windows shlex.split quote bug."""
    tools = bootstrap_external_tools()
    tess_bin = tools.get("tesseract")
    if not tess_bin:
        raise TesseractOcrError(
            "Tesseract OCR executable not found. Run install_windows.bat (Windows) or ./scripts/setup_env.sh (Linux)."
        )

    tessdata_str = tools.get("tessdata_dir")
    tessdata_dir = Path(tessdata_str) if tessdata_str else None
    effective_lang = negotiate_ocr_lang(lang, tessdata_dir)

    env = os.environ.copy()
    if tessdata_dir is not None:
        env["TESSDATA_PREFIX"] = str(tessdata_dir)
    else:
        env.pop("TESSDATA_PREFIX", None)

    with tempfile.TemporaryDirectory(prefix="zugferd_ocr_") as tmpdir:
        img_path = Path(tmpdir) / "crop.png"
        image.save(img_path, format="PNG")

        cmd = [
            tess_bin,
            str(img_path),
            "stdout",
            "-l",
            effective_lang,
            "--oem",
            "3",
            "--psm",
            str(psm),
        ]
        if tessdata_dir is not None:
            # Passed as raw argv list item - NEVER quote-wrapped!
            cmd.extend(["--tessdata-dir", str(tessdata_dir)])

        proc = subprocess.run(cmd, env=env, capture_output=True, timeout=timeout_seconds)
        if proc.returncode != 0:
            stderr_msg = proc.stderr.decode("utf-8", errors="replace").strip()
            avail = sorted(_valid_traineddata_langs(tessdata_dir)) if tessdata_dir else []
            raise TesseractOcrError(
                f"Tesseract failed (lang={effective_lang!r}, tessdata={tessdata_str!r}, available={avail}): {stderr_msg}"
            )
        return proc.stdout.decode("utf-8", errors="replace")
