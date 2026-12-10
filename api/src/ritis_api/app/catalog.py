"""What booking each format costs in each language and currency, and which offer is in force.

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
    # The full price of a package, which the site shows; the booking does not charge it.
    from_minor: _Prices | None = None
    per: Literal["month"] | None = None

    @model_validator(mode="after")
    def _priced_one_way(self) -> Self:
        if (self.price_minor is None) == (self.starts_with is None):
            raise ValueError("a format has either a price of its own or a format it starts with")
        return self


class _CatalogFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # What each language of the site sells in: its pages show their prices in it, and a booking
    # made in it is charged in it unless the customer picks one of also_sold_in.
    currency: dict[Language, Currency]
    # Currencies a language also takes at payment, its pages showing none of them: on Russian
    # pages priced in euros, a card issued in Russia pays in roubles.
    also_sold_in: dict[Language, list[Currency]] = Field(default_factory=dict)
    # Currencies paid by bank transfer to the owner's account, not at the card provider's
    # checkout: such a booking asks for no email, and its page shows the account to pay to.
    paid_by_transfer: frozenset[Currency] = frozenset()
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
    def _each_currency_once(self) -> Self:
        for language, extra in self.also_sold_in.items():
            if len(set(extra)) != len(extra) or self.currency.get(language) in extra:
                raise ValueError(f"{language} names a currency twice")
        return self

    @property
    def _sold_in(self) -> set[Currency]:
        return set(self.currency.values()).union(*self.also_sold_in.values())

    @model_validator(mode="after")
    def _paid_by_transfer_when_sold(self) -> Self:
        unsold = sorted(self.paid_by_transfer - self._sold_in)
        if unsold:
            raise ValueError(f"no language sells in {unsold}, yet it is paid by transfer")
        return self

    @model_validator(mode="after")
    def _one_way_to_pay_per_language(self) -> Self:
        # The site builds a language's booking form for one way: an email field for a card, the
        # account for a transfer.
        for language, own in self.currency.items():
            ways = {c in self.paid_by_transfer for c in [own, *self.also_sold_in.get(language, [])]}
            if len(ways) > 1:
                raise ValueError(f"{language} sells both by card and by transfer")
        return self

    @model_validator(mode="after")
    def _priced_in_each_currency_sold_in(self) -> Self:
        sold_in = self._sold_in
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


class CurrencyNotSoldError(ValueError):
    """The language does not sell in that currency."""


@dataclass(frozen=True, slots=True)
class Prices:
    """What a format costs in one language: in the currency of its pages, and in each other
    currency the customer may pick instead."""

    own: Money
    also: tuple[Money, ...] = ()

    def __post_init__(self) -> None:
        currencies = [money.currency for money in self.all]
        if len(set(currencies)) != len(currencies):
            raise ValueError(f"a currency priced twice: {currencies}")

    @property
    def all(self) -> tuple[Money, ...]:
        return (self.own, *self.also)


@dataclass(frozen=True, slots=True)
class Offer:
    prices: Mapping[Language, Prices]

    def price(self, language: Language, currency: Currency | None = None) -> Money:
        """The price in `currency`, or in the language's own when None."""
        prices = self.prices[language]
        if currency is None:
            return prices.own
        for money in prices.all:
            if money.currency is currency:
                return money
        raise CurrencyNotSoldError(f"{language} does not sell in {currency}")


@dataclass(frozen=True, slots=True)
class Catalog:
    offers: Mapping[BookingFormat, Offer]
    offer_revision: date
    # The format each one is charged as: itself, or the format it starts with.
    charged_as: Mapping[BookingFormat, BookingFormat]
    # Paid by bank transfer to the owner's account rather than at the provider's checkout.
    paid_by_transfer: frozenset[Currency] = frozenset()

    def offer(self, booking_format: BookingFormat) -> Offer:
        return self.offers[booking_format]

    @property
    def charged_formats(self) -> frozenset[BookingFormat]:
        return frozenset(self.charged_as.values())

    @property
    def currencies(self) -> frozenset[Currency]:
        """Every currency a booking may be charged in."""
        return frozenset(
            money.currency
            for offer in self.offers.values()
            for prices in offer.prices.values()
            for money in prices.all
        )


def load_catalog(path: Path) -> Catalog:
    parsed = _CatalogFile.model_validate_json(path.read_bytes())
    own = {fmt: e.price_minor for fmt, e in parsed.formats.items() if e.price_minor is not None}

    def prices(entry: _Format, booking_format: BookingFormat) -> dict[Language, Prices]:
        minor = own[entry.starts_with or booking_format]
        return {
            language: Prices(
                Money(minor[own_currency], own_currency),
                tuple(Money(minor[c], c) for c in parsed.also_sold_in.get(language, ())),
            )
            for language, own_currency in parsed.currency.items()
        }

    return Catalog(
        {fmt: Offer(prices(entry, fmt)) for fmt, entry in parsed.formats.items()},
        parsed.offer_revision,
        {fmt: entry.starts_with or fmt for fmt, entry in parsed.formats.items()},
        parsed.paid_by_transfer,
    )
