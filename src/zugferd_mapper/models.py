from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Literal

from pydantic import BaseModel, Field

TWO_PLACES = Decimal("0.01")


def q2(val: Decimal | int | str) -> Decimal:
    return Decimal(val).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


class FieldMeta(BaseModel):
    field_path: str
    bt_id: str
    label: str
    required: bool = False
    suggested_page: Literal["first", "last"] = "first"
    input_type: Literal["text", "date", "decimal"] = "text"
    placeholder: str = ""


FIELD_CATALOG: dict[str, FieldMeta] = {
    item.field_path: item
    for item in [
        FieldMeta(
            field_path="header.invoice_number",
            bt_id="BT-1",
            label="Invoice Number (Rechnungsnummer)",
            required=True,
            suggested_page="first",
            placeholder="RE-2026-10042",
        ),
        FieldMeta(
            field_path="header.issue_date",
            bt_id="BT-2",
            label="Issue Date (Rechnungsdatum)",
            required=True,
            suggested_page="first",
            input_type="date",
            placeholder="2026-12-15",
        ),
        FieldMeta(
            field_path="header.type_code",
            bt_id="BT-3",
            label="Invoice Type Code (380=Invoice, 381=Credit Note)",
            required=True,
            suggested_page="first",
            placeholder="380",
        ),
        FieldMeta(
            field_path="header.currency",
            bt_id="BT-5",
            label="Currency Code",
            required=True,
            suggested_page="first",
            placeholder="EUR",
        ),
        FieldMeta(
            field_path="header.delivery_date",
            bt_id="BT-72",
            label="Delivery / Service Date (Leistungsdatum)",
            required=False,
            suggested_page="first",
            input_type="date",
            placeholder="2026-12-15",
        ),
        FieldMeta(
            field_path="header.billing_period_start",
            bt_id="BT-73",
            label="Billing Period Start (Abrechnungszeitraum von)",
            suggested_page="first",
            input_type="date",
            placeholder="2026-12-01",
        ),
        FieldMeta(
            field_path="header.billing_period_end",
            bt_id="BT-74",
            label="Billing Period End (Abrechnungszeitraum bis)",
            suggested_page="first",
            input_type="date",
            placeholder="2026-12-31",
        ),
        FieldMeta(
            field_path="header.buyer_reference",
            bt_id="BT-10",
            label="Buyer Reference / Customer No.",
            suggested_page="first",
            placeholder="KD-88412",
        ),
        FieldMeta(
            field_path="header.order_reference",
            bt_id="BT-13",
            label="Purchase Order Reference (Bestellnummer)",
            suggested_page="first",
            placeholder="PO-99201",
        ),
        FieldMeta(
            field_path="header.despatch_advice_reference",
            bt_id="BT-16",
            label="Delivery Note Reference (Lieferschein-Nr.)",
            suggested_page="first",
            placeholder="LS-55410",
        ),
        FieldMeta(
            field_path="header.notes",
            bt_id="BT-22",
            label="Invoice Note / Remark (Freitextbemerkung)",
            suggested_page="first",
            placeholder="Zusätzliche Bemerkung zur Rechnung",
        ),
        FieldMeta(
            field_path="seller.name",
            bt_id="BT-27",
            label="Seller Name",
            required=True,
            suggested_page="first",
            placeholder="Muster Lieferant GmbH",
        ),
        FieldMeta(
            field_path="seller.street",
            bt_id="BT-35",
            label="Seller Street & Number",
            suggested_page="first",
            placeholder="Musterstr. 1",
        ),
        FieldMeta(
            field_path="seller.street2",
            bt_id="BT-36",
            label="Seller Address Line 2 (Adresszusatz)",
            suggested_page="first",
            placeholder="Gebäude B",
        ),
        FieldMeta(
            field_path="seller.postal_code",
            bt_id="BT-38",
            label="Seller Postal Code",
            required=True,
            suggested_page="first",
            placeholder="80331",
        ),
        FieldMeta(
            field_path="seller.city",
            bt_id="BT-37",
            label="Seller City",
            required=True,
            suggested_page="first",
            placeholder="München",
        ),
        FieldMeta(
            field_path="seller.country_code",
            bt_id="BT-40",
            label="Seller Country Code (ISO 3166-1 alpha-2)",
            required=True,
            suggested_page="first",
            placeholder="DE",
        ),
        FieldMeta(
            field_path="seller.vat_id",
            bt_id="BT-31",
            label="Seller VAT ID (USt-IdNr.)",
            suggested_page="last",
            placeholder="DE123456789",
        ),
        FieldMeta(
            field_path="seller.tax_number",
            bt_id="BT-32",
            label="Seller Tax Number (Steuernummer)",
            suggested_page="last",
            placeholder="000/000/00000",
        ),
        FieldMeta(
            field_path="seller.contact_name",
            bt_id="BT-41",
            label="Seller Contact Name",
            suggested_page="first",
            placeholder="Max Mustermann",
        ),
        FieldMeta(
            field_path="seller.contact_email",
            bt_id="BT-43",
            label="Seller Contact Email",
            suggested_page="first",
            placeholder="rechnung@seller.example",
        ),
        FieldMeta(
            field_path="seller.contact_phone",
            bt_id="BT-42",
            label="Seller Contact Phone",
            suggested_page="first",
            placeholder="+49 89 0000000",
        ),
        FieldMeta(
            field_path="seller.electronic_address",
            bt_id="BT-34",
            label="Seller Electronic Address (EM / Endpoint)",
            suggested_page="first",
            placeholder="rechnung@seller.example",
        ),
        FieldMeta(
            field_path="buyer.name",
            bt_id="BT-44",
            label="Buyer Name",
            required=True,
            suggested_page="first",
            placeholder="Muster Kunde AG",
        ),
        FieldMeta(
            field_path="buyer.street",
            bt_id="BT-50",
            label="Buyer Street & Number",
            suggested_page="first",
            placeholder="Beispielweg 10",
        ),
        FieldMeta(
            field_path="buyer.street2",
            bt_id="BT-51",
            label="Buyer Address Line 2 (Adresszusatz)",
            suggested_page="first",
            placeholder="Abteilung Einkauf",
        ),
        FieldMeta(
            field_path="buyer.postal_code",
            bt_id="BT-53",
            label="Buyer Postal Code",
            required=True,
            suggested_page="first",
            placeholder="20457",
        ),
        FieldMeta(
            field_path="buyer.city",
            bt_id="BT-52",
            label="Buyer City",
            required=True,
            suggested_page="first",
            placeholder="Hamburg",
        ),
        FieldMeta(
            field_path="buyer.country_code",
            bt_id="BT-55",
            label="Buyer Country Code (ISO 3166-1 alpha-2)",
            required=True,
            suggested_page="first",
            placeholder="DE",
        ),
        FieldMeta(
            field_path="buyer.vat_id",
            bt_id="BT-48",
            label="Buyer VAT ID (Kunden-USt-IdNr.)",
            suggested_page="first",
            placeholder="DE987654321",
        ),
        FieldMeta(
            field_path="buyer.contact_name",
            bt_id="BT-56",
            label="Buyer Contact Name",
            suggested_page="first",
            placeholder="Erika Beispiel",
        ),
        FieldMeta(
            field_path="buyer.contact_phone",
            bt_id="BT-57",
            label="Buyer Contact Phone",
            suggested_page="first",
            placeholder="+49 40 0000000",
        ),
        FieldMeta(
            field_path="buyer.contact_email",
            bt_id="BT-58",
            label="Buyer Contact Email",
            suggested_page="first",
            placeholder="einkauf@buyer.example",
        ),
        FieldMeta(
            field_path="buyer.electronic_address",
            bt_id="BT-49",
            label="Buyer Electronic Address (EM / Endpoint)",
            suggested_page="first",
            placeholder="einkauf@buyer.example",
        ),
        FieldMeta(
            field_path="payment.means_code",
            bt_id="BT-81",
            label="Payment Means Code (58=SEPA, 30=Transfer)",
            suggested_page="last",
            placeholder="58",
        ),
        FieldMeta(
            field_path="payment.iban",
            bt_id="BT-84",
            label="Seller IBAN",
            suggested_page="last",
            placeholder="DE89370400440532013000",
        ),
        FieldMeta(
            field_path="payment.bic",
            bt_id="BT-86",
            label="Seller BIC",
            suggested_page="last",
            placeholder="COBADEFFXXX",
        ),
        FieldMeta(
            field_path="payment.account_name",
            bt_id="BT-85",
            label="Bank Account Holder Name",
            suggested_page="last",
            placeholder="Muster Lieferant GmbH",
        ),
        FieldMeta(
            field_path="payment.payment_terms",
            bt_id="BT-20",
            label="Payment Terms (Zahlungsbedingungen)",
            suggested_page="last",
            placeholder="Zahlbar innerhalb von 14 Tagen netto ohne Abzug.",
        ),
        FieldMeta(
            field_path="payment.due_date",
            bt_id="BT-9",
            label="Payment Due Date (Fälligkeitsdatum)",
            suggested_page="last",
            input_type="date",
            placeholder="2026-12-29",
        ),
        FieldMeta(
            field_path="extracted_totals.pdf_net_total",
            bt_id="PDF-NET",
            label="PDF Printed Net Total",
            suggested_page="last",
            input_type="decimal",
            placeholder="1234.56",
        ),
        FieldMeta(
            field_path="extracted_totals.pdf_vat_total",
            bt_id="PDF-VAT",
            label="PDF Printed VAT Total",
            suggested_page="last",
            input_type="decimal",
            placeholder="234.57",
        ),
        FieldMeta(
            field_path="extracted_totals.pdf_gross_total",
            bt_id="PDF-GROSS",
            label="PDF Printed Gross Total",
            suggested_page="last",
            input_type="decimal",
            placeholder="1469.13",
        ),
    ]
}


class MissingFieldIssue(BaseModel):
    field_path: str
    bt_id: str
    label: str
    reason: str
    suggested_page: Literal["first", "last"] = "first"
    input_type: Literal["text", "date", "decimal"] = "text"
    placeholder: str = ""
    alternatives: list[str] = Field(default_factory=list)


class MissingFieldsError(Exception):
    """Raised when mandatory EN 16931 or profile-required fields are missing after mapping."""

    def __init__(self, missing: list[MissingFieldIssue]):
        self.missing = missing
        summary = ", ".join(f"{m.field_path} ({m.bt_id})" for m in missing)
        super().__init__(f"Missing {len(missing)} required invoice field(s): {summary}")


class InvoiceHeader(BaseModel):
    invoice_number: str | None = None
    issue_date: date | None = None
    type_code: str = "380"
    currency: str = "EUR"
    delivery_date: date | None = None
    billing_period_start: date | None = None
    billing_period_end: date | None = None
    buyer_reference: str | None = None
    order_reference: str | None = None
    despatch_advice_reference: str | None = None
    notes: list[str] = Field(default_factory=list)


class TradeParty(BaseModel):
    name: str | None = None
    street: str | None = None
    street2: str | None = None
    postal_code: str | None = None
    city: str | None = None
    country_code: str | None = None
    vat_id: str | None = None
    tax_number: str | None = None
    contact_name: str | None = None
    contact_phone: str | None = None
    contact_email: str | None = None
    electronic_address: str | None = None


class PaymentDetails(BaseModel):
    means_code: str = "58"
    iban: str | None = None
    bic: str | None = None
    account_name: str | None = None
    payment_terms: str | None = None
    due_date: date | None = None


class InvoiceLineItem(BaseModel):
    line_id: str
    name: str
    description: str | None = None
    seller_item_id: str | None = None
    buyer_item_id: str | None = None
    gtin: str | None = None
    quantity: Decimal
    unit_code: str = "C62"
    net_unit_price: Decimal
    price_base_quantity: Decimal = Decimal("1")
    line_discount_amount: Decimal | None = None
    line_net_amount: Decimal | None = None
    vat_category: str = "S"
    vat_rate: Decimal = Decimal("19.00")
    line_note: str | None = None

    def resolved_line_net(self) -> Decimal:
        if self.line_net_amount is not None:
            return q2(self.line_net_amount)
        base = self.price_base_quantity if self.price_base_quantity != 0 else Decimal("1")
        disc = q2(abs(self.line_discount_amount)) if self.line_discount_amount else Decimal("0.00")
        return q2((self.quantity / base) * self.net_unit_price - disc)


class AllowanceCharge(BaseModel):
    is_charge: bool = True
    amount: Decimal
    reason: str
    vat_category: str = "S"
    vat_rate: Decimal = Decimal("19.00")


class ExtractedTotals(BaseModel):
    pdf_net_total: Decimal | None = None
    pdf_vat_total: Decimal | None = None
    pdf_gross_total: Decimal | None = None
    source_net_total: Decimal | None = None
    source_vat_total: Decimal | None = None
    source_gross_total: Decimal | None = None


class TaxBucket(BaseModel):
    vat_category: str
    vat_rate: Decimal
    basis_amount: Decimal
    tax_amount: Decimal
    exemption_reason: str | None = None


class ComputedTotals(BaseModel):
    line_total_amount: Decimal
    charge_total_amount: Decimal
    allowance_total_amount: Decimal
    tax_basis_total_amount: Decimal
    tax_total_amount: Decimal
    grand_total_amount: Decimal
    prepaid_amount: Decimal = Decimal("0.00")
    due_payable_amount: Decimal
    tax_buckets: list[TaxBucket] = Field(default_factory=list)


class FieldProvenance(BaseModel):
    field_path: str
    source_type: Literal["static", "data", "pdf_text", "pdf_ocr", "manual", "default"]
    detail: str = ""
    raw_value: str | None = None


class CanonicalInvoice(BaseModel):
    header: InvoiceHeader = Field(default_factory=InvoiceHeader)
    seller: TradeParty = Field(default_factory=TradeParty)
    buyer: TradeParty = Field(default_factory=TradeParty)
    payment: PaymentDetails = Field(default_factory=PaymentDetails)
    lines: list[InvoiceLineItem] = Field(default_factory=list)
    allowances_charges: list[AllowanceCharge] = Field(default_factory=list)
    extracted_totals: ExtractedTotals = Field(default_factory=ExtractedTotals)
    prepaid_amount: Decimal = Decimal("0.00")
    provenance: dict[str, FieldProvenance] = Field(default_factory=dict)

    def get_field(self, field_path: str) -> Any:
        parts = field_path.split(".")
        cur: Any = self
        for part in parts:
            if cur is None:
                return None
            cur = getattr(cur, part, None)
        return cur

    def compute_totals(self) -> ComputedTotals:
        line_sum = Decimal("0.00")
        bucket_basis: dict[tuple[str, Decimal], Decimal] = {}

        for line in self.lines:
            lnet = line.resolved_line_net()
            line_sum += lnet
            key = (line.vat_category, q2(line.vat_rate))
            bucket_basis[key] = bucket_basis.get(key, Decimal("0.00")) + lnet

        charge_sum = Decimal("0.00")
        allowance_sum = Decimal("0.00")
        for ac in self.allowances_charges:
            amt = q2(ac.amount)
            key = (ac.vat_category, q2(ac.vat_rate))
            if ac.is_charge:
                charge_sum += amt
                bucket_basis[key] = bucket_basis.get(key, Decimal("0.00")) + amt
            else:
                allowance_sum += amt
                bucket_basis[key] = bucket_basis.get(key, Decimal("0.00")) - amt

        tax_buckets: list[TaxBucket] = []
        tax_total = Decimal("0.00")
        for (cat, rate), basis in sorted(bucket_basis.items(), key=lambda x: (x[0][0], x[0][1])):
            basis_q = q2(basis)
            tax_q = q2(basis_q * rate / Decimal("100"))
            exemption = None
            if cat in {"E", "AE", "K", "G", "O"} and rate == Decimal("0.00"):
                exemption = {
                    "E": "VAT exempt",
                    "AE": "Reverse charge",
                    "K": "Intra-community supply",
                    "G": "Export outside the EU",
                    "O": "Not subject to VAT",
                }.get(cat)
            tax_buckets.append(
                TaxBucket(
                    vat_category=cat,
                    vat_rate=rate,
                    basis_amount=basis_q,
                    tax_amount=tax_q,
                    exemption_reason=exemption,
                )
            )
            tax_total += tax_q

        tax_basis_total = q2(line_sum + charge_sum - allowance_sum)
        grand_total = q2(tax_basis_total + tax_total)
        prepaid = q2(self.prepaid_amount)
        due_payable = q2(grand_total - prepaid)

        return ComputedTotals(
            line_total_amount=q2(line_sum),
            charge_total_amount=q2(charge_sum),
            allowance_total_amount=q2(allowance_sum),
            tax_basis_total_amount=tax_basis_total,
            tax_total_amount=q2(tax_total),
            grand_total_amount=grand_total,
            prepaid_amount=prepaid,
            due_payable_amount=due_payable,
            tax_buckets=tax_buckets,
        )

    def detect_missing_fields(
        self, extra_required: list[str] | None = None, require_delivery_date: bool = True
    ) -> list[MissingFieldIssue]:
        issues: list[MissingFieldIssue] = []
        seen: set[str] = set()

        def _is_empty(val: Any) -> bool:
            if val is None:
                return True
            if isinstance(val, list):
                return not any(str(x).strip() for x in val if x is not None)
            if isinstance(val, str) and not val.strip():
                return True
            return False

        def _add(field_path: str, reason: str, alternatives: list[str] | None = None) -> None:
            if field_path in seen:
                return
            seen.add(field_path)
            meta = FIELD_CATALOG.get(
                field_path,
                FieldMeta(field_path=field_path, bt_id="CUSTOM", label=field_path),
            )
            issues.append(
                MissingFieldIssue(
                    field_path=field_path,
                    bt_id=meta.bt_id,
                    label=meta.label,
                    reason=reason,
                    suggested_page=meta.suggested_page,
                    input_type=meta.input_type,
                    placeholder=meta.placeholder,
                    alternatives=alternatives or [],
                )
            )

        for path, meta in FIELD_CATALOG.items():
            if meta.required and _is_empty(self.get_field(path)):
                _add(path, f"Mandatory EN 16931 field ({meta.bt_id})")

        # Seller tax identification: BR-CO-09 / BR-S-02
        if _is_empty(self.seller.vat_id) and _is_empty(self.seller.tax_number):
            _add(
                "seller.vat_id",
                "EN 16931 (BR-CO-09 / BR-S-02) requires Seller VAT ID (BT-31) or Tax Number (BT-32)",
                alternatives=["seller.tax_number"],
            )

        # German § 14 UStG delivery date or billing period
        if require_delivery_date:
            has_delivery = not _is_empty(self.header.delivery_date)
            has_period = (
                not _is_empty(self.header.billing_period_start)
                and not _is_empty(self.header.billing_period_end)
            )
            if not has_delivery and not has_period:
                _add(
                    "header.delivery_date",
                    "German § 14(4) UStG requires Delivery Date (BT-72) or Billing Period (BT-73..74)",
                    alternatives=["header.billing_period_start", "header.billing_period_end"],
                )

        # Payment terms or due date when due_payable > 0 (BR-CO-25)
        totals = self.compute_totals()
        if totals.due_payable_amount > Decimal("0.00"):
            if _is_empty(self.payment.payment_terms) and _is_empty(self.payment.due_date):
                _add(
                    "payment.payment_terms",
                    "EN 16931 (BR-CO-25) requires Payment Terms (BT-20) or Due Date (BT-9) when amount due > 0",
                    alternatives=["payment.due_date"],
                )

        # IBAN required for SEPA / credit transfer payment means (30, 58)
        if self.payment.means_code in {"30", "58"} and _is_empty(self.payment.iban):
            _add(
                "payment.iban",
                f"IBAN (BT-84) is required for credit transfer payment means ({self.payment.means_code})",
            )

        for path in extra_required or []:
            if _is_empty(self.get_field(path)):
                _add(path, "Required by active mapping profile")

        return issues
