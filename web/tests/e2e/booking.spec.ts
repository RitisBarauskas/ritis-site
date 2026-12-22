import type { Request, Route } from '@playwright/test';
import {
  agree,
  answer,
  asksAgain,
  booking,
  byTransfer,
  CHECKOUT,
  fakeCheckout,
  fillForm,
  ID,
  inFlight,
  openPayment,
  payField,
  payIn,
  requested,
  statusSequence,
  TRANSFER_BY,
} from './booking-mocks';
import { expect, test } from './fixtures';

test.describe('оплата по ссылке', () => {
  test('анкета уходит в API и ведёт на страницу оплаты', async ({ page }) => {
    const requests: Request[] = [];
    await fakeCheckout(page);
    await page.route('**/api/bookings', (route) => {
      requests.push(route.request());
      return route.fulfill({ status: 201, json: booking('awaiting_payment', CHECKOUT) });
    });
    await openPayment(page);
    await fillForm(page);
    await agree(page);

    await payIn(page).click();

    await expect(page).toHaveURL(CHECKOUT);
    expect(requests).toHaveLength(1);
    expect(requests[0].method()).toBe('POST');
    expect(requests[0].headers()['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/);
    expect(requests[0].postDataJSON()).toEqual({
      format: 'start',
      name: 'Тест',
      contact: 'test@example.com',
      email: 'buyer@example.com',
      currency: 'EUR',
      consent: true,
      start_immediately: true,
      language: 'ru',
      website: '',
    });
  });

  test('российская карта платит в рублях, зарубежная в евро', async ({ page }) => {
    const currencies: unknown[] = [];
    await fakeCheckout(page);
    await page.route('**/api/bookings', (route) => {
      currencies.push(route.request().postDataJSON().currency);
      return route.fulfill({ status: 201, json: booking('awaiting_payment', CHECKOUT) });
    });
    await openPayment(page, 'launch');

    await expect(page.locator('#pay')).toContainText('К оплате: 500 € (50 000 ₽)');
    await expect(page.locator('#pay-form [data-pay-in]')).toHaveText(['Российской картой — 50 000 ₽ →', 'Зарубежной картой — 500 € →']);
    await fillForm(page);
    await agree(page);
    await payIn(page, 'RUB').click();

    await expect(page).toHaveURL(CHECKOUT);
    expect(currencies).toEqual(['RUB']);
  });

  test('Enter в поле не выбирает за человека, какой картой платить', async ({ page }) => {
    await openPayment(page);
    await fillForm(page);
    await agree(page);
    const sent = requested(page, '**/api/bookings');

    await payField(page, 'Почта или Telegram').press('Enter');

    expect(await sent).toBe(false);
    await expect(page).toHaveURL('/pay/?format=start');
  });

  test('почта без домена для платёжного сервиса не годится', async ({ page }) => {
    await openPayment(page);
    // A browser takes it as an email; the API and the card provider do not.
    await fillForm(page, 'test@example.com', 'buyer@example');
    await agree(page);
    const sent = requested(page, '**/api/bookings');

    await payIn(page).click();

    await expect(page.locator('#email:invalid')).toHaveCount(1);
    expect(await sent).toBe(false);
  });

  test('без почты для платёжного сервиса анкета не уходит', async ({ page }) => {
    await openPayment(page);
    await fillForm(page, 'test@example.com', null);
    await agree(page);
    const sent = requested(page, '**/api/bookings');

    await payIn(page).click();

    // The card provider refuses a payment without it, after the booking would already be made.
    await expect(page.locator('#email:invalid')).toHaveCount(1);
    expect(await sent).toBe(false);
  });

  test('без просьбы начать работу сразу анкета не уходит', async ({ page }) => {
    await openPayment(page);
    await fillForm(page);
    await page.locator('#consent').check();

    await payIn(page).click();

    // The refund terms keep the cost of work done only if the customer asked to start at once.
    await expect(page.locator('#start-now:invalid')).toHaveCount(1);
    await expect(page).toHaveURL('/pay/?format=start');
  });

  test('без согласия с офертой анкета не уходит', async ({ page }) => {
    await openPayment(page);
    await fillForm(page);
    await page.locator('#start-now').check();

    await payIn(page).click();

    // The browser stops the submission on the unticked box, before any request.
    await expect(page.locator('#consent:invalid')).toHaveCount(1);
    await expect(page).toHaveURL('/pay/?format=start');
  });

  test('ловушка для ботов людям не видна и клавиатурой до неё не дойти', async ({ page }) => {
    await openPayment(page);
    await expect(page.locator('#pay-form [name="leave_empty"]')).not.toBeInViewport();
    await page.locator('#pay-format').focus();

    const reached: string[] = [];
    for (let step = 0; step < 12; step++) {
      await page.keyboard.press('Tab');
      reached.push(await page.evaluate(() => document.activeElement?.getAttribute('name') ?? ''));
    }

    expect(reached).toContain('email');
    expect(reached).not.toContain('leave_empty');
  });

  test('имя из одних пробелов браузер не пропускает', async ({ page }) => {
    await openPayment(page);
    await fillForm(page);
    await payField(page, 'Как вас зовут').fill('   ');
    await agree(page);

    await payIn(page).click();

    // The API trims spaces and would refuse an empty name with a message about the whole form.
    await expect(page.locator('#pay-form [name="name"]:invalid')).toHaveCount(1);
  });

  test('пока ждём API, анкету не поправить', async ({ page }) => {
    await page.route('**/api/bookings', () => new Promise<void>(() => {}));
    await openPayment(page);
    await fillForm(page);
    await agree(page);

    await payIn(page).click();

    // An edit now would leave the page showing one thing and the booking holding another.
    await expect(payIn(page)).toHaveText('Открываем оплату…');
    await expect(payField(page, 'Почта или Telegram')).toBeDisabled();
  });

  test('на телефоне страницу оплаты не закрывает кнопка «начнём проект»', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/');
    await expect(page.locator('.mbar')).toBeVisible();

    await openPayment(page);

    await expect(page.locator('.mbar')).toHaveCount(0);
  });

  // The link names what was agreed on; one that names nothing known opens the first stage.
  for (const [address, format] of [['/pay/?format=launch', 'launch'], ['/pay/', 'start'], ['/pay/?format=teardown', 'start']]) {
    test(`ссылка ${address} открывает оплату формата ${format}`, async ({ page }) => {
      await page.goto(address);

      await expect(page.locator('#pay-format')).toHaveValue(format);
    });
  }

  // Packages are paid for as the technical start that opens them; launch preparation has its own price.
  // A card of a Russian bank pays in roubles, any other in euros.
  const charges: Array<[string, string, string, string]> = [
    ['start', '20 000 ₽', '200 €', 'К оплате: 200 € (20 000 ₽) — репозиторий под вашу задачу через 5 рабочих дней после оплаты.'],
    ['launch', '50 000 ₽', '500 €', 'К оплате: 500 € (50 000 ₽) — исправления пулл-реквестами в вашем репозитории.'],
    ['foundation', '20 000 ₽', '200 €', 'К оплате сейчас: 200 € (20 000 ₽) — технический старт, первый этап. Сумма засчитается в «Фундамент», если вы его закажете.'],
    ['subscription', '20 000 ₽', '200 €', 'К оплате сейчас: 200 € (20 000 ₽) — технический старт, первый этап. Сумма засчитается в первый месяц разработки по подписке, если вы её закажете.'],
  ];
  for (const [format, roubles, euros, text] of charges) {
    test(`формат ${format}: к оплате ${euros} (${roubles}) и за что`, async ({ page }) => {
      await openPayment(page, format);

      await expect(page.locator('#pay')).toContainText(text);
      await expect(page.locator('#pay-form [data-pay-in]')).toHaveText([`Российской картой — ${roubles} →`, `Зарубежной картой — ${euros} →`]);
    });
  }

  test('API молчит: через 20 секунд понятное сообщение', async ({ page }) => {
    await page.clock.install();
    await page.route('**/api/bookings', () => new Promise<void>(() => {}));
    await openPayment(page);
    await fillForm(page);
    await agree(page);
    await payIn(page).click();
    await expect(payIn(page)).toHaveText('Открываем оплату…');

    await page.clock.runFor(20_000);

    await expect(page.locator('#pay-error')).toHaveText(/Сервер долго не отвечает/);
    await expect(payIn(page)).toBeEnabled();
  });

  test('сбой платёжного сервиса: понятное сообщение и повтор того же запроса', async ({ page }) => {
    const keys: string[] = [];
    await fakeCheckout(page);
    await page.route('**/api/bookings', (route) => {
      keys.push(route.request().headers()['idempotency-key']);
      return keys.length === 1
        ? route.fulfill({ status: 502, json: { detail: 'payment_provider_unavailable' } })
        : route.fulfill({ status: 201, json: booking('awaiting_payment', CHECKOUT) });
    });
    await openPayment(page);
    await fillForm(page);
    await agree(page);

    await payIn(page).click();
    await expect(page.locator('#pay-error')).toHaveText(/Платёжный сервис сейчас не отвечает/);
    await expect(payIn(page)).toBeEnabled();
    await expect(payIn(page)).toHaveText('Зарубежной картой — 200 € →');

    await payIn(page).click();
    await expect(page).toHaveURL(CHECKOUT);
    expect(keys[1]).toBe(keys[0]);
  });

  test('слишком много запросов: своё сообщение, и можно повторить', async ({ page }) => {
    // As Cloud Run answers when every instance is busy: its own page, not the API's JSON.
    await page.route('**/api/bookings', (route) =>
      route.fulfill({ status: 429, contentType: 'text/html', body: '<html>Rate exceeded.</html>' }),
    );
    await openPayment(page);
    await fillForm(page);
    await agree(page);

    await payIn(page).click();

    await expect(page.locator('#pay-error')).toHaveText(/Сейчас слишком много запросов/);
    await expect(payIn(page)).toBeEnabled();
  });

  test('исправленная после сбоя анкета уходит с новым ключом', async ({ page }) => {
    const keys: string[] = [];
    await page.route('**/api/bookings', (route) => {
      keys.push(route.request().headers()['idempotency-key']);
      return route.fulfill({ status: 502, json: { detail: 'payment_provider_unavailable' } });
    });
    await openPayment(page);
    await fillForm(page, 'tpyo@example.com');
    await agree(page);
    await payIn(page).click();
    await expect(page.locator('#pay-error')).toBeVisible();

    await payField(page, 'Почта или Telegram').fill('typo@example.com');
    await payIn(page).click();

    await expect.poll(() => keys.length).toBe(2);
    expect(keys[1]).not.toBe(keys[0]);
  });

  const failures: Array<[string, (route: Route) => Promise<void>, RegExp]> = [
    ['API не принял анкету', (route) => route.fulfill({ status: 422, json: { detail: [] } }), /Проверьте анкету/],
    ['нет связи с сервером', (route) => route.abort(), /Нет связи с сервером/],
    ['сервер ответил ошибкой', (route) => route.fulfill({ status: 500, body: 'oops' }), /на нашей стороне/],
    // Not a missing booking: the API is not where the site expects it.
    ['по адресу API ничего нет', (route) => route.fulfill({ status: 404, body: 'Not Found' }), /на нашей стороне/],
    ['API ответил непонятно', (route) => route.fulfill({ status: 201, json: {} }), /на нашей стороне/],
    // Neither a card nor a transfer: the page could neither poll it nor show where to pay.
    ['API ответил без способа оплаты', (route) => route.fulfill({ status: 201, json: { ...booking('awaiting_payment', CHECKOUT), payment: undefined } }), /на нашей стороне/],
    // A transfer page would ask for «NaN ₾».
    ['API ответил без суммы', (route) => route.fulfill({ status: 201, json: { ...booking('awaiting_payment', CHECKOUT), amount_minor: undefined } }), /на нашей стороне/],
    ['API ответил без валюты', (route) => route.fulfill({ status: 201, json: { ...booking('awaiting_payment', CHECKOUT), currency: undefined } }), /на нашей стороне/],
    ['API ответил без срока перевода', (route) => route.fulfill({ status: 201, json: { ...booking('awaiting_payment', CHECKOUT), transfer_by: undefined } }), /на нашей стороне/],
  ];
  for (const [why, reply, message] of failures) {
    test(`${why}: понятное сообщение, анкета остаётся`, async ({ page }) => {
      await page.route('**/api/bookings', reply);
      await openPayment(page);
      await fillForm(page);
      await agree(page);

      await payIn(page).click();

      await expect(page.locator('#pay-error')).toHaveText(message);
      await expect(payField(page, 'Почта или Telegram')).toHaveValue('test@example.com');
    });
  }

  test('повтор уже оплаченной анкеты ведёт на страницу брони', async ({ page }) => {
    await page.route('**/api/bookings', (route) => route.fulfill({ status: 201, json: booking('paid') }));
    await statusSequence(page, [answer('paid')]);
    await openPayment(page);
    await fillForm(page);
    await agree(page);

    await payIn(page).click();

    await expect(page).toHaveURL(`/booking/?id=${ID}`);
    await expect(page.locator('#booking-title')).toHaveText('Оплачено');
  });
});

test.describe('страница брони', () => {
  test('оплачено', async ({ page }) => {
    await statusSequence(page, [answer('paid')]);
    await page.goto(`/booking/?id=${ID}`);
    await expect(page.locator('#booking-title')).toHaveText('Оплачено');
    await expect(page.locator('#booking-retry')).toBeHidden();
  });

  test('пока оплата в пути, страница спрашивает снова и показывает итог', async ({ page }) => {
    await page.clock.install();
    const calls = await statusSequence(page, [inFlight(1), inFlight(2), answer('paid')]);
    await page.goto(`/booking/?id=${ID}`);

    // One poll at a time: the page shows each answer's link in the same turn as it sets the
    // timer for the next poll, so the clock moves only once that timer is there.
    for (let asked = 1; asked < 3; asked++) {
      await expect(page.locator('#booking-resume')).toHaveAttribute('href', `${CHECKOUT}#${asked}`);
      await page.clock.runFor(3000);
    }

    await expect(page.locator('#booking-title')).toHaveText('Оплачено');
    expect(calls()).toBe(3);
  });

  test('опрос не бесконечный', async ({ page }) => {
    await page.clock.install();
    const marks = Array.from({ length: 20 }, (_, index) => index + 1);
    const calls = await statusSequence(page, marks.map((mark) => inFlight(mark)));
    await page.goto(`/booking/?id=${ID}`);

    for (const mark of marks.slice(0, -1)) {
      await expect(page.locator('#booking-resume')).toHaveAttribute('href', `${CHECKOUT}#${mark}`);
      await page.clock.runFor(3000);
    }

    await expect(page.locator('#booking-title')).toHaveText('Оплата пока не подтвердилась');
    // Its text sends the customer back to the checkout, which is still open.
    await expect(page.locator('#booking-resume')).toBeVisible();
    await expect(page.locator('#booking-resume')).toHaveAttribute('href', `${CHECKOUT}#20`);
    expect(calls()).toBe(20);
    const again = asksAgain(page);
    await page.clock.runFor(3000 * 10);
    expect(await again).toBe(false);
  });

  test('об оплате сообщили, а списания не видно: второй раз платить не просит', async ({ page }) => {
    await page.clock.install();
    // No checkout and no retry: the API gives nothing to pay until the charge shows.
    const calls = await statusSequence(page, [answer('awaiting_payment')]);
    await page.goto(`/booking/?id=${ID}`);

    await expect(page.locator('#booking-title')).toHaveText('Проверяем оплату…');
    for (let asked = 1; asked < 20; asked++) {
      await expect.poll(calls).toBe(asked);
      await page.clock.runFor(3000);
    }

    await expect(page.locator('#booking-title')).toHaveText('Оплата пока не подтвердилась');
    await expect(page.locator('#booking-text')).toContainText('ещё раз платить не нужно');
    await expect(page.locator('#booking-resume')).toBeHidden();
    await expect(page.locator('#booking-retry')).toBeHidden();
  });

  test('временный сбой связи не останавливает опрос', async ({ page }) => {
    await page.clock.install();
    const calls = await statusSequence(page, [(route) => route.abort(), answer('paid')]);
    await page.goto(`/booking/?id=${ID}`);
    await expect(page.locator('#booking-title')).toHaveText('Не удалось проверить оплату');
    await expect(page.locator('#booking-text')).toHaveText(/Нет связи с сервером/);

    await page.clock.runFor(3000);

    await expect(page.locator('#booking-title')).toHaveText('Оплачено');
    expect(calls()).toBe(2);
  });

  test('оплата открыта: можно вернуться к ней', async ({ page }) => {
    await fakeCheckout(page);
    await statusSequence(page, [inFlight()]);
    await page.goto(`/booking/?id=${ID}`);
    await expect(page.getByRole('link', { name: 'Вернуться к оплате' })).toBeVisible();

    await page.getByRole('link', { name: 'Вернуться к оплате' }).click();

    await expect(page).toHaveURL(CHECKOUT);
  });

  test('оплату не удалось открыть: страница не ждёт впустую', async ({ page }) => {
    await page.clock.install();
    const calls = await statusSequence(page, [answer('awaiting_payment', true)]);
    await page.goto(`/booking/?id=${ID}`);
    await expect(page.locator('#booking-title')).toHaveText('Не удалось открыть оплату');
    const again = asksAgain(page);

    await page.clock.runFor(3000 * 3);

    expect(await again).toBe(false);
    expect(calls()).toBe(1);
    await expect(page.locator('#booking-title')).toHaveText('Не удалось открыть оплату');
  });

  for (const [status, title] of [
    ['declined', 'Оплата не прошла'],
    ['expired', 'Время на оплату истекло'],
    // A checkout that could not be opened: the provider was down when the last one was asked for.
    ['awaiting_payment', 'Не удалось открыть оплату'],
  ] as const) {
    test(`${title}: «Оплатить снова» открывает новую страницу оплаты`, async ({ page }) => {
      const again: Request[] = [];
      await fakeCheckout(page);
      await statusSequence(page, [answer(status, true)]);
      await page.route(`**/api/bookings/${ID}/payments`, (route) => {
        again.push(route.request());
        return route.fulfill({ json: booking('awaiting_payment', 'https://pay.example/again') });
      });
      await page.goto(`/booking/?id=${ID}`);
      await expect(page.locator('#booking-title')).toHaveText(title);

      await page.locator('#booking-retry').click();

      await expect(page).toHaveURL('https://pay.example/again');
      expect(again.map((request) => request.method())).toEqual(['POST']);
    });
  }

  test('«Оплатить снова», а бронь тем временем оплачена: показывает её статус', async ({ page }) => {
    await statusSequence(page, [answer('declined', true), answer('paid')]);
    await page.route(`**/api/bookings/${ID}/payments`, (route) =>
      route.fulfill({ status: 409, json: { detail: 'booking_conflict' } }),
    );
    await page.goto(`/booking/?id=${ID}`);
    await expect(page.locator('#booking-title')).toHaveText('Оплата не прошла');

    await page.locator('#booking-retry').click();

    await expect(page.locator('#booking-title')).toHaveText('Оплачено');
    await expect(page.locator('#booking-retry')).toBeHidden();
  });

  test('«Оплатить снова», а платёжный сервис не отвечает: можно повторить', async ({ page }) => {
    await statusSequence(page, [answer('declined', true)]);
    await page.route(`**/api/bookings/${ID}/payments`, (route) =>
      route.fulfill({ status: 502, json: { detail: 'payment_provider_unavailable' } }),
    );
    await page.goto(`/booking/?id=${ID}`);
    await expect(page.locator('#booking-title')).toHaveText('Оплата не прошла');

    await page.locator('#booking-retry').click();

    await expect(page.locator('#booking-title')).toHaveText('Не удалось открыть оплату');
    await expect(page.locator('#booking-text')).toHaveText(/Платёжный сервис сейчас не отвечает/);
    await expect(page.locator('#booking-retry')).toBeVisible();
    await expect(page.locator('#booking-retry')).toBeEnabled();
  });

  test('оплата на проверке: повтор не предлагается', async ({ page }) => {
    await statusSequence(page, [answer('needs_review')]);
    await page.goto(`/booking/?id=${ID}`);
    await expect(page.locator('#booking-title')).toHaveText('Бронь ждёт проверки');
    await expect(page.locator('#booking-retry')).toBeHidden();
  });

  for (const query of ['?error=not_found', '?id=../../etc', '?id=ABC']) {
    test(`ссылка без брони не ходит в API: ${query}`, async ({ page }) => {
      let calls = 0;
      await page.route('**/api/**', (route) => {
        calls += 1;
        return route.abort();
      });
      await page.goto(`/booking/${query}`);
      await expect(page.locator('#booking-title')).toHaveText('Бронь не найдена');
      expect(calls).toBe(0);
    });
  }

  test('бронь, которой нет у API: больше не спрашивает', async ({ page }) => {
    await page.clock.install();
    const calls = await statusSequence(page, [
      (route) => route.fulfill({ status: 404, json: { detail: 'booking_not_found' } }),
    ]);
    await page.goto(`/booking/?id=${ID}`);
    await expect(page.locator('#booking-title')).toHaveText('Бронь не найдена');
    const again = asksAgain(page);

    await page.clock.runFor(3000 * 3);

    expect(await again).toBe(false);
    expect(calls()).toBe(1);
  });

  test('шапка ведёт на разделы главной', async ({ page }) => {
    await statusSequence(page, [answer('paid')]);
    await page.goto(`/booking/?id=${ID}`);

    await page.getByRole('banner').getByRole('link', { name: 'Цены' }).click();

    await expect(page).toHaveURL('/#help');
    await expect(page.locator('#help')).toBeInViewport();
  });
});

test.describe('бронь в лари: перевод на счёт', () => {
  const awaiting = (route: Route) => route.fulfill({ json: byTransfer('awaiting_payment') });

  test('страница не спрашивает почту, бронирует и ведёт к реквизитам', async ({ page }) => {
    const requests: unknown[] = [];
    await page.route('**/api/bookings', (route) => {
      requests.push(route.request().postDataJSON());
      return route.fulfill({ status: 201, json: byTransfer('awaiting_payment') });
    });
    await statusSequence(page, [awaiting]);
    await page.goto('/ka/pay/');
    // The card provider is the one who needs an email; a transfer goes without.
    await expect(page.locator('#email')).toHaveCount(0);
    await page.locator('#pay-form [name="name"]').fill('Test');
    await page.locator('#pay-form [name="contact"]').fill('test@example.com');
    await agree(page);
    await expect(page.locator('#pay-form [data-pay-in]')).toHaveText(['დაჯავშნა — 600 ₾ →']);

    await page.locator('#pay-form [data-pay-in]').click();

    await expect(page).toHaveURL(`/ka/booking/?id=${ID}`);
    expect(requests).toMatchObject([{ language: 'ka', currency: 'GEL', email: null }]);
    await expect(page.locator('#booking-title')).toHaveText('ველოდებით გადარიცხვას');
    await expect(page.locator('#booking-transfer')).toContainText('GE63TB7528545064300126');
    await expect(page.locator('#booking-transfer')).toContainText('TBCBGE22');
    await expect(page.locator('#transfer-amount')).toHaveText('600 ₾');
    // The owner finds the booking by it when the money arrives.
    await expect(page.locator('#transfer-reference')).toHaveText(ID);
    // The moment the money must arrive by, as the API gives it, in Georgian, its zone named:
    // a bank statement may be in another one.
    const [due, unzoned] = await page.evaluate((iso) => {
      const moment = { year: 'numeric', month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit' } as const;
      return [
        new Intl.DateTimeFormat('ka', { ...moment, timeZoneName: 'short' }).format(new Date(iso)),
        new Intl.DateTimeFormat('ka', moment).format(new Date(iso)),
      ];
    }, TRANSFER_BY);
    expect(due).not.toBe(unzoned);
    await expect(page.locator('#transfer-due')).toHaveText(due);
    await expect(page.locator('#transfer-due')).toContainText('2099');
  });

  test('срок перевода прошёл: реквизитов нет, деньги после срока вернутся', async ({ page }) => {
    await statusSequence(page, [(route) => route.fulfill({ json: byTransfer('awaiting_payment', '2020-01-01T00:00:00Z') })]);

    await page.goto(`/ka/booking/?id=${ID}`);

    await expect(page.locator('#booking-title')).toHaveText('გადარიცხვის ვადა გავიდა');
    await expect(page.locator('#booking-text')).toContainText('უფრო გვიან მიღებულ თანხას დაგიბრუნებთ');
    await expect(page.locator('#booking-transfer')).toBeHidden();
  });

  test('открытая вкладка убирает реквизиты, как только срок прошёл', async ({ page }) => {
    // Opened a minute before the deadline and left open: the account must not stay on screen.
    await page.clock.install({ time: Date.parse(TRANSFER_BY) - 60_000 });
    await statusSequence(page, [awaiting]);
    await page.goto(`/ka/booking/?id=${ID}`);
    await expect(page.locator('#booking-transfer')).toBeVisible();

    await page.clock.runFor(61_000);

    await expect(page.locator('#booking-title')).toHaveText('გადარიცხვის ვადა გავიდა');
    await expect(page.locator('#booking-transfer')).toBeHidden();
  });

  test('вкладка, которую не видели до срока, при возврате убирает реквизиты', async ({ page }) => {
    // A device asleep past the deadline: its timer has not fired yet when the tab is seen again.
    const deadline = Date.parse(TRANSFER_BY);
    await page.clock.install({ time: deadline - 60_000 });
    await statusSequence(page, [awaiting]);
    await page.goto(`/ka/booking/?id=${ID}`);
    await expect(page.locator('#booking-transfer')).toBeVisible();
    await page.clock.pauseAt(deadline - 30_000);
    await page.clock.setSystemTime(deadline + 3_600_000);

    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));

    await expect(page.locator('#booking-title')).toHaveText('გადარიცხვის ვადა გავიდა');
    await expect(page.locator('#booking-transfer')).toBeHidden();
  });

  test('перевод отметили, пока вкладка открыта: в срок страница говорит «оплачено», а не «срок прошёл»', async ({ page }) => {
    await page.clock.install({ time: Date.parse(TRANSFER_BY) - 60_000 });
    await statusSequence(page, [awaiting, (route) => route.fulfill({ json: byTransfer('paid') })]);
    await page.goto(`/ka/booking/?id=${ID}`);
    await expect(page.locator('#booking-transfer')).toBeVisible();

    await page.clock.runFor(61_000);

    await expect(page.locator('#booking-title')).toHaveText('გადახდილია');
    await expect(page.locator('#booking-transfer')).toBeHidden();
  });

  test('в срок API недоступен: реквизиты всё равно убраны', async ({ page }) => {
    await page.clock.install({ time: Date.parse(TRANSFER_BY) - 60_000 });
    await statusSequence(page, [awaiting, (route) => route.abort()]);
    await page.goto(`/ka/booking/?id=${ID}`);
    await expect(page.locator('#booking-transfer')).toBeVisible();

    await page.clock.runFor(61_000);

    await expect(page.locator('#booking-title')).toHaveText('გადარიცხვის ვადა გავიდა');
    await expect(page.locator('#booking-transfer')).toBeHidden();
  });

  test('часы устройства поправили, пока вкладка открыта: при возврате срок сверяется с API заново', async ({ page }) => {
    // Loaded with the device an hour behind the API; the device is set right later. By the
    // offset measured at load the deadline has passed; by the API it is half an hour away.
    const deadline = Date.parse(TRANSFER_BY);
    const at = (ms: number) => new Date(deadline + ms).toUTCString();
    await page.clock.install({ time: deadline - 90 * 60_000 });
    const calls = await statusSequence(page, [
      (route) => route.fulfill({ json: byTransfer('awaiting_payment'), headers: { Date: at(-30 * 60_000) } }),
      (route) => route.fulfill({ json: byTransfer('awaiting_payment'), headers: { Date: at(-29 * 60_000) } }),
    ]);
    await page.goto(`/ka/booking/?id=${ID}`);
    await expect(page.locator('#booking-transfer')).toBeVisible();
    await page.clock.setSystemTime(deadline - 29 * 60_000);

    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));

    await expect.poll(calls).toBe(2);
    await expect(page.locator('#booking-title')).toHaveText('ველოდებით გადარიცხვას');
    await expect(page.locator('#booking-transfer')).toBeVisible();
  });

  test('ответ, пришедший позже нового, не возвращает старый экран', async ({ page }) => {
    // Two reads at once: the first answers «awaiting» after the second has shown it paid.
    await page.clock.install({ time: Date.parse(TRANSFER_BY) - 30 * 60_000 });
    let answered!: () => void;
    const firstAnswered = new Promise<void>((resolve) => (answered = resolve));
    await statusSequence(page, [
      awaiting,
      async (route) => {
        await new Promise((resolve) => setTimeout(resolve, 500));
        await awaiting(route);
        answered();
      },
      (route) => route.fulfill({ json: byTransfer('paid') }),
    ]);
    await page.goto(`/ka/booking/?id=${ID}`);
    await expect(page.locator('#booking-transfer')).toBeVisible();

    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await expect(page.locator('#booking-title')).toHaveText('გადახდილია');
    await firstAnswered;
    // The older answer reaches the page a moment later: give it that moment.
    await page.waitForTimeout(300);

    await expect(page.locator('#booking-title')).toHaveText('გადახდილია');
    await expect(page.locator('#booking-transfer')).toBeHidden();
  });

  test('реквизиты убраны без ответа API: через минуту страница спрашивает снова', async ({ page }) => {
    // The read at the deadline fails, the page closes on what it last knew; the transfer was
    // recorded in time, and the next read shows it.
    await page.clock.install({ time: Date.parse(TRANSFER_BY) - 60_000 });
    await statusSequence(page, [awaiting, (route) => route.abort(), (route) => route.fulfill({ json: byTransfer('paid') })]);
    await page.goto(`/ka/booking/?id=${ID}`);
    await page.clock.runFor(61_000);
    await expect(page.locator('#booking-title')).toHaveText('გადარიცხვის ვადა გავიდა');

    await page.clock.runFor(60_000);

    await expect(page.locator('#booking-title')).toHaveText('გადახდილია');
  });

  test('бронь, которой у API больше нет, не спрашивается раз в минуту', async ({ page }) => {
    await page.clock.install({ time: Date.parse(TRANSFER_BY) + 60_000 });
    const calls = await statusSequence(page, [awaiting, (route) => route.fulfill({ status: 404, json: { detail: 'booking_not_found' } })]);
    await page.goto(`/ka/booking/?id=${ID}`);
    await expect(page.locator('#booking-title')).toHaveText('გადარიცხვის ვადა გავიდა');
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await expect.poll(calls).toBe(2);

    const again = asksAgain(page);
    await page.clock.runFor(61_000);

    expect(await again).toBe(false);
    await expect(page.locator('#booking-title')).toHaveText('გადარიცხვის ვადა გავიდა');
  });

  test('закрытая страница при возврате на вкладку спрашивает снова, и удачный ответ сильнее неудачного', async ({ page }) => {
    // Seen past the deadline; back on the tab, two reads at once: the one that fails comes
    // back first, the one that shows the transfer recorded after it.
    await page.clock.install({ time: Date.parse(TRANSFER_BY) + 60_000 });
    await statusSequence(page, [
      awaiting,
      async (route) => {
        await new Promise((resolve) => setTimeout(resolve, 500));
        await route.fulfill({ json: byTransfer('paid') });
      },
      (route) => route.abort(),
    ]);
    await page.goto(`/ka/booking/?id=${ID}`);
    await expect(page.locator('#booking-title')).toHaveText('გადარიცხვის ვადა გავიდა');

    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));

    await expect(page.locator('#booking-title')).toHaveText('გადახდილია');
  });

  for (const [title, device, server, open] of [
    ['часы устройства отстают: срок прошёл по часам API, реквизитов нет', -3_600_000, 60_000, false],
    ['часы устройства спешат: по часам API срок не прошёл, реквизиты на месте', 3_600_000, -60_000, true],
  ] as const) {
    test(title, async ({ page }) => {
      await page.clock.install({ time: Date.parse(TRANSFER_BY) + device });
      const serverTime = new Date(Date.parse(TRANSFER_BY) + server).toUTCString();
      await statusSequence(page, [(route) => route.fulfill({ json: byTransfer('awaiting_payment'), headers: { Date: serverTime } })]);

      await page.goto(`/ka/booking/?id=${ID}`);

      await expect(page.locator('#booking-title')).toHaveText(open ? 'ველოდებით გადარიცხვას' : 'გადარიცხვის ვადა გავიდა');
      await expect(page.locator('#booking-transfer')).toBeVisible({ visible: open });
    });
  }

  test('на телефоне счёт и номер брони не рассыпаются по буквам', async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 780 });
    await statusSequence(page, [awaiting]);
    await page.goto(`/ka/booking/?id=${ID}`);
    await expect(page.locator('#booking-transfer')).toBeVisible();

    // Each label above its value: the value takes the width of the box, not what the
    // longest Georgian label leaves of it.
    const box = await page.locator('#booking-transfer').boundingBox();
    const reference = await page.locator('#transfer-reference').boundingBox();
    expect(reference!.width).toBeGreaterThan(box!.width * 0.8);
  });

  test('пока ждёт перевод, страница не спрашивает API снова и оплатить картой не предлагает', async ({ page }) => {
    await page.clock.install();
    const calls = await statusSequence(page, [awaiting]);
    await page.goto(`/ka/booking/?id=${ID}`);
    await expect(page.locator('#booking-transfer')).toBeVisible();
    const again = asksAgain(page);

    await page.clock.runFor(3000 * 3);

    expect(await again).toBe(false);
    expect(calls()).toBe(1);
    await expect(page.locator('#booking-retry')).toBeHidden();
    await expect(page.locator('#booking-resume')).toBeHidden();
  });

  test('перевод отмечен: бронь оплачена, реквизиты не показаны', async ({ page }) => {
    await statusSequence(page, [(route) => route.fulfill({ json: byTransfer('paid') })]);

    await page.goto(`/ka/booking/?id=${ID}`);

    await expect(page.locator('#booking-title')).toHaveText('გადახდილია');
    await expect(page.locator('#booking-transfer')).toBeHidden();
  });
});
