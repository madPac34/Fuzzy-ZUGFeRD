from pathlib import Path

from zugferd_mapper.pipeline import convert_single_invoice, run_dry_run
from zugferd_mapper.profile import MappingProfile

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"
PROFILES = ROOT / "profiles"


def test_long_1500_line_xml_and_pdf_mustang_valid(tmp_path: Path):
    prof = MappingProfile.from_file(PROFILES / "example_legacy_xml.yaml")
    out_pdf = tmp_path / "long_1500_zugferd.pdf"

    res = convert_single_invoice(
        pdf_path=SAMPLES / "long_collective_1500_lines.pdf",
        data_path=SAMPLES / "long_collective_1500_lines.xml",
        profile=prof,
        output_pdf=out_pdf,
        validate=True,
    )

    assert res.status == "SUCCESS", f"Failed: {res.error_message} | validation={res.validation}"
    assert res.mapping is not None
    assert len(res.mapping.invoice.lines) == 1500
    assert res.mapping.skipped_rows == 6       # 6 intermediate SUBTOTAL rows skipped
    assert res.mapping.folded_comment_rows == 6  # 6 TEXT section headers folded into next item description
    assert "Teillieferung Block 1" in (res.mapping.invoice.lines[0].description or "")

    assert res.reconciliation is not None
    assert res.reconciliation.status == "PASS"

    assert res.validation is not None
    assert res.validation.executed is True
    assert res.validation.overall_valid is True
    assert res.validation.pdfa_valid is True
    assert res.validation.xml_valid is True
    assert out_pdf.exists()


def test_scanned_raster_pdf_tesseract_ocr_and_csv_mustang_valid(tmp_path: Path):
    prof = MappingProfile.from_file(PROFILES / "example_legacy_csv.yaml")
    out_pdf = tmp_path / "scanned_ocr_zugferd.pdf"

    res = convert_single_invoice(
        pdf_path=SAMPLES / "scanned_legacy_invoice.pdf",
        data_path=SAMPLES / "scanned_legacy_invoice.csv",
        profile=prof,
        output_pdf=out_pdf,
        validate=True,
    )

    assert res.status == "SUCCESS", f"Failed: {res.error_message} | validation={res.validation}"
    assert res.mapping is not None
    inv = res.mapping.invoice
    # Confirm Tesseract OCR actually ran on the zero-text scanned PDF
    assert inv.provenance["header.invoice_number"].source_type == "pdf_ocr"
    assert inv.header.invoice_number == "SCAN-2026-509"
    assert inv.buyer.postal_code == "70629"
    assert len(inv.lines) == 4
    assert res.reconciliation is not None
    assert res.reconciliation.status == "PASS"
    assert res.validation is not None and res.validation.overall_valid is True


def test_incomplete_profile_raises_needs_input():
    prof = MappingProfile.from_file(PROFILES / "incomplete_demo.yaml")
    dry = run_dry_run(
        pdf_path=SAMPLES / "long_collective_1500_lines.pdf",
        data_path=SAMPLES / "long_collective_1500_lines.xml",
        profile=prof,
    )
    assert dry.status == "NEEDS_INPUT"
    assert dry.mapping is not None
    missing_paths = {m.field_path for m in dry.mapping.missing_fields}
    assert "header.delivery_date" in missing_paths
    assert "payment.iban" in missing_paths
