from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from zugferd_mapper.models import CanonicalInvoice, ComputedTotals, q2
from zugferd_mapper.profile import ReconciliationConfig


class TotalComparison(BaseModel):
    label: str
    computed: Decimal
    reference: Decimal
    delta: Decimal
    status: Literal["PASS", "WARN", "FAIL"]


class BusinessRuleFinding(BaseModel):
    rule_id: str
    severity: Literal["ERROR", "WARNING"]
    message: str


class ReconciliationReport(BaseModel):
    status: Literal["PASS", "WARN", "FAIL", "UNVERIFIED"]
    computed_totals: ComputedTotals
    comparisons: list[TotalComparison] = Field(default_factory=list)
    line_math_mismatches: list[str] = Field(default_factory=list)
    preflight_findings: list[BusinessRuleFinding] = Field(default_factory=list)

    @property
    def has_preflight_errors(self) -> bool:
        return any(f.severity == "ERROR" for f in self.preflight_findings)


def reconcile_and_preflight(
    invoice: CanonicalInvoice,
    config: ReconciliationConfig | None = None,
) -> ReconciliationReport:
    cfg = config or ReconciliationConfig()
    totals = invoice.compute_totals()
    comparisons: list[TotalComparison] = []
    line_mismatches: list[str] = []

    # 1. Line-level arithmetic check: round((qty / base_qty) * net_unit_price - discount, 2) vs line_net_amount
    for ln in invoice.lines:
        if ln.line_net_amount is not None:
            base = ln.price_base_quantity if ln.price_base_quantity != 0 else Decimal("1")
            disc = q2(abs(ln.line_discount_amount)) if ln.line_discount_amount else Decimal("0.00")
            expected = q2((ln.quantity / base) * ln.net_unit_price - disc)
            actual = q2(ln.line_net_amount)
            diff = abs(expected - actual)
            if diff > Decimal("0.01"):
                line_mismatches.append(
                    f"Line {ln.line_id} ({ln.name[:30]}): provided line_net_amount={actual} differs from qty*price={expected} by {diff}"
                )

    # 2. Totals comparison against PDF footer OCR / data header totals
    def _compare(label: str, computed_val: Decimal, ref_val: Decimal | None) -> None:
        if ref_val is None:
            return
        ref_q = q2(ref_val)
        delta = computed_val - ref_q
        abs_d = abs(delta)
        if abs_d == Decimal("0.00"):
            st: Literal["PASS", "WARN", "FAIL"] = "PASS"
        elif abs_d <= cfg.rounding_tolerance:
            st = "WARN"
        else:
            st = "FAIL"
        comparisons.append(
            TotalComparison(
                label=label,
                computed=computed_val,
                reference=ref_q,
                delta=delta,
                status=st,
            )
        )

    ext = invoice.extracted_totals
    if cfg.enabled:
        if cfg.compare_pdf_net:
            _compare("PDF Net Total vs XML Tax Basis", totals.tax_basis_total_amount, ext.pdf_net_total)
        if cfg.compare_pdf_vat:
            _compare("PDF VAT Total vs XML Tax Total", totals.tax_total_amount, ext.pdf_vat_total)
        if cfg.compare_pdf_gross:
            _compare("PDF Gross Total vs XML Grand Total", totals.grand_total_amount, ext.pdf_gross_total)
        _compare("Source Net Total vs XML Tax Basis", totals.tax_basis_total_amount, ext.source_net_total)
        _compare("Source Gross Total vs XML Grand Total", totals.grand_total_amount, ext.source_gross_total)

    # 3. Fast EN 16931 Pre-flight Business Rules
    findings: list[BusinessRuleFinding] = []

    if not invoice.header.invoice_number:
        findings.append(BusinessRuleFinding(rule_id="BR-02", severity="ERROR", message="An Invoice shall have an Invoice number (BT-1)."))
    if not invoice.header.issue_date:
        findings.append(BusinessRuleFinding(rule_id="BR-03", severity="ERROR", message="An Invoice shall have an Invoice issue date (BT-2)."))
    if not invoice.seller.name:
        findings.append(BusinessRuleFinding(rule_id="BR-06", severity="ERROR", message="An Invoice shall contain the Seller name (BT-27)."))
    if not invoice.buyer.name:
        findings.append(BusinessRuleFinding(rule_id="BR-07", severity="ERROR", message="An Invoice shall contain the Buyer name (BT-44)."))
    if not invoice.seller.country_code or len(invoice.seller.country_code) != 2:
        findings.append(BusinessRuleFinding(rule_id="BR-09", severity="ERROR", message="The Seller postal address shall contain a 2-letter Country code (BT-40)."))
    if not invoice.buyer.country_code or len(invoice.buyer.country_code) != 2:
        findings.append(BusinessRuleFinding(rule_id="BR-11", severity="ERROR", message="The Buyer postal address shall contain a 2-letter Country code (BT-55)."))
    if not invoice.lines:
        findings.append(BusinessRuleFinding(rule_id="BR-16", severity="ERROR", message="An Invoice shall have at least one Invoice line (BG-25)."))

    has_standard_vat = any(b.vat_category == "S" for b in totals.tax_buckets)
    if has_standard_vat and not (invoice.seller.vat_id or invoice.seller.tax_number):
        findings.append(
            BusinessRuleFinding(
                rule_id="BR-S-02",
                severity="ERROR",
                message="Invoices with Standard rated VAT (S) must contain Seller VAT identifier (BT-31) or Seller tax registration identifier (BT-32).",
            )
        )

    if invoice.seller.vat_id and len(invoice.seller.vat_id) >= 2 and not invoice.seller.vat_id[:2].isalpha():
        findings.append(
            BusinessRuleFinding(
                rule_id="BR-CO-09",
                severity="ERROR",
                message=f"Seller VAT ID {invoice.seller.vat_id!r} must be prefixed by a 2-letter ISO country code (e.g. DE...).",
            )
        )

    if totals.due_payable_amount > Decimal("0.00") and not (invoice.payment.payment_terms or invoice.payment.due_date):
        findings.append(
            BusinessRuleFinding(
                rule_id="BR-CO-25",
                severity="ERROR",
                message="In case the Amount due for payment (BT-115) is positive, either the Payment due date (BT-9) or the Payment terms (BT-20) shall be present.",
            )
        )

    for ln in invoice.lines:
        if ln.net_unit_price < Decimal("0"):
            findings.append(
                BusinessRuleFinding(
                    rule_id="BR-27",
                    severity="ERROR",
                    message=f"Line {ln.line_id}: Item net price (BT-146) shall NOT be negative ({ln.net_unit_price}). Use negative quantity for credit/returns.",
                )
            )
            break

    # Determine overall reconciliation status
    if line_mismatches or any(c.status == "FAIL" for c in comparisons):
        overall: Literal["PASS", "WARN", "FAIL", "UNVERIFIED"] = "FAIL"
    elif any(c.status == "WARN" for c in comparisons):
        overall = "WARN"
    elif comparisons:
        overall = "PASS"
    else:
        overall = "UNVERIFIED"

    return ReconciliationReport(
        status=overall,
        computed_totals=totals,
        comparisons=comparisons,
        line_math_mismatches=line_mismatches,
        preflight_findings=findings,
    )
