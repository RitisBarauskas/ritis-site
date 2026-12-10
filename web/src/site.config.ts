// Prices live in shared/catalog.json, the same file the API charges by; they are not final.
import catalog from '../../shared/catalog.json';
import type { Locale } from './i18n/locales';

const NBSP = String.fromCharCode(0xa0); // non-breaking space

type BookingFormat = 'start' | 'launch' | 'foundation' | 'subscription' | 'teardown';
export type PaidFormat = Exclude<BookingFormat, 'teardown'>;

type Minor = Record<string, number>; // by currency
type CatalogFormat = { price_minor?: Minor; starts_with?: string; from_minor?: Minor; per?: string };
const formats: Record<PaidFormat, CatalogFormat> = catalog.formats;

/** How a language writes a price: where the sign goes, "from", "a month", thousands separator. */
interface MoneyStyle {
  amount: (whole: string, sign: string) => string;
  from: (price: string) => string;
  month: string;
  group: string;
}

const MONEY: Record<Locale, MoneyStyle> = {
  ru: { amount: (n, sign) => `${n}${NBSP}${sign}`, from: (p) => `от ${p}`, month: '/мес', group: NBSP },
  ka: { amount: (n, sign) => `${n}${NBSP}${sign}`, from: (p) => `${p}-დან`, month: `${NBSP}თვეში`, group: NBSP },
  en: { amount: (n, sign) => `${sign}${n}`, from: (p) => `from ${p}`, month: '/month', group: ',' },
};

const SIGNS: Record<string, string> = { EUR: '€', GEL: '₾', RUB: '₽' };

/** The language's own currency first, then those the customer may pick instead at payment. */
export function currenciesOf(locale: Locale): string[] {
  const also: Partial<Record<Locale, string[]>> = catalog.also_sold_in;
  return [catalog.currency[locale], ...(also[locale] ?? [])];
}

/**
 * Lari go by bank transfer to the owner's account, not through the card provider: the booking
 * asks for no email and its page shows where to transfer (api/README.md, «Paid by bank transfer»).
 */
export const paidByTransfer = (locale: Locale): boolean =>
  (catalog.paid_by_transfer as string[]).includes(catalog.currency[locale]);

/**
 * A price in `currency`: by default the language's own, the one the offers show; a booking may be
 * charged in another the language also sells in (roubles on the Russian pages).
 *
 * A price offered in Georgia is stated in lari (Organic Law on the National Bank of Georgia,
 * art. 34(2¹)); a service to a citizen of another country may be priced in a foreign currency
 * when it is offered only in a foreign language (Order of the President of the National Bank
 * No. 93/04, point 8). So Georgian sells in lari, Russian and English in euros, and the offer
 * (6.1) says the euro prices are for customers who are not citizens of Georgia.
 */
function money(locale: Locale, prices: Minor | undefined, what: string, currency = catalog.currency[locale]): string {
  const amountMinor = prices?.[currency];
  if (!amountMinor || amountMinor % 100 !== 0 || !SIGNS[currency]) {
    throw new Error(`catalog: ${what} has no whole price in ${currency}`);
  }
  return formatMoney(locale, amountMinor, currency);
}

/** An amount as the language writes it: whole units, or with two decimals where it has a fraction. */
export function formatMoney(locale: Locale, amountMinor: number, currency: string): string {
  const style = MONEY[locale];
  const units = amountMinor / 100;
  const whole = Number.isInteger(units) ? String(units) : units.toFixed(2);
  return style.amount(whole.replace(/\B(?=(\d{3})+(?!\d))/g, style.group), SIGNS[currency] ?? currency);
}

/** What booking a format charges: its own price, or the price of the format it starts with. */
function bookedAt(locale: Locale, format: PaidFormat, currency?: string): string {
  const own = formats[format];
  const priced = own.starts_with ? formats[own.starts_with as PaidFormat] : own;
  return money(locale, priced?.price_minor, `${format} booking`, currency);
}

function from(locale: Locale, format: PaidFormat): string {
  const { from_minor: amount, per } = formats[format];
  if (per && per !== 'month') throw new Error(`catalog: ${format} is priced per ${per}, which the site cannot show`);
  return MONEY[locale].from(money(locale, amount, `${format} package`)) + (per ? MONEY[locale].month : '');
}

export type Prices = Record<PaidFormat, string>;

/** Prices as the offers show them. */
export const pricesIn = (locale: Locale): Prices => ({
  start: bookedAt(locale, 'start'),
  launch: bookedAt(locale, 'launch'),
  foundation: from(locale, 'foundation'),
  subscription: from(locale, 'subscription'),
});

/** What the booking dialog charges now for each paid format, in the language's own currency or another it takes. */
export const bookingPricesIn = (locale: Locale, currency?: string): Prices => ({
  start: bookedAt(locale, 'start', currency),
  launch: bookedAt(locale, 'launch', currency),
  foundation: bookedAt(locale, 'foundation', currency),
  subscription: bookedAt(locale, 'subscription', currency),
});

const MONTHS: Record<Locale, string[]> = {
  ru: ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'],
  ka: ['იანვარი', 'თებერვალი', 'მარტი', 'აპრილი', 'მაისი', 'ივნისი', 'ივლისი', 'აგვისტო', 'სექტემბერი', 'ოქტომბერი', 'ნოემბერი', 'დეკემბერი'],
  en: ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'],
};

/** A date as the legal pages write it. */
export function legalDate(locale: Locale, iso: string): string {
  const [year, month, day] = iso.split('-').map(Number);
  const name = MONTHS[locale][month - 1];
  if (locale === 'ru') return `${day} ${name} ${year} года`;
  if (locale === 'ka') return `${year} წლის ${day} ${name}`;
  return `${day} ${name} ${year}`;
}

/** The offer in force, from the catalog the API stamps on every booking; the refund terms share it. */
export const offerRevision = catalog.offer_revision;

export const links = {
  github: 'https://github.com/RitisBarauskas',
  linkedin: 'https://www.linkedin.com/in/ritis-barauskas/',
  youtube: 'https://www.youtube.com/@ritisdoit',
  telegram: 'https://t.me/ritisdoit',
  email: 'hello@ritis.dev',
} as const;

/** The party to the offer; its name in each language is in the content of that language. */
export const merchant = {
  nameLatin: 'Individual Entrepreneur Ritis Barauskas',
  registryId: '304748094',
} as const;

/** Where a booking in lari is paid: the owner's account at TBC. */
export const transferAccount = {
  holder: 'P/E RITIS BARAUSKAS',
  iban: 'GE63TB7528545064300126',
  bank: 'TBC Bank',
  swift: 'TBCBGE22',
} as const;
