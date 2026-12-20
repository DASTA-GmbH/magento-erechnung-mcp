"""XRechnung 3.0 in UBL 2.1 syntax (Invoice and CreditNote)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from decimal import Decimal

from .model import Address, Document

CUSTOMIZATION = "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0"
PROFILE = "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"

NS = {
    "Invoice": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
    "CreditNote": "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
}
CAC = "{" + NS["cac"] + "}"
CBC = "{" + NS["cbc"] + "}"


def _num(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
        if "." in text and len(text.split(".")[1]) == 1:
            text += "0"
    return text


def _amount(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


def cbc(parent: ET.Element, tag: str, text: str | None = None, **attrs: str) -> ET.Element:
    el = ET.SubElement(parent, CBC + tag, attrs)
    if text is not None:
        el.text = text
    return el


def cac(parent: ET.Element, tag: str) -> ET.Element:
    return ET.SubElement(parent, CAC + tag)


def _address(parent: ET.Element, tag: str, address: Address) -> None:
    el = cac(parent, tag)
    if address.street:
        cbc(el, "StreetName", address.street)
    if address.additional:
        cbc(el, "AdditionalStreetName", address.additional)
    cbc(el, "CityName", address.city)
    cbc(el, "PostalZone", address.postcode)
    country = cac(el, "Country")
    cbc(country, "IdentificationCode", address.country)


def _tax_category(parent: ET.Element, tag: str, category: str, rate: Decimal, reason: tuple[str, str]) -> None:
    el = cac(parent, tag)
    cbc(el, "ID", category)
    cbc(el, "Percent", _num(rate))
    if reason[0]:
        cbc(el, "TaxExemptionReasonCode", reason[0])
        cbc(el, "TaxExemptionReason", reason[1])
    scheme = cac(el, "TaxScheme")
    cbc(scheme, "ID", "VAT")


def render(doc: Document) -> bytes:
    root_name = "Invoice" if doc.kind == "invoice" else "CreditNote"
    ET.register_namespace("", NS[root_name])
    ET.register_namespace("cac", NS["cac"])
    ET.register_namespace("cbc", NS["cbc"])
    root = ET.Element("{" + NS[root_name] + "}" + root_name)
    cur = doc.currency

    cbc(root, "CustomizationID", CUSTOMIZATION)
    cbc(root, "ProfileID", PROFILE)
    cbc(root, "ID", doc.number)
    cbc(root, "IssueDate", doc.issue_date.isoformat())
    if doc.kind == "invoice":
        if doc.due_date:
            cbc(root, "DueDate", doc.due_date.isoformat())
        cbc(root, "InvoiceTypeCode", doc.type_code)
    else:
        cbc(root, "CreditNoteTypeCode", doc.type_code)
    for note in doc.notes:
        cbc(root, "Note", note)
    cbc(root, "DocumentCurrencyCode", cur)
    cbc(root, "BuyerReference", doc.buyer_reference)
    if doc.order_number:
        order = cac(root, "OrderReference")
        cbc(order, "ID", doc.order_number)
    if doc.preceding_invoice:
        billing = cac(root, "BillingReference")
        ref = cac(billing, "InvoiceDocumentReference")
        cbc(ref, "ID", doc.preceding_invoice)
        if doc.preceding_invoice_date:
            cbc(ref, "IssueDate", doc.preceding_invoice_date.isoformat())

    # Seller
    s = doc.seller
    supplier = cac(cac(root, "AccountingSupplierParty"), "Party")
    cbc(supplier, "EndpointID", s.email, schemeID="EM")
    name = cac(supplier, "PartyName")
    cbc(name, "Name", s.name)
    _address(supplier, "PostalAddress", Address(s.street, "", s.postcode, s.city, s.country))
    if s.vat_id:
        tax = cac(supplier, "PartyTaxScheme")
        cbc(tax, "CompanyID", s.vat_id)
        cbc(cac(tax, "TaxScheme"), "ID", "VAT")
    if s.tax_number:
        tax = cac(supplier, "PartyTaxScheme")
        cbc(tax, "CompanyID", s.tax_number)
        cbc(cac(tax, "TaxScheme"), "ID", "FC")
    legal = cac(supplier, "PartyLegalEntity")
    cbc(legal, "RegistrationName", s.name)
    if s.legal_info:
        cbc(legal, "CompanyLegalForm", s.legal_info)
    contact = cac(supplier, "Contact")
    cbc(contact, "Name", s.contact_name)
    cbc(contact, "Telephone", s.phone)
    cbc(contact, "ElectronicMail", s.email)

    # Buyer
    b = doc.buyer
    customer = cac(cac(root, "AccountingCustomerParty"), "Party")
    cbc(customer, "EndpointID", b.email, schemeID="EM")
    _address(customer, "PostalAddress", b.address)
    if b.vat_id:
        tax = cac(customer, "PartyTaxScheme")
        cbc(tax, "CompanyID", b.vat_id)
        cbc(cac(tax, "TaxScheme"), "ID", "VAT")
    legal = cac(customer, "PartyLegalEntity")
    cbc(legal, "RegistrationName", b.name)
    if b.contact:
        cbc(cac(customer, "Contact"), "Name", b.contact)

    # Delivery
    delivery = cac(root, "Delivery")
    cbc(delivery, "ActualDeliveryDate", doc.delivery_date.isoformat())
    if doc.delivery and doc.delivery.country:
        location = cac(delivery, "DeliveryLocation")
        _address(location, "Address", doc.delivery)
        party = cac(delivery, "DeliveryParty")
        cbc(cac(party, "PartyName"), "Name", doc.delivery_name)

    # Payment
    means = cac(root, "PaymentMeans")
    cbc(means, "PaymentMeansCode", doc.payment_code, name=doc.payment_info)
    if doc.kind == "invoice":
        cbc(means, "PaymentID", doc.number)
    if doc.iban:
        account = cac(means, "PayeeFinancialAccount")
        cbc(account, "ID", doc.iban)
        cbc(account, "Name", s.name)
        if doc.bic:
            branch = cac(account, "FinancialInstitutionBranch")
            cbc(branch, "ID", doc.bic)
    if doc.payment_terms:
        cbc(cac(root, "PaymentTerms"), "Note", doc.payment_terms)

    # Totals
    subtotals = doc.subtotals
    total = cac(root, "TaxTotal")
    cbc(total, "TaxAmount", _amount(doc.tax_total), currencyID=cur)
    for sub in subtotals:
        el = cac(total, "TaxSubtotal")
        cbc(el, "TaxableAmount", _amount(sub.taxable), currencyID=cur)
        cbc(el, "TaxAmount", _amount(sub.tax), currencyID=cur)
        _tax_category(el, "TaxCategory", sub.category, sub.rate, (sub.exemption_code, sub.exemption_reason))
    monetary = cac(root, "LegalMonetaryTotal")
    cbc(monetary, "LineExtensionAmount", _amount(doc.line_total), currencyID=cur)
    cbc(monetary, "TaxExclusiveAmount", _amount(doc.line_total), currencyID=cur)
    cbc(monetary, "TaxInclusiveAmount", _amount(doc.gross_total), currencyID=cur)
    if doc.prepaid:
        cbc(monetary, "PrepaidAmount", _amount(doc.prepaid), currencyID=cur)
    cbc(monetary, "PayableAmount", _amount(doc.payable), currencyID=cur)

    # Lines
    line_tag = "InvoiceLine" if doc.kind == "invoice" else "CreditNoteLine"
    qty_tag = "InvoicedQuantity" if doc.kind == "invoice" else "CreditedQuantity"
    for line in doc.lines:
        el = cac(root, line_tag)
        cbc(el, "ID", line.id)
        cbc(el, qty_tag, _num(line.quantity), unitCode=doc.unit_code)
        cbc(el, "LineExtensionAmount", _amount(line.net), currencyID=cur)
        if line.allowance:
            allowance = cac(el, "AllowanceCharge")
            cbc(allowance, "ChargeIndicator", "false")
            cbc(allowance, "AllowanceChargeReasonCode", "95")
            cbc(allowance, "AllowanceChargeReason", "Rabatt")
            cbc(allowance, "Amount", _amount(line.allowance), currencyID=cur)
        item = cac(el, "Item")
        cbc(item, "Name", line.name)
        if line.sku:
            cbc(cac(item, "SellersItemIdentification"), "ID", line.sku)
        _tax_category(item, "ClassifiedTaxCategory", line.category, line.rate, ("", ""))
        price = cac(el, "Price")
        cbc(price, "PriceAmount", _num(line.price), currencyID=cur)

    ET.indent(root)
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)
