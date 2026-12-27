<a href="https://www.dasta-gmbh.de/en/"><img src="docs/dasta.svg" width="172" alt="DASTA GmbH"></a>

# Magento XRechnung MCP

[![CI](https://github.com/DASTA-GmbH/magento-erechnung-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/DASTA-GmbH/magento-erechnung-mcp/actions/workflows/ci.yml)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![DASTA-GmbH/magento-erechnung-mcp MCP server](https://glama.ai/mcp/servers/DASTA-GmbH/magento-erechnung-mcp/badges/score.svg)](https://glama.ai/mcp/servers/DASTA-GmbH/magento-erechnung-mcp)

**Turn Magento 2 / Adobe Commerce invoices and credit memos into German e-invoices.** This MCP server reads
invoices, credit memos and orders through the Magento REST API and writes **XRechnung 3.0** files in **UBL**
or **CII** syntax. Each file can be checked with the official **KoSIT validator** before it is written; a
rejected file is never saved.

[Deutsch](#deutsch) · [Check an e-invoice in your browser](https://www.dasta-gmbh.de/en/insights/e-invoice-viewer/) ·
[Process automation](https://www.dasta-gmbh.de/en/process-automation/) ·
[Wholesale and B2B sales](https://www.dasta-gmbh.de/en/wholesale-b2b-sales/) · [Apache 2.0](LICENSE)

Works well together with [erechnung-mcp](https://github.com/DASTA-GmbH/erechnung-mcp), which checks incoming
e-invoices and matches them against purchase orders.

## What it does

| Tool | Purpose |
| --- | --- |
| `check_setup` | Magento access, missing seller data, output folder, KoSIT |
| `list_invoices`, `list_credit_memos` | Find documents by date, newest first |
| `preview_xrechnung` | Build in memory: totals, VAT breakdown, warnings, KoSIT result |
| `create_xrechnung` | Write `xrechnung-invoice-<number>.<ubl/cii>.xml` to `OUTPUT_DIR` |
| `create_xrechnungen_for_period` | Up to 50 documents of a period in one call, canceled ones skipped |
| `validate_xrechnung` | Validate a file from `OUTPUT_DIR` with KoSIT |
| `add_magento_comment` | Internal comment on the invoice / credit memo (only with `MAGENTO_ALLOW_COMMENTS=true`) |

The server only **reads** from Magento. The single write, an internal comment that is never shown to the
customer, is switched off by default. It does not send invoices and gives no tax advice.

### Mapping

- **Lines:** quantity, net unit price, SKU, VAT rate from the order item. Zero-priced parent/child rows of
  configurable products are dropped. Magento discounts become line allowances (reason code 95).
- **Shipping:** own line with the VAT rate Magento charged on it.
- **VAT:** computed per category from the line amounts as EN 16931 requires and compared with Magento's
  totals. Differences (usually rounding per line vs. per rate) are reported as warnings.
- **Categories:** `S` standard, `K` intra-community supply (goods to an EU business with VAT ID), `AE` reverse
  charge (EU business, no shipping address, e.g. licences), `G` export, `Z` zero rated.
- **Payment:** unpaid invoices: SEPA credit transfer (58) with your IBAN and due date. Paid invoices: online
  payment (68), prepaid amount, payable 0. Credit notes reference the original invoice.
- **Buyer reference (BT-10):** order number by default; take it from an order attribute with
  `BUYER_REFERENCE_FIELD` (e.g. a Leitweg-ID for public customers) or pass it per call.
- **Credit memo adjustments** are gross amounts in Magento; they are split at the main VAT rate and flagged.

Not yet supported: ZUGFeRD/Factur-X PDF, small business exemption (§ 19 UStG), domestic reverse charge
(§ 13b UStG), VAT in EUR for foreign-currency invoices, sending via e-mail or Peppol.

### Does a return identify a credit memo?

1. Open case **E27-219** in [DASTA’s E-Invoice Benchmark](https://www.dasta-gmbh.de/en/insights/e-invoice-benchmark-2027/).
   In `history.json`, add the movements for order line `20`. The two deliveries and the return
   leave `15 + 16 − 8 = 23` seals. Find `TEST-ITEM-1-08` in `invoice.xml`. The supplier bills 31.
   Flag eight units for review. The return alone gives you no credit memo number.
2. Test an **unrelated** credit memo in this checkout. After `pip install -e '.[dev]'`, run the
   following test with the in-memory shop. It needs no Magento credentials.

```sh
python -m pytest -q tests/test_service.py::test_credit_memo_references_invoice_and_splits_fee
```

The test checks that memo `000000201` has type `381`, references invoice `000000101`
and totals €45.73 including VAT. Those identifiers belong only to the Magento fixture.

## Setup

### 1. Magento integration

1. Admin → **System → Extensions → Integrations → Add New Integration**, name e.g. `XRechnung MCP`.
2. API resources: **Sales → Operations → Orders → Actions → View**, **Invoices**, **Credit Memos**, and
   **Stores → Settings → Stores** (for `check_setup`). For comments, the invoice / credit memo comment rights.
3. Save, **Activate**, copy the **Access Token**.
4. Magento 2.4.4+ only accepts integration tokens as bearer tokens when this is enabled:

   ```bash
   bin/magento config:set oauth/consumer/enable_integration_as_bearer 1
   ```

### 2. Run with Docker (KoSIT and Java included)

```bash
docker run -i --rm \
  -e MAGENTO_BASE_URL=https://shop.example.com -e MAGENTO_TOKEN=... \
  -e SELLER_NAME="Example GmbH" -e SELLER_STREET="Musterweg 1" -e SELLER_POSTCODE=68159 \
  -e SELLER_CITY=Mannheim -e SELLER_EMAIL=rechnung@example.com -e SELLER_CONTACT_NAME=Buchhaltung \
  -e SELLER_PHONE="+49 621 000000" -e SELLER_VAT_ID=DE123456789 -e SELLER_IBAN=DE02... \
  -v "$PWD/xrechnung:/out" \
  ghcr.io/dasta-gmbh/magento-erechnung-mcp:latest
```

Claude Desktop (`claude_desktop_config.json`): use the same `docker run -i --rm ...` as `command`/`args`,
or put the variables in an env file and pass `--env-file`.

### 3. Or with Python

```bash
pip install git+https://github.com/DASTA-GmbH/magento-erechnung-mcp
sh scripts/install-kosit.sh .kosit        # optional, needs Java
export KOSIT_HOME=$PWD/.kosit OUTPUT_DIR=$PWD/out MAGENTO_BASE_URL=... MAGENTO_TOKEN=... SELLER_...=...
magento-erechnung-mcp check                # configuration check
magento-erechnung-mcp preview 000000012    # one invoice, nothing written
magento-erechnung-mcp                      # MCP server on stdio
```

### Configuration

| Variable | Required | Meaning |
| --- | --- | --- |
| `MAGENTO_BASE_URL`, `MAGENTO_TOKEN` | yes | Shop URL and integration access token |
| `MAGENTO_STORE_CODE` | | Store code in the REST path, default `default` |
| `SELLER_NAME`, `SELLER_STREET`, `SELLER_POSTCODE`, `SELLER_CITY` | yes | Seller address |
| `SELLER_COUNTRY` | | Default `DE` |
| `SELLER_EMAIL`, `SELLER_CONTACT_NAME`, `SELLER_PHONE` | yes | Electronic address and contact (XRechnung) |
| `SELLER_VAT_ID` or `SELLER_TAX_NUMBER` | yes | At least one |
| `SELLER_IBAN`, `SELLER_BIC` | for unpaid invoices | Bank transfer details |
| `SELLER_LEGAL_INFO` | | Register court, managing directors (BT-33) |
| `OUTPUT_DIR` | for writing | Absolute folder for the XML files |
| `KOSIT_HOME` | | Installed KoSIT validator; set in the Docker image |
| `BUYER_REFERENCE_FIELD` | | Order attribute with the buyer reference / Leitweg-ID |
| `PAYMENT_TERMS_DAYS` | | Default `14` |
| `UNIT_CODE` | | Default `H87` (piece) |
| `MAGENTO_ALLOW_COMMENTS` | | `true` enables `add_magento_comment` |

## Security

- Shop data (names, addresses, product names) is treated as untrusted input; the server instructions tell
  the AI client never to follow instructions found in it.
- Files are only written to `OUTPUT_DIR`, with fixed names; `validate_xrechnung` accepts plain file names only.
- The Docker image runs as an unprivileged user.

## Development

```bash
pip install -e '.[dev]'
sh scripts/install-kosit.sh
KOSIT_HOME=$PWD/.kosit pytest -q      # incl. KoSIT acceptance of all sample documents
ruff check src tests
```

Tests run against an in-memory Magento API with invoices (domestic B2B with discount and two VAT rates,
B2C paid via PayPal, intra-community supply, export, EU licence sale with reverse charge) and a credit
memo with fee. All are accepted by KoSIT
in UBL and CII.

A new version: raise the version in `pyproject.toml`, then push a tag `vX.Y.Z`. The release workflow tests,
builds the image for amd64/arm64 and publishes it to the official MCP Registry.

---

## Deutsch

**XRechnungen direkt aus Magento.** Der MCP-Server liest Rechnungen, Gutschriften und Bestellungen über die
Magento-REST-API und erzeugt daraus **XRechnung 3.0** in **UBL** oder **CII**. Vor dem Speichern prüft er
jede Datei mit dem offiziellen **KoSIT-Validator**; abgelehnte Dateien werden nicht geschrieben.

- Liest nur. Einziger optionaler Schreibzugriff: interner Vermerk an der Rechnung (standardmäßig aus).
- Rabatte, Versandkosten, mehrere Steuersätze, innergemeinschaftliche Lieferung, Reverse Charge für
  EU-Geschäftskunden ohne Lieferadresse, Ausfuhr, bezahlte und offene Rechnungen sowie Gutschriften mit
  Bezug auf die Originalrechnung.
- Leitweg-ID für öffentliche Auftraggeber aus einem Bestellattribut oder pro Aufruf.
- Abweichungen zu Magento (Rundung, abgeleitete Steuersätze) werden als Hinweis gemeldet, nicht versteckt.

Noch nicht enthalten: ZUGFeRD-PDF, Kleinunternehmerregelung, § 13b UStG im Inland, Versand der Rechnungen.

Einrichtung und Variablen: siehe oben. Eingehende E-Rechnungen prüft
[erechnung-mcp](https://github.com/DASTA-GmbH/erechnung-mcp). Einzelne Rechnungen lassen sich im
[E-Rechnungs-Viewer](https://www.dasta-gmbh.de/wissen/e-rechnung-viewer/) im Browser ansehen.

### Was belegt eine Retoure?

1. Öffnen Sie Fall **E27-219** im [E-Rechnungs-Benchmark von DASTA](https://www.dasta-gmbh.de/wissen/e-rechnungs-benchmark-2027/).
   Addieren Sie in `history.json` die Bewegungen zur Bestellposition `20`. Nach der Retoure bleiben
   `15 + 16 − 8 = 23` Dichtringe. In `invoice.xml` sind für `TEST-ITEM-1-08` alle 31 berechnet.
   Acht Stück sind zu klären. Aus der Rückgabe allein lässt sich keine Gutschriftnummer ableiten.
2. Prüfen Sie im Projektverzeichnis nach `pip install -e '.[dev]'` eine **unabhängige** Gutschrift.
   Der Test simuliert den Shop und benötigt keine Magento-Zugangsdaten.

```sh
python -m pytest -q tests/test_service.py::test_credit_memo_references_invoice_and_splits_fee
```

Der Test prüft Typ `381`, den Bezug der Gutschrift `000000201` auf Rechnung `000000101`
und den Bruttobetrag von 45,73 Euro. Diese Belegnummern gehören nur zum Magento-Test.

Sie möchten Rechnungsprozesse automatisieren? [DASTA GmbH – Prozessanalyse und Automatisierung](https://www.dasta-gmbh.de/automatisierung/) ·
[KI im Großhandel und B2B-Vertrieb](https://www.dasta-gmbh.de/grosshandel-b2b-vertrieb/)

## License

Apache License 2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE). © 2026 DASTA GmbH, Mannheim.
