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

const SIGNS: Record<string, string> = { EUR: '€', GEL: '₾' };

/**
 * A price in the currency the catalog sells the language in, the one its bookings are charged in.
 * A price offered in Georgia is stated in lari (Organic Law on the National Bank of Georgia,
 * art. 34(2¹)); a service to a citizen of another country may be priced in a foreign currency
 * when it is offered only in a foreign language (Order of the President of the National Bank
 * No. 93/04, point 8). So Georgian sells in lari, Russian and English in euros, and the offer
 * (6.1) says the euro prices are for customers who are not citizens of Georgia.
 */
function money(locale: Locale, prices: Minor | undefined, what: string): string {
  const currency = catalog.currency[locale];
  const amountMinor = prices?.[currency];
  if (!amountMinor || amountMinor % 100 !== 0 || !SIGNS[currency]) {
    throw new Error(`catalog: ${what} has no whole price in ${currency}`);
  }
  const style = MONEY[locale];
  const whole = String(amountMinor / 100).replace(/\B(?=(\d{3})+(?!\d))/g, style.group);
  return style.amount(whole, SIGNS[currency]);
}

/** What booking a format charges: its own price, or the price of the format it starts with. */
function bookedAt(locale: Locale, format: PaidFormat): string {
  const own = formats[format];
  const priced = own.starts_with ? formats[own.starts_with as PaidFormat] : own;
  return money(locale, priced?.price_minor, `${format} booking`);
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

/** What the booking dialog charges now for each paid format. */
export const bookingPricesIn = (locale: Locale): Prices => ({
  start: bookedAt(locale, 'start'),
  launch: bookedAt(locale, 'launch'),
  foundation: bookedAt(locale, 'foundation'),
  subscription: bookedAt(locale, 'subscription'),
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

export const payments = {
  // Flitt's test merchant: no real money moves. Switched off with the real merchant account.
  testMode: true,
} as const;
