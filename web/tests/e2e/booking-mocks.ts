// The booking API as the browser tests stand it in: answers are mocked per test with page.route.
import type { Page, Route } from '@playwright/test';

export const ID = 'a'.repeat(32);
export const CHECKOUT = 'https://pay.example/checkout';

export function booking(status: string, checkoutUrl: string | null = null, canRetry = false) {
  return {
    id: ID,
    status,
    format: 'start',
    amount_minor: 20000,
    currency: 'EUR',
    payment: 'card',
    transfer_by: null as string | null,
    checkout_url: checkoutUrl,
    can_retry_payment: canRetry,
  };
}

/** When the mocked transfer must arrive by: far ahead, unless a test moves the clock past it. */
export const TRANSFER_BY = '2099-01-15T09:30:00Z';

/** A booking in lari: paid by bank transfer, so it never has a checkout. */
export const byTransfer = (status: string, transferBy = TRANSFER_BY) => ({
  ...booking(status),
  amount_minor: 60000,
  currency: 'GEL',
  payment: 'transfer',
  transfer_by: transferBy,
});

/** Stands in for the provider's checkout page, so a redirect to it can be observed. */
export async function fakeCheckout(page: Page): Promise<void> {
  await page.route('https://pay.example/**', (route) =>
    route.fulfill({ contentType: 'text/html', body: '<title>checkout</title>' }),
  );
}

/** Answers status requests with the given answers in turn, repeating the last one. */
export async function statusSequence(page: Page, answers: Array<(route: Route) => Promise<void>>) {
  let calls = 0;
  await page.route(`**/api/bookings/${ID}`, (route) => {
    const answer = answers[Math.min(calls, answers.length - 1)];
    calls += 1;
    return answer(route);
  });
  return () => calls;
}

/**
 * Whether the page sends a request to `url` within `ms` of real time. Start it before the
 * action: a request the page sends reaches the test only a little later.
 */
export function requested(page: Page, url: string, ms = 2000): Promise<boolean> {
  return page.waitForRequest(url, { timeout: ms }).then(
    () => true,
    () => false,
  );
}

export const asksAgain = (page: Page) => requested(page, `**/api/bookings/${ID}`);

export const answer = (status: string, canRetry = false) => (route: Route) =>
  route.fulfill({ json: booking(status, null, canRetry) });

/**
 * A checkout is open and the customer has not finished it yet. A mark tells the answers
 * apart: the page shows the link, and the test can wait for it before moving the clock.
 */
export const inFlight =
  (mark?: number) =>
  (route: Route): Promise<void> =>
    route.fulfill({ json: booking('awaiting_payment', mark ? `${CHECKOUT}#${mark}` : CHECKOUT) });

/** The payment page's button that pays in `currency`: on Russian pages, euros by a card of a bank outside Russia. */
export const payIn = (page: Page, currency = 'EUR') => page.locator(`#pay-form [data-pay-in][value="${currency}"]`);

/** The payment page, by the link the owner sends once the two have agreed. */
export async function openPayment(page: Page, format = 'start', site = ''): Promise<void> {
  await page.goto(`${site}/pay/?format=${format}`);
}

/** Accepts the offer and asks to start at once: a paid booking needs both. */
export async function agree(page: Page): Promise<void> {
  await page.locator('#consent').check();
  await page.locator('#start-now').check();
}

/** A field of the payment form: the meeting dialog, on every page, asks for some of the same. */
export const payField = (page: Page, label: string) => page.locator('#pay-form').getByLabel(label);

/** The email is for the card provider: a transfer goes without (null). */
export async function fillForm(page: Page, contact = 'test@example.com', email: string | null = 'buyer@example.com'): Promise<void> {
  await payField(page, 'Как вас зовут').fill('Тест');
  await payField(page, 'Почта или Telegram').fill(contact);
  if (email !== null) await payField(page, 'Почта для платёжного сервиса').fill(email);
}

/** The meeting dialog, opened by a button of the main page. */
export async function openMeeting(page: Page, format = 'undecided', site = ''): Promise<void> {
  await page.goto(`${site}/`);
  await page.locator(`main [data-book="${format}"]`).first().click();
  // A click made before the page's scripts ran is answered a little later.
  await page.locator('#book').waitFor();
}

export async function fillMeeting(page: Page): Promise<void> {
  await page.locator('#book').getByLabel('Как вас зовут').fill('Анна');
  await page.locator('#book').getByLabel('Почта или Telegram').fill('@anna');
}
