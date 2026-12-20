"""Map Magento invoices and credit memos to an EN 16931 / XRechnung document model.

All amounts are Decimal in document currency. VAT per category is computed from the line amounts,
as EN 16931 requires, and compared with Magento's own totals; differences become warnings.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from .config import Seller, Settings

CENT = Decimal("0.01")
ZERO = Decimal("0")

EU = {
    "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR", "HU", "IE",
    "IT", "LT", "LU", "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK",
}  # fmt: skip

BANK_METHODS = {"banktransfer", "checkmo", "purchaseorder", "invoice", "free"}


class MappingError(ValueError):
    """Message is safe to show to the user."""


def dec(value: Any) -> Decimal:
    if value is None or value == "":
        return ZERO
    try:
        return Decimal(str(value))
    except InvalidOperation:
        raise MappingError(f"Magento returned an invalid number: {value!r}") from None


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def qty(value: Decimal) -> Decimal:
    q = value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP).normalize()
    return q if q.as_tuple().exponent <= 0 else q.quantize(Decimal("1"))


def rate(value: Decimal) -> Decimal:
    r = value.quantize(CENT, rounding=ROUND_HALF_UP).normalize()
    return r if r.as_tuple().exponent <= 0 else r.quantize(Decimal("1"))


@dataclass
class Address:
    street: str = ""
    additional: str = ""
    postcode: str = ""
    city: str = ""
    country: str = ""


@dataclass
class Buyer:
    name: str
    email: str
    address: Address
    vat_id: str = ""
    contact: str = ""


@dataclass
class Line:
    id: str
    sku: str
    name: str
    quantity: Decimal
    price: Decimal  # net unit price, non-negative
    allowance: Decimal  # net line discount, non-negative
    category: str
    rate: Decimal

    @property
    def net(self) -> Decimal:
        return money(self.quantity * self.price) - self.allowance


@dataclass
class TaxSubtotal:
    category: str
    rate: Decimal
    taxable: Decimal
    tax: Decimal
    exemption_code: str = ""
    exemption_reason: str = ""


@dataclass
class Document:
    kind: str  # "invoice" | "credit_memo"
    number: str
    issue_date: date
    currency: str
    buyer_reference: str
    order_number: str
    seller: Seller
    buyer: Buyer
    lines: list[Line]
    delivery: Address | None
    delivery_name: str
    delivery_date: date
    payment_code: str
    payment_info: str
    iban: str
    bic: str
    payment_terms: str
    due_date: date | None
    prepaid: Decimal
    preceding_invoice: str = ""
    preceding_invoice_date: date | None = None
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    magento_total: Decimal = ZERO
    magento_tax: Decimal = ZERO
    unit_code: str = "H87"

    @property
    def type_code(self) -> str:
        return "380" if self.kind == "invoice" else "381"

    @property
    def line_total(self) -> Decimal:
        return sum((line.net for line in self.lines), ZERO)

    @property
    def subtotals(self) -> list[TaxSubtotal]:
        groups: dict[tuple[str, Decimal], Decimal] = {}
        for line in self.lines:
            key = (line.category, line.rate)
            groups[key] = groups.get(key, ZERO) + line.net
        result = []
        for (category, r), taxable in sorted(groups.items(), key=lambda kv: (kv[0][0], -kv[0][1])):
            tax = money(taxable * r / 100) if category == "S" else ZERO
            code, reason = exemption(category)
            result.append(TaxSubtotal(category, r, money(taxable), tax, code, reason))
        return result

    @property
    def tax_total(self) -> Decimal:
        return sum((s.tax for s in self.subtotals), ZERO)

    @property
    def gross_total(self) -> Decimal:
        return self.line_total + self.tax_total

    @property
    def payable(self) -> Decimal:
        return self.gross_total - self.prepaid

    def summary(self) -> dict[str, Any]:
        return {
            "type": "invoice" if self.kind == "invoice" else "credit note",
            "number": self.number,
            "issue_date": self.issue_date.isoformat(),
            "order": self.order_number,
            "buyer": self.buyer.name,
            "buyer_reference": self.buyer_reference,
            "currency": self.currency,
            "lines": len(self.lines),
            "net": str(self.line_total),
            "vat": str(self.tax_total),
            "gross": str(self.gross_total),
            "prepaid": str(self.prepaid),
            "payable": str(self.payable),
            "vat_breakdown": [
                {"category": s.category, "rate": str(s.rate), "taxable": str(s.taxable), "vat": str(s.tax)}
                for s in self.subtotals
            ],
            "payment_means_code": self.payment_code,
            "magento_grand_total": str(self.magento_total),
            "warnings": list(self.warnings),
        }


def exemption(category: str) -> tuple[str, str]:
    return {
        "K": ("VATEX-EU-IC", "Steuerfreie innergemeinschaftliche Lieferung"),
        "G": ("VATEX-EU-G", "Steuerfreie Ausfuhrlieferung"),
        "AE": ("VATEX-EU-AE", "Steuerschuldnerschaft des Leistungsempfängers (Reverse Charge)"),
    }.get(category, ("", ""))


def parse_date(raw: Any) -> date:
    text = str(raw or "")[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise MappingError(f"Magento returned an invalid date: {raw!r}") from None


def clean(text: Any, limit: int = 200) -> str:
    """Single line, printable, bounded. Shop data is untrusted."""
    value = " ".join(str(text or "").split())
    value = "".join(ch for ch in value if ch.isprintable())
    return value[:limit]


def _address(raw: dict[str, Any] | None) -> Address:
    raw = raw or {}
    street = raw.get("street") or []
    if isinstance(street, str):
        street = [street]
    street = [clean(s, 100) for s in street if clean(s)]
    return Address(
        street=street[0] if street else "",
        additional=", ".join(street[1:]),
        postcode=clean(raw.get("postcode"), 20),
        city=clean(raw.get("city"), 100),
        country=clean(raw.get("country_id"), 2).upper(),
    )


def _person(raw: dict[str, Any] | None) -> str:
    raw = raw or {}
    return clean(" ".join(x for x in (raw.get("firstname"), raw.get("lastname")) if x), 100)


def _shipping_address(order: dict[str, Any]) -> dict[str, Any] | None:
    ext = order.get("extension_attributes") or {}
    for assignment in ext.get("shipping_assignments") or []:
        address = ((assignment or {}).get("shipping") or {}).get("address")
        if address:
            return address
    return None


def _buyer_reference(order: dict[str, Any], field_name: str) -> str:
    if field_name:
        candidates = [order.get(field_name), (order.get("extension_attributes") or {}).get(field_name)]
        payment = order.get("payment") or {}
        candidates.append(payment.get(field_name))
        for custom in order.get("custom_attributes") or []:
            if isinstance(custom, dict) and custom.get("attribute_code") == field_name:
                candidates.append(custom.get("value"))
        for candidate in candidates:
            if clean(candidate):
                return clean(candidate, 100)
    return clean(order.get("increment_id"), 100)


def _category(rate_value: Decimal, seller: Seller, buyer: Buyer, delivery: Address | None) -> str:
    if rate_value > 0:
        return "S"
    country = (delivery.country if delivery and delivery.country else buyer.address.country) or seller.country
    if country != seller.country and country in EU and buyer.vat_id and seller.vat_id:
        # Goods shipped to an EU business: intra-community supply. Without a shipping address
        # (services, downloads) the buyer owes the VAT: reverse charge.
        return "K" if delivery and delivery.country else "AE"
    if country and country not in EU:
        return "G"
    return "Z"


def _snap_rate(value: Decimal, known: list[Decimal]) -> tuple[Decimal, bool]:
    candidates = sorted(set(known) | {Decimal("19"), Decimal("7"), ZERO})
    best = min(candidates, key=lambda c: abs(c - value))
    return best, abs(best - value) <= Decimal("0.6")


def _items(doc: dict[str, Any], order: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Pair document items with order items and drop zero-priced parent/child duplicates."""
    order_items = {int(i.get("item_id")): i for i in order.get("items") or [] if i.get("item_id") is not None}
    parents = {int(i["parent_item_id"]) for i in order_items.values() if i.get("parent_item_id")}
    result = []
    for item in doc.get("items") or []:
        if dec(item.get("qty")) == 0:
            continue
        oid = item.get("order_item_id")
        order_item = order_items.get(int(oid)) if oid is not None else None
        order_item = order_item or {}
        row = dec(item.get("row_total"))
        is_child = bool(order_item.get("parent_item_id"))
        is_parent = order_item.get("item_id") is not None and int(order_item["item_id"]) in parents
        if (is_child or is_parent) and row == 0 and dec(item.get("price")) == 0:
            continue
        result.append((item, order_item))
    return result


def _payment(order: dict[str, Any], paid: bool, kind: str, settings: Settings) -> tuple[str, str]:
    method = clean((order.get("payment") or {}).get("method"), 60).lower()
    if kind == "credit_memo":
        return "1", f"Erstattung über die ursprüngliche Zahlungsart ({method or 'unbekannt'})"
    if not paid:
        if not settings.seller.iban:
            raise MappingError("The invoice is not paid yet; configure SELLER_IBAN for the bank transfer.")
        return "58", "SEPA-Überweisung"
    if method in BANK_METHODS and settings.seller.iban:
        return "58", f"Bezahlt per Überweisung ({method})"
    # Card codes 48/54/55 would require card data (BR-DE-24-a), which Magento does not expose.
    return "68", f"Bezahlt über Online-Zahlungsdienst ({method or 'unbekannt'})"


def build(
    kind: str,
    doc: dict[str, Any],
    order: dict[str, Any],
    settings: Settings,
    buyer_reference: str | None = None,
    preceding: dict[str, Any] | None = None,
) -> Document:
    seller = settings.seller
    missing = seller.missing()
    if missing:
        raise MappingError("Seller data incomplete, set: " + ", ".join(missing))

    number = clean(doc.get("increment_id"), 50)
    if not number:
        raise MappingError("The document has no number (increment_id).")
    currency = clean(doc.get("order_currency_code") or order.get("order_currency_code"), 3).upper()
    if len(currency) != 3:
        raise MappingError("The document has no currency.")
    issue_date = parse_date(doc.get("created_at"))

    billing = order.get("billing_address") or {}
    company = clean(billing.get("company"), 100)
    person = _person(billing) or _person(
        {"firstname": order.get("customer_firstname"), "lastname": order.get("customer_lastname")}
    )
    email = clean(order.get("customer_email") or billing.get("email"), 100)
    if not email:
        raise MappingError("The order has no customer e-mail, needed as buyer electronic address (BT-49).")
    buyer = Buyer(
        name=company or person or "Kunde",
        email=email,
        address=_address(billing),
        vat_id=clean(billing.get("vat_id") or order.get("customer_taxvat"), 30).replace(" ", "").upper(),
        contact=person if company else "",
    )
    if not buyer.address.country:
        raise MappingError("The billing address has no country.")

    shipping_raw = _shipping_address(order)
    delivery = _address(shipping_raw) if shipping_raw else None
    delivery_name = ""
    if shipping_raw:
        delivery_name = clean(shipping_raw.get("company"), 100) or _person(shipping_raw)

    warnings: list[str] = []
    if buyer.vat_id and not buyer.vat_id[:2].isalpha():
        warnings.append("Buyer VAT ID has no country prefix; check it in Magento.")
    if currency != "EUR" and seller.country == "DE":
        warnings.append(f"Currency {currency}: German VAT must also be stated in EUR; not added automatically.")

    lines: list[Line] = []
    known_rates: list[Decimal] = []
    item_discount_total = ZERO
    magento_tax_items = ZERO
    for index, (item, order_item) in enumerate(_items(doc, order), start=1):
        quantity = dec(item.get("qty"))
        price = dec(item.get("price"))
        row_total = dec(item.get("row_total"))
        discount = abs(dec(item.get("discount_amount")))
        compensation = dec(item.get("discount_tax_compensation_amount"))
        item_discount_total += discount
        magento_tax_items += dec(item.get("tax_amount"))
        if price < 0:
            raise MappingError(f"Line {index} has a negative price; not supported.")
        if money(quantity * price) != money(row_total):
            warnings.append(f"Line {index}: quantity × price differs from Magento row total.")
        tax_percent = order_item.get("tax_percent")
        if tax_percent is None:
            net_after = row_total - discount + compensation
            tax_percent = (dec(item.get("tax_amount")) / net_after * 100) if net_after else ZERO
            line_rate, ok = _snap_rate(dec(tax_percent), known_rates)
            if not ok:
                warnings.append(f"Line {index}: VAT rate derived from amounts ({dec(tax_percent):.2f} %).")
        else:
            line_rate = dec(tax_percent)
        line_rate = rate(line_rate)
        known_rates.append(line_rate)
        allowance = money(discount - compensation)
        if allowance < 0:
            allowance = ZERO
        lines.append(
            Line(
                id=str(index),
                sku=clean(item.get("sku"), 100),
                name=clean(item.get("name"), 200) or clean(item.get("sku"), 100) or "Artikel",
                quantity=qty(quantity),
                price=price,
                allowance=allowance,
                category=_category(line_rate, seller, buyer, delivery),
                rate=line_rate,
            )
        )

    # Shipping as its own line: same VAT rate as Magento charged on it.
    shipping = dec(doc.get("shipping_amount"))
    shipping_tax = dec(doc.get("shipping_tax_amount"))
    shipping_discount = abs(dec(doc.get("discount_amount"))) - item_discount_total
    if shipping_discount < CENT:
        shipping_discount = ZERO
    shipping_comp = dec(doc.get("shipping_discount_tax_compensation_amnt"))
    if shipping > 0:
        net_shipping = shipping - shipping_discount + shipping_comp
        derived = (shipping_tax / net_shipping * 100) if net_shipping > 0 else ZERO
        ship_rate, ok = _snap_rate(derived, known_rates)
        if not ok:
            warnings.append(f"Shipping VAT rate derived from amounts ({derived:.2f} %); check it.")
        ship_rate = rate(ship_rate)
        lines.append(
            Line(
                id=str(len(lines) + 1),
                sku="",
                name=clean(order.get("shipping_description"), 150) or "Versandkosten",
                quantity=Decimal("1"),
                price=money(shipping),
                allowance=money(max(shipping_discount - shipping_comp, ZERO)),
                category=_category(ship_rate, seller, buyer, delivery),
                rate=ship_rate,
            )
        )

    # Credit memo adjustments are gross amounts in Magento; split them at the main VAT rate.
    if kind == "credit_memo":
        main_rate = max(known_rates) if known_rates else ZERO
        for field_name, sign, label in (
            ("adjustment_positive", 1, "Erstattungsanpassung"),
            ("adjustment_negative", -1, "Gebühr (einbehalten)"),
        ):
            gross = abs(dec(doc.get(field_name)))
            if gross > 0:
                net = money(gross / (1 + main_rate / 100))
                lines.append(
                    Line(
                        id=str(len(lines) + 1),
                        sku="",
                        name=label,
                        quantity=Decimal(sign),
                        price=net,
                        allowance=ZERO,
                        category=_category(main_rate, seller, buyer, delivery),
                        rate=rate(main_rate),
                    )
                )
                warnings.append(
                    f"{label}: Magento stores it as a gross amount; split at {rate(main_rate)} % VAT."
                )

    if not lines:
        raise MappingError("The document has no billable lines.")

    paid = kind == "invoice" and str(doc.get("state")) == "2"
    payment_code, payment_info = _payment(order, paid, kind, settings)

    document = Document(
        kind=kind,
        number=number,
        issue_date=issue_date,
        currency=currency,
        buyer_reference=clean(buyer_reference, 100) or _buyer_reference(order, settings.buyer_reference_field),
        order_number=clean(order.get("increment_id"), 50),
        seller=seller,
        buyer=buyer,
        lines=lines,
        delivery=delivery,
        delivery_name=delivery_name or buyer.name,
        delivery_date=issue_date,
        payment_code=payment_code,
        payment_info=payment_info,
        iban=seller.iban if payment_code == "58" else "",
        bic=seller.bic if payment_code == "58" else "",
        payment_terms="",
        due_date=None,
        prepaid=ZERO,
        warnings=warnings,
        magento_total=money(dec(doc.get("grand_total"))),
        magento_tax=money(dec(doc.get("tax_amount"))),
        unit_code=settings.unit_code,
    )
    if paid:
        document.prepaid = document.gross_total
        document.payment_terms = "Der Rechnungsbetrag wurde bereits bezahlt."
    elif kind == "invoice":
        days = settings.payment_terms_days
        document.due_date = issue_date + timedelta(days=days)
        document.payment_terms = (
            f"Zahlbar innerhalb von {days} Tagen ohne Abzug." if days else "Zahlbar sofort ohne Abzug."
        )
    else:
        document.payment_terms = "Der Betrag wird über die ursprüngliche Zahlungsart erstattet."

    if preceding:
        document.preceding_invoice = clean(preceding.get("increment_id"), 50)
        try:
            document.preceding_invoice_date = parse_date(preceding.get("created_at"))
        except MappingError:
            document.preceding_invoice_date = None

    diff = document.gross_total - document.magento_total
    if abs(diff) >= CENT:
        warnings.append(
            f"Gross total {document.gross_total} differs from Magento grand total "
            f"{document.magento_total} by {diff}; usually VAT rounding per line vs. per rate."
        )
    return document
