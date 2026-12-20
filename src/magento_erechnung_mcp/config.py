"""Configuration from environment variables. Nothing is read from files or the shop."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path


class ConfigError(ValueError):
    """Message is safe to show to the user."""


def _bool(raw: str | None, default: bool = False) -> bool:
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "ja"}


def _int(name: str, raw: str | None, default: int, low: int, high: int) -> int:
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number.") from None
    if not low <= value <= high:
        raise ConfigError(f"{name} must be between {low} and {high}.")
    return value


@dataclass(frozen=True)
class Seller:
    name: str
    street: str
    postcode: str
    city: str
    country: str
    email: str
    contact_name: str
    phone: str
    vat_id: str = ""
    tax_number: str = ""
    iban: str = ""
    bic: str = ""
    legal_info: str = ""

    def missing(self) -> list[str]:
        """Fields XRechnung needs that are not configured, as env variable names."""
        required = {
            "SELLER_NAME": self.name,
            "SELLER_STREET": self.street,
            "SELLER_POSTCODE": self.postcode,
            "SELLER_CITY": self.city,
            "SELLER_COUNTRY": self.country,
            "SELLER_EMAIL": self.email,
            "SELLER_CONTACT_NAME": self.contact_name,
            "SELLER_PHONE": self.phone,
        }
        result = [k for k, v in required.items() if not v]
        if not self.vat_id and not self.tax_number:
            result.append("SELLER_VAT_ID or SELLER_TAX_NUMBER")
        return result


@dataclass(frozen=True)
class Settings:
    base_url: str
    token: str
    seller: Seller
    store_code: str = "default"
    verify_tls: bool = True
    timeout: float = 30.0
    allow_comments: bool = False
    output_dir: Path | None = None
    payment_terms_days: int = 14
    buyer_reference_field: str = ""
    unit_code: str = "H87"
    kosit_home: str = ""

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        e = dict(os.environ if env is None else env)

        base_url = (e.get("MAGENTO_BASE_URL") or "").strip().rstrip("/")
        if not re.match(r"^https?://[^\s/]+", base_url):
            raise ConfigError(
                "MAGENTO_BASE_URL is missing or not an http(s) URL, e.g. https://shop.example.com"
            )
        token = (e.get("MAGENTO_TOKEN") or "").strip()
        if not token:
            raise ConfigError("MAGENTO_TOKEN is missing (access token of a Magento integration).")
        store_code = (e.get("MAGENTO_STORE_CODE") or "default").strip()
        if not re.fullmatch(r"[a-z0-9_]{1,32}", store_code):
            raise ConfigError("MAGENTO_STORE_CODE may only contain a-z, 0-9 and underscore.")

        out_raw = (e.get("OUTPUT_DIR") or "").strip()
        output_dir = None
        if out_raw:
            output_dir = Path(out_raw)
            if not output_dir.is_absolute():
                raise ConfigError("OUTPUT_DIR must be an absolute path.")

        country = (e.get("SELLER_COUNTRY") or "DE").strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", country):
            raise ConfigError("SELLER_COUNTRY must be a two-letter ISO code such as DE.")
        unit_code = (e.get("UNIT_CODE") or "H87").strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{2,3}", unit_code):
            raise ConfigError("UNIT_CODE must be a UN/ECE Recommendation 20 code such as H87 or C62.")
        reference_field = (e.get("BUYER_REFERENCE_FIELD") or "").strip()
        if reference_field and not re.fullmatch(r"[A-Za-z0-9_]{1,64}", reference_field):
            raise ConfigError("BUYER_REFERENCE_FIELD must be a plain attribute code.")

        seller = Seller(
            name=(e.get("SELLER_NAME") or "").strip(),
            street=(e.get("SELLER_STREET") or "").strip(),
            postcode=(e.get("SELLER_POSTCODE") or "").strip(),
            city=(e.get("SELLER_CITY") or "").strip(),
            country=country,
            email=(e.get("SELLER_EMAIL") or "").strip(),
            contact_name=(e.get("SELLER_CONTACT_NAME") or "").strip(),
            phone=(e.get("SELLER_PHONE") or "").strip(),
            vat_id=(e.get("SELLER_VAT_ID") or "").replace(" ", "").upper(),
            tax_number=(e.get("SELLER_TAX_NUMBER") or "").strip(),
            iban=(e.get("SELLER_IBAN") or "").replace(" ", "").upper(),
            bic=(e.get("SELLER_BIC") or "").replace(" ", "").upper(),
            legal_info=(e.get("SELLER_LEGAL_INFO") or "").strip(),
        )
        return cls(
            base_url=base_url,
            token=token,
            seller=seller,
            store_code=store_code,
            verify_tls=_bool(e.get("MAGENTO_VERIFY_TLS"), default=True),
            timeout=float(_int("MAGENTO_TIMEOUT", e.get("MAGENTO_TIMEOUT"), 30, 5, 300)),
            allow_comments=_bool(e.get("MAGENTO_ALLOW_COMMENTS")),
            output_dir=output_dir,
            payment_terms_days=_int("PAYMENT_TERMS_DAYS", e.get("PAYMENT_TERMS_DAYS"), 14, 0, 365),
            buyer_reference_field=reference_field,
            unit_code=unit_code,
            kosit_home=(e.get("KOSIT_HOME") or "").strip(),
        )
