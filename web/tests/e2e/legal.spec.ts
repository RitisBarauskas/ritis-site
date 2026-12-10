import { createHash } from 'node:crypto';
import { LOCALES } from '../../src/i18n/locales';
import { expect, test } from './fixtures';

// The offer as a customer accepts it, in each language: its page (with the refund terms and
// prices) and the two checkboxes of the booking dialog. Changing any of it makes a new revision
// of the offer: set offer_revision in shared/catalog.json to the publication date, then update
// the hash of every language whose text changed.
const OFFER_TEXT_SHA256: Record<string, string> = {
  ru: '474a4831814b7162c29fad4c93faa45d90775116381d8207457d4faa19825b48',
  ka: '2b0eb3d37e57fbf68f36e43dc3721b8348b13f2fbcdfb0dbe53fde52b768d4cb',
  en: '10571da09e93f2bb6879ea8f645bac7c99f8b6f09b6ce227e9966069f033a1e3',
};

const NBSP = String.fromCharCode(0xa0);

/** Each language's legal pages, as its footer names them and as their headings read. */
const SITES: Record<string, { home: string; pages: Array<[string, string, string]>; offerPrices: string[] }> = {
  ru: {
    home: '/',
    pages: [
      ['Оферта', '/offer/', 'Публичная оферта'],
      ['Возврат', '/refund/', 'Условия возврата'],
      ['Конфиденциальность', '/privacy/', 'Политика конфиденциальности'],
      ['Реквизиты', '/details/', 'Реквизиты и контакты'],
    ],
    offerPrices: [
      `Технический старт — 200${NBSP}€`,
      `Подготовка к запуску — 500${NBSP}€`,
      `Фундамент — от 2${NBSP}000${NBSP}€`,
      `Разработка по подписке — от 1${NBSP}000${NBSP}€/мес`,
    ],
  },
  ka: {
    home: '/ka/',
    pages: [
      ['საჯარო ოფერტა', '/ka/offer/', 'საჯარო ოფერტა'],
      ['თანხის დაბრუნება', '/ka/refund/', 'თანხის დაბრუნების პირობები'],
      ['კონფიდენციალურობა', '/ka/privacy/', 'კონფიდენციალურობის პოლიტიკა'],
      ['რეკვიზიტები', '/ka/details/', 'რეკვიზიტები და კონტაქტები'],
    ],
    offerPrices: [
      `ტექნიკური სტარტი — 600${NBSP}₾`,
      `გაშვებისთვის მომზადება — 1${NBSP}500${NBSP}₾`,
      `ფუნდამენტი — 6${NBSP}000${NBSP}₾-დან`,
      `შემუშავება გამოწერით — 3${NBSP}000${NBSP}₾-დან${NBSP}თვეში`,
    ],
  },
  en: {
    home: '/en/',
    pages: [
      ['Public offer', '/en/offer/', 'Public offer'],
      ['Refunds', '/en/refund/', 'Refund terms'],
      ['Privacy', '/en/privacy/', 'Privacy policy'],
      ['Business details', '/en/details/', 'Business details and contacts'],
    ],
    offerPrices: [
      'Technical start — €200',
      'Launch preparation — €500',
      'Foundation — from €2,000',
      'Development subscription — from €1,000/month',
    ],
  },
};

const offerOf = (locale: string) => SITES[locale].pages[0][1];
const refundOf = (locale: string) => SITES[locale].pages[1][1];

test('юридические страницы проверены на каждом языке сайта', () => {
  expect(Object.keys(SITES).sort()).toEqual([...LOCALES].sort());
  expect(Object.keys(OFFER_TEXT_SHA256).sort()).toEqual([...LOCALES].sort());
});

for (const locale of Object.keys(SITES)) {
  const { home, pages, offerPrices } = SITES[locale];

  test.describe(`юридические страницы [${locale}]`, () => {
    for (const [link, path, title] of pages) {
      test(`ссылка «${link}» в подвале ведёт на страницу «${title}»`, async ({ page }) => {
        await page.goto(home);

        await page.locator('footer').getByRole('link', { name: link, exact: true }).click();

        await expect(page).toHaveURL(path);
        await expect(page.getByRole('heading', { level: 1 })).toHaveText(title);
      });
    }

    test('согласие в окне брони ведёт на оферту, политику и условия возврата этого языка', async ({ page }) => {
      await page.goto(home);
      await page.locator('main [data-book="start"]').first().click();

      const links = await page.locator('#book .paid-only a').evaluateAll((all) => all.map((a) => a.getAttribute('href')));

      expect(links).toEqual([offerOf(locale), pages[2][1], refundOf(locale)]);
    });

    test('условия возврата в оферте и на своей странице одни и те же', async ({ page }) => {
      await page.goto(refundOf(locale));
      const standalone = await page.locator('ol.refund').innerText();

      await page.goto(offerOf(locale));

      await expect(page.locator('#refund + ol.refund')).toHaveText(standalone);
    });

    test('текст оферты меняется только вместе с датой редакции', async ({ page }) => {
      const text = (s: string | null) => (s ?? '').replace(/\s+/g, ' ').trim();
      await page.goto(offerOf(locale));
      const offer = text(await page.locator('main').textContent());
      await page.goto(home);
      // The two boxes the customer ticks; the email field beside them is not part of the offer.
      const checkboxes = (await page.locator('#book label.consent').allTextContents()).map(text);

      const hash = createHash('sha256').update([offer, ...checkboxes].join('\n')).digest('hex');

      expect(hash).toBe(OFFER_TEXT_SHA256[locale]);
    });

    test('в оферте у каждого формата своя цена', async ({ page }) => {
      await page.goto(offerOf(locale));

      // Raw textContent: toHaveText would normalise a non-breaking space into a plain one.
      const formats = await page.locator('dl.formats dt').allTextContents();

      expect(formats).toEqual(offerPrices);
    });
  });
}

for (const [locale, { home, pages }] of Object.entries(SITES)) {
  test(`[${locale}] внутренние ссылки ведут на существующие страницы и разделы и не уводят на другой язык`, async ({ page, request }) => {
    // Every page of the language and every link on it: about 20 s alone, past 30 s beside the
    // rest of the suite on a loaded machine.
    test.slow();
    const links = new Set<string>();
    const strays: string[] = [];
    for (const path of [home, ...pages.map(([, p]) => p)]) {
      await page.goto(path);
      await expect(page.locator('a[href="#"]'), path).toHaveCount(0);
      // The language switcher is the one way to another language.
      const hrefs = await page
        .locator('a[href^="/"]:not([data-lang-switch])')
        .evaluateAll((all) => all.map((a) => a.getAttribute('href') ?? ''));
      for (const href of hrefs) {
        links.add(href);
        const prefixed = /^\/([a-z]{2})(?=\/|#|$)/.exec(href)?.[1];
        if ((prefixed ?? 'ru') !== locale) strays.push(`${path} → ${href}`);
      }
    }

    expect(strays).toEqual([]);
    for (const link of links) {
      const [path, section] = link.split('#');
      expect((await request.get(path)).status(), link).toBe(200);
      if (section) {
        await page.goto(path);
        await expect(page.locator(`#${section}`), link).toHaveCount(1);
      }
    }
  });
}
