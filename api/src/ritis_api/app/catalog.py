"""What booking each format costs in each language, how it reads at the provider, and which
offer is in force.

Read from shared/catalog.json: the same file the site is built from.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ritis_api.domain.booking import BookingFormat, Language
from ritis_api.domain.money import Currency, Money

_Prices = dict[Currency, Annotated[int, Field(gt=0)]]


class _Format(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # A format is booked either at its own price or as the format it starts with.
    price_minor: _Prices | None = None
    starts_with: BookingFormat | None = None
    # What the customer sees at the payment provider, in each language of the site.
    description: dict[Language, Annotated[str, Field(min_length=1, max_length=200)]]
    # The full price of a package, which the site shows; the booking does not charge it.
    from_minor: _Prices | None = None
    per: Literal["month"] | None = None

    @model_validator(mode="after")
    def _priced_one_way(self) -> Self:
        if (self.price_minor is None) == (self.starts_with is None):
            raise ValueError("a format has either a price of its own or a format it starts with")
        return self

    @model_validator(mode="after")
    def _described_in_every_language(self) -> Self:
        missing = set(Language) - set(self.description)
        if missing:
            raise ValueError(f"no description in {sorted(missing)}")
        return self


class _CatalogFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # What each language of the site sells in: its pages show their prices in it, and a booking
    # made in it is charged in it.
    currency: dict[Language, Currency]
    # The prices are part of the offer: a new price is a new revision of it.
    offer_revision: date
    formats: dict[BookingFormat, _Format]

    @model_validator(mode="after")
    def _a_currency_for_every_language(self) -> Self:
        missing = set(Language) - set(self.currency)
        if missing:
            raise ValueError(f"no currency for {sorted(missing)}")
        return self

    @model_validator(mode="after")
    def _priced_in_each_currency_sold_in(self) -> Self:
        sold_in = set(self.currency.values())
        for name, entry in self.formats.items():
            for prices in (entry.price_minor, entry.from_minor):
                # Exactly: a price in a currency no language sells in is never shown or charged.
                if prices is not None and set(prices) != sold_in:
                    raise ValueError(f"{name} is not priced in exactly {sorted(sold_in)}")
        return self

    @model_validator(mode="after")
    def _every_format_bookable(self) -> Self:
        missing = set(BookingFormat) - set(self.formats)
        if missing:
            raise ValueError(f"no catalog entry for {sorted(missing)}")
        for name, entry in self.formats.items():
            if (
                entry.starts_with is not None
                and self.formats[entry.starts_with].price_minor is None
            ):
                raise ValueError(f"{name} starts with {entry.starts_with}, which has no price")
        return self


@dataclass(frozen=True, slots=True)
class Offer:
    prices: Mapping[Language, Money]  # charged when the format is booked in that language
    descriptions: Mapping[Language, str]  # what the customer sees at the payment provider

    def price(self, language: Language) -> Money:
        return self.prices[language]

    def description(self, language: Language) -> str:
        return self.descriptions[language]


@dataclass(frozen=True, slots=True)
class Catalog:
    offers: Mapping[BookingFormat, Offer]
    offer_revision: date

    def offer(self, booking_format: BookingFormat) -> Offer:
        return self.offers[booking_format]


def load_catalog(path: Path) -> Catalog:
    parsed = _CatalogFile.model_validate_json(path.read_bytes())
    own = {fmt: e.price_minor for fmt, e in parsed.formats.items() if e.price_minor is not None}

    def prices(entry: _Format, booking_format: BookingFormat) -> dict[Language, Money]:
        minor = own[entry.starts_with or booking_format]
        return {
            lang: Money(minor[currency], currency) for lang, currency in parsed.currency.items()
        }

    return Catalog(
        {
            fmt: Offer(prices(entry, fmt), entry.description)
            for fmt, entry in parsed.formats.items()
        },
        parsed.offer_revision,
    )
