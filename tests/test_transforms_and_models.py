from datetime import date
from decimal import Decimal

from zugferd_mapper.models import CanonicalInvoice, InvoiceLineItem
from zugferd_mapper.transforms import (
    map_unit_code,
    parse_date_value,
    parse_decimal,
    parse_german_address_block,
    render_template,
)


def test_parse_decimal_formats():
    assert parse_decimal("1.234,56 EUR") == Decimal("1234.56")
    assert parse_decimal("1,234.56") == Decimal("1234.56")
    assert parse_decimal("14,3250") == Decimal("14.3250")
    assert parse_decimal("250,40-") == Decimal("-250.40")
    assert parse_decimal("-99,10 €") == Decimal("-99.10")


def test_parse_dates():
    assert parse_date_value("15.12.2026") == date(2026, 12, 15)
    assert parse_date_value("2026-12-15T10:30:00") == date(2026, 12, 15)
    assert parse_date_value("15. Dezember 2026") == date(2026, 12, 15)


def test_unit_code_mapping():
    assert map_unit_code("Stk") == "H87"
    assert map_unit_code("Stück") == "H87"
    assert map_unit_code("Std.") == "HUR"
    assert map_unit_code("Psch") == "LS"
    assert map_unit_code("kg") == "KGM"
    assert map_unit_code("CustomBox", custom_map={"custombox": "XCT"}) == "XCT"
    assert map_unit_code("UnknownThing", default_code="C62") == "C62"


def test_german_address_block_parser():
    block = """Muster GmbH - Str. 1 - 80331 München
    Muster Kunde AG
    Beispielweg 10
    20457 Hamburg
    Deutschland"""
    parsed = parse_german_address_block(block)
    assert parsed["name"] == "Muster Kunde AG"
    assert parsed["street"] == "Beispielweg 10"
    assert parsed["postal_code"] == "20457"
    assert parsed["city"] == "Hamburg"
    assert parsed["country_code"] == "DE"


def test_template_rendering_cleans_empty_tokens():
    assert render_template("{Desc} (LS: {LSNo})", {"Desc": "Ventil", "LSNo": "991"}) == "Ventil (LS: 991)"
    assert render_template("{Desc} (LS: {LSNo})", {"Desc": "Ventil", "LSNo": ""}) == "Ventil"


def test_totals_and_missing_fields_detection():
    inv = CanonicalInvoice()
    inv.lines.append(
        InvoiceLineItem(
            line_id="1",
            name="Item A",
            quantity=Decimal("10"),
            unit_code="H87",
            net_unit_price=Decimal("12.345"),
            vat_category="S",
            vat_rate=Decimal("19.00"),
        )
    )
    totals = inv.compute_totals()
    assert totals.line_total_amount == Decimal("123.45")
    assert totals.tax_total_amount == Decimal("23.46")
    assert totals.grand_total_amount == Decimal("146.91")

    missing = inv.detect_missing_fields()
    missing_paths = {m.field_path for m in missing}
    assert "header.invoice_number" in missing_paths
    assert "header.issue_date" in missing_paths
    assert "header.delivery_date" in missing_paths
    assert "seller.vat_id" in missing_paths
    assert "payment.iban" in missing_paths
    assert "payment.payment_terms" in missing_paths
