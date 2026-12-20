from __future__ import annotations

import json
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from fake_magento import FakeMagento

from magento_erechnung_mcp.config import ConfigError, Settings
from magento_erechnung_mcp.magento import Magento, MagentoError
from magento_erechnung_mcp.service import Service, ServiceError

KOSIT = os.getenv("KOSIT_HOME", "")
needs_kosit = pytest.mark.skipif(not KOSIT, reason="KOSIT_HOME not set")

ENV = {
    "MAGENTO_BASE_URL": "https://shop.example.com",
    "MAGENTO_TOKEN": "secret-token",
    "SELLER_NAME": "Demo Shop GmbH",
    "SELLER_STREET": "Musterweg 1",
    "SELLER_POSTCODE": "68305",
    "SELLER_CITY": "Mannheim",
    "SELLER_EMAIL": "rechnung@example.com",
    "SELLER_CONTACT_NAME": "Buchhaltung",
    "SELLER_PHONE": "+49 621 000000",
    "SELLER_VAT_ID": "DE999999999",
    "SELLER_IBAN": "DE02120300000000202051",
    "SELLER_LEGAL_INFO": "Amtsgericht Mannheim HRB 000000",
}


def make(tmp_path: Path | None = None, **extra: str) -> tuple[Service, FakeMagento]:
    env = {**ENV, **extra}
    if tmp_path is not None:
        env["OUTPUT_DIR"] = str(tmp_path)
    if KOSIT:
        env["KOSIT_HOME"] = KOSIT
    settings = Settings.from_env(env)
    fake = FakeMagento()
    return Service(settings, Magento(settings, transport=fake.transport())), fake


# ------------------------------------------------------------------ config


def test_config_requires_url_and_token():
    with pytest.raises(ConfigError):
        Settings.from_env({"MAGENTO_TOKEN": "x"})
    with pytest.raises(ConfigError):
        Settings.from_env({"MAGENTO_BASE_URL": "https://shop.example.com"})
    with pytest.raises(ConfigError):
        Settings.from_env({**ENV, "OUTPUT_DIR": "relative/path"})


def test_missing_seller_fields_are_reported():
    settings = Settings.from_env({"MAGENTO_BASE_URL": "https://s.example", "MAGENTO_TOKEN": "t"})
    missing = settings.seller.missing()
    assert "SELLER_NAME" in missing and "SELLER_VAT_ID or SELLER_TAX_NUMBER" in missing


def test_check_setup_reports_shop_and_kosit(tmp_path):
    service, _ = make(tmp_path)
    result = service.check_setup()
    assert result["magento_reachable"] and result["seller_missing"] == []
    assert result["output_dir_writable"] and result["comments_enabled"] is False


def test_wrong_token_gives_clear_message():
    service, fake = make()
    fake.token = "other"
    with pytest.raises(MagentoError, match="401"):
        service.list_documents("invoice", None, None, 1, 20)


# ----------------------------------------------------------------- mapping


def test_invoice_totals_match_magento():
    service, _ = make()
    doc, _ = service.document("invoice", "000000101")
    assert [line.sku for line in doc.lines] == ["TSHIRT-BLUE-M", "BOOK-123", ""]  # child item dropped
    assert doc.lines[0].allowance == Decimal("8.39")
    assert doc.gross_total == Decimal("115.64") == doc.magento_total
    assert {(s.rate, s.tax) for s in doc.subtotals} == {(Decimal("19"), Decimal("15.27")), (7, Decimal("1.31"))}
    assert doc.payment_code == "58" and doc.due_date.isoformat() == "2026-12-29"
    assert doc.warnings == []


def test_paid_invoice_is_prepaid_with_online_payment():
    service, _ = make()
    doc, _ = service.document("invoice", "000000102")
    assert doc.payable == 0 and doc.prepaid == Decimal("30.00")
    assert doc.payment_code == "68" and doc.iban == ""


def test_intra_community_and_export_categories():
    service, _ = make()
    eu, _ = service.document("invoice", "000000103")
    assert {line.category for line in eu.lines} == {"K"}
    assert eu.subtotals[0].exemption_code == "VATEX-EU-IC"
    export, _ = service.document("invoice", "000000104")
    assert {line.category for line in export.lines} == {"G"}
    service_eu, _ = service.document("invoice", "000000106")  # licence, no shipping address
    assert {line.category for line in service_eu.lines} == {"AE"}
    assert service_eu.subtotals[0].exemption_code == "VATEX-EU-AE"


def test_credit_memo_references_invoice_and_splits_fee():
    service, _ = make()
    doc, _ = service.document("credit_memo", "000000201")
    assert doc.type_code == "381" and doc.preceding_invoice == "000000101"
    assert doc.gross_total == Decimal("45.73") == doc.magento_total
    fee = doc.lines[-1]
    assert fee.quantity == -1 and fee.price == Decimal("4.20")
    assert any("gross amount" in w for w in doc.warnings)


def test_canceled_invoice_is_refused():
    service, _ = make()
    with pytest.raises(ServiceError, match="canceled"):
        service.document("invoice", "000000105")


def test_unknown_number_and_bad_input():
    service, _ = make()
    with pytest.raises(MagentoError, match="No invoice"):
        service.document("invoice", "999")
    with pytest.raises(MagentoError):
        service.document("invoice", "../orders/42")
    with pytest.raises(ServiceError):
        service.document("order", "000000101")


def test_buyer_reference_override_and_html_is_escaped():
    service, _ = make()
    doc, _ = service.document("invoice", "000000102", "04011000-1234512345-06")
    assert doc.buyer_reference == "04011000-1234512345-06"
    xml = service.render(doc, "ubl").decode()
    assert "&lt;script&gt;" in xml and "<script>" not in xml


def test_listing_filters_by_date():
    service, _ = make()
    result = service.list_documents("invoice", "2026-12-17", "2026-12-18", 1, 20)
    assert [i["number"] for i in result["items"]] == ["000000105", "000000104", "000000103"]
    assert result["items"][0]["state"] == "canceled"
    with pytest.raises(MagentoError):
        service.list_documents("invoice", "17.12.2026", None, 1, 20)


# ----------------------------------------------------------- files, KoSIT


@needs_kosit
@pytest.mark.parametrize(
    ("kind", "number"),
    [
        ("invoice", "000000101"),
        ("invoice", "000000102"),
        ("invoice", "000000103"),
        ("invoice", "000000104"),
        ("invoice", "000000106"),
        ("credit_memo", "000000201"),
    ],
)
@pytest.mark.parametrize("syntax", ["ubl", "cii"])
def test_kosit_accepts_all_documents(kind, number, syntax):
    service, _ = make()
    result = service.preview(kind, number, syntax, None)
    assert result["validation"]["status"] == "accepted", result["validation"]["messages"]


def test_create_writes_file_and_refuses_overwrite(tmp_path):
    service, _ = make(tmp_path)
    result = service.create("invoice", "000000101", "cii", None)
    assert result["written"] and (tmp_path / result["file"]).is_file()
    assert result["file"] == "xrechnung-invoice-000000101.cii.xml"
    with pytest.raises(ServiceError, match="exists"):
        service.create("invoice", "000000101", "cii", None)
    assert service.create("invoice", "000000101", "cii", None, overwrite=True)["written"]


def test_create_period_skips_canceled(tmp_path):
    service, _ = make(tmp_path)
    result = service.create_period("invoice", "2026-12-01", "2026-12-31", "ubl", 50, False)
    states = {r["number"]: r for r in result["results"]}
    assert states["000000105"]["skipped"] == "canceled"
    assert sum(1 for r in result["results"] if r.get("written")) == 5


def test_validate_file_rejects_paths(tmp_path):
    service, _ = make(tmp_path)
    for bad in ("../etc/passwd.xml", "/etc/hosts", "a/b.xml", "x.txt"):
        with pytest.raises(ServiceError):
            service.validate_file(bad)


def test_comments_disabled_by_default_and_internal_when_enabled(tmp_path):
    service, fake = make(tmp_path)
    with pytest.raises(ServiceError, match="disabled"):
        service.comment("invoice", "000000101", "Test")
    service, fake = make(tmp_path, MAGENTO_ALLOW_COMMENTS="true")
    service.create("invoice", "000000101", "ubl", None, comment=True)
    path, body = fake.comments[0]
    assert path == "invoices/comments"
    assert body["entity"]["parent_id"] == 1001 and body["entity"]["is_visible_on_front"] == 0
    service.comment("credit_memo", "000000201", "Gutschrift als XRechnung versendet")
    assert fake.comments[1][0] == "creditmemo/2001/comments"


# ----------------------------------------------------------------- stdio


def test_stdio_lists_tools_without_comment_tool():
    env = {**os.environ, **ENV}
    env.pop("MAGENTO_ALLOW_COMMENTS", None)
    proc = subprocess.Popen(
        [sys.executable, "-m", "magento_erechnung_mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )

    def send(msg):
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    try:
        send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "t", "version": "1"},
                },
            }
        )
        init = json.loads(proc.stdout.readline())
        assert init["result"]["serverInfo"]["name"] == "Magento XRechnung"
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = {t["name"] for t in json.loads(proc.stdout.readline())["result"]["tools"]}
        assert {"check_setup", "preview_xrechnung", "create_xrechnung", "list_invoices"} <= tools
        assert "add_magento_comment" not in tools
    finally:
        proc.stdin.close()
        proc.wait(timeout=10)
