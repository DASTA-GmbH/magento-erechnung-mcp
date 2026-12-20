"""In-memory Magento 2 REST API with realistic invoices, credit memos and orders.

Amounts follow Magento's own arithmetic: grand_total = subtotal + discount_amount (negative)
+ shipping_amount + tax_amount + discount compensation.
"""

from __future__ import annotations

import copy
import json
import re
from urllib.parse import parse_qs, urlsplit

import httpx

SHIP_DE = {
    "firstname": "Anna",
    "lastname": "Schmidt",
    "company": "Muster Handels GmbH",
    "street": ["Lagerstraße 5", "Tor 2"],
    "city": "Ludwigshafen",
    "postcode": "67059",
    "country_id": "DE",
}


def _order(entity_id, increment, email, billing, items, method, shipping=None, desc="Versand - DHL"):
    order = {
        "entity_id": entity_id,
        "increment_id": increment,
        "order_currency_code": "EUR",
        "customer_email": email,
        "customer_firstname": billing.get("firstname"),
        "customer_lastname": billing.get("lastname"),
        "billing_address": billing,
        "shipping_description": desc,
        "payment": {"method": method},
        "items": items,
        "extension_attributes": {},
    }
    if shipping:
        order["extension_attributes"]["shipping_assignments"] = [{"shipping": {"address": shipping}}]
    return order


ORDERS = {
    42: _order(
        42,
        "100000042",
        "einkauf@muster-handel.de",
        {
            "firstname": "Anna",
            "lastname": "Schmidt",
            "company": "Muster Handels GmbH",
            "street": ["Hauptstraße 1"],
            "city": "Mannheim",
            "postcode": "68159",
            "country_id": "DE",
            "vat_id": "DE123456789",
            "email": "einkauf@muster-handel.de",
        },
        [
            {
                "item_id": 501,
                "sku": "TSHIRT-BLUE-M",
                "name": "T-Shirt Blau",
                "product_type": "configurable",
                "tax_percent": 19,
                "parent_item_id": None,
            },
            {
                "item_id": 502,
                "sku": "TSHIRT-BLUE-M",
                "name": "T-Shirt Blau M",
                "product_type": "simple",
                "tax_percent": 19,
                "parent_item_id": 501,
            },
            {
                "item_id": 503,
                "sku": "BOOK-123",
                "name": "Fachbuch E-Rechnung",
                "product_type": "simple",
                "tax_percent": 7,
                "parent_item_id": None,
            },
        ],
        "banktransfer",
        SHIP_DE,
    ),
    43: _order(
        43,
        "100000043",
        "max@example.org",
        {
            "firstname": "Max",
            "lastname": "Mustermann",
            "street": ["Am Ring 7"],
            "city": "Heidelberg",
            "postcode": "69117",
            "country_id": "DE",
        },
        [
            {
                "item_id": 601,
                "sku": "MUG-01",
                "name": "Tasse <script>alert(1)</script>",
                "product_type": "simple",
                "tax_percent": 19,
                "parent_item_id": None,
            }
        ],
        "paypal_express",
    ),
    44: _order(
        44,
        "100000044",
        "office@alpen-technik.at",
        {
            "firstname": "Lukas",
            "lastname": "Huber",
            "company": "Alpen Technik GmbH",
            "street": ["Ringstraße 10"],
            "city": "Wien",
            "postcode": "1010",
            "country_id": "AT",
            "vat_id": "ATU12345678",
        },
        [
            {
                "item_id": 701,
                "sku": "PUMP-500",
                "name": "Pumpe 500",
                "product_type": "simple",
                "tax_percent": 0,
                "parent_item_id": None,
            }
        ],
        "banktransfer",
        {
            "firstname": "Lukas",
            "lastname": "Huber",
            "company": "Alpen Technik GmbH",
            "street": ["Ringstraße 10"],
            "city": "Wien",
            "postcode": "1010",
            "country_id": "AT",
        },
    ),
    45: _order(
        45,
        "100000045",
        "buy@helvetia-labs.ch",
        {
            "firstname": "Sara",
            "lastname": "Meier",
            "company": "Helvetia Labs AG",
            "street": ["Seestrasse 3"],
            "city": "Zürich",
            "postcode": "8001",
            "country_id": "CH",
        },
        [
            {
                "item_id": 801,
                "sku": "SENSOR-X",
                "name": "Sensor X",
                "product_type": "simple",
                "tax_percent": 0,
                "parent_item_id": None,
            }
        ],
        "stripe_payments",
        {
            "firstname": "Sara",
            "lastname": "Meier",
            "company": "Helvetia Labs AG",
            "street": ["Seestrasse 3"],
            "city": "Zürich",
            "postcode": "8001",
            "country_id": "CH",
        },
    ),
    46: _order(
        46,
        "100000046",
        "compta@atelier-numerique.fr",
        {
            "firstname": "Claire",
            "lastname": "Martin",
            "company": "Atelier Numérique SARL",
            "street": ["12 rue de la Paix"],
            "city": "Paris",
            "postcode": "75002",
            "country_id": "FR",
            "vat_id": "FR12345678901",
        },
        [
            {
                "item_id": 901,
                "sku": "LIC-PRO-1Y",
                "name": "Softwarelizenz Pro (1 Jahr)",
                "product_type": "virtual",
                "tax_percent": 0,
                "parent_item_id": None,
            }
        ],
        "banktransfer",
    ),
}

INVOICES = [
    {
        "entity_id": 1001,
        "increment_id": "000000101",
        "order_id": 42,
        "state": 1,
        "created_at": "2026-12-15 10:12:00",
        "order_currency_code": "EUR",
        "subtotal": 102.55,
        "discount_amount": -8.39,
        "shipping_amount": 4.90,
        "shipping_tax_amount": 0.93,
        "tax_amount": 16.58,
        "grand_total": 115.64,
        "items": [
            {
                "order_item_id": 501,
                "sku": "TSHIRT-BLUE-M",
                "name": "T-Shirt Blau",
                "qty": 2,
                "price": 41.93,
                "row_total": 83.86,
                "discount_amount": 8.39,
                "tax_amount": 14.34,
                "discount_tax_compensation_amount": 0,
            },
            {
                "order_item_id": 502,
                "sku": "TSHIRT-BLUE-M",
                "name": "T-Shirt Blau M",
                "qty": 2,
                "price": 0,
                "row_total": 0,
                "discount_amount": 0,
                "tax_amount": 0,
            },
            {
                "order_item_id": 503,
                "sku": "BOOK-123",
                "name": "Fachbuch E-Rechnung",
                "qty": 1,
                "price": 18.69,
                "row_total": 18.69,
                "discount_amount": 0,
                "tax_amount": 1.31,
            },
        ],
    },
    {
        "entity_id": 1002,
        "increment_id": "000000102",
        "order_id": 43,
        "state": 2,
        "created_at": "2026-12-16 08:00:00",
        "order_currency_code": "EUR",
        "subtotal": 25.21,
        "discount_amount": 0,
        "shipping_amount": 0,
        "shipping_tax_amount": 0,
        "tax_amount": 4.79,
        "grand_total": 30.00,
        "items": [
            {
                "order_item_id": 601,
                "sku": "MUG-01",
                "name": "Tasse <script>alert(1)</script>",
                "qty": 1,
                "price": 25.21,
                "row_total": 25.21,
                "discount_amount": 0,
                "tax_amount": 4.79,
            },
        ],
    },
    {
        "entity_id": 1003,
        "increment_id": "000000103",
        "order_id": 44,
        "state": 1,
        "created_at": "2026-12-17 09:30:00",
        "order_currency_code": "EUR",
        "subtotal": 1500.00,
        "discount_amount": 0,
        "shipping_amount": 20.00,
        "shipping_tax_amount": 0,
        "tax_amount": 0,
        "grand_total": 1520.00,
        "items": [
            {
                "order_item_id": 701,
                "sku": "PUMP-500",
                "name": "Pumpe 500",
                "qty": 3,
                "price": 500.00,
                "row_total": 1500.00,
                "discount_amount": 0,
                "tax_amount": 0,
            },
        ],
    },
    {
        "entity_id": 1004,
        "increment_id": "000000104",
        "order_id": 45,
        "state": 2,
        "created_at": "2026-12-18 14:00:00",
        "order_currency_code": "EUR",
        "subtotal": 120.00,
        "discount_amount": 0,
        "shipping_amount": 15.00,
        "shipping_tax_amount": 0,
        "tax_amount": 0,
        "grand_total": 135.00,
        "items": [
            {
                "order_item_id": 801,
                "sku": "SENSOR-X",
                "name": "Sensor X",
                "qty": 1,
                "price": 120.00,
                "row_total": 120.00,
                "discount_amount": 0,
                "tax_amount": 0,
            },
        ],
    },
    {
        "entity_id": 1005,
        "increment_id": "000000105",
        "order_id": 43,
        "state": 3,
        "created_at": "2026-12-18 15:00:00",
        "order_currency_code": "EUR",
        "subtotal": 25.21,
        "tax_amount": 4.79,
        "grand_total": 30.00,
        "items": [],
    },
]

# EU business buying a licence (virtual product, no shipping address): reverse charge.
INVOICES.append(
    {
        "entity_id": 1006,
        "increment_id": "000000106",
        "order_id": 46,
        "state": 1,
        "created_at": "2026-12-19 09:00:00",
        "order_currency_code": "EUR",
        "subtotal": 990.00,
        "discount_amount": 0,
        "shipping_amount": 0,
        "shipping_tax_amount": 0,
        "tax_amount": 0,
        "grand_total": 990.00,
        "items": [
            {
                "order_item_id": 901,
                "sku": "LIC-PRO-1Y",
                "name": "Softwarelizenz Pro (1 Jahr)",
                "qty": 1,
                "price": 990.00,
                "row_total": 990.00,
                "discount_amount": 0,
                "tax_amount": 0,
            },
        ],
    }
)

CREDIT_MEMOS = [
    {
        "entity_id": 2001,
        "increment_id": "000000201",
        "order_id": 42,
        "invoice_id": 1001,
        "state": 2,
        "created_at": "2026-12-19 11:00:00",
        "order_currency_code": "EUR",
        "subtotal": 41.93,
        "discount_amount": -4.20,
        "shipping_amount": 4.90,
        "shipping_tax_amount": 0.93,
        "adjustment_positive": 0,
        "adjustment_negative": 5.00,
        "adjustment": -5.00,
        "tax_amount": 8.10,
        "grand_total": 45.73,
        "items": [
            {
                "order_item_id": 501,
                "sku": "TSHIRT-BLUE-M",
                "name": "T-Shirt Blau",
                "qty": 1,
                "price": 41.93,
                "row_total": 41.93,
                "discount_amount": 4.20,
                "tax_amount": 7.17,
            },
            {
                "order_item_id": 502,
                "sku": "TSHIRT-BLUE-M",
                "name": "T-Shirt Blau M",
                "qty": 1,
                "price": 0,
                "row_total": 0,
                "discount_amount": 0,
                "tax_amount": 0,
            },
            {
                "order_item_id": 503,
                "sku": "BOOK-123",
                "name": "Fachbuch E-Rechnung",
                "qty": 0,
                "price": 18.69,
                "row_total": 0,
                "discount_amount": 0,
                "tax_amount": 0,
            },
        ],
    },
]


class FakeMagento:
    def __init__(self, token: str = "secret-token"):
        self.token = token
        self.comments: list[tuple[str, dict]] = []
        self.requests: list[str] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    @staticmethod
    def _filter(params: dict[str, list[str]], items: list[dict]) -> list[dict]:
        result = list(items)
        groups: dict[str, dict[str, str]] = {}
        for key, values in params.items():
            m = re.match(r"searchCriteria\[filterGroups\]\[(\d+)\]\[filters\]\[0\]\[(\w+)\]", key)
            if m:
                groups.setdefault(m.group(1), {})[m.group(2)] = values[0]
        for f in groups.values():
            fld, value, cond = f["field"], f["value"], f.get("conditionType", "eq")
            if cond == "eq":
                result = [i for i in result if str(i.get(fld)) == value]
            elif cond == "gteq":
                result = [i for i in result if str(i.get(fld)) >= value]
            elif cond == "lteq":
                result = [i for i in result if str(i.get(fld)) <= value]
        result.sort(key=lambda i: i["created_at"], reverse=True)
        size = int(params.get("searchCriteria[pageSize]", ["20"])[0])
        page = int(params.get("searchCriteria[currentPage]", ["1"])[0])
        return result[(page - 1) * size : page * size], len(result)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization") != f"Bearer {self.token}":
            return httpx.Response(401, json={"message": "unauthorized"})
        url = urlsplit(str(request.url))
        path = url.path.removeprefix("/rest/default/V1/")
        params = parse_qs(url.query)
        self.requests.append(f"{request.method} {path}")
        if request.method == "POST":
            body = json.loads(request.content)
            self.comments.append((path, body))
            return httpx.Response(200, json={"entity_id": 1, **body["entity"]})
        if path == "store/storeConfigs":
            return httpx.Response(
                200, json=[{"code": "default", "base_currency_code": "EUR", "locale": "de_DE"}]
            )
        for base, data in (("invoices", INVOICES), ("creditmemos", CREDIT_MEMOS)):
            if path == base:
                items, total = self._filter(params, data)
                return httpx.Response(200, json={"items": copy.deepcopy(items), "total_count": total})
        m = re.fullmatch(r"(invoices|creditmemo|orders)/(\d+)", path)
        if m:
            source = {"invoices": INVOICES, "creditmemo": CREDIT_MEMOS}.get(m.group(1))
            ident = int(m.group(2))
            if source is None:
                if ident in ORDERS:
                    return httpx.Response(200, json=copy.deepcopy(ORDERS[ident]))
            else:
                for item in source:
                    if item["entity_id"] == ident:
                        return httpx.Response(200, json=copy.deepcopy(item))
            return httpx.Response(404, json={"message": "not found"})
        return httpx.Response(404, json={"message": "no route"})
