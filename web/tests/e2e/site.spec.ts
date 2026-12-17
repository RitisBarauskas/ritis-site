import type { Page } from '@playwright/test';
import sharp from 'sharp';
import { expect, test } from './fixtures';

const NBSP = String.fromCharCode(0xa0);
/** The home page of each language: its layout differs with the length of its texts. */
const HOMES: Record<string, string> = { ru: '/', ka: '/ka/', en: '/en/' };

/** WCAG's, of two colours written as #rrggbb. */
function contrast(a: string, b: string): number {
  const [light, dark] = [a, b]
    .map((colour) => {
      const [r, g, b] = [1, 3, 5].map((at) => {
        const part = parseInt(colour.slice(at, at + 2), 16) / 255;
        return part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    })
    .sort((x, y) => y - x);
  return (light + 0.05) / (dark + 0.05);
}

async function collectErrors(page: Page): Promise<string[]> {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => {
    if (msg.type() === 'error') errors.push(msg.text());
  });
  return errors;
}

test.describe('страница', () => {
  test('значок для iPhone без прозрачных углов: там они чёрные', async ({ request }) => {
    const icon = sharp(await (await request.get('/apple-touch-icon.png')).body());

    expect((await icon.metadata()).width).toBe(180);
    expect((await icon.stats()).isOpaque).toBe(true);
  });

  for (const [locale, home] of Object.entries(HOMES)) {
    test(`[${locale}] загружается без ошибок в консоли`, async ({ page }) => {
      const errors = await collectErrors(page);

      await page.goto(home, { waitUntil: 'networkidle' });

      expect(errors).toEqual([]);
    });

    test(`[${locale}] значок вкладки открывается в каждом виде`, async ({ page, request }) => {
      await page.goto(home);
      const icons = await page
        .locator('link[rel="icon"], link[rel="apple-touch-icon"]')
        .evaluateAll((links) => links.map((link) => link.getAttribute('href') ?? ''));
      expect(icons).toEqual(['/favicon.ico', '/favicon.svg', '/apple-touch-icon.png']);

      for (const icon of icons) {
        // Not by the page: where requests are routed (./fixtures), Playwright drops the one for favicon.ico.
        const answer = await request.get(icon);
        const data = `data:${answer.headers()['content-type']};base64,${(await answer.body()).toString('base64')}`;
        const width = await page.evaluate(async (src) => {
          const image = new Image();
          image.src = src;
          await image.decode(); // throws at what is no image
          return image.naturalWidth;
        }, data);
        expect(width, icon).toBeGreaterThan(0);
      }
    });

    // Where the header gains something, it is at its tightest: the word «Veritas» at 360, the button
    // at 641, the sign at 781, the sections at 1241. 667 is a phone on its side.
    for (const width of [320, 360, 390, 641, 667, 781, 1241, 1440]) {
      test(`[${locale}] не даёт горизонтальной прокрутки на ширине ${width} ни на одной вкладке демо`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 });
        await page.goto(home);

        // Each demo tab has different content, so each one can push the layout wider.
        const overflow: number[] = [];
        for (const tab of await page.getByRole('tab').all()) {
          await tab.click();
          overflow.push(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth));
        }

        expect(overflow).toEqual([0, 0, 0]);
      });

      if (width === 390) {
        test(`[${locale}] на ширине 390 текст не вылезает за свои блоки`, async ({ page }) => {
          await page.setViewportSize({ width, height: 900 });
          await page.goto(home);

          const clipped = await page.evaluate(() => {
            const found: string[] = [];
            // Code scrolls inside its own box; a photo is cropped by its frame.
            for (const el of document.querySelectorAll('header *, main *, footer *')) {
              if (el.closest('pre, figure > :not(figcaption)') || getComputedStyle(el).overflowX !== 'visible') continue;
              if (el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1) found.push(el.outerHTML.slice(0, 80));
            }
            return found;
          });

          expect(clipped).toEqual([]);
        });
      }

      test(`[${locale}] шапка на ширине ${width} умещается в одну строку`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 });
        await page.goto(home);

        // Wrapped links or buttons stand taller than the bar, whose height is fixed, or stick out
        // into its margins.
        const clipped = await page.locator('header.nav .nav-in > *:visible, header.nav .nav-in > * > *:visible').evaluateAll((all) => {
          const inner = document.querySelector('header.nav .nav-in')!;
          const bar = inner.getBoundingClientRect();
          const { paddingLeft, paddingRight } = getComputedStyle(inner);
          const [left, right] = [bar.left + parseFloat(paddingLeft), bar.right - parseFloat(paddingRight)];
          return all
            .filter((el) => {
              const box = el.getBoundingClientRect();
              return box.top < bar.top || box.bottom > bar.bottom || box.left < left - 1 || box.right > right + 1;
            })
            .map((el) => el.outerHTML.slice(0, 60));
        });

        expect(clipped).toEqual([]);
      });
    }
  }

  test('все фото загружаются, когда до них доходит прокрутка', async ({ page }) => {
    await page.goto('/');
    const images = page.locator('main img');

    const loaded: boolean[] = [];
    for (const img of await images.all()) {
      await img.scrollIntoViewIfNeeded();
      loaded.push(await img.evaluate((el: HTMLImageElement) =>
        el.complete && el.naturalWidth > 0
          ? true
          : new Promise<boolean>((resolve) => {
              el.addEventListener('load', () => resolve(el.naturalWidth > 0), { once: true });
              el.addEventListener('error', () => resolve(false), { once: true });
            })));
    }

    expect(loaded).toEqual([true, true, true]);
  });

  test('внешние ссылки открываются в новой вкладке без доступа к opener', async ({ page }) => {
    await page.goto('/');

    const unsafe = await page.locator('a[href^="http"]').evaluateAll((links) =>
      links
        .filter((a) => a.getAttribute('target') !== '_blank' || !/\bnoopener\b/.test(a.getAttribute('rel') ?? ''))
        .map((a) => a.getAttribute('href')));

    expect(unsafe).toEqual([]);
  });

  for (const [locale, home] of Object.entries(HOMES)) {
    test(`[${locale}] называет автора полным именем и ведёт в Veritas`, async ({ page }) => {
      await page.goto(home);

      const name = { ru: 'Ритис Бараускас', ka: 'რიტის ბარაუსკასი', en: 'Ritis Barauskas' }[locale]!;
      await expect(page.locator('header .name')).toHaveText(name);
      await expect(page.locator('#about h2')).toContainText(name);
      await expect(page).toHaveTitle(new RegExp(`^${name} `));
      await expect(page.locator('main a[href="https://veritas.ritis.dev"]')).toBeVisible();
    });

    for (const width of [320, 390, 1440]) {
      test(`[${locale}] ссылка на Veritas в шапке видна на ширине ${width}`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 });
        await page.goto(home);

        const link = page.locator('header').getByRole('link', { name: 'Veritas', exact: true });
        await expect(link).toHaveAttribute('href', 'https://veritas.ritis.dev');
        await expect(link.locator('svg:visible').last()).toBeInViewport({ ratio: 1 });
      });
    }
  }

  test('обещает только те способы оплаты, что подключены', async ({ page }) => {
    await page.goto('/');

    await expect(page.locator('#help .payment')).toHaveText(/^Картой российского банка платите в рублях, зарубежной в евро\./);
    // Lava's checkout pays by card unless asked for another method, and the site asks for none;
    // card brands are not named either, as Lava does not list them.
    const text = await page.locator('body').textContent();
    expect(text).not.toMatch(/«Мир»|СБП|Visa|Mastercard/);
  });

  for (const [home, method] of [
    ['/en/', /^Payment in euros by bank card\./],
    ['/ka/', /^გადახდა ლარში, საბანკო გადარიცხვით/],
  ] as const) {
    test(`${home}: способы оплаты этого языка`, async ({ page }) => {
      await page.goto(home);

      await expect(page.locator('#help .payment')).toHaveText(method);
      expect(await page.locator('body').textContent()).not.toMatch(/Visa|Mastercard/);
    });
  }

  test('фото не растёт вместе с текстом: слова остаются на стене', async ({ page }) => {
    await page.setViewportSize({ width: 1181, height: 900 });
    await page.goto('/');
    const height = (selector: string) => page.locator(selector).evaluate((el) => Math.round(el.getBoundingClientRect().height));
    const usual = await height('.hero img');

    await page.addStyleTag({ content: '.hero .lead{line-height:3!important}' });

    expect(await height('.hero')).toBeGreaterThan(usual + 40);
    expect(await height('.hero img')).toBe(usual);
  });

  test('на низком экране панели не закрывают текст', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 400 });
    await page.goto('/#help');

    await expect(page.locator('#help h2')).toBeInViewport();
    await expect(page.locator('header.nav')).not.toBeInViewport();
    await expect(page.locator('.mbar')).not.toBeInViewport();
  });

  test('цена стоит сразу под названием того, за что она', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/');

    const places = await page.locator('#help article').evaluateAll((articles) =>
      articles.map((article) => {
        const name = article.querySelector('h3')?.getBoundingClientRect();
        const price = article.querySelector('.price')!.getBoundingClientRect();
        return name && { aside: price.left - name.left, below: price.top - name.bottom };
      }));

    expect(places).toHaveLength(4);
    for (const place of places) {
      expect(place?.aside).toBe(0);
      expect(place?.below).toBeGreaterThanOrEqual(0);
      expect(place?.below).toBeLessThan(24);
    }
  });

  for (const width of [390, 1440, 1920]) {
    test(`на ширине ${width} при прокрутке текст не наезжает на текст`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.goto('/');

      const met = await page.evaluate(async () => {
        const texts = [...document.querySelectorAll('main :is(h1,h2,h3,p,li,dt,dd,summary,figcaption,pre)')].filter((el) => el.checkVisibility());
        const found = new Set<string>();
        for (let y = 0; y < document.documentElement.scrollHeight; y += 300) {
          scrollTo({ top: y, behavior: 'instant' });
          await new Promise(requestAnimationFrame);
          const boxes = texts.map((el) => ({ el, box: el.getBoundingClientRect() })).filter(({ box }) => box.bottom > 0 && box.top < innerHeight);
          for (const a of boxes) {
            for (const b of boxes) {
              if (a === b || a.el.contains(b.el) || b.el.contains(a.el)) continue;
              const across = Math.min(a.box.right, b.box.right) - Math.max(a.box.left, b.box.left);
              const down = Math.min(a.box.bottom, b.box.bottom) - Math.max(a.box.top, b.box.top);
              if (across > 1 && down > 1) found.add([a, b].map(({ el }) => el.textContent?.trim().slice(0, 30)).sort().join(' × '));
            }
          }
        }
        return [...found];
      });

      expect(met).toEqual([]);
    });

    test(`на ширине ${width} строка не длиннее 80 знаков`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.goto('/');

      const long = await page.locator('main .page :is(p,li,dd)').evaluateAll((texts) =>
        texts
          .map((el) => {
            const range = document.createRange();
            range.selectNodeContents(el);
            const lines = new Set([...range.getClientRects()].map((box) => Math.round(box.bottom / 8))).size;
            return { lines, signs: (el.textContent?.trim().length ?? 0) / lines, text: el.textContent?.trim().slice(0, 40) };
          })
          .filter(({ lines, signs }) => lines > 1 && signs > 80));

      expect(long).toEqual([]);
    });
  }

  test('главная мысль раздела отмечена маркером, одна и та же в каждом языке', async ({ page }) => {
    const marked: Record<string, Record<string, number>> = {};
    for (const [locale, home] of Object.entries(HOMES)) {
      await page.goto(home);
      marked[locale] = await page.locator('main > section').evaluateAll((sections) =>
        Object.fromEntries(sections.map((section, i) => [section.id || i, section.querySelectorAll('mark').length]).filter(([, marks]) => marks)));
    }

    expect(marked.ru).toEqual({ about: 1, ask: 2, veritas: 1, models: 1, help: 1, 9: 1 });
    expect(marked.ka).toEqual(marked.ru);
    expect(marked.en).toEqual(marked.ru);
  });

  for (const scheme of ['light', 'dark'] as const) {
    test(`[${scheme}] Veritas не сливается со страницей, и слова на цвете читаются`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.goto('/');

      const [root, veritas] = await Promise.all(['html', '.veritas'].map((place) =>
        page.locator(place).evaluate((el) => {
          const style = getComputedStyle(el);
          return Object.fromEntries(['bg', 'surface', 'ink', 'muted', 'tint', 'marker', 'red', 'green'].map((name) => [name, style.getPropertyValue(`--${name}`).trim()]));
        })));

      expect(contrast(root.bg, veritas.bg), 'полоса на странице').toBeGreaterThan(10);
      expect(contrast(root.ink, root.marker), 'слова на маркере').toBeGreaterThanOrEqual(4.5);
      for (const colour of [root.tint, root.red, root.green]) expect(contrast(colour, root.bg), colour).toBeGreaterThanOrEqual(4.5);
      expect(contrast(root.tint, root.surface), root.tint).toBeGreaterThanOrEqual(4.5);
      expect(contrast(veritas.ink, veritas.marker), 'слова на маркере Veritas').toBeGreaterThanOrEqual(4.5);
      for (const colour of [veritas.ink, veritas.muted, veritas.red]) expect(contrast(colour, veritas.surface), colour).toBeGreaterThanOrEqual(4.5);
    });
  }

  // Raw textContent: toHaveText would normalise a non-breaking space into a plain one.
  const PRICES: Record<string, string[]> = {
    ru: [`200${NBSP}€`, `от 2${NBSP}000${NBSP}€`, `500${NBSP}€`, `от 1${NBSP}000${NBSP}€/мес`],
    ka: [`600${NBSP}₾`, `6${NBSP}000${NBSP}₾-დან`, `1${NBSP}500${NBSP}₾`, `3${NBSP}000${NBSP}₾-დან${NBSP}თვეში`],
    en: ['€200', 'from €2,000', '€500', 'from €1,000/month'],
  };
  // In brackets, what a card of a Russian bank pays: only where roubles are taken.
  const ALSO: Record<string, string[]> = {
    ru: [`(20${NBSP}000${NBSP}₽)`, `(200${NBSP}000${NBSP}₽)`, `(50${NBSP}000${NBSP}₽)`, `(100${NBSP}000${NBSP}₽)`],
    ka: [],
    en: [],
  };
  for (const [locale, expected] of Object.entries(PRICES)) {
    test(`[${locale}] цены из каталога, в записи этого языка`, async ({ page }) => {
      await page.goto(HOMES[locale]);

      expect(await page.locator('#help .price b').allTextContents()).toEqual(expected);
      expect(await page.locator('#help .price .also').allTextContents()).toEqual(ALSO[locale]);
    });
  }

  test('и в тексте цена в евро, а в скобках в рублях', async ({ page }) => {
    await page.goto('/');

    await expect(page.locator('#help .note')).toContainText('с технического старта за 200 € (20 000 ₽).');
    expect(await page.locator('#faq').textContent()).toContain(`Технический старт стоит 200${NBSP}€ (20${NBSP}000${NBSP}₽), подготовка к запуску 500${NBSP}€ (50${NBSP}000${NBSP}₽).`);
  });
});

test.describe('тема', () => {
  for (const scheme of ['light', 'dark'] as const) {
    test(`без выбора — как в системе: ${scheme}`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.goto('/');

      await expect(page.locator('html')).toHaveAttribute('data-theme', scheme);
    });
  }

  test('система сменила тему при открытой странице: без выбора страница идёт за ней', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'light' });
    await page.goto('/');
    await page.emulateMedia({ colorScheme: 'dark' });

    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  });

  test('переключатель включает светлую и запоминает её после перезагрузки', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto('/');
    await page.getByRole('button', { name: 'Сменить тему' }).click();

    await page.reload();

    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  });

  test('сохранённая тёмная тема сильнее светлой системы', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'light' });
    await page.addInitScript(() => localStorage.setItem('ritis-theme', 'dark'));

    await page.goto('/');

    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  });

  test('с закрытым хранилищем тема берётся из системы и всё равно переключается', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.addInitScript(() => {
      Object.defineProperty(window, 'localStorage', { get() { throw new DOMException('denied', 'SecurityError'); } });
    });
    const errors = await collectErrors(page);

    await page.goto('/');
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    await page.getByRole('button', { name: 'Сменить тему' }).click();

    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    // The system goes round once: what was chosen on this visit stays. Each turn is waited for: the
    // page hears of it with a frame, and before that its theme is the chosen one whatever it does.
    await page.evaluate(() => {
      matchMedia('(prefers-color-scheme: dark)').addEventListener('change', ({ matches }) => {
        document.documentElement.dataset.heard = matches ? 'dark' : 'light';
      });
    });
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme });
      await expect(page.locator('html')).toHaveAttribute('data-heard', colorScheme);
    }
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    expect(errors).toEqual([]);
  });

  test('сохранённая светлая тема применяется до отрисовки тела страницы', async ({ page }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.addInitScript(() => {
      localStorage.setItem('ritis-theme', 'light');
      // Init scripts run before <html> exists, so watch the whole document for <body> to appear.
      new MutationObserver((_, observer) => {
        if (!document.body) return;
        (window as unknown as { themeAtBody: string | undefined }).themeAtBody = document.documentElement.dataset.theme;
        observer.disconnect();
      }).observe(document, { childList: true, subtree: true });
    });

    await page.goto('/');

    expect(await page.evaluate(() => (window as unknown as { themeAtBody?: string }).themeAtBody)).toBe('light');
  });
});

test.describe('демо «Как я работаю с ИИ»', () => {
  test('вкладка «Как спрашиваю я» показывает свою панель и прячет первую', async ({ page }) => {
    await page.goto('/');

    await page.getByRole('tab', { name: 'Как спрашиваю я' }).click();

    await expect(page.locator('#panel-pro')).toBeVisible();
    await expect(page.locator('#panel-naive')).toBeHidden();
  });

  test('стрелка вправо переводит фокус и выбор на следующую вкладку', async ({ page }) => {
    await page.goto('/');
    await page.getByRole('tab', { name: 'Как спрашивают обычно' }).focus();

    await page.keyboard.press('ArrowRight');

    await expect(page.getByRole('tab', { name: 'Как спрашиваю я' })).toHaveAttribute('aria-selected', 'true');
  });

  test('находка подсвечивает ровно свои строки кода', async ({ page }) => {
    await page.goto('/');
    await page.getByRole('tab', { name: 'Как спрашиваю я' }).click();

    await page.locator('#panel-pro .cmt[data-lines="3-5"]').click();

    const highlighted = await page.locator('.ln.hl').evaluateAll((lines) => lines.map((l) => l.getAttribute('data-n')));
    expect(highlighted).toEqual(['3', '4', '5']);
  });

  test('смена вкладки снимает подсветку', async ({ page }) => {
    await page.goto('/');
    await page.getByRole('tab', { name: 'Как спрашиваю я' }).click();
    await page.locator('#panel-pro .cmt[data-lines="1-2"]').click();

    await page.getByRole('tab', { name: 'Как спрашивают обычно' }).click();

    await expect(page.locator('.ln.hl')).toHaveCount(0);
  });

  test('кнопка «А на самом деле…» открывает третью вкладку', async ({ page }) => {
    await page.goto('/');
    await page.getByRole('tab', { name: 'Как спрашиваю я' }).click();

    await page.getByRole('button', { name: /А на самом деле/ }).click();

    await expect(page.locator('#panel-real')).toBeVisible();
  });
});

test.describe('окно брони', () => {
  const triggers: Array<[string, string]> = [
    ['start', 'Технический старт'],
    ['foundation', 'Фундамент: от идеи до репозитория'],
    ['launch', 'Подготовка к запуску'],
    ['subscription', 'Разработка по подписке'],
  ];

  for (const [format, label] of triggers) {
    test(`кнопка формата «${label}» открывает окно с этим форматом`, async ({ page }) => {
      await page.goto('/');

      await page.locator(`main [data-book="${format}"]`).first().click();

      await expect(page.locator('#format')).toHaveValue(format);
    });
  }

  // Packages are booked as the technical start that opens them; launch preparation has its own price.
  // A card of a Russian bank pays in roubles, any other in euros.
  const charges: Array<[string, string, string, string]> = [
    ['start', '20 000 ₽', '200 €', 'К оплате: 200 € (20 000 ₽) — созвон по задаче, а через 5 рабочих дней после него — репозиторий под неё.'],
    ['launch', '50 000 ₽', '500 €', 'К оплате: 500 € (50 000 ₽) — исправления пулл-реквестами в вашем репозитории.'],
    ['foundation', '20 000 ₽', '200 €', 'К оплате сейчас: 200 € (20 000 ₽) — технический старт, первый этап. Сумма засчитается в «Фундамент», если вы его закажете.'],
    ['subscription', '20 000 ₽', '200 €', 'К оплате сейчас: 200 € (20 000 ₽) — технический старт, первый этап. Сумма засчитается в первый месяц разработки по подписке, если вы её закажете.'],
  ];
  for (const [format, roubles, euros, text] of charges) {
    test(`формат ${format}: к оплате ${euros} (${roubles}) и за что`, async ({ page }) => {
      await page.goto('/');

      await page.locator(`main [data-book="${format}"]`).first().click();

      await expect(page.locator('#pay')).toContainText(text);
      await expect(page.locator('#book [data-pay-in]')).toHaveText([`Российской картой — ${roubles} →`, `Зарубежной картой — ${euros} →`]);
    });
  }

  test('кнопка брони, нажатая до загрузки скриптов, открывает окно, как только они загрузятся', async ({ page }) => {
    // A visitor on a slow connection can click before the page's own scripts arrive: the click
    // must not be lost, and the dialog must open with the format chosen.
    let release = (): void => {};
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route('**/_astro/*.js', async (route) => {
      await held;
      await route.continue();
    });
    await page.goto('/', { waitUntil: 'commit' });

    await page.locator('main [data-book="foundation"]').first().click();
    release();

    await expect(page.locator('#pay')).toContainText('Сумма засчитается в «Фундамент»');
    await expect(page.locator('#format')).toHaveValue('foundation');
    await expect(page).toHaveURL('/');
  });

  for (const [locale, home] of Object.entries(HOMES)) {
    test(`[${locale}] на ширине 390 содержимое окна не вылезает за его края`, async ({ page }) => {
      await page.setViewportSize({ width: 390, height: 844 });
      await page.goto(home);
      await page.locator('main [data-book="foundation"]').first().click();

      // The honeypot is squeezed to 1px on purpose.
      const overflowing = await page.locator('#book .dlg-body *').evaluateAll((all) =>
        all
          .filter((el) => !el.closest('.hp') && el.scrollWidth > el.clientWidth + 1)
          .map((el) => el.outerHTML.slice(0, 80)));

      expect(overflowing).toEqual([]);
    });
  }

  test('клик по затемнению вокруг окна закрывает его', async ({ page }) => {
    await page.goto('/');
    await page.locator('main [data-book="start"]').first().click();

    await page.mouse.click(5, 5);

    await expect(page.locator('#book')).not.toHaveAttribute('open');
  });
});
