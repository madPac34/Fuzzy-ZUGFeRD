from decimal import Decimal
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from zugferd_mapper.data_readers import inspect_data_file
from zugferd_mapper.pipeline import convert_single_invoice
from zugferd_mapper.profile import MappingProfile

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ROOT / "profiles"

SPREADSHEETML_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<?mso-application progid="Excel.Sheet"?>
<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet"
 xmlns:o="urn:schemas-microsoft-com:office:office"
 xmlns:x="urn:schemas-microsoft-com:office:excel"
 xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">
 <DocumentProperties xmlns="urn:schemas-microsoft-com:office:office">
  <Created>2026-12-14T13:04:17Z</Created>
  <Company>HM-Software</Company>
  <Version>16.00</Version>
 </DocumentProperties>
 <Worksheet ss:Name="HM-Exportdata">
  <Table ss:ExpandedColumnCount="29" ss:ExpandedRowCount="6">
   <Row ss:Index="2">
    <Cell><Data ss:Type="String">Pos_</Data></Cell>
    <Cell><Data ss:Type="String">Typ</Data></Cell>
    <Cell><Data ss:Type="String">Pos</Data></Cell>
    <Cell><Data ss:Type="String">U-Pos</Data></Cell>
    <Cell><Data ss:Type="String">Pos-Text</Data></Cell>
    <Cell><Data ss:Type="String">Anzahl</Data></Cell>
    <Cell><Data ss:Type="String">Auftrag___</Data></Cell>
    <Cell><Data ss:Type="String">Beschreibung</Data></Cell>
    <Cell><Data ss:Type="String">Kundeninfo5</Data></Cell>
    <Cell><Data ss:Type="String">Betrag</Data></Cell>
    <Cell><Data ss:Type="String">Zuschlagsart</Data></Cell>
    <Cell><Data ss:Type="String">Kundeninfo4</Data></Cell>
    <Cell><Data ss:Type="String">Zuschlag</Data></Cell>
    <Cell><Data ss:Type="String">Kundeninfo3</Data></Cell>
    <Cell><Data ss:Type="String">E-Preis+Zuschlag</Data></Cell>
    <Cell><Data ss:Type="String">Gesamt</Data></Cell>
    <Cell><Data ss:Type="String">Rabattart</Data></Cell>
    <Cell><Data ss:Type="String">Rabatt_%</Data></Cell>
    <Cell><Data ss:Type="String">Rabatt_Betrag</Data></Cell>
    <Cell><Data ss:Type="String">Kundeninfo2</Data></Cell>
    <Cell><Data ss:Type="String">Kundeninfo1</Data></Cell>
    <Cell><Data ss:Type="String">Betrag2</Data></Cell>
    <Cell><Data ss:Type="String">MwSt</Data></Cell>
    <Cell><Data ss:Type="String">GR</Data></Cell>
    <Cell><Data ss:Type="String">Warencode</Data></Cell>
    <Cell><Data ss:Type="String">Textbaustein</Data></Cell>
    <Cell><Data ss:Type="String">Probenbezeichnung</Data></Cell>
    <Cell><Data ss:Type="String">Nummer</Data></Cell>
    <Cell><Data ss:Type="String">Reihenfolge</Data></Cell>
   </Row>
   <!-- Group header row without quantity -> folded into next item description -->
   <Row>
    <Cell><Data ss:Type="Number">0</Data></Cell>
    <Cell><Data ss:Type="Number">1</Data></Cell>
    <Cell ss:Index="8"><Data ss:Type="String">Probengruppe Charge A</Data></Cell>
   </Row>
   <!-- Item 1 with sparse ss:Index cells and IEEE-754 float noise on Pos-Text -->
   <Row>
    <Cell><Data ss:Type="Number">1</Data></Cell>
    <Cell><Data ss:Type="Number">11</Data></Cell>
    <Cell><Data ss:Type="Number">1</Data></Cell>
    <Cell><Data ss:Type="Number">1</Data></Cell>
    <Cell><Data ss:Type="Number">1.1000000000000001</Data></Cell>
    <Cell><Data ss:Type="Number">2</Data></Cell>
    <Cell><Data ss:Type="String">AUF-2026-900</Data></Cell>
    <Cell><Data ss:Type="String">Mikrobiologische Untersuchung Standard</Data></Cell>
    <Cell ss:Index="10"><Data ss:Type="Number">45.00</Data></Cell>
    <Cell ss:Index="15"><Data ss:Type="Number">50.00</Data></Cell>
    <Cell><Data ss:Type="Number">100.00</Data></Cell>
    <Cell ss:Index="18"><Data ss:Type="Number">10</Data></Cell>
    <Cell><Data ss:Type="Number">10.00</Data></Cell>
    <Cell ss:Index="22"><Data ss:Type="Number">90.00</Data></Cell>
    <Cell><Data ss:Type="Number">0.19</Data></Cell>
    <Cell ss:Index="27"><Data ss:Type="String">Musterprobe 01</Data></Cell>
    <Cell><Data ss:Type="String">AN-101</Data></Cell>
    <Cell><Data ss:Type="Number">1</Data></Cell>
   </Row>
   <!-- Item 2 without discount (Betrag2 omitted, falls back to Gesamt; E-Preis+Zuschlag omitted, falls back to Betrag) -->
   <Row>
    <Cell><Data ss:Type="Number">2</Data></Cell>
    <Cell><Data ss:Type="Number">11</Data></Cell>
    <Cell><Data ss:Type="Number">1</Data></Cell>
    <Cell><Data ss:Type="Number">2</Data></Cell>
    <Cell><Data ss:Type="Number">1.2</Data></Cell>
    <Cell><Data ss:Type="Number">1</Data></Cell>
    <Cell><Data ss:Type="String">AUF-2026-900</Data></Cell>
    <Cell><Data ss:Type="String">Rückstandsanalyse Spektrum B</Data></Cell>
    <Cell ss:Index="10"><Data ss:Type="Number">110.00</Data></Cell>
    <Cell ss:Index="16"><Data ss:Type="Number">110.00</Data></Cell>
    <Cell ss:Index="23"><Data ss:Type="Number">19</Data></Cell>
    <Cell ss:Index="27"><Data ss:Type="String">Musterprobe 02</Data></Cell>
    <Cell><Data ss:Type="String">AN-205</Data></Cell>
    <Cell><Data ss:Type="Number">2</Data></Cell>
   </Row>
  </Table>
 </Worksheet>
</Workbook>
"""


def test_hm_spreadsheetml_profile_end_to_end_mustang_valid(tmp_path: Path):
    xml_path = tmp_path / "hm_export.xml"
    xml_path.write_text(SPREADSHEETML_SAMPLE, encoding="utf-8")

    # 1. Verify schema auto-discovery recognizes SpreadsheetML and all 29 headers
    info = inspect_data_file(xml_path)
    assert info.detected_format == "excel_xml"
    assert info.collections[0].lines_path == "HM-Exportdata"
    discovered_names = [f.path for f in info.collections[0].fields]
    assert "Beschreibung" in discovered_names
    assert "E-Preis+Zuschlag" in discovered_names
    assert "Betrag2" in discovered_names
    assert len(discovered_names) == 29

    # 2. Generate a matching legacy PDF invoice (Net = 200.00, VAT 19% = 38.00, Gross = 238.00)
    pdf_path = tmp_path / "legacy_hm_invoice.pdf"
    w, h = A4
    c = canvas.Canvas(str(pdf_path), pagesize=A4)
    c.setFont("Helvetica", 10)
    c.drawString(45, h - 140, "Muster Kunde AG")
    c.drawString(45, h - 155, "Beispielweg 10")
    c.drawString(45, h - 170, "20457 Hamburg")

    c.drawString(330, h - 120, "Rechnungsnummer: RE-2026-5501")
    c.drawString(330, h - 136, "Rechnungsdatum: 15.12.2026")
    c.drawString(330, h - 152, "Leistungszeitraum: 01.12.2026 - 14.12.2026")
    c.drawString(330, h - 168, "Kunden-Nr.: KD-1020")

    c.drawString(330, h - 620, "Summe Netto: 200,00 EUR")
    c.drawString(330, h - 636, "zzgl. 19% MwSt: 38,00 EUR")
    c.drawString(330, h - 654, "Rechnungsbetrag Brutto: 238,00 EUR")

    c.drawString(45, h - 710, "Zahlungsziel: 14 Tage netto ohne Abzug.")
    c.drawString(45, h - 726, "IBAN: DE89370400440532013000 | BIC: COBADEFFXXX")
    c.drawString(45, h - 742, "USt-IdNr.: DE123456789")
    c.save()

    prof = MappingProfile.from_file(PROFILES / "hm_spreadsheet_xml.yaml")
    out_pdf = tmp_path / "hm_zugferd.pdf"

    res = convert_single_invoice(
        pdf_path=pdf_path,
        data_path=xml_path,
        profile=prof,
        output_pdf=out_pdf,
        manual_overrides={
            "seller.name": "Muster Labor GmbH",
            "seller.street": "Laborstr. 5",
            "seller.postal_code": "80331",
            "seller.city": "München",
            "seller.country_code": "DE",
        },
        validate=True,
    )

    assert res.status == "SUCCESS", f"Failed: {res.error_message} | validation={res.validation}"
    assert res.mapping is not None
    inv = res.mapping.invoice
    assert len(inv.lines) == 2
    assert inv.lines[0].line_id == "1.1"  # float noise 1.1000000000000001 cleaned to 1.1!
    assert inv.lines[0].line_discount_amount == Decimal("10.00")
    assert inv.lines[0].resolved_line_net() == Decimal("90.00")
    assert inv.lines[0].vat_rate == Decimal("19.00")  # 0.19 normalized to 19.00!
    assert "Probengruppe Charge A" in (inv.lines[0].description or "")
    assert "Probe: Musterprobe 01" in (inv.lines[0].description or "")
    assert inv.header.order_reference == "AUF-2026-900"
    assert str(inv.header.billing_period_start) == "2026-12-01"
    assert str(inv.header.billing_period_end) == "2026-12-14"

    assert res.reconciliation is not None
    assert res.reconciliation.status == "PASS"
    assert res.validation is not None and res.validation.overall_valid is True
