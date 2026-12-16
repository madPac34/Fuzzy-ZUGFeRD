#!/usr/bin/env python3
"""Generate realistic legacy non-PDF/A invoice PDFs (including a 1,500-line multi-page PDF and a raster scanned PDF)
paired with unknown ERP XML and CSV line-item exports."""
from __future__ import annotations

import io
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from xml.sax.saxutils import escape

import pypdfium2 as pdfium
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
SAMPLES_DIR = ROOT / "samples"
TWO = Decimal("0.01")


def q2(val: Decimal) -> Decimal:
    return val.quantize(TWO, rounding=ROUND_HALF_UP)


def fmt_de(val: Decimal, decimals: int = 2) -> str:
    q = Decimal(f"10 ** -{decimals}") if False else Decimal("0." + "0" * (decimals - 1) + "1")
    v = val.quantize(q, rounding=ROUND_HALF_UP)
    s = f"{v:,.{decimals}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


CATALOG = [
    ("ART-1001", "Hydraulikventil DN25 Edelstahl", "Stk", Decimal("48.7500"), Decimal("19.00")),
    ("ART-1042", "Hochdruckschlauch 2SN DN12", "m", Decimal("14.3250"), Decimal("19.00")),
    ("ART-2088", "Dichtungssatz FKM Viton", "Set", Decimal("19.9000"), Decimal("19.00")),
    ("ART-3015", "Montage & Prüflauf Techniker", "Std", Decimal("92.5000"), Decimal("19.00")),
    ("ART-4010", "Spezialschmierstoff Bio-Synth", "kg", Decimal("11.4000"), Decimal("19.00")),
    ("ART-5099", "Fachhandbuch Hydrauliknormen (Print)", "Stk", Decimal("34.0000"), Decimal("7.00")),
    ("ART-6005", "Kleinmaterial- & Rüstpauschale", "Psch", Decimal("25.0000"), Decimal("19.00")),
]


def generate_long_1500_line_fixture(num_items: int = 1500) -> None:
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    pdf_path = SAMPLES_DIR / "long_collective_1500_lines.pdf"
    xml_path = SAMPLES_DIR / "long_collective_1500_lines.xml"

    items = []
    bucket_basis: dict[Decimal, Decimal] = {}
    for i in range(1, num_items + 1):
        sku, title, unit, base_price, vat_rate = CATALOG[(i - 1) % len(CATALOG)]
        qty = Decimal(str(((i * 3) % 17) + 1))
        if unit == "m":
            qty = qty + Decimal("0.5")
        line_net = q2(qty * base_price)
        ls_no = f"LS-2026-{9000 + ((i - 1) // 25)}"
        items.append(
            {
                "pos": i,
                "sku": f"{sku}-{i:04d}",
                "title": title,
                "qty": qty,
                "unit": unit,
                "unit_price": base_price,
                "line_net": line_net,
                "vat_rate": vat_rate,
                "ls_no": ls_no,
            }
        )
        bucket_basis[vat_rate] = bucket_basis.get(vat_rate, Decimal("0.00")) + line_net

    net_total = sum(bucket_basis.values(), Decimal("0.00"))
    vat_19 = q2(bucket_basis.get(Decimal("19.00"), Decimal("0.00")) * Decimal("0.19"))
    vat_7 = q2(bucket_basis.get(Decimal("7.00"), Decimal("0.00")) * Decimal("0.07"))
    vat_total = q2(vat_19 + vat_7)
    gross_total = q2(net_total + vat_total)

    # 1. Write 'unknown' legacy ERP XML (contains ONLY positions, section comments, and subtotals - NO header/buyer/totals!)
    xml_lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<LegacyWarenwirtschaftExport System="AS400-Faktura-v3">',
        "  <PositionenListe>",
    ]
    running_sub = Decimal("0.00")
    for it in items:
        if (it["pos"] - 1) % 250 == 0:
            batch_idx = ((it["pos"] - 1) // 250) + 1
            xml_lines.append(
                f'    <Pos PosTyp="TEXT"><Bezeichnung>Teillieferung Block {batch_idx} Werk Hamburg</Bezeichnung></Pos>'
            )
        running_sub += it["line_net"]
        xml_lines.append(
            f'    <Pos PosTyp="ITEM" LaufNr="{it["pos"]}">'
            f'<ArtNr>{escape(it["sku"])}</ArtNr>'
            f'<Bezeichnung>{escape(it["title"])}</Bezeichnung>'
            f'<LieferscheinNr>{escape(it["ls_no"])}</LieferscheinNr>'
            f'<Menge>{fmt_de(it["qty"], 2)}</Menge>'
            f'<ME>{escape(it["unit"])}</ME>'
            f'<EinzelpreisNetto>{fmt_de(it["unit_price"], 4)}</EinzelpreisNetto>'
            f'<PosNetto>{fmt_de(it["line_net"], 2)}</PosNetto>'
            f'<MwStSatz>{fmt_de(it["vat_rate"], 2)}</MwStSatz>'
            f"</Pos>"
        )
        if it["pos"] % 250 == 0:
            xml_lines.append(
                f'    <Pos PosTyp="SUBTOTAL"><Bezeichnung>Zwischensumme</Bezeichnung><PosNetto>{fmt_de(running_sub, 2)}</PosNetto></Pos>'
            )
    xml_lines.extend(["  </PositionenListe>", "</LegacyWarenwirtschaftExport>"])
    xml_path.write_text("\n".join(xml_lines), encoding="utf-8")

    # 2. Render Legacy Multi-Page PDF (Normal PDF 1.4, unembedded Type1 fonts)
    w, h = A4  # 595.27 x 841.89 pt
    c = canvas.Canvas(str(pdf_path), pagesize=A4, pageCompression=1)
    c.setTitle("Sammelrechnung RE-2026-88401")

    # Page 1 Header (top-left sender + buyer address window; top-right invoice metadata box)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(42, h - 48, "Muster Lieferant GmbH")
    c.setFont("Helvetica", 8)
    c.drawString(42, h - 62, "Muster Lieferant GmbH - Musterstr. 1 - 80331 München")

    # Buyer address block: normalized bbox approx [0.06, 0.14, 0.48, 0.30]
    c.setFont("Helvetica", 10)
    c.drawString(45, h - 140, "Muster Kunde AG")
    c.drawString(45, h - 154, "Beispielweg 10")
    c.drawString(45, h - 168, "20457 Hamburg")
    c.drawString(45, h - 182, "Deutschland")

    # Right header metadata box: normalized bbox approx [0.54, 0.08, 0.95, 0.30]
    c.setFont("Helvetica-Bold", 12)
    c.drawString(340, h - 95, "SAMMELRECHNUNG")
    c.setFont("Helvetica", 9.5)
    c.drawString(340, h - 116, "Rechnungsnummer: RE-2026-88401")
    c.drawString(340, h - 131, "Rechnungsdatum: 15.12.2026")
    c.drawString(340, h - 146, "Lieferdatum: 12.12.2026")
    c.drawString(340, h - 161, "Kunden-Nr.: KD-44910")
    c.drawString(340, h - 176, "Bestellnummer: PO-77520")
    c.drawString(340, h - 191, "Kunden-USt-IdNr.: DE987654321")

    def draw_table_header(y_top: float) -> float:
        c.setFont("Helvetica-Bold", 8.5)
        c.drawString(42, y_top, "Pos")
        c.drawString(75, y_top, "Art-Nr.")
        c.drawString(155, y_top, "Bezeichnung / Lieferschein")
        c.drawRightString(385, y_top, "Menge")
        c.drawString(393, y_top, "ME")
        c.drawRightString(475, y_top, "E-Preis EUR")
        c.drawRightString(552, y_top, "Netto EUR")
        c.line(42, y_top - 4, 554, y_top - 4)
        return y_top - 16

    y = draw_table_header(h - 235)
    page_no = 1
    for it in items:
        if y < 85:
            c.setFont("Helvetica", 8)
            c.drawRightString(552, 34, f"Seite {page_no}")
            c.showPage()
            page_no += 1
            y = draw_table_header(h - 55)
        c.setFont("Helvetica", 8)
        c.drawString(42, y, str(it["pos"]))
        c.drawString(75, y, it["sku"])
        c.drawString(155, y, f'{it["title"][:30]} ({it["ls_no"]})')
        c.drawRightString(385, y, fmt_de(it["qty"], 2))
        c.drawString(393, y, it["unit"])
        c.drawRightString(475, y, fmt_de(it["unit_price"], 4))
        c.drawRightString(552, y, fmt_de(it["line_net"], 2))
        y -= 13.5

    # Ensure enough space on last page for footer summary & bank/tax details
    if y < 235:
        c.setFont("Helvetica", 8)
        c.drawRightString(552, 34, f"Seite {page_no}")
        c.showPage()
        page_no += 1
        y = h - 70

    # Summary Totals Box on Last Page: normalized bbox approx [0.46, 0.62, 0.96, 0.95]
    c.line(310, h - 550, 554, h - 550)
    c.setFont("Helvetica", 9.5)
    c.drawString(315, h - 568, "Summe Netto:")
    c.drawRightString(552, h - 568, f"{fmt_de(net_total, 2)} EUR")
    c.drawString(315, h - 584, "zzgl. 19,00% USt:")
    c.drawRightString(552, h - 584, f"{fmt_de(vat_19, 2)} EUR")
    c.drawString(315, h - 600, "zzgl. 7,00% USt:")
    c.drawRightString(552, h - 600, f"{fmt_de(vat_7, 2)} EUR")
    c.drawString(315, h - 616, "Umsatzsteuer gesamt:")
    c.drawRightString(552, h - 616, f"{fmt_de(vat_total, 2)} EUR")
    c.setFont("Helvetica-Bold", 10.5)
    c.drawString(315, h - 636, "Rechnungsbetrag Brutto:")
    c.drawRightString(552, h - 636, f"{fmt_de(gross_total, 2)} EUR")

    # Payment & Legal Footer on Last Page
    c.setFont("Helvetica", 8.5)
    c.drawString(42, h - 690, "Zahlungsbedingungen: Zahlbar bis zum 14.01.2027 ohne Abzug.")
    c.drawString(42, h - 705, "Fälligkeitsdatum: 14.01.2027")
    c.drawString(42, h - 725, "Bankverbindung: Musterbank | IBAN: DE89370400440532013000 | BIC: COBADEFFXXX")
    c.drawString(42, h - 740, "Muster Lieferant GmbH | Musterstr. 1 | 80331 München | USt-IdNr.: DE123456789")
    c.drawRightString(552, 34, f"Seite {page_no}")
    c.save()


def generate_scanned_ocr_csv_fixture() -> None:
    """Create a 2-page rasterized/scanned PDF (ZERO embedded text!) + semicolon CSV line-item export."""
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    vec_buf = io.BytesIO()
    w, h = A4
    c = canvas.Canvas(vec_buf, pagesize=A4)

    rows = [
        ("1", "SRV-101", "Wartung Druckluftanlage Werk 2", Decimal("6.50"), "Std", Decimal("98.00"), Decimal("19.00")),
        ("2", "FLT-440", "Feinfilterelement Typ H14", Decimal("4.00"), "Stk", Decimal("64.50"), Decimal("19.00")),
        ("3", "KBL-210", "Steuerleitung Typ 5x2,5", Decimal("35.00"), "m", Decimal("4.80"), Decimal("19.00")),
        ("4", "ANF-001", "Anfahrtspauschale Region Süd", Decimal("1.00"), "Psch", Decimal("49.00"), Decimal("19.00")),
    ]

    net_total = Decimal("0.00")
    csv_lines = ["Pos;ArtikelNr;Bezeichnung;Menge;Einheit;Einzelpreis;ZeilenNetto;MwSt"]
    for pos, sku, title, qty, unit, price, vat in rows:
        lnet = q2(qty * price)
        net_total += lnet
        csv_lines.append(
            f"{pos};{sku};{title};{fmt_de(qty, 2)};{unit};{fmt_de(price, 2)};{fmt_de(lnet, 2)};{fmt_de(vat, 2)}"
        )

    vat_total = q2(net_total * Decimal("0.19"))
    gross_total = q2(net_total + vat_total)

    (SAMPLES_DIR / "scanned_legacy_invoice.csv").write_text("\n".join(csv_lines), encoding="utf-8")

    # Page 1 (will be rasterized to pure image)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(45, h - 55, "Beispiel Maschinenbau GmbH")
    c.setFont("Helvetica", 10.5)
    c.drawString(45, h - 140, "Beispiel Logistik KG")
    c.drawString(45, h - 156, "Musterweg 9")
    c.drawString(45, h - 172, "70629 Stuttgart")

    c.setFont("Helvetica-Bold", 12)
    c.drawString(330, h - 110, "RECHNUNG")
    c.setFont("Helvetica", 10.5)
    c.drawString(330, h - 134, "Rechnungsnummer: SCAN-2026-509")
    c.drawString(330, h - 152, "Rechnungsdatum: 10.12.2026")
    c.drawString(330, h - 170, "Leistungsdatum: 09.12.2026")
    c.drawString(330, h - 188, "Kunden-Nr.: KL-3021")

    y = h - 255
    c.setFont("Helvetica-Bold", 10)
    c.drawString(45, y, "Pos   Art-Nr.     Bezeichnung                             Menge       Netto EUR")
    y -= 22
    c.setFont("Helvetica", 10)
    for pos, sku, title, qty, unit, price, _ in rows:
        lnet = q2(qty * price)
        c.drawString(45, y, f"{pos}     {sku}    {title[:34]:34s}   {fmt_de(qty, 2)} {unit:4s}   {fmt_de(lnet, 2)}")
        y -= 18
    c.showPage()

    # Page 2 (Last Page - Totals & Footer, also rasterized)
    c.setFont("Helvetica", 11)
    c.drawString(310, h - 570, f"Summe Netto: {fmt_de(net_total, 2)} EUR")
    c.drawString(310, h - 590, f"Umsatzsteuer 19%: {fmt_de(vat_total, 2)} EUR")
    c.setFont("Helvetica-Bold", 12)
    c.drawString(310, h - 614, f"Gesamtbetrag Brutto: {fmt_de(gross_total, 2)} EUR")

    c.setFont("Helvetica", 10)
    c.drawString(45, h - 680, "Zahlungsziel: 30 Tage netto. Fälligkeitsdatum: 09.01.2027")
    c.drawString(45, h - 700, "IBAN: DE89370400440532013000")
    c.drawString(45, h - 720, "Beispiel Maschinenbau GmbH - Musterpark 7 - 83022 Rosenheim - USt-IdNr.: DE111111111")
    c.save()

    # Rasterize every page to a pure RGB bitmap PDF (zero embedded text!)
    doc = pdfium.PdfDocument(vec_buf.getvalue())
    pil_pages: list[Image.Image] = []
    for idx in range(len(doc)):
        bmp = doc[idx].render(scale=220 / 72.0)
        pil_pages.append(bmp.to_pil().convert("RGB"))
    doc.close()

    scanned_pdf = SAMPLES_DIR / "scanned_legacy_invoice.pdf"
    pil_pages[0].save(
        str(scanned_pdf),
        "PDF",
        resolution=220.0,
        save_all=True,
        append_images=pil_pages[1:],
    )


if __name__ == "__main__":
    generate_long_1500_line_fixture(1500)
    generate_scanned_ocr_csv_fixture()
    print(f"Generated sample fixtures in {SAMPLES_DIR}")
