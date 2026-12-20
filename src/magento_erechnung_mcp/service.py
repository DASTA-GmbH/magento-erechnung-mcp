"""Use cases shared by the MCP tools and the command line."""

from __future__ import annotations

import hashlib
import os
import re
from typing import Any

from . import cii, kosit, ubl
from .config import Settings
from .magento import Magento, MagentoError
from .model import Document, MappingError, build, clean

KINDS = ("invoice", "credit_memo")
SYNTAXES = ("ubl", "cii")
SAFE_NAME = re.compile(r"^[A-Za-z0-9._\-]{1,120}\.xml$")


class ServiceError(ValueError):
    """Message is safe to show to the user."""


def _kind(kind: str) -> str:
    kind = (kind or "").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "creditmemo": "credit_memo",
        "credit_note": "credit_memo",
        "gutschrift": "credit_memo",
        "rechnung": "invoice",
    }
    kind = aliases.get(kind, kind)
    if kind not in KINDS:
        raise ServiceError("Use document 'invoice' or 'credit_memo'.")
    return kind


def _syntax(syntax: str) -> str:
    syntax = (syntax or "ubl").strip().lower()
    if syntax not in SYNTAXES:
        raise ServiceError("Use syntax 'ubl' or 'cii'.")
    return syntax


class Service:
    def __init__(self, settings: Settings, magento: Magento | None = None):
        self.settings = settings
        self.magento = magento or Magento(settings)

    # ---------------------------------------------------------------- setup

    def check_setup(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "magento_url": self.settings.base_url,
            "store_code": self.settings.store_code,
            "seller_missing": self.settings.seller.missing(),
            "iban_configured": bool(self.settings.seller.iban),
            "output_dir": str(self.settings.output_dir) if self.settings.output_dir else None,
            "output_dir_writable": self._output_writable(),
            "kosit_available": kosit.available(self.settings.kosit_home),
            "comments_enabled": self.settings.allow_comments,
        }
        try:
            result["magento"] = self.magento.store_check()
            result["magento_reachable"] = True
        except MagentoError as exc:
            result["magento_reachable"] = False
            result["magento_error"] = str(exc)
        return result

    def _output_writable(self) -> bool:
        out = self.settings.output_dir
        return bool(out and out.is_dir() and os.access(out, os.W_OK))

    # ----------------------------------------------------------------- list

    def list_documents(
        self, kind: str, date_from: str | None, date_to: str | None, page: int, size: int
    ) -> dict[str, Any]:
        kind = _kind(kind)
        if not 1 <= size <= 100 or not 1 <= page <= 1000:
            raise ServiceError("Use page 1-1000 and page_size 1-100.")
        data = self.magento.search(kind, date_from, date_to, page, size)
        items = [
            {
                "number": clean(d.get("increment_id"), 50),
                "entity_id": d.get("entity_id"),
                "order_id": d.get("order_id"),
                "created_at": clean(d.get("created_at"), 19),
                "grand_total": str(d.get("grand_total")),
                "currency": clean(d.get("order_currency_code"), 3),
                "state": {1: "open", 2: "paid", 3: "canceled"}.get(int(d.get("state") or 0), "unknown")
                if kind == "invoice"
                else {1: "pending", 2: "refunded", 3: "canceled"}.get(int(d.get("state") or 0), "unknown"),
            }
            for d in data["items"]
            if isinstance(d, dict)
        ]
        return {"document": kind, "page": page, "total_count": data["total_count"], "items": items}

    # ---------------------------------------------------------------- build

    def document(self, kind: str, ident: str, buyer_reference: str | None = None) -> tuple[Document, dict]:
        kind = _kind(kind)
        raw = self.magento.document(kind, ident)
        if kind == "invoice" and str(raw.get("state")) == "3":
            raise ServiceError("This invoice is canceled in Magento; no e-invoice is created.")
        order = self.magento.order(int(raw.get("order_id") or 0))
        preceding = None
        if kind == "credit_memo" and raw.get("invoice_id"):
            try:
                preceding = self.magento.invoice_by_id(int(raw["invoice_id"]))
            except MagentoError:
                preceding = None
        try:
            doc = build(kind, raw, order, self.settings, buyer_reference, preceding)
        except MappingError as exc:
            raise ServiceError(str(exc)) from None
        if kind == "credit_memo" and not doc.preceding_invoice:
            doc.warnings.append("No original invoice linked in Magento; BillingReference is missing.")
        return doc, raw

    @staticmethod
    def render(doc: Document, syntax: str) -> bytes:
        return ubl.render(doc) if _syntax(syntax) == "ubl" else cii.render(doc)

    def preview(self, kind: str, ident: str, syntax: str, buyer_reference: str | None) -> dict[str, Any]:
        doc, _ = self.document(kind, ident, buyer_reference)
        xml = self.render(doc, syntax)
        result = doc.summary()
        result["syntax"] = _syntax(syntax)
        result["size_bytes"] = len(xml)
        result["validation"] = kosit.validate(xml, self.settings.kosit_home)
        result["written"] = False
        return result

    def create(
        self,
        kind: str,
        ident: str,
        syntax: str,
        buyer_reference: str | None,
        overwrite: bool = False,
        comment: bool = False,
    ) -> dict[str, Any]:
        out = self.settings.output_dir
        if not self._output_writable():
            raise ServiceError("OUTPUT_DIR is not set or not writable.")
        doc, raw = self.document(kind, ident, buyer_reference)
        syntax = _syntax(syntax)
        xml = self.render(doc, syntax)
        validation = kosit.validate(xml, self.settings.kosit_home)
        if validation["status"] == "rejected":
            result = doc.summary()
            result.update({"syntax": syntax, "written": False, "validation": validation})
            result["warnings"].append("KoSIT rejected the document; no file was written.")
            return result
        label = "invoice" if doc.kind == "invoice" else "creditnote"
        safe_number = re.sub(r"[^A-Za-z0-9_\-]", "_", doc.number)
        name = f"xrechnung-{label}-{safe_number}.{syntax}.xml"
        target = out / name  # type: ignore[operator]
        if target.exists() and not overwrite:
            raise ServiceError(f"{name} already exists. Set overwrite=true to replace it.")
        tmp = target.with_suffix(".tmp")
        tmp.write_bytes(xml)
        tmp.replace(target)
        digest = hashlib.sha256(xml).hexdigest()
        result = doc.summary()
        result.update(
            {
                "syntax": syntax,
                "written": True,
                "file": name,
                "sha256": digest,
                "size_bytes": len(xml),
                "validation": validation,
            }
        )
        if comment:
            result["comment"] = self.comment(
                doc.kind, doc.number, f"XRechnung {syntax.upper()} erstellt: {name} (SHA-256 {digest[:16]})"
            )
        return result

    def create_period(
        self, kind: str, date_from: str, date_to: str, syntax: str, limit: int, overwrite: bool
    ) -> dict[str, Any]:
        if not 1 <= limit <= 50:
            raise ServiceError("Use limit 1-50.")
        if not date_from or not date_to:
            raise ServiceError("Give date_from and date_to, e.g. 2026-12-01 and 2026-12-31.")
        listing = self.list_documents(kind, date_from, date_to, 1, limit)
        results = []
        for item in listing["items"]:
            if item["state"] == "canceled":
                results.append({"number": item["number"], "skipped": "canceled"})
                continue
            try:
                created = self.create(kind, item["number"], syntax, None, overwrite)
                results.append(
                    {
                        "number": item["number"],
                        "written": created["written"],
                        "file": created.get("file"),
                        "validation": created["validation"]["status"],
                        "warnings": created["warnings"],
                    }
                )
            except (ServiceError, MagentoError) as exc:
                results.append({"number": item["number"], "error": str(exc)})
        return {
            "document": _kind(kind),
            "found": listing["total_count"],
            "processed": len(results),
            "more_available": listing["total_count"] > len(results),
            "results": results,
        }

    # ------------------------------------------------------------- validate

    def validate_file(self, name: str) -> dict[str, Any]:
        out = self.settings.output_dir
        if not out or not out.is_dir():
            raise ServiceError("OUTPUT_DIR is not set.")
        if not SAFE_NAME.match(name or ""):
            raise ServiceError(
                "Give a plain file name from OUTPUT_DIR, e.g. xrechnung-invoice-000000012.ubl.xml."
            )
        path = out / name
        if path.is_symlink() or not path.is_file():
            raise ServiceError("File not found in OUTPUT_DIR.")
        if path.stat().st_size > 10 * 1024**2:
            raise ServiceError("File larger than 10 MB.")
        return {"file": name, "validation": kosit.validate(path.read_bytes(), self.settings.kosit_home)}

    # -------------------------------------------------------------- comment

    def comment(self, kind: str, ident: str, text: str) -> dict[str, Any]:
        if not self.settings.allow_comments:
            raise ServiceError("Comments are disabled. Set MAGENTO_ALLOW_COMMENTS=true to allow them.")
        kind = _kind(kind)
        text = clean(text, 500)
        if not text:
            raise ServiceError("The comment is empty.")
        raw = self.magento.document(kind, ident)
        self.magento.add_comment(kind, int(raw["entity_id"]), text)
        return {"document": kind, "number": clean(raw.get("increment_id"), 50), "comment_added": True}
