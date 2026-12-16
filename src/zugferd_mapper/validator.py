from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Literal

from lxml import etree
from pydantic import BaseModel, Field

from zugferd_mapper.system_tools import DEFAULT_MUSTANG_JAR, bootstrap_external_tools


class ValidationMessage(BaseModel):
    section: Literal["pdfa", "xml", "general"]
    severity: Literal["error", "warning", "notice"]
    criterion: str = ""
    message: str


class ValidationReport(BaseModel):
    executed: bool
    overall_valid: bool
    pdfa_valid: bool | None = None
    xml_valid: bool | None = None
    profile_detected: str | None = None
    errors: list[ValidationMessage] = Field(default_factory=list)
    warnings: list[ValidationMessage] = Field(default_factory=list)
    raw_output: str = ""


def validate_with_mustang(
    zugferd_pdf: str | Path,
    mustang_jar: str | Path | None = None,
    timeout_seconds: int = 120,
) -> ValidationReport:
    """Validate a generated ZUGFeRD PDF offline using Mustangproject CLI (veraPDF + EN 16931 Schematron)."""
    tools = bootstrap_external_tools()
    jar_path = Path(mustang_jar) if mustang_jar else DEFAULT_MUSTANG_JAR
    java_bin = tools.get("java") or shutil.which("java")

    if not java_bin or not jar_path.exists():
        return ValidationReport(
            executed=False,
            overall_valid=False,
            errors=[
                ValidationMessage(
                    section="general",
                    severity="error",
                    message=f"Java or Mustang-CLI jar not found at {jar_path}",
                )
            ],
        )

    cmd = [
        java_bin,
        "-jar",
        str(jar_path),
        "--action",
        "validate",
        "--disable-file-logging",
        "--source",
        str(Path(zugferd_pdf).resolve()),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_seconds)
    combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")

    # Extract <validation>...</validation> XML block emitted by Mustang-CLI
    xml_start = combined.find("<validation")
    xml_end = combined.rfind("</validation>")
    errors: list[ValidationMessage] = []
    warnings: list[ValidationMessage] = []
    pdfa_valid: bool | None = None
    xml_valid: bool | None = None
    overall_valid = proc.returncode == 0
    profile_detected: str | None = None

    if xml_start != -1 and xml_end != -1:
        xml_snippet = combined[xml_start : xml_end + len("</validation>")]
        try:
            root = etree.fromstring(xml_snippet.encode("utf-8", errors="replace"))
            summary_el = root.find("summary")
            if summary_el is not None and summary_el.get("status"):
                overall_valid = summary_el.get("status") == "valid"

            pdf_el = root.find("pdf")
            if pdf_el is not None:
                p_sum = pdf_el.find("summary")
                if p_sum is not None and p_sum.get("status"):
                    pdfa_valid = p_sum.get("status") == "valid"
                _collect_mustang_messages(pdf_el, "pdfa", errors, warnings)

            xml_el = root.find("xml")
            if xml_el is not None:
                x_sum = xml_el.find("summary")
                if x_sum is not None and x_sum.get("status"):
                    xml_valid = x_sum.get("status") == "valid"
                prof_el = xml_el.find(".//profile")
                if prof_el is not None and prof_el.text:
                    profile_detected = prof_el.text.strip()
                _collect_mustang_messages(xml_el, "xml", errors, warnings)
        except Exception as exc:
            warnings.append(
                ValidationMessage(
                    section="general",
                    severity="warning",
                    message=f"Could not parse Mustang XML report: {exc}",
                )
            )
    elif not overall_valid:
        errors.append(
            ValidationMessage(
                section="general",
                severity="error",
                message=f"Mustang validation exited with code {proc.returncode}",
            )
        )

    return ValidationReport(
        executed=True,
        overall_valid=overall_valid,
        pdfa_valid=pdfa_valid,
        xml_valid=xml_valid,
        profile_detected=profile_detected,
        errors=errors,
        warnings=warnings,
        raw_output=combined[-8000:],
    )


def _collect_mustang_messages(
    section_el: etree._Element,
    section_name: Literal["pdfa", "xml"],
    errors: list[ValidationMessage],
    warnings: list[ValidationMessage],
) -> None:
    for err in section_el.findall(".//error"):
        txt = "".join(err.itertext()).strip()
        if txt:
            errors.append(
                ValidationMessage(
                    section=section_name,
                    severity="error",
                    criterion=err.get("criterion", err.get("type", "")),
                    message=txt,
                )
            )
    for warn in section_el.findall(".//warning"):
        txt = "".join(warn.itertext()).strip()
        if txt:
            warnings.append(
                ValidationMessage(
                    section=section_name,
                    severity="warning",
                    criterion=warn.get("criterion", warn.get("type", "")),
                    message=txt,
                )
            )
