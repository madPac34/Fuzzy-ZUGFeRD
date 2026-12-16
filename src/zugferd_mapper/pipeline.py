from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from zugferd_mapper.cii_builder import build_cii_xml
from zugferd_mapper.mapper import MappingResult, map_invoice
from zugferd_mapper.models import MissingFieldIssue, MissingFieldsError
from zugferd_mapper.pdfa_embedder import assemble_zugferd_pdf
from zugferd_mapper.profile import MappingProfile
from zugferd_mapper.reconciler import ReconciliationReport, reconcile_and_preflight
from zugferd_mapper.validator import ValidationReport, validate_with_mustang


class PipelineResult(BaseModel):
    status: Literal["SUCCESS", "NEEDS_INPUT", "RECONCILIATION_FAILED", "VALIDATION_FAILED", "ERROR"]
    pdf_path: str
    data_path: str
    output_pdf: str | None = None
    mapping: MappingResult | None = None
    reconciliation: ReconciliationReport | None = None
    validation: ValidationReport | None = None
    cii_xml_preview: str | None = None
    error_message: str | None = None


def run_dry_run(
    *,
    pdf_path: str | Path | None,
    data_path: str | Path,
    profile: MappingProfile,
    manual_overrides: dict[str, Any] | None = None,
) -> PipelineResult:
    """Fast (<1s) mapping + missing-field detection + reconciliation + CII XML preview."""
    mapping_res = map_invoice(
        pdf_path=pdf_path,
        data_path=data_path,
        profile=profile,
        manual_overrides=manual_overrides,
        strict_missing=False,
    )
    recon = reconcile_and_preflight(mapping_res.invoice, profile.reconciliation)

    xml_preview: str | None = None
    if not mapping_res.missing_fields and not recon.has_preflight_errors:
        try:
            xml_bytes = build_cii_xml(mapping_res.invoice, validate_xsd=True)
            xml_preview = xml_bytes.decode("utf-8")
        except Exception as exc:
            return PipelineResult(
                status="ERROR",
                pdf_path=str(pdf_path or ""),
                data_path=str(data_path),
                mapping=mapping_res,
                reconciliation=recon,
                error_message=f"CII XML XSD validation error: {exc}",
            )

    if mapping_res.missing_fields:
        st: Literal["SUCCESS", "NEEDS_INPUT", "RECONCILIATION_FAILED", "VALIDATION_FAILED", "ERROR"] = "NEEDS_INPUT"
    elif recon.status == "FAIL" or recon.has_preflight_errors:
        st = "RECONCILIATION_FAILED"
    else:
        st = "SUCCESS"

    return PipelineResult(
        status=st,
        pdf_path=str(pdf_path or ""),
        data_path=str(data_path),
        mapping=mapping_res,
        reconciliation=recon,
        cii_xml_preview=xml_preview,
    )


def convert_single_invoice(
    *,
    pdf_path: str | Path,
    data_path: str | Path,
    profile: MappingProfile,
    output_pdf: str | Path,
    manual_overrides: dict[str, Any] | None = None,
    validate: bool = True,
    fail_on_reconcile_error: bool = True,
    fail_on_reconcile_warn: bool = False,
    raise_on_missing: bool = False,
) -> PipelineResult:
    """Execute full ZUGFeRD generation pipeline: extract/OCR -> map -> reconcile -> PDF/A-3b + XML -> Mustang validate."""
    mapping_res = map_invoice(
        pdf_path=pdf_path,
        data_path=data_path,
        profile=profile,
        manual_overrides=manual_overrides,
        strict_missing=raise_on_missing,
    )

    if mapping_res.missing_fields:
        recon = reconcile_and_preflight(mapping_res.invoice, profile.reconciliation)
        return PipelineResult(
            status="NEEDS_INPUT",
            pdf_path=str(pdf_path),
            data_path=str(data_path),
            mapping=mapping_res,
            reconciliation=recon,
            error_message=f"Missing {len(mapping_res.missing_fields)} required field(s)",
        )

    recon = reconcile_and_preflight(mapping_res.invoice, profile.reconciliation)
    if recon.has_preflight_errors or (fail_on_reconcile_error and recon.status == "FAIL") or (
        fail_on_reconcile_warn and recon.status == "WARN"
    ):
        return PipelineResult(
            status="RECONCILIATION_FAILED",
            pdf_path=str(pdf_path),
            data_path=str(data_path),
            mapping=mapping_res,
            reconciliation=recon,
            error_message="Reconciliation or EN 16931 preflight checks failed.",
        )

    try:
        cii_bytes = build_cii_xml(mapping_res.invoice, validate_xsd=True)
    except Exception as exc:
        return PipelineResult(
            status="ERROR",
            pdf_path=str(pdf_path),
            data_path=str(data_path),
            mapping=mapping_res,
            reconciliation=recon,
            error_message=f"Failed to generate XSD-valid CII XML: {exc}",
        )

    inv = mapping_res.invoice
    pdf_meta = {
        "author": inv.seller.name or "",
        "title": f"Invoice {inv.header.invoice_number}",
        "subject": f"ZUGFeRD EN 16931 Invoice {inv.header.invoice_number}",
    }

    try:
        out_file = assemble_zugferd_pdf(
            input_pdf=pdf_path,
            cii_xml_bytes=cii_bytes,
            output_pdf=output_pdf,
            pdf_metadata=pdf_meta,
        )
    except Exception as exc:
        return PipelineResult(
            status="ERROR",
            pdf_path=str(pdf_path),
            data_path=str(data_path),
            mapping=mapping_res,
            reconciliation=recon,
            cii_xml_preview=cii_bytes.decode("utf-8"),
            error_message=f"PDF/A-3b conversion or embedding failed: {exc}",
        )

    val_report: ValidationReport | None = None
    if validate:
        val_report = validate_with_mustang(out_file)
        if val_report.executed and not val_report.overall_valid:
            return PipelineResult(
                status="VALIDATION_FAILED",
                pdf_path=str(pdf_path),
                data_path=str(data_path),
                output_pdf=str(out_file),
                mapping=mapping_res,
                reconciliation=recon,
                validation=val_report,
                cii_xml_preview=cii_bytes.decode("utf-8"),
                error_message="Mustang CLI validation reported errors.",
            )

    return PipelineResult(
        status="SUCCESS",
        pdf_path=str(pdf_path),
        data_path=str(data_path),
        output_pdf=str(out_file),
        mapping=mapping_res,
        reconciliation=recon,
        validation=val_report,
        cii_xml_preview=cii_bytes.decode("utf-8"),
    )


def discover_invoice_pairs(input_dir: str | Path) -> list[tuple[Path, Path]]:
    """Pair <stem>.pdf with <stem>.(xml|csv|json) in input_dir."""
    in_dir = Path(input_dir)
    pairs: list[tuple[Path, Path]] = []
    for pdf in sorted(in_dir.glob("*.pdf")):
        if pdf.name.endswith("_zugferd.pdf"):
            continue
        for ext in (".xml", ".XML", ".csv", ".CSV", ".json", ".JSON"):
            candidate = in_dir / f"{pdf.stem}{ext}"
            if candidate.exists():
                pairs.append((pdf, candidate))
                break
    return pairs


def convert_batch(
    *,
    input_dir: str | Path,
    output_dir: str | Path,
    profile: MappingProfile,
    validate: bool = True,
    workers: int = 2,
) -> list[PipelineResult]:
    pairs = discover_invoice_pairs(input_dir)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[PipelineResult] = []

    def _run_one(pair: tuple[Path, Path]) -> PipelineResult:
        pdf_f, data_f = pair
        out_f = out_dir / f"{pdf_f.stem}_zugferd.pdf"
        return convert_single_invoice(
            pdf_path=pdf_f,
            data_path=data_f,
            profile=profile,
            output_pdf=out_f,
            validate=validate,
        )

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futs = {pool.submit(_run_one, p): p for p in pairs}
        for fut in as_completed(futs):
            results.append(fut.result())

    results.sort(key=lambda r: r.pdf_path)
    return results
