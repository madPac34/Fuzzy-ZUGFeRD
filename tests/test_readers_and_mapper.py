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
