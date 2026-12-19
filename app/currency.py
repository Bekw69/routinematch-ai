"""Unified currency conversion and formatting (KZT default, USD supported)."""

from __future__ import annotations

from typing import Literal

CurrencyCode = Literal["KZT", "USD"]

# Explicit approximate demo conversion rate (no mandatory external FX API)
DEMO_KZT_PER_USD: float = 500.0
FX_DISCLOSURE_RU: str = (
    "Цены каталога указаны ориентировочно (демо-курс: 1 USD ≈ 500 ₸, "
    "обновлено для прототипа и не является прайсом конкретного магазина)."
)
FX_SHORT_NOTE_RU: str = "ориентир каталога (демо-курс 1 USD ≈ 500 ₸)"
PRICE_SOURCE_USD_RU: str = "ориентир каталога (USD)"


def usd_to_currency(amount_usd: float, currency: CurrencyCode) -> float:
    if currency == "KZT":
        return float(round(amount_usd * DEMO_KZT_PER_USD))
    return round(float(amount_usd), 2)


def currency_to_usd(amount: float, currency: CurrencyCode) -> float:
    if currency == "KZT":
        return round(float(amount) / DEMO_KZT_PER_USD, 2)
    return round(float(amount), 2)


def format_amount_from_usd(amount_usd: float, currency: CurrencyCode) -> str:
    if currency == "KZT":
        kzt = int(round(amount_usd * DEMO_KZT_PER_USD))
        return f"{kzt:,}".replace(",", " ") + " ₸"
    val = round(float(amount_usd), 2)
    return f"${int(val)}" if abs(val - round(val)) < 1e-6 else f"${val:.2f}"


def format_currency_value(amount: float, currency: CurrencyCode) -> str:
    if currency == "KZT":
        kzt = int(round(amount))
        return f"{kzt:,}".replace(",", " ") + " ₸"
    val = round(float(amount), 2)
    return f"${int(val)}" if abs(val - round(val)) < 1e-6 else f"${val:.2f}"


def price_source_label(currency: CurrencyCode) -> str:
    return FX_SHORT_NOTE_RU if currency == "KZT" else PRICE_SOURCE_USD_RU


def count_ru(n: int, forms: tuple[str, str, str] = ("шаг", "шага", "шагов")) -> str:
    last = n % 10
    form = 2 if 11 <= n % 100 <= 14 else 0 if last == 1 else 1 if 2 <= last <= 4 else 2
    return f"{n} {forms[form]}"
