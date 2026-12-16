from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from facturx import generate_from_file

from zugferd_mapper.system_tools import bootstrap_external_tools


class PdfAConversionError(RuntimeError):
    pass


def convert_to_pdfa3b(input_pdf: str | Path, output_pdfa: str | Path) -> Path:
    """Upgrade any normal/legacy PDF (including multi-hundred-page invoices) to strict PDF/A-3b."""
    tools = bootstrap_external_tools()
    in_path = Path(input_pdf).resolve()
    out_path = Path(output_pdfa).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Primary strategy: ocrmypdf --skip-text --output-type pdfa-3 --optimize 0
    # Uses Ghostscript + pikepdf + sRGB ICC OutputIntent without re-OCR'ing or recompressing 100s of pages.
    ocrmypdf_bin = tools.get("ocrmypdf") or shutil.which("ocrmypdf")
    if ocrmypdf_bin:
        cmd = [
            ocrmypdf_bin,
            "--skip-text",
            "--output-type",
            "pdfa-3",
            "--optimize",
            "0",
            "--quiet",
            str(in_path),
            str(out_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode == 0 and out_path.exists():
            return out_path

    # Fallback strategy: direct Ghostscript PDF/A-3b conversion with explicit sRGB ICC OutputIntent
    gs_bin = (
        tools.get("ghostscript")
        or shutil.which("gs")
        or shutil.which("gswin64c")
        or shutil.which("gswin32c")
    )
    if not gs_bin:
        raise PdfAConversionError(
            "Neither ocrmypdf nor Ghostscript (gs / gswin64c.exe) succeeded or was found. "
            "Run install_windows.bat (Windows) or ./scripts/setup_env.sh (Linux)."
        )

    gs_root = Path(gs_bin).resolve().parents[1]
    icc_candidates = [
        gs_root / "iccprofiles" / "srgb.icc",
        Path("/usr/share/color/icc/sRGB.icc"),
        Path("/usr/share/ghostscript/10.02.1/iccprofiles/srgb.icc"),
    ]
    icc_path = next((p for p in icc_candidates if p.exists()), None)
    if icc_path is None:
        for search_dir in (gs_root, Path("/usr/share/ghostscript")):
            if search_dir.exists():
                found = list(search_dir.rglob("srgb.icc"))
                if found:
                    icc_path = found[0]
                    break

    with tempfile.TemporaryDirectory() as tmpdir:
        pdfa_def = Path(tmpdir) / "pdfa_def.ps"
        # Always use forward slashes inside PostScript string literals so Windows backslashes aren't parsed as escapes
        icc_str = icc_path.resolve().as_posix() if icc_path else "srgb.icc"
        pdfa_def.write_text(
            f"""%!
[ /Title (Invoice)
  /DOCINFO pdfmark
[ /_objdef {{icc_PDFA}} /type /stream /OBJ pdfmark
[ {{icc_PDFA}} << /N 3 >> /PUT pdfmark
[ {{icc_PDFA}} ({icc_str}) (r) file /PUT pdfmark
[ /Type /OutputIntent
  /S /GTS_PDFA1
  /OutputConditionIdentifier (sRGB)
  /DestOutputProfile {{icc_PDFA}}
  /Info (sRGB IEC61966-2.1)
  / OutputIntent pdfmark
""",
            encoding="utf-8",
        )
        gs_cmd = [
            gs_bin,
            "-dPDFA=3",
            "-dBATCH",
            "-dNOPAUSE",
            "-dNOOUTERSAVE",
            "-sColorConversionStrategy=RGB",
            "-sDEVICE=pdfwrite",
            "-dPDFACompatibilityPolicy=1",
            f"-sOutputFile={out_path}",
            str(pdfa_def),
            str(in_path),
        ]
        proc_gs = subprocess.run(gs_cmd, capture_output=True, text=True)
        if proc_gs.returncode != 0 or not out_path.exists():
            raise PdfAConversionError(
                f"Ghostscript PDF/A-3b conversion failed: {proc_gs.stderr or proc_gs.stdout}"
            )
    return out_path


def assemble_zugferd_pdf(
    *,
    input_pdf: str | Path,
    cii_xml_bytes: bytes,
    output_pdf: str | Path,
    pdf_metadata: dict[str, str] | None = None,
) -> Path:
    """Convert input_pdf to PDF/A-3b and embed factur-x.xml + EN 16931 XMP metadata."""
    out_path = Path(output_pdf).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmpdir:
        clean_pdfa = Path(tmpdir) / "clean_pdfa3.pdf"
        convert_to_pdfa3b(input_pdf, clean_pdfa)

        generate_from_file(
            str(clean_pdfa),
            cii_xml_bytes,
            flavor="factur-x",
            level="en16931",
            check_xsd=True,
            pdf_metadata=pdf_metadata,
            afrelationship="data",
            output_pdf_file=str(out_path),
        )
    return out_path
