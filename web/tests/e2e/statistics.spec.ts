// What is told of a visit, to whom, and what never is. PostHog itself is out of reach: a test
// reads what the page would have sent. Only visitors of ritis.dev are counted, so these tests
// open that address, answered from the build under test.
import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';
import { gunzipSync } from 'node:zlib';
import type { Page } from '@playwright/test';
import { agree, answer, booking, CHECKOUT, fakeCheckout, fillForm, fillMeeting, ID, openMeeting, openPayment, payIn, statusSequence } from './booking-mocks';
import { expect, test as base } from './fixtures';

const SITE = 'https://ritis.dev';

interface Event {
  event: string;
  properties: Record<string, unknown>;
}

class Counter {
  readonly events: Event[] = [];
  /** Everything sent, as text: for what must be nowhere in it. */
  raw = '';

  take(body: Buffer | null): void {
    if (!body?.length) return;
    const zipped = body[0] === 0x1f && body[1] === 0x8b;
    const sent = (zipped ? gunzipSync(body) : body).toString('utf8');
    this.raw += sent;
    this.events.push(...JSON.parse(sent).batch);
  }

  async listen(page: Page, local: string): Promise<void> {
    await page.context().route('https://*.posthog.com/**', async (route) => {
      this.take(route.request().postDataBuffer());
      await route.fulfill({ json: { status: 1 } });
    });
    await page.context().route(`${SITE}/**`, async (route) => {
      const { pathname, search } = new URL(route.request().url());
      if (pathname.startsWith('/api/')) return route.fallback();
      await route.fulfill({ response: await route.fetch({ url: `${local}${pathname}${search}` }) });
    });
  }

  of = (name: string) => this.events.filter(({ event }) => event === name).map(({ properties }) => properties);

  /** The one told of `name`, waited for: events leave a few seconds after they happen. */
  async one(name: string): Promise<Record<string, unknown>> {
    await expect.poll(() => this.of(name).length, { timeout: 10_000 }).toBe(1);
    return this.of(name)[0];
  }
}

const test = base.extend<{ counter: Counter }>({
  counter: async ({ page, baseURL }, use) => {
    const counter = new Counter();
    // Playwright does not see what a closing page leaves to the browser to send (sendBeacon): that
    // goes to a server of the test's own.
    const last = createServer((request, response) => {
      const parts: Buffer[] = [];
      request.on('data', (part: Buffer) => parts.push(part));
      request.on('end', () => {
        counter.take(Buffer.concat(parts));
        response.end();
      });
    }).listen(0, '127.0.0.1');
    await new Promise((listening) => last.once('listening', listening));
    await page.addInitScript((to) => {
      Object.defineProperty(Navigator.prototype, 'webdriver', { get: () => false });
      const beacon = navigator.sendBeacon.bind(navigator);
      navigator.sendBeacon = (_, body) => beacon(to, body);
    }, `http://127.0.0.1:${(last.address() as AddressInfo).port}/`);
    await counter.listen(page, baseURL!);
    await use(counter);
    last.closeAllConnections();
    last.close();
  },
});

// The library does not count robots, and a browser under test says that it is one. Told to the
// browser itself: Playwright's own `userAgent` no longer holds while a page is being closed.
const PERSON = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36';
// And a page of a site may not reach this machine unless allowed to.
test.use({ launchOptions: { args: [`--user-agent=${PERSON}`, '--disable-features=LocalNetworkAccessChecks'] } });

const leave = (page: Page) => page.goto('about:blank');

test('открытая страница посчитана: откуда пришли, без cookies и без следов на устройстве', async ({ page, counter }) => {
  await page.goto(`${SITE}/?utm_source=linkedin&utm_campaign=veritas&fbclid=secret`, { referer: 'https://www.linkedin.com/feed/update/42' });

  const view = await counter.one('$pageview');

  expect(view).toMatchObject({
    $cookieless_mode: true,
    $current_url: `${SITE}/?utm_source=linkedin&utm_campaign=veritas`,
    $pathname: '/',
    $referrer: 'https://www.linkedin.com/',
    $referring_domain: 'www.linkedin.com',
    utm_source: 'linkedin',
    utm_campaign: 'veritas',
    $browser: 'Chrome',
  });
  expect(counter.raw).not.toContain('secret');
  expect(await page.context().cookies()).toEqual([]);
  expect(await page.evaluate(() => [...Object.keys(localStorage), ...Object.keys(sessionStorage)])).toEqual([]);
});

test('прочитанный раздел посчитан в секундах, пока на него смотрят', async ({ page, counter }) => {
  await page.clock.install();
  await page.goto(`${SITE}/`);
  await page.locator('#help').evaluate((part) => part.scrollIntoView({ block: 'start' }));
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
  await page.waitForTimeout(300); // the observer speaks a frame later
  await page.clock.runFor(20_000);
  await page.keyboard.press('Shift');
  // Then the page is left open for an hour: only the first minute of it may be reading.
  await page.clock.runFor(3_600_000);
  await leave(page);

  await expect.poll(() => counter.of('section_read').some(({ part }) => part === 'help')).toBe(true);
  const help = counter.of('section_read').find(({ part }) => part === 'help')!;
  expect(help.seconds).toBeGreaterThanOrEqual(79);
  expect(help.seconds).toBeLessThan(90);
  await counter.one('$pageleave');
});

test('уход по ссылке посчитан: куда и из какого раздела', async ({ page, counter }) => {
  await page.context().route('https://www.youtube.com/**', (route) => route.fulfill({ body: '' }));
  await page.goto(`${SITE}/`);
  await page.locator('.channel a', { hasText: 'YouTube' }).click();

  expect(await counter.one('link_followed')).toMatchObject({ to: 'www.youtube.com', part: 'channel' });
});

test('брошенная анкета: известно последнее поле, но не то, что в нём написано', async ({ page, counter }) => {
  await page.goto(`${SITE}/`);
  await page.locator('#help [data-book="launch"]').click();
  await page.locator('#book').getByLabel('Как вас зовут').fill('Секретное Имя');
  await page.locator('#book').getByLabel('Почта или Telegram').fill('secret@example.com');
  await page.locator('#book .close').click();

  expect(await counter.one('booking_opened')).toMatchObject({ format: 'launch', part: 'help' });
  expect(await counter.one('booking_left')).toMatchObject({ format: 'launch', last_field: 'contact' });
  expect(counter.raw).not.toMatch(/Секретное|secret/);
});

test('заявка на встречу посчитана: сбой, потом успех, и закрытое после неё окно не брошено', async ({ page, counter }) => {
  let calls = 0;
  await page.route('**/api/meetings', (route) =>
    ++calls === 1 ? route.fulfill({ status: 502, json: { detail: 'owner_not_reached' } }) : route.fulfill({ status: 204 }),
  );
  await openMeeting(page, 'launch', SITE);
  await fillMeeting(page);
  await page.locator('#book-send').click();
  await expect(page.locator('#book-failed')).toBeVisible();
  await page.locator('#book-send').click();
  await expect(page.locator('#book-done')).toBeVisible();
  await page.locator('#book .close').click();
  // Looked at once more: the answer is there, and nothing is begun or given up again.
  await page.locator('main [data-book="launch"]').first().click();
  await page.locator('#book .close').click();
  await leave(page);

  expect(await counter.one('booking_failed')).toMatchObject({ reason: 'owner_away' });
  expect(await counter.one('booking_sent')).toMatchObject({ format: 'launch' });
  await counter.one('$pageleave');
  expect(counter.of('booking_opened')).toHaveLength(1);
  expect(counter.of('booking_left')).toEqual([]);
  expect(counter.raw).not.toMatch(/Анна|@anna/);
});

test('сбой оплаты и уход на неё посчитаны', async ({ page, counter }) => {
  let calls = 0;
  await fakeCheckout(page);
  await page.route('**/api/bookings', (route) =>
    ++calls === 1
      ? route.fulfill({ status: 502, json: { detail: 'payment_provider_unavailable' } })
      : route.fulfill({ status: 201, json: booking('awaiting_payment', CHECKOUT) }),
  );
  await openPayment(page, 'start', SITE);
  await fillForm(page);
  await agree(page);
  await payIn(page).click();
  await expect(page.locator('#pay-error')).toBeVisible();
  await payIn(page).click();
  await expect(page).toHaveURL(CHECKOUT);

  expect(await counter.one('payment_failed')).toMatchObject({ reason: 'provider_down' });
  expect(await counter.one('checkout_opened')).toMatchObject({ format: 'start', currency: 'EUR' });
  expect(counter.raw).not.toMatch(/test@example|buyer@example/);
});

test('страница брони говорит статус, но не номер брони, и следующая страница его не выдаёт', async ({ page, counter }) => {
  await statusSequence(page, [answer('paid')]);
  await page.goto(`${SITE}/booking/?id=${ID}`);
  expect(await counter.one('booking_shown')).toMatchObject({ status: 'paid', $current_url: `${SITE}/booking/` });

  await page.locator('.status a', { hasText: 'главную' }).click();
  await expect(page).toHaveURL(`${SITE}/`);

  await expect.poll(() => counter.of('$pageview').length, { timeout: 10_000 }).toBe(2);
  expect(counter.of('$pageview')[1].$referrer).toBe(`${SITE}/booking/`);
  expect(counter.raw).not.toContain(ID);
});

test('отказ на странице конфиденциальности прекращает счёт и помнится', async ({ page, counter }) => {
  await page.goto(`${SITE}/privacy/`);
  await counter.one('$pageview');
  await page.getByLabel('Не считать мои посещения').check();
  const before = counter.events.length;

  await page.goto(`${SITE}/`);
  await page.locator('.channel').scrollIntoViewIfNeeded();
  await page.goto(`${SITE}/privacy/`);
  await expect(page.getByLabel('Не считать мои посещения')).toBeChecked();
  await page.waitForTimeout(4000); // longer than events are held before they leave
  expect(counter.events).toHaveLength(before);

  await page.getByLabel('Не считать мои посещения').uncheck();
  await page.goto(`${SITE}/offer/`);
  await expect.poll(() => counter.of('$pageview').at(-1)?.$pathname, { timeout: 10_000 }).toBe('/offer/');
});

for (const [asks, signal] of [['Global Privacy Control', 'globalPrivacyControl'], ['Do Not Track', 'doNotTrack']]) {
  test(`браузер просит не отслеживать (${asks}): посещение не считается`, async ({ page, counter }) => {
    await page.addInitScript((name) => {
      Object.defineProperty(Navigator.prototype, name, { get: () => (name === 'doNotTrack' ? '1' : true) });
    }, signal);
    await page.goto(`${SITE}/`);
    await page.waitForTimeout(4000);
    await leave(page);
    expect(counter.events).toEqual([]);
  });
}

test('вне ritis.dev никто не считается, и библиотека не загружается', async ({ page, counter }) => {
  const scripts: string[] = [];
  page.on('request', (request) => scripts.push(request.url()));
  await page.goto('/');
  await page.waitForTimeout(4000);
  await leave(page);
  expect(counter.events).toEqual([]);
  expect(scripts.filter((url) => url.includes('statistics-sender'))).toEqual([]);
});

test('блокировщик не пустил статистику: встреча и оплата работают', async ({ page, counter }) => {
  await fakeCheckout(page);
  await page.route('**/api/meetings', (route) => route.fulfill({ status: 204 }));
  await page.route('**/api/bookings', (route) => route.fulfill({ status: 201, json: booking('awaiting_payment', CHECKOUT) }));
  let blocked = 0;
  await page.context().route('**/_astro/statistics*', (route) => {
    blocked += 1;
    return route.abort();
  });
  await openMeeting(page, 'undecided', SITE);
  await fillMeeting(page);
  await page.locator('#book-send').click();
  await expect(page.locator('#book-done')).toBeVisible();

  await openPayment(page, 'start', SITE);
  await fillForm(page);
  await agree(page);
  await payIn(page).click();
  await expect(page).toHaveURL(CHECKOUT);
  expect(blocked).toBeGreaterThan(1);
  expect(counter.events).toEqual([]);
});

test('PostHog недоступен: сайт работает', async ({ page, counter }) => {
  await page.context().route('https://*.posthog.com/**', (route) => route.abort());
  await page.goto(`${SITE}/`);
  await page.locator('main [data-book="start"]').first().click();
  await expect(page.locator('#book')).toBeVisible();
  expect(counter.events).toEqual([]);
});
