"""Minimal Magento 2 REST client. Reads invoices, credit memos and orders; can add one comment."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

import httpx

from .config import Settings


class MagentoError(RuntimeError):
    """Message is safe to show to the user."""


DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
INCREMENT = re.compile(r"^[A-Za-z0-9_\-]{1,50}$")


class Magento:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self._client = httpx.Client(
            base_url=f"{settings.base_url}/rest/{settings.store_code}/V1/",
            headers={
                "Authorization": f"Bearer {settings.token}",
                "Accept": "application/json",
                "User-Agent": "magento-erechnung-mcp (DASTA GmbH)",
            },
            timeout=settings.timeout,
            verify=settings.verify_tls,
            transport=transport,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._client.close()

    # ------------------------------------------------------------------ http

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise MagentoError(f"Magento is not reachable: {type(exc).__name__}.") from None
        if response.status_code == 401:
            raise MagentoError("Magento rejected the access token (401). Check MAGENTO_TOKEN.")
        if response.status_code == 403:
            raise MagentoError("The Magento integration lacks the permission for this resource (403).")
        if response.status_code == 404:
            raise MagentoError("Not found in Magento (404).")
        if response.status_code >= 400:
            raise MagentoError(f"Magento answered with HTTP {response.status_code}.")
        try:
            return response.json()
        except ValueError:
            raise MagentoError("Magento did not answer with JSON. Check MAGENTO_BASE_URL.") from None

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self._request("GET", path, params=params)

    @staticmethod
    def _criteria(filters: list[tuple[str, str, str]], page: int, size: int) -> dict[str, Any]:
        params: dict[str, Any] = {
            "searchCriteria[currentPage]": page,
            "searchCriteria[pageSize]": size,
            "searchCriteria[sortOrders][0][field]": "created_at",
            "searchCriteria[sortOrders][0][direction]": "DESC",
        }
        for i, (fld, value, cond) in enumerate(filters):
            params[f"searchCriteria[filterGroups][{i}][filters][0][field]"] = fld
            params[f"searchCriteria[filterGroups][{i}][filters][0][value]"] = value
            params[f"searchCriteria[filterGroups][{i}][filters][0][conditionType]"] = cond
        return params

    # ----------------------------------------------------------------- reads

    def store_check(self) -> dict[str, Any]:
        configs = self._get("store/storeConfigs")
        if not isinstance(configs, list):
            raise MagentoError("Unexpected answer from store/storeConfigs.")
        return {
            "stores": [
                {
                    "code": c.get("code"),
                    "base_currency": c.get("base_currency_code"),
                    "locale": c.get("locale"),
                }
                for c in configs[:20]
                if isinstance(c, dict)
            ]
        }

    def search(
        self,
        kind: str,
        date_from: str | None = None,
        date_to: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> dict[str, Any]:
        path = {"invoice": "invoices", "credit_memo": "creditmemos"}[kind]
        filters: list[tuple[str, str, str]] = []
        for value, cond, suffix in ((date_from, "gteq", " 00:00:00"), (date_to, "lteq", " 23:59:59")):
            if value:
                if not DATE.match(value):
                    raise MagentoError("Dates must look like 2026-12-31.")
                filters.append(("created_at", value + suffix, cond))
        data = self._get(path, self._criteria(filters, page, size))
        if not isinstance(data, dict):
            raise MagentoError("Unexpected answer from Magento search.")
        return {"items": data.get("items") or [], "total_count": int(data.get("total_count") or 0)}

    def document(self, kind: str, ident: str) -> dict[str, Any]:
        """Resolve an increment id (e.g. 000000012) or an entity id."""
        ident = (ident or "").strip()
        if not INCREMENT.match(ident):
            raise MagentoError("Use the invoice or credit memo number, e.g. 000000012.")
        path = {"invoice": "invoices", "credit_memo": "creditmemos"}[kind]
        found = self._get(path, self._criteria([("increment_id", ident, "eq")], 1, 2))
        items = found.get("items") if isinstance(found, dict) else None
        if items:
            return items[0]
        if ident.isdigit():
            single = {"invoice": "invoices/", "credit_memo": "creditmemo/"}[kind]
            try:
                doc = self._get(single + quote(ident))
            except MagentoError as exc:
                if "404" not in str(exc):
                    raise
                doc = None
            if isinstance(doc, dict) and doc.get("entity_id"):
                return doc
        raise MagentoError(f"No {kind.replace('_', ' ')} with number {ident} found.")

    def invoice_by_id(self, entity_id: int) -> dict[str, Any]:
        return self._get(f"invoices/{int(entity_id)}")

    def order(self, entity_id: int) -> dict[str, Any]:
        data = self._get(f"orders/{int(entity_id)}")
        if not isinstance(data, dict) or not data.get("entity_id"):
            raise MagentoError("The order of this document could not be read.")
        return data

    # ---------------------------------------------------------------- writes

    def add_comment(self, kind: str, entity_id: int, comment: str) -> None:
        """Internal comment: never visible to the customer, no notification."""
        body = {
            "entity": {
                "parent_id": int(entity_id),
                "comment": comment,
                "is_customer_notified": 0,
                "is_visible_on_front": 0,
            }
        }
        path = "invoices/comments" if kind == "invoice" else f"creditmemo/{int(entity_id)}/comments"
        self._request("POST", path, json=body)
