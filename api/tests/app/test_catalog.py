from __future__ import annotations

import copy
import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from ritis_api.app.catalog import CurrencyNotSoldError, Prices, load_catalog
from ritis_api.domain.booking import BookingFormat, Language
from ritis_api.domain.money import Currency, Money

SHARED_CATALOG = Path(__file__).resolve().parents[3] / "shared" / "catalog.json"


VALID: dict[str, Any] = {
    "currency": {"ru": "EUR", "ka": "GEL", "en": "EUR"},
    "also_sold_in": {"ru": ["RUB"]},
    "offer_revision": "2026-11-27",
    "formats": {
        "start": {"price_minor": {"EUR": 100, "GEL": 300, "RUB": 10000}},
        "launch": {"price_minor": {"EUR": 300, "GEL": 900, "RUB": 30000}},
        "foundation": {
            "starts_with": "start",
            "from_minor": {"EUR": 1000, "GEL": 3000, "RUB": 100000},
        },
        "subscription": {
            "starts_with": "start",
            "from_minor": {"EUR": 500, "GEL": 1500, "RUB": 50000},
            "per": "month",
        },
    },
}


def write(tmp_path: Path, content: dict[str, Any]) -> Path:
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(content), encoding="utf-8")
    return path


def test_reads_the_catalog_the_site_is_built_from() -> None:
    catalog = load_catalog(SHARED_CATALOG)

    euros = {
        BookingFormat.START: Money(20000, Currency.EUR),
        BookingFormat.LAUNCH: Money(50000, Currency.EUR),
        BookingFormat.FOUNDATION: Money(20000, Currency.EUR),
        BookingFormat.SUBSCRIPTION: Money(20000, Currency.EUR),
    }
    lari = {
        BookingFormat.START: Money(60000, Currency.GEL),
        BookingFormat.LAUNCH: Money(150000, Currency.GEL),
        BookingFormat.FOUNDATION: Money(60000, Currency.GEL),
        BookingFormat.SUBSCRIPTION: Money(60000, Currency.GEL),
    }
    prices = {
        lang: {fmt: catalog.offer(fmt).price(lang) for fmt in BookingFormat} for lang in Language
    }
    assert prices == {Language.RU: euros, Language.KA: lari, Language.EN: euros}
    assert catalog.offer_revision == date(2026, 12, 10)
    # Russian pages also take roubles: 20 000 for the start, 50 000 for the launch.
    roubles = {fmt: catalog.offer(fmt).price(Language.RU, Currency.RUB) for fmt in BookingFormat}
    assert roubles[BookingFormat.START] == Money(2_000_000, Currency.RUB)
    assert roubles[BookingFormat.LAUNCH] == Money(5_000_000, Currency.RUB)
    # Lari go by bank transfer to the owner's account; the site reads the same list.
    assert catalog.paid_by_transfer == {Currency.GEL}
    # A package is paid at its first stage: Lava needs a product for each format paid.
    assert catalog.charged_formats == {BookingFormat.START, BookingFormat.LAUNCH}


def test_a_package_is_booked_at_the_price_of_the_format_it_starts_with(tmp_path: Path) -> None:
    catalog = load_catalog(write(tmp_path, VALID))

    assert catalog.offer(BookingFormat.FOUNDATION).price(Language.RU) == Money(100, Currency.EUR)
    assert catalog.offer(BookingFormat.LAUNCH).price(Language.RU) == Money(300, Currency.EUR)
    assert catalog.charged_as[BookingFormat.FOUNDATION] is BookingFormat.START
    assert catalog.charged_as[BookingFormat.LAUNCH] is BookingFormat.LAUNCH


def test_a_booking_is_priced_in_the_currency_of_its_language(tmp_path: Path) -> None:
    catalog = load_catalog(write(tmp_path, VALID))

    start = catalog.offer(BookingFormat.START)
    assert {lang: start.price(lang) for lang in Language} == {
        Language.RU: Money(100, Currency.EUR),
        Language.KA: Money(300, Currency.GEL),
        Language.EN: Money(100, Currency.EUR),
    }


def test_a_language_also_sells_in_the_currencies_it_names(tmp_path: Path) -> None:
    start = load_catalog(write(tmp_path, VALID)).offer(BookingFormat.START)

    assert start.price(Language.RU, Currency.RUB) == Money(10000, Currency.RUB)
    assert start.price(Language.RU, Currency.EUR) == Money(100, Currency.EUR)
    # No currency picked: the language's own, whatever else it also sells in.
    assert start.price(Language.RU) == Money(100, Currency.EUR)
    for language, currency in [(Language.EN, Currency.RUB), (Language.KA, Currency.EUR)]:
        with pytest.raises(CurrencyNotSoldError):
            start.price(language, currency)


def _drop_format(c: dict[str, Any]) -> None:
    del c["formats"]["launch"]


def _unknown_format(c: dict[str, Any]) -> None:
    c["formats"]["teardown"] = {"price_minor": 100}


def _both_prices(c: dict[str, Any]) -> None:
    c["formats"]["foundation"]["price_minor"] = {"EUR": 100, "GEL": 300, "RUB": 10000}


def _no_price(c: dict[str, Any]) -> None:
    del c["formats"]["foundation"]["starts_with"]


def _starts_with_a_package(c: dict[str, Any]) -> None:
    c["formats"]["foundation"]["starts_with"] = "subscription"


def _zero_price(c: dict[str, Any]) -> None:
    c["formats"]["start"]["price_minor"]["EUR"] = 0


def _other_currency(c: dict[str, Any]) -> None:
    c["currency"]["ru"] = "USD"


def _no_currency_for_a_language(c: dict[str, Any]) -> None:
    del c["currency"]["en"]


def _price_missing_a_currency(c: dict[str, Any]) -> None:
    del c["formats"]["launch"]["price_minor"]["GEL"]


def _package_price_missing_a_currency(c: dict[str, Any]) -> None:
    del c["formats"]["subscription"]["from_minor"]["EUR"]


def _price_in_a_currency_not_sold_in(c: dict[str, Any]) -> None:
    c["formats"]["start"]["price_minor"]["USD"] = 100


def _unknown_field(c: dict[str, Any]) -> None:
    c["formats"]["start"]["discount"] = 5


def _old_layout(c: dict[str, Any]) -> None:
    c["call"] = {"amount_minor": 20000}


def _a_description_left_from_the_checkout_of_old(c: dict[str, Any]) -> None:
    c["formats"]["launch"]["description"] = {"ru": "launch"}


def _also_sold_in_its_own_currency(c: dict[str, Any]) -> None:
    c["also_sold_in"]["ru"] = ["EUR"]


def _also_sold_in_one_currency_twice(c: dict[str, Any]) -> None:
    c["also_sold_in"]["ru"] = ["RUB", "RUB"]


def _also_sold_in_without_its_prices(c: dict[str, Any]) -> None:
    del c["formats"]["start"]["price_minor"]["RUB"]


def _also_sold_in_by_an_unknown_language(c: dict[str, Any]) -> None:
    c["also_sold_in"]["de"] = ["RUB"]


def _no_offer_revision(c: dict[str, Any]) -> None:
    del c["offer_revision"]


@pytest.mark.parametrize(
    "breakage",
    [
        _drop_format,
        _unknown_format,
        _both_prices,
        _no_price,
        _starts_with_a_package,
        _zero_price,
        _other_currency,
        _no_currency_for_a_language,
        _price_missing_a_currency,
        _package_price_missing_a_currency,
        _price_in_a_currency_not_sold_in,
        _unknown_field,
        _old_layout,
        _a_description_left_from_the_checkout_of_old,
        _also_sold_in_its_own_currency,
        _also_sold_in_one_currency_twice,
        _also_sold_in_without_its_prices,
        _also_sold_in_by_an_unknown_language,
        _no_offer_revision,
    ],
)
def test_rejects_a_broken_catalog(
    tmp_path: Path, breakage: Callable[[dict[str, Any]], None]
) -> None:
    content = copy.deepcopy(VALID)
    breakage(content)
    with pytest.raises(ValidationError):
        load_catalog(write(tmp_path, content))


def test_names_the_currencies_paid_by_transfer(tmp_path: Path) -> None:
    content = {**VALID, "paid_by_transfer": ["GEL"]}

    assert load_catalog(write(tmp_path, content)).paid_by_transfer == {Currency.GEL}
    # None named: every currency is paid at the card provider's checkout.
    assert load_catalog(write(tmp_path, VALID)).paid_by_transfer == frozenset()


def test_a_currency_paid_by_transfer_is_one_a_language_sells_in(tmp_path: Path) -> None:
    content = {**VALID, "paid_by_transfer": ["USD"]}

    with pytest.raises(ValidationError, match="paid by transfer"):
        load_catalog(write(tmp_path, content))


def test_a_language_sells_by_card_or_by_transfer_not_both(tmp_path: Path) -> None:
    content = {**VALID, "paid_by_transfer": ["RUB"]}

    with pytest.raises(ValidationError, match="both by card and by transfer"):
        load_catalog(write(tmp_path, content))


def test_a_currency_is_priced_once_per_language() -> None:
    euros = Money(20000, Currency.EUR)

    with pytest.raises(ValueError, match="priced twice"):
        Prices(euros, (Money(25000, Currency.EUR),))
