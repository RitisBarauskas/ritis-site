import type { Route } from '@playwright/test';
import { fillMeeting, openMeeting, requested } from './booking-mocks';
import { expect, test } from './fixtures';

const taken = (route: Route) => route.fulfill({ status: 204 });

test.describe('заявка на встречу', () => {
  test('форма уходит в API целиком, и человек видит, что заявка дошла', async ({ page }) => {
    const sent: unknown[] = [];
    await page.route('**/api/meetings', (route) => {
      sent.push(route.request().postDataJSON());
      return taken(route);
    });
    await openMeeting(page, 'launch');
    await fillMeeting(page);
    await page.getByLabel('Когда вам удобно?').fill('будни после 18:00');
    await page.getByLabel('Расскажите о проекте').fill('Магазин, https://github.com/anna/shop');

    await page.locator('#book-send').click();

    await expect(page.locator('#book-done')).toContainText('Заявка у меня');
    await expect(page.locator('#book-form')).toBeHidden();
    expect(sent).toEqual([
      {
        format: 'launch',
        name: 'Анна',
        contact: '@anna',
        convenient_time: 'будни после 18:00',
        about: 'Магазин, https://github.com/anna/shop',
        language: 'ru',
        website: '',
      },
    ]);
  });

  test('хватает имени и контакта; невыбранный формат так и уходит', async ({ page }) => {
    let format: unknown = 'none sent';
    await page.route('**/api/meetings', (route) => {
      format = route.request().postDataJSON().format;
      return taken(route);
    });
    await openMeeting(page);
    await fillMeeting(page);

    await page.locator('#book-send').click();

    await expect(page.locator('#book-done')).toBeVisible();
    expect(format).toBeNull();
  });

  test('окно не просит ни денег, ни согласия с офертой', async ({ page }) => {
    await openMeeting(page, 'start');

    await expect(page.locator('#book')).toContainText('Это бесплатно');
    await expect(page.locator('#book input[type="checkbox"], #book [data-pay-in], #book input[type="email"]')).toHaveCount(0);
    await expect(page.locator('#book')).not.toContainText(/€|₽/);
  });

  test('заявка не дошла: окно так и говорит, форма цела, рядом почта, и можно повторить', async ({ page }) => {
    let calls = 0;
    await page.route('**/api/meetings', (route) =>
      ++calls === 1 ? route.fulfill({ status: 502, json: { detail: 'owner_not_reached' } }) : taken(route),
    );
    await openMeeting(page);
    await fillMeeting(page);

    await page.locator('#book-send').click();

    // Its text is there even while it is hidden.
    await expect(page.locator('#book-failed')).toBeVisible();
    await expect(page.locator('#book-failed')).toContainText('Заявка не дошла');
    await expect(page.locator('#book-failed a')).toHaveAttribute('href', 'mailto:hello@ritis.dev');
    await expect(page.locator('#book-done')).toBeHidden();
    await expect(page.locator('#book [name="contact"]')).toHaveValue('@anna');
    await expect(page.locator('#book-send')).toHaveText('Забронировать встречу');

    await page.locator('#book-send').click();
    await expect(page.locator('#book-done')).toBeVisible();
  });

  test('чужой ответ «OK» не выдаётся за принятую заявку', async ({ page }) => {
    // A host in front of the API that serves its own page for the address.
    await page.route('**/api/meetings', (route) => route.fulfill({ status: 200, contentType: 'text/html', body: '<html></html>' }));
    await openMeeting(page);
    await fillMeeting(page);

    await page.locator('#book-send').click();

    await expect(page.locator('#book-failed')).toContainText('на нашей стороне');
    await expect(page.locator('#book-done')).toBeHidden();
  });

  test('окно закрыли, пока заявка в пути: открытое снова, оно показывает, что она дошла', async ({ page }) => {
    let release = () => {};
    let calls = 0;
    await page.route('**/api/meetings', async (route) => {
      calls += 1;
      await new Promise<void>((resolve) => (release = resolve));
      await taken(route);
    });
    await openMeeting(page);
    await fillMeeting(page);
    await page.locator('#book-send').click();
    await expect(page.locator('#book-send')).toHaveText('Отправляем…');
    await expect(page.locator('#book [name="contact"]')).toBeDisabled();
    await expect.poll(() => calls).toBe(1);

    await page.keyboard.press('Escape');
    release();
    await page.locator('main [data-book="undecided"]').first().click();

    await expect(page.locator('#book-done')).toBeVisible();
    expect(calls).toBe(1);
  });

  for (const [field, value] of [['name', '   '], ['contact', ' @ ']]) {
    test(`поле ${field} из «${value}» браузер не пропускает`, async ({ page }) => {
      await openMeeting(page);
      await fillMeeting(page);
      await page.locator(`#book [name="${field}"]`).fill(value);
      const sent = requested(page, '**/api/meetings');

      await page.locator('#book-send').click();

      await expect(page.locator(`#book [name="${field}"]:invalid`)).toHaveCount(1);
      expect(await sent).toBe(false);
    });
  }

  test('ловушка для ботов в окне встречи людям не видна, и клавиатурой до неё не дойти', async ({ page }) => {
    await openMeeting(page);
    await expect(page.locator('#book [name="leave_empty"]')).not.toBeInViewport();
    await page.locator('#book [name="name"]').focus();

    const reached: string[] = [];
    for (let step = 0; step < 8; step++) {
      await page.keyboard.press('Tab');
      reached.push(await page.evaluate(() => document.activeElement?.getAttribute('name') ?? ''));
    }

    expect(reached).toContain('format');
    expect(reached).not.toContain('leave_empty');
  });
});
