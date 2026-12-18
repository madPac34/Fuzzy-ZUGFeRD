import json
from decimal import Decimal
from pathlib import Path

import pytest

from zugferd_mapper.data_readers import inspect_data_file
from zugferd_mapper.mapper import map_invoice
from zugferd_mapper.models import MissingFieldsError
from zugferd_mapper.profile import MappingProfile
from zugferd_mapper.reconciler import reconcile_and_preflight


def test_json_mapping_and_missing_fields_override(tmp_path: Path):
    json_file = tmp_path / "export.json"
    json_file.write_text(
        json.dumps(
            {
                "meta": {"inv_no": "JS-2026-01"},
                "positions": [
                    {"sku": "P-1", "title": "Sensor Modul", "qty": "3", "unit": "Stk", "price": "100.00", "tax": "19"},
                    {"sku": "P-2", "title": "Kabel", "qty": "5.5", "unit": "m", "price": "10.00", "tax": "19"},
                ],
            }
        ),
        encoding="utf-8",
    )

    inspected = inspect_data_file(json_file)
    assert inspected.detected_format == "json"
    assert inspected.collections[0].count == 2

    prof = MappingProfile.from_dict(
        {
            "profile_name": "json_test",
            "data_source": {"format": "json", "lines_path": "$.positions[*]"},
            "fields": {
                "header.invoice_number": {"source": "data", "path": "meta.inv_no"},
                "seller.name": "ACME GmbH",
                "seller.postal_code": "10115",
                "seller.city": "Berlin",
                "seller.vat_id": "DE111222333",
                "buyer.name": "Kunde GmbH",
                "buyer.postal_code": "50667",
                "buyer.city": "Köln",
                "payment.payment_terms": "Sofort fällig",
            },
            "line_fields": {
                "seller_item_id": "sku",
                "name": "title",
                "quantity": {"path": "qty", "transforms": ["parse_decimal"]},
                "unit_code": {"path": "unit", "transforms": ["map_unit"]},
                "net_unit_price": {"path": "price", "transforms": ["parse_decimal"]},
                "vat_rate": {"path": "tax", "transforms": ["parse_decimal"]},
            },
        }
    )

    # Missing issue_date, delivery_date, and payment.iban -> strict_missing=True raises MissingFieldsError
    with pytest.raises(MissingFieldsError) as exc_info:
        map_invoice(pdf_path=None, data_path=json_file, profile=prof, strict_missing=True)
    missing_ids = {m.field_path for m in exc_info.value.missing}
    assert {"header.issue_date", "header.delivery_date", "payment.iban"}.issubset(missing_ids)

    # Supplying manual_overrides resolves all missing fields cleanly
    res = map_invoice(
        pdf_path=None,
        data_path=json_file,
        profile=prof,
        manual_overrides={
            "header.issue_date": "15.12.2026",
            "header.delivery_date": "14.12.2026",
            "payment.iban": "DE89 3704 0044 0532 0130 00",
        },
        strict_missing=True,
    )
    assert not res.missing_fields
    assert len(res.invoice.lines) == 2
    assert res.invoice.provenance["header.issue_date"].source_type == "manual"

    # Check reconciliation mismatch detection when PDF gross total differs
    res.invoice.extracted_totals.pdf_gross_total = Decimal("999.99")
    recon = reconcile_and_preflight(res.invoice, prof.reconciliation)
    assert recon.status == "FAIL"


def test_xml_multi_column_join_choice_document_row_modes_and_folding(tmp_path: Path):
    from zugferd_mapper.cii_builder import build_cii_xml

    xml_path = tmp_path / "multi_col_export.xml"
    xml_path.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<Export>
  <Header>
    <DocNo>RE-2026-77</DocNo>
  </Header>
  <Rows>
    <Row>
      <Pos>1</Pos>
      <UPos></UPos>
      <Titel></Titel>
      <StdTitel>Gruppenkopf Alpha</StdTitel>
      <Anzahl></Anzahl>
      <EPreis></EPreis>
    </Row>
    <Row>
      <Pos>1</Pos>
      <UPos>1</UPos>
      <Titel></Titel>
      <StdTitel>Analyse A</StdTitel>
      <Anzahl>2</Anzahl>
      <SonderPreis></SonderPreis>
      <ListenPreis>50.00</ListenPreis>
      <MwSt>19</MwSt>
      <Probe>P-100</Probe>
      <Textbaustein></Textbaustein>
      <Info1>Charge Nord</Info1>
      <Auftrag>ORD-10</Auftrag>
      <Bemerkung>Eilauftrag</Bemerkung>
    </Row>
    <Row>
      <Pos>1</Pos>
      <UPos>2</UPos>
      <Titel>Spezial-Analyse B</Titel>
      <StdTitel>Fallback-Titel</StdTitel>
      <Anzahl>1</Anzahl>
      <SonderPreis>75.00</SonderPreis>
      <ListenPreis>90.00</ListenPreis>
      <MwSt>19</MwSt>
      <Probe>P-200</Probe>
      <Textbaustein>Kühlung</Textbaustein>
      <Info1>Charge Süd</Info1>
      <Auftrag>ORD-20</Auftrag>
      <Bemerkung>Eilauftrag</Bemerkung>
    </Row>
  </Rows>
</Export>
""",
        encoding="utf-8",
    )

    prof = MappingProfile.from_dict(
        {
            "profile_name": "multi_col_bt_test",
            "data_source": {
                "format": "xml",
                "lines_path": "/Export/Rows/Row",
                "skip_row_if": [{"field": "Anzahl", "is_empty": True}],
                "fold_comment_row": {
                    "when": {"field": "Anzahl", "is_empty": True},
                    "text_path": ["StdTitel", "Pos"],
                    "combine_mode": "join",
                    "column_delimiter": " #",
                    "fold_mode": "join",
                    "delimiter": " :: ",
                    "attach_to": "next",
                    "target_field": "description",
                },
            },
            "fields": {
                "header.invoice_number": {"source": "data", "path": "/Export/Header/DocNo"},
                "header.issue_date": "2026-12-15",
                "header.delivery_date": "2026-12-15",
                "header.order_reference": {
                    "source": "data",
                    "path": ["Auftrag"],
                    "row_mode": "unique_join",
                    "row_delimiter": ", ",
                },
                "header.notes": {
                    "source": "data",
                    "path": ["Auftrag", "Bemerkung"],
                    "combine_mode": "join",
                    "delimiter": ": ",
                    "row_mode": "unique_join",
                    "row_delimiter": " | ",
                },
                "seller.name": "Muster Labor GmbH",
                "seller.postal_code": "80331",
                "seller.city": "München",
                "seller.vat_id": "DE123456789",
                "buyer.name": "Muster Kunde AG",
                "buyer.postal_code": "20457",
                "buyer.city": "Hamburg",
                "payment.iban": "DE89370400440532013000",
                "payment.payment_terms": "14 Tage netto",
            },
            "line_fields": {
                "line_id": {
                    "path": ["Pos", "UPos"],
                    "combine_mode": "join",
                    "delimiter": ".",
                },
                "name": {
                    "path": ["Titel", "StdTitel"],
                    "combine_mode": "choice",
                },
                "description": {
                    "path": ["Probe", "Textbaustein", "Info1"],
                    "combine_mode": "join",
                    "delimiter": " | ",
                },
                "quantity": {"path": "Anzahl", "transforms": ["parse_decimal"]},
                "net_unit_price": {
                    "path": ["SonderPreis", "ListenPreis"],
                    "combine_mode": "choice",
                    "transforms": ["parse_decimal"],
                },
                "vat_rate": {"path": "MwSt", "transforms": ["parse_decimal"]},
            },
        }
    )

    res = map_invoice(pdf_path=None, data_path=xml_path, profile=prof, strict_missing=True)
    assert not res.missing_fields
    inv = res.invoice
    assert len(inv.lines) == 2

    # Line 1: folded comment row joined with custom delimiter ' :: ', empty Textbaustein skipped in ' | ' join
    assert inv.lines[0].line_id == "1.1"
    assert inv.lines[0].name == "Analyse A"
    assert inv.lines[0].net_unit_price == Decimal("50.00")
    assert inv.lines[0].description == "Gruppenkopf Alpha #1 :: P-100 | Charge Nord"

    # Line 2: choice picks SonderPreis and Titel over fallbacks
    assert inv.lines[1].line_id == "1.2"
    assert inv.lines[1].name == "Spezial-Analyse B"
    assert inv.lines[1].net_unit_price == Decimal("75.00")
    assert inv.lines[1].description == "P-200 | Kühlung | Charge Süd"

    # Document multi-row bindings into BT-13 & BT-22
    assert inv.header.order_reference == "ORD-10, ORD-20"
    assert inv.header.notes == ["ORD-10: Eilauftrag | ORD-20: Eilauftrag"]

    cii_bytes = build_cii_xml(inv, validate_xsd=True)
    assert b"ORD-10: Eilauftrag | ORD-20: Eilauftrag" in cii_bytes
    assert b"ORD-10, ORD-20" in cii_bytes


def test_comment_fold_choice_mode_only_fills_empty_target(tmp_path: Path):
    csv_path = tmp_path / "fold_choice.csv"
    csv_path.write_text(
        "Pos;Menge;Titel;Text;Preis\n"
        "0;;Textzeile Falls Leer;Hinweis Text;\n"
        "1;1;Eigenname;;20.00\n"
        "2;;;Nur Kopfzeile;\n"
        "3;2;;Position Drei;15.00\n",
        encoding="utf-8",
    )

    prof = MappingProfile.from_dict(
        {
            "profile_name": "fold_choice_test",
            "data_source": {
                "format": "csv",
                "csv_delimiter": ";",
                "skip_row_if": [{"field": "Menge", "is_empty": True}],
                "fold_comment_row": {
                    "when": {"field": "Menge", "is_empty": True},
                    "text_path": ["Titel", "Text"],
                    "combine_mode": "choice",
                    "fold_mode": "choice",
                    "attach_to": "next",
                    "target_field": "description",
                },
            },
            "fields": {
                "header.invoice_number": "RE-1",
                "header.issue_date": "2026-12-15",
                "header.delivery_date": "2026-12-15",
                "seller.name": "Seller",
                "seller.postal_code": "10115",
                "seller.city": "Berlin",
                "seller.vat_id": "DE111222333",
                "buyer.name": "Buyer",
                "buyer.postal_code": "20095",
                "buyer.city": "Hamburg",
                "payment.iban": "DE89370400440532013000",
                "payment.payment_terms": "Netto",
            },
            "line_fields": {
                "name": {"path": ["Titel", "Text"], "combine_mode": "choice"},
                "description": {"path": "Text"},
                "quantity": {"path": "Menge", "transforms": ["parse_decimal"]},
                "net_unit_price": {"path": "Preis", "transforms": ["parse_decimal"]},
            },
        }
    )
    res = map_invoice(pdf_path=None, data_path=csv_path, profile=prof, strict_missing=True)
    assert len(res.invoice.lines) == 2
    assert res.invoice.lines[0].description == "Textzeile Falls Leer"
    # Second line already has Text="Position Drei", so choice-mode folding preserves it rather than overwriting/appending
    assert res.invoice.lines[1].description == "Position Drei"

