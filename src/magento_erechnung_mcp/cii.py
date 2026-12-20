"""XRechnung 3.0 in UN/CEFACT Cross Industry Invoice (CII D16B) syntax."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal

from .model import Address, Document
from .ubl import CUSTOMIZATION, PROFILE, _amount, _num

NS = {
    "rsm": "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100",
    "ram": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
    "udt": "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100",
    "qdt": "urn:un:unece:uncefact:data:standard:QualifiedDataType:100",
}
RSM = "{" + NS["rsm"] + "}"
RAM = "{" + NS["ram"] + "}"
UDT = "{" + NS["udt"] + "}"


def ram(parent: ET.Element, tag: str, text: str | None = None, **attrs: str) -> ET.Element:
    el = ET.SubElement(parent, RAM + tag, attrs)
    if text is not None:
        el.text = text
    return el


def _date(parent: ET.Element, tag: str, value: date, qualified: bool = False) -> None:
    holder = ram(parent, tag)
    ns = "{" + NS["qdt"] + "}" if qualified else UDT
    el = ET.SubElement(holder, ns + "DateTimeString", {"format": "102"})
    el.text = value.strftime("%Y%m%d")


def _address(parent: ET.Element, address: Address) -> None:
    el = ram(parent, "PostalTradeAddress")
    ram(el, "PostcodeCode", address.postcode)
    if address.street:
        ram(el, "LineOne", address.street)
    if address.additional:
        ram(el, "LineTwo", address.additional)
    ram(el, "CityName", address.city)
    ram(el, "CountryID", address.country)


def _tax(parent: ET.Element, category: str, rate: Decimal) -> None:
    el = ram(parent, "ApplicableTradeTax")
    ram(el, "TypeCode", "VAT")
    ram(el, "CategoryCode", category)
    ram(el, "RateApplicablePercent", _num(rate))


def render(doc: Document) -> bytes:
    for prefix, uri in NS.items():
        ET.register_namespace(prefix, uri)
    root = ET.Element(RSM + "CrossIndustryInvoice")
    cur = doc.currency

    context = ET.SubElement(root, RSM + "ExchangedDocumentContext")
    ram(ram(context, "BusinessProcessSpecifiedDocumentContextParameter"), "ID", PROFILE)
    ram(ram(context, "GuidelineSpecifiedDocumentContextParameter"), "ID", CUSTOMIZATION)

    header = ET.SubElement(root, RSM + "ExchangedDocument")
    ram(header, "ID", doc.number)
    ram(header, "TypeCode", doc.type_code)
    _date(header, "IssueDateTime", doc.issue_date)
    for note in doc.notes:
        ram(ram(header, "IncludedNote"), "Content", note)

    transaction = ET.SubElement(root, RSM + "SupplyChainTradeTransaction")

    for line in doc.lines:
        item = ram(transaction, "IncludedSupplyChainTradeLineItem")
        ram(ram(item, "AssociatedDocumentLineDocument"), "LineID", line.id)
        product = ram(item, "SpecifiedTradeProduct")
        if line.sku:
            ram(product, "SellerAssignedID", line.sku)
        ram(product, "Name", line.name)
        agreement = ram(item, "SpecifiedLineTradeAgreement")
        ram(ram(agreement, "NetPriceProductTradePrice"), "ChargeAmount", _num(line.price))
        delivery = ram(item, "SpecifiedLineTradeDelivery")
        ram(delivery, "BilledQuantity", _num(line.quantity), unitCode=doc.unit_code)
        settlement = ram(item, "SpecifiedLineTradeSettlement")
        _tax(settlement, line.category, line.rate)
        if line.allowance:
            allowance = ram(settlement, "SpecifiedTradeAllowanceCharge")
            indicator = ram(allowance, "ChargeIndicator")
            ET.SubElement(indicator, UDT + "Indicator").text = "false"
            ram(allowance, "ActualAmount", _amount(line.allowance))
            ram(allowance, "ReasonCode", "95")
            ram(allowance, "Reason", "Rabatt")
        summation = ram(settlement, "SpecifiedTradeSettlementLineMonetarySummation")
        ram(summation, "LineTotalAmount", _amount(line.net))

    # Agreement: buyer reference, parties, order reference
    agreement = ram(transaction, "ApplicableHeaderTradeAgreement")
    ram(agreement, "BuyerReference", doc.buyer_reference)
    s = doc.seller
    seller = ram(agreement, "SellerTradeParty")
    ram(seller, "Name", s.name)
    if s.legal_info:
        ram(seller, "Description", s.legal_info)
    legal = ram(seller, "SpecifiedLegalOrganization")
    ram(legal, "TradingBusinessName", s.name)
    contact = ram(seller, "DefinedTradeContact")
    ram(contact, "PersonName", s.contact_name)
    ram(ram(contact, "TelephoneUniversalCommunication"), "CompleteNumber", s.phone)
    ram(ram(contact, "EmailURIUniversalCommunication"), "URIID", s.email)
    _address(seller, Address(s.street, "", s.postcode, s.city, s.country))
    ram(ram(seller, "URIUniversalCommunication"), "URIID", s.email, schemeID="EM")
    if s.tax_number:
        ram(ram(seller, "SpecifiedTaxRegistration"), "ID", s.tax_number, schemeID="FC")
    if s.vat_id:
        ram(ram(seller, "SpecifiedTaxRegistration"), "ID", s.vat_id, schemeID="VA")

    b = doc.buyer
    buyer = ram(agreement, "BuyerTradeParty")
    ram(buyer, "Name", b.name)
    if b.contact:
        ram(ram(buyer, "DefinedTradeContact"), "PersonName", b.contact)
    _address(buyer, b.address)
    ram(ram(buyer, "URIUniversalCommunication"), "URIID", b.email, schemeID="EM")
    if b.vat_id:
        ram(ram(buyer, "SpecifiedTaxRegistration"), "ID", b.vat_id, schemeID="VA")
    if doc.order_number:
        ram(ram(agreement, "BuyerOrderReferencedDocument"), "IssuerAssignedID", doc.order_number)

    # Delivery
    delivery = ram(transaction, "ApplicableHeaderTradeDelivery")
    if doc.delivery and doc.delivery.country:
        ship_to = ram(delivery, "ShipToTradeParty")
        ram(ship_to, "Name", doc.delivery_name)
        _address(ship_to, doc.delivery)
    event = ram(delivery, "ActualDeliverySupplyChainEvent")
    _date(event, "OccurrenceDateTime", doc.delivery_date)

    # Settlement
    settlement = ram(transaction, "ApplicableHeaderTradeSettlement")
    if doc.kind == "invoice":
        ram(settlement, "PaymentReference", doc.number)
    ram(settlement, "InvoiceCurrencyCode", cur)
    means = ram(settlement, "SpecifiedTradeSettlementPaymentMeans")
    ram(means, "TypeCode", doc.payment_code)
    ram(means, "Information", doc.payment_info)
    if doc.iban:
        account = ram(means, "PayeePartyCreditorFinancialAccount")
        ram(account, "IBANID", doc.iban)
        ram(account, "AccountName", s.name)
        if doc.bic:
            ram(ram(means, "PayeeSpecifiedCreditorFinancialInstitution"), "BICID", doc.bic)
    for sub in doc.subtotals:
        tax = ram(settlement, "ApplicableTradeTax")
        ram(tax, "CalculatedAmount", _amount(sub.tax))
        ram(tax, "TypeCode", "VAT")
        if sub.exemption_reason:
            ram(tax, "ExemptionReason", sub.exemption_reason)
        ram(tax, "BasisAmount", _amount(sub.taxable))
        ram(tax, "CategoryCode", sub.category)
        if sub.exemption_code:
            ram(tax, "ExemptionReasonCode", sub.exemption_code)
        ram(tax, "RateApplicablePercent", _num(sub.rate))
    if doc.payment_terms or doc.due_date:
        terms = ram(settlement, "SpecifiedTradePaymentTerms")
        if doc.payment_terms:
            ram(terms, "Description", doc.payment_terms)
        if doc.due_date:
            _date(terms, "DueDateDateTime", doc.due_date)
    totals = ram(settlement, "SpecifiedTradeSettlementHeaderMonetarySummation")
    ram(totals, "LineTotalAmount", _amount(doc.line_total))
    ram(totals, "TaxBasisTotalAmount", _amount(doc.line_total))
    ram(totals, "TaxTotalAmount", _amount(doc.tax_total), currencyID=cur)
    ram(totals, "GrandTotalAmount", _amount(doc.gross_total))
    if doc.prepaid:
        ram(totals, "TotalPrepaidAmount", _amount(doc.prepaid))
    ram(totals, "DuePayableAmount", _amount(doc.payable))
    if doc.preceding_invoice:
        ref = ram(settlement, "InvoiceReferencedDocument")
        ram(ref, "IssuerAssignedID", doc.preceding_invoice)
        if doc.preceding_invoice_date:
            _date(ref, "FormattedIssueDateTime", doc.preceding_invoice_date, qualified=True)

    ET.indent(root)
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)
