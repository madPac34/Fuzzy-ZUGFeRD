from __future__ import annotations

from decimal import Decimal

from drafthorse.models.accounting import (
    ApplicableTradeTax,
    CategoryTradeTax,
    TradeAllowanceCharge,
)
from drafthorse.models.document import Document
from drafthorse.models.note import IncludedNote
from drafthorse.models.party import TaxRegistration
from drafthorse.models.payment import PaymentMeans, PaymentTerms
from drafthorse.models.tradelines import LineItem

from zugferd_mapper.models import CanonicalInvoice, TradeParty as CanonicalParty, q2

EN16931_GUIDELINE_ID = "urn:cen.eu:en16931:2017"


def _populate_party(target_party, src: CanonicalParty) -> None:
    if src.name:
        target_party.name = src.name
    if src.street:
        target_party.address.line_one = src.street
    if src.street2:
        target_party.address.line_two = src.street2
    if src.postal_code:
        target_party.address.postcode = src.postal_code
    if src.city:
        target_party.address.city_name = src.city
    if src.country_code:
        target_party.address.country_id = src.country_code.upper()

    if src.contact_name or src.contact_phone or src.contact_email:
        if src.contact_name:
            target_party.contact.person_name = src.contact_name
        if src.contact_phone:
            target_party.contact.telephone.number = src.contact_phone
        if src.contact_email:
            target_party.contact.email.address = src.contact_email

    if src.electronic_address:
        scheme = "EM" if "@" in src.electronic_address else "9930"
        target_party.electronic_address.uri_ID = (scheme, src.electronic_address)

    if src.vat_id:
        tr = TaxRegistration()
        tr.id = ("VA", src.vat_id.strip())
        target_party.tax_registrations.add(tr)

    if src.tax_number:
        tr_fc = TaxRegistration()
        tr_fc.id = ("FC", src.tax_number.strip())
        target_party.tax_registrations.add(tr_fc)


def build_cii_xml(invoice: CanonicalInvoice, validate_xsd: bool = True) -> bytes:
    """Build an EN 16931 compliant UN/CEFACT CrossIndustryInvoice XML (factur-x.xml)."""
    doc = Document()
    doc.context.guideline_parameter.id = EN16931_GUIDELINE_ID

    # Header (ExchangedDocument)
    if not invoice.header.invoice_number:
        raise ValueError("Cannot build CII XML without header.invoice_number (BT-1)")
    if not invoice.header.issue_date:
        raise ValueError("Cannot build CII XML without header.issue_date (BT-2)")

    doc.header.id = invoice.header.invoice_number
    doc.header.type_code = invoice.header.type_code or "380"
    doc.header.issue_date_time = invoice.header.issue_date

    for note_txt in invoice.header.notes:
        if note_txt and note_txt.strip():
            n = IncludedNote()
            n.content = note_txt.strip()
            doc.header.notes.add(n)

    # Trade Agreement (BG-4 Seller, BG-7 Buyer, References)
    if invoice.header.buyer_reference:
        doc.trade.agreement.buyer_reference = invoice.header.buyer_reference
    _populate_party(doc.trade.agreement.seller, invoice.seller)
    _populate_party(doc.trade.agreement.buyer, invoice.buyer)

    if invoice.header.order_reference:
        doc.trade.agreement.buyer_order.issuer_assigned_id = invoice.header.order_reference

    # Trade Delivery (BT-72 Delivery Date, BT-16 Despatch Advice)
    if invoice.header.delivery_date:
        doc.trade.delivery.event.occurrence = invoice.header.delivery_date
    if invoice.header.despatch_advice_reference:
        doc.trade.delivery.despatch_advice.issuer_assigned_id = (
            invoice.header.despatch_advice_reference
        )

    # Line Items (BG-25)
    for ln in invoice.lines:
        li = LineItem()
        li.document.line_id = str(ln.line_id)
        if ln.line_note:
            ln_note = IncludedNote()
            ln_note.content = ln.line_note
            li.document.notes.add(ln_note)

        li.product.name = ln.name
        if ln.description:
            li.product.description = ln.description
        if ln.seller_item_id:
            li.product.seller_assigned_id = ln.seller_item_id
        if ln.buyer_item_id:
            li.product.buyer_assigned_id = ln.buyer_item_id
        if ln.gtin:
            li.product.global_id = ("0160", ln.gtin)

        # Net price (BT-146) - may carry 4+ decimals; negative prices prohibited by BR-27
        li.agreement.net.amount = ln.net_unit_price
        if ln.price_base_quantity and ln.price_base_quantity != Decimal("1"):
            li.agreement.net.basis_quantity = (ln.price_base_quantity, ln.unit_code)

        li.delivery.billed_quantity = (ln.quantity, ln.unit_code)

        li.settlement.trade_tax.type_code = "VAT"
        li.settlement.trade_tax.category_code = ln.vat_category
        li.settlement.trade_tax.rate_applicable_percent = q2(ln.vat_rate)
        if ln.line_discount_amount and abs(ln.line_discount_amount) > Decimal("0.00"):
            ltac = TradeAllowanceCharge()
            ltac.indicator = False
            ltac.actual_amount = q2(abs(ln.line_discount_amount))
            ltac.reason = "Rabatt"
            li.settlement.allowance_charge.add(ltac)
        li.settlement.monetary_summation.total_amount = ln.resolved_line_net()

        doc.trade.items.add(li)

    # Trade Settlement (Currency, Billing Period, Payment Means, Allowances/Charges, Taxes, Totals)
    currency = (invoice.header.currency or "EUR").upper()
    doc.trade.settlement.currency_code = currency

    if invoice.header.billing_period_start or invoice.header.billing_period_end:
        if invoice.header.billing_period_start:
            doc.trade.settlement.period.start = invoice.header.billing_period_start
        if invoice.header.billing_period_end:
            doc.trade.settlement.period.end = invoice.header.billing_period_end

    if invoice.payment.means_code:
        pm = PaymentMeans()
        pm.type_code = invoice.payment.means_code
        if invoice.payment.iban:
            pm.payee_account.iban = invoice.payment.iban
            if invoice.payment.account_name:
                pm.payee_account.account_name = invoice.payment.account_name
        if invoice.payment.bic:
            pm.payee_institution.bic = invoice.payment.bic
        doc.trade.settlement.payment_means.add(pm)

    for ac in invoice.allowances_charges:
        tac = TradeAllowanceCharge()
        tac.indicator = ac.is_charge
        tac.actual_amount = q2(ac.amount)
        tac.reason = ac.reason
        ctax = CategoryTradeTax()
        ctax.type_code = "VAT"
        ctax.category_code = ac.vat_category
        ctax.rate_applicable_percent = q2(ac.vat_rate)
        tac.trade_tax.add(ctax)
        doc.trade.settlement.allowance_charge.add(tac)

    totals = invoice.compute_totals()
    for bucket in totals.tax_buckets:
        att = ApplicableTradeTax()
        att.type_code = "VAT"
        att.category_code = bucket.vat_category
        att.basis_amount = bucket.basis_amount
        att.calculated_amount = bucket.tax_amount
        att.rate_applicable_percent = bucket.vat_rate
        if bucket.exemption_reason:
            att.exemption_reason = bucket.exemption_reason
        doc.trade.settlement.trade_tax.add(att)

    if invoice.payment.payment_terms or invoice.payment.due_date:
        pt = PaymentTerms()
        if invoice.payment.payment_terms:
            pt.description = invoice.payment.payment_terms
        if invoice.payment.due_date:
            pt.due = invoice.payment.due_date
        doc.trade.settlement.terms.add(pt)

    ms = doc.trade.settlement.monetary_summation
    ms.line_total = totals.line_total_amount
    if totals.charge_total_amount > Decimal("0.00"):
        ms.charge_total = totals.charge_total_amount
    if totals.allowance_total_amount > Decimal("0.00"):
        ms.allowance_total = totals.allowance_total_amount
    ms.tax_basis_total = totals.tax_basis_total_amount
    ms.tax_total = (totals.tax_total_amount, currency)
    ms.grand_total = totals.grand_total_amount
    if totals.prepaid_amount > Decimal("0.00"):
        ms.prepaid_total = totals.prepaid_amount
    ms.due_amount = totals.due_payable_amount

    schema = "FACTUR-X_EN16931" if validate_xsd else None
    return doc.serialize(schema=schema)
