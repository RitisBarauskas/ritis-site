// Prove that the browser tests can fail: break each key rule of the booking flow and expect its
// own tests to catch it. Run from web/: npm run mutations [-- --shard I/N]
//
// A mutant counts as caught only when its named tests run and fail. A mutant that breaks the
// build or a page script (the guard in tests/e2e/fixtures.ts marks that), or names no test, is
// reported as broken, not as caught; one mutant breaks a script on purpose, so that this path is
// proven on every run. Each fragment must occur exactly once in its file, so a refactoring that
// moves a rule makes this script fail at once, naming every such row, until the mutation is updated. The original of the
// file being mutated is kept in .mutation-backup until it is restored, so a run killed half-way
// is repaired by the next one.
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync, unlinkSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('..', import.meta.url));
const BACKUP = `${root}.mutation-backup`;
const PLAYWRIGHT = `${root}node_modules/@playwright/test/cli.js`;

class Mutation {
  /**
   * @param {string} caughtBy the start of the title of the tests that must fail
   * @param {string} expected the verdict this mutant must get
   */
  constructor(file, original, mutant, caughtBy, expected = 'caught') {
    // A Windows checkout has CRLF line endings and CI has LF: a fragment must not span lines.
    if (original.includes('\n')) throw new Error(`${file}: fragment spans lines: ${original}`);
    Object.assign(this, { file, original, mutant, caughtBy, expected });
  }

  /** Whether the fragment occurs exactly once in its file. */
  applies() {
    return readFileSync(root + this.file, 'utf8').split(this.original).length === 2;
  }

  /** Write the mutant and return the file's original bytes, to be restored as they were. */
  apply() {
    const path = root + this.file;
    const original = readFileSync(path);
    const source = original.toString('utf8');
    writeFileSync(BACKUP, JSON.stringify({ path, original: original.toString('base64') }));
    // A function, not a string: a replacement string would expand $& and the like.
    writeFileSync(path, source.replace(this.original, () => this.mutant));
    return original;
  }

  restore(original) {
    writeFileSync(root + this.file, original);
    unlinkSync(BACKUP);
  }
}

const M = (...args) => new Mutation(...args);
const FORM = 'src/components/PaymentForm.astro';
const MEETING = 'src/components/MeetingDialog.astro';
const API = 'src/scripts/booking-api.ts';
const ASK = 'src/scripts/api.ts';
const PAGE = 'src/scripts/booking-page.ts';
const RU = 'src/i18n/ru.ts';
const CLIENT_TEXT = 'src/i18n/client.ts';
const RU_OFFER = 'src/legal/ru/Offer.astro';
const LOCALES = 'src/i18n/locales.ts';
const HEADER = 'src/components/Header.astro';
const VERITAS_NAME = 'src/components/VeritasName.astro';
const BASE = 'src/layouts/Base.astro';
const ICON = 'src/pages/[icon].ts';
const OFFERS = 'src/sections/Offers.astro';
const MODELS = 'src/sections/Models.astro';
const STATISTICS = 'src/scripts/statistics.ts';
const SENDER = 'src/scripts/statistics-sender.ts';
const READING = 'src/scripts/reading.ts';
const VISIT = 'src/scripts/visit.ts';
const TRAIL = 'src/scripts/booking-trail.ts';

const MUTATIONS = [
  // The meeting dialog: the owner has the request, or the visitor knows that they do not.
  M(MEETING, 'format: format.value === UNDECIDED ? null : format.value,', 'format: format.value,', 'хватает имени и контакта'),
  M(MEETING, "convenient_time: field('convenient_time'),", "convenient_time: '',", 'форма уходит в API целиком'),
  M(MEETING, 'if (form.hidden || fields.disabled) return;', '', 'заявка на встречу посчитана'),
  M(MEETING, 'fields.disabled = true;', '', 'окно закрыли, пока заявка в пути'),
  M(MEETING, 'failed.hidden = false;', '', 'заявка не дошла'),
  M(MEETING, 'send.textContent = sendLabel;', '', 'заявка не дошла'),
  M('src/scripts/meeting-api.ts', "if (status !== 204) throw new ApiError('server');", '', 'чужой ответ «OK»'),
  M(ASK, "['owner_not_reached', 'owner_away'],", '', 'заявка не дошла'),
  M(MEETING, 'tabindex="-1" autocomplete="off"', 'autocomplete="off"', 'ловушка для ботов в окне встречи'),
  M(MEETING, String.raw`required maxlength="100" pattern=".*\S.*"`, 'required maxlength="100"', 'поле name из'),
  M(MEETING, "if (window.ritisEarlyBooking) openFor(window.ritisEarlyBooking, 'page');", '', 'кнопка брони, нажатая до загрузки скриптов'),
  M(MEETING, "import { tell } from '../scripts/happened';", "import { statistics } from '../scripts/statistics'; const tell = statistics.tell;", 'блокировщик не пустил статистику'),
  M(MEETING, 'trail.sending();', '', 'заявка на встречу посчитана'),
  M(TRAIL, "this.tell('booking_sent', { format });", '', 'заявка на встречу посчитана'),
  // The payment page.
  M(FORM, "if ([...format.options].some((option) => option.value === agreed)) format.value = agreed!;", '', 'ссылка /pay/?format=launch'),
  M(FORM, "if ([...format.options].some((option) => option.value === agreed)) format.value = agreed!;", 'if (agreed) format.value = agreed;', 'ссылка /pay/?format=teardown', 'BROKEN (script)'),
  M(FORM, "if (booking.checkout_url) tell('checkout_opened', { format: request.format, currency: request.currency });", '', 'сбой оплаты и уход на неё посчитаны'),
  M('src/pages/[...locale]/pay/index.astro', ' unlisted>', '>', 'в карте сайта все страницы'),
  M(FORM, 'if (payload !== this.payload) {', 'if (true) {', 'сбой платёжного сервиса: понятное сообщение и повтор'),
  M(FORM, 'if (payload !== this.payload) {', "if (this.key === '') {", 'исправленная после сбоя анкета'),
  M(FORM, 'id="consent" required>', 'id="consent">', 'без согласия с офертой'),
  M(FORM, 'start_immediately: startNow.checked,', 'start_immediately: false,', 'анкета уходит в API и ведёт на страницу оплаты'),
  M(FORM, 'language: locale,', "language: 'ru',", 'оплата на английском без открытой оплаты'),
  M(FORM, 'tabindex="-1" autocomplete="off"', 'autocomplete="off"', 'ловушка для ботов людям'),
  M(FORM, "booking.checkout_url ?? `${localized(locale, '/booking/')}?id=", "booking.checkout_url ?? `${localized(locale, '/')}?id=", 'повтор уже оплаченной анкеты'),
  M(FORM, 'if (!event.persisted) return;', 'return;', 'возврат со страницы оплаты кнопкой «Назад» страница оплаты'),
  M(FORM, 'fields.disabled = true;', 'fields.disabled = false;', 'пока ждём API, анкету не поправить'),
  M(FORM, String.raw`required maxlength="100" pattern=".*\S.*"`, 'required maxlength="100"', 'имя из одних пробелов'),
  M(FORM, 'button.textContent = payButtonIn(text, button.value, byTransfer)(prices[chosen]);', 'button.textContent = payButtonIn(text, button.value, byTransfer)(prices.start);', 'формат launch: к оплате'),
  // What the booking is charged in and where its receipt goes.
  M(FORM, 'requestFrom(new FormData(form), submit.value)', "requestFrom(new FormData(form), 'EUR')", 'российская карта платит в рублях'),
  M(FORM, "email: byTransfer ? null : field('email'),", 'email: null,', 'анкета уходит в API и ведёт на страницу оплаты'),
  M(FORM, 'id="email" required ', 'id="email" ', 'без почты для платёжного сервиса'),
  M(FORM, '{!byTransfer && <label>{t.email}', '{<label>{t.email}', 'страница не спрашивает почту'),
  M(FORM, "if (event.key === 'Enter' && event.target instanceof HTMLInputElement && payButtons.length > 1) {", 'if (false) {', 'Enter в поле не выбирает'),
  M(FORM, ' && payButtons.length > 1) {', ') {', 'Enter в поле отправляет анкету'),
  M('src/scripts/booking-api.ts', "typeof view.amount_minor === 'number' &&", '', 'API ответил без суммы'),
  M('src/scripts/booking-api.ts', "typeof view.currency === 'string' &&", '', 'API ответил без валюты'),
  M('src/scripts/booking-api.ts', "(view.transfer_by === null || typeof view.transfer_by === 'string') &&", '', 'API ответил без срока перевода'),
  // A transfer: the moment it must arrive by, the window closed past it, the account readable on a phone.
  M(PAGE, 'const open = transferTimeLeft(booking, this.now()) > 0;', 'const open = true;', 'срок перевода прошёл'),
  // Past the deadline the account leaves the screen even in a tab left open, by the API's clock.
  M(PAGE, 'else if (Number.isFinite(left)) this.deadlineTimer = setTimeout(() => this.watchDeadline(), Math.min(left, DEADLINE_CHECK_MS));', '', 'открытая вкладка убирает реквизиты'),
  M(PAGE, "if (document.visibilityState === 'visible') void this.readAgain();", '', 'вкладка, которую не видели до срока'),
  // Past the deadline the booking is read again before the page says so: it may be paid by now,
  // and the answer measures the API's clock afresh; a failed read decides on what is shown.
  M(PAGE, 'if (left <= 0) void this.readAgain();', 'if (left <= 0) this.showBooking(shown);', 'перевод отметили, пока вкладка открыта'),
  M(PAGE, "if (document.visibilityState === 'visible') void this.readAgain();", "if (document.visibilityState === 'visible' && this.shownTransfer) this.showBooking(this.shownTransfer);", 'часы устройства поправили, пока вкладка открыта'),
  M(PAGE, 'this.awaitedTransfer = awaitingTransfer(booking) ? booking : null;', 'this.awaitedTransfer = null;', 'перевод отметили, пока вкладка открыта'),
  M(PAGE, 'this.showBooking(this.awaitedTransfer);', 'return;', 'в срок API недоступен'),
  M(PAGE, 'if (!this.shownTransfer && !gone) this.deadlineTimer = setTimeout(() => void this.readAgain(), DEADLINE_CHECK_MS);', '', 'реквизиты убраны без ответа API'),
  M(PAGE, "const gone = ApiError.failureOf(error) === 'not_found';", 'const gone = false;', 'бронь, которой у API больше нет'),
  M(PAGE, 'if (read < this.answered) return;', '', 'ответ, пришедший позже нового'),
  M(API, 'if (Number.isFinite(serverTime)) this.clockOffsetMs = serverTime - Date.now();', '', 'часы устройства'),
  M('src/pages/[...locale]/booking/index.astro', '() => Date.now() + api.clockOffsetMs,', '() => Date.now(),', 'часы устройства'),
  M('src/pages/[...locale]/booking/index.astro', "minute: '2-digit', timeZoneName: 'short' };", "minute: '2-digit' };", 'страница не спрашивает почту, бронирует и ведёт к реквизитам'),
  M(PAGE, "due.textContent = actions.transfer.transfer_by ? this.moment(actions.transfer.transfer_by) : '';", "due.textContent = '';", 'страница не спрашивает почту, бронирует и ведёт к реквизитам'),
  M('src/pages/[...locale]/booking/index.astro', '@media (max-width:520px){.transfer{grid-template-columns:1fr;gap:2px}.transfer dd+dt{margin-top:10px}}', '', 'на телефоне счёт и номер брони не рассыпаются по буквам'),
  M(FORM, 'pattern="[^@\\s]+@[^@\\s]+\\.[^@\\s]+" ', '', 'почта без домена для платёжного сервиса'),
  // A language whose card buttons leave out a currency it sells in must not build: without the
  // guard the dialog would quietly stop selling in it, and the tests would catch that instead.
  M(CLIENT_TEXT, "    { currency: 'EUR', button: (price) => `Зарубежной картой — ${price} →` },", '', 'анкета уходит в API', 'BROKEN (exit 1)'),
  // The dialog's build check stops a language whose cards and catalog disagree, either way.
  M('src/site.config.ts', 'return [catalog.currency[locale], ...(also[locale] ?? [])];', 'return [catalog.currency[locale]];', 'российская карта платит в рублях', 'BROKEN (exit 1)'),
  M('src/site.config.ts', 'return [catalog.currency[locale], ...(also[locale] ?? [])];', "return [catalog.currency[locale], ...(also[locale] ?? []), ...(locale === 'en' ? ['RUB'] : [])];", 'оплата на английском', 'BROKEN (exit 1)'),
  M(FORM, '{buttonCurrencies.map((currency) => (', '{buttonCurrencies.slice(1).map((currency) => (', 'российская карта платит в рублях'),
  // A currency twice in the catalog (which the API's validator refuses) would pass a count alone.
  M('src/site.config.ts', 'return [catalog.currency[locale], ...(also[locale] ?? [])];', "return [catalog.currency[locale], ...(locale === 'ru' ? [catalog.currency[locale]] : (also[locale] ?? []))];", 'российская карта платит в рублях', 'BROKEN (exit 1)'),
  M('src/site.config.ts', '(catalog.paid_by_transfer as string[]).includes(catalog.currency[locale]);', 'false;', 'страница не спрашивает почту'),
  M(CLIENT_TEXT, "Сумма засчитается в «Фундамент», если вы его закажете.'", "'", 'формат foundation: к оплате'),
  M(RU, '<a href="${offer}" target="_blank">оферту</a>', '<a href="#" target="_blank">оферту</a>', 'юридические страницы [ru] согласие на странице оплаты'),
  // What is told of a visit, and what is not.
  M(SENDER, "cookieless_mode: 'always',", '', 'открытая страница посчитана'),
  M(SENDER, 'if (origin !== window.location.origin) return `${origin}/`;', '', 'открытая страница посчитана'),
  M(SENDER, ".filter(([name]) => name.startsWith('utm_'))", '', 'страница брони говорит статус, но не номер брони'),
  M(SENDER, "for (const name of ['$current_url', '$referrer']) {", "for (const name of ['$current_url']) {", 'страница брони говорит статус, но не номер брони'),
  M(SENDER, 'name in OURS || THEIRS.has(name)', 'true', 'открытая страница посчитана'),
  M(SENDER, 'at && { timestamp: at }', '{ timestamp: at ?? new Date() }', 'прочитанный раздел посчитан'),
  M(STATISTICS, 'window.location.hostname === posthog.countedOn && ', '', 'вне ritis.dev никто не считается'),
  M(STATISTICS, ' && !this.refused;', ';', 'отказ на странице конфиденциальности'),
  M(STATISTICS, "if (refused) localStorage.setItem(REFUSED, 'off');", 'if (refused) return;', 'отказ на странице конфиденциальности'),
  M(STATISTICS, 'globalPrivacyControl === true || ', '', 'браузер просит не отслеживать (Global Privacy Control)'),
  M(STATISTICS, " || navigator.doNotTrack === '1'", '', 'браузер просит не отслеживать (Do Not Track)'),
  M(READING, 'Math.min(now, this.stirred + IDLE_MS)', 'now', 'прочитанный раздел посчитан'),
  M(VISIT, "if (link.protocol === 'mailto:')", 'if (true)', 'уход по ссылке посчитан'),
  M(TRAIL, 'this.lastField = field;', '', 'брошенная анкета'),
  // The legal pages.
  M('src/components/Footer.astro', "<a href={localized(locale, '/refund/')}>{t.refund}</a>", '<a href="#">{t.refund}</a>', 'юридические страницы [ru] ссылка «Возврат» в подвале'),
  M(RU_OFFER, '<RefundTerms />', '<ol class="refund"><li>Иначе.</li></ol>', 'юридические страницы [ru] условия возврата в оферте и на своей странице'),
  M(RU_OFFER, '<dt>Технический старт — {prices.start}</dt>', '<dt>Технический старт — {prices.launch}</dt>', 'юридические страницы [ru] в оферте у каждого формата своя цена'),
  M(RU_OFFER, '<a href="/refund/">условия возврата</a>', '<a href="/refnd/">условия возврата</a>', 'внутренние ссылки ведут на существующие страницы'),
  M(RU_OFFER, '<h2 id="refund">', '<h2>', 'внутренние ссылки ведут на существующие страницы'),
  // What each failure of the API turns into.
  M(ASK, "if (status === 422 && Array.isArray(detail)) return 'invalid';", "if (false) return 'invalid';", 'API не принял анкету'),
  M(ASK, "['payment_provider_unavailable', 'provider_down'],", '', 'сбой платёжного сервиса'),
  M(ASK, "if (status === 429) return 'rate_limited';", '', 'слишком много запросов'),
  M(ASK, "new ApiError(timedOut ? 'timeout' : 'network');", "new ApiError('server');", 'нет связи с сервером'),
  M(ASK, "new ApiError(timedOut ? 'timeout' : 'network');", "new ApiError('network');", 'API молчит'),
  M(ASK, "if (typeof detail === 'string')", "if (status === 404) return 'not_found'; if (typeof detail === 'string')", 'по адресу API ничего нет'),
  M(API, "if (!isBookingView(body)) throw new ApiError('server');", '', 'API ответил непонятно'),
  M(API, '(PAYMENTS as readonly unknown[]).includes(view.payment) &&', '', 'API ответил без способа оплаты'),
  // The booking page.
  M(PAGE, 'if (!id || !BOOKING_ID.test(id)) {', 'if (!id) {', 'ссылка без брони не ходит в API'),
  M(PAGE, 'attempt <= this.poll.attempts', 'attempt < this.poll.attempts', 'опрос не бесконечный'),
  M(PAGE, "booking.status === 'awaiting_payment' && !booking.can_retry_payment;", "booking.status === 'awaiting_payment';", 'оплату не удалось открыть: страница не ждёт впустую'),
  M(PAGE, 'this.show(this.text.stillWaiting, { resume: waiting.checkout_url });', 'this.show(this.text.stillWaiting);', 'опрос не бесконечный'),
  M(PAGE, 'else this.show(this.text.paymentNotSeen);', 'else this.show(this.text.stillWaiting);', 'об оплате сообщили, а списания не видно'),
  M(PAGE, "if (failure === 'not_found') return;", 'return;', 'временный сбой связи не останавливает опрос'),
  M(PAGE, "if (failure === 'not_found') return;", 'if (false) return;', 'бронь, которой нет у API: больше не спрашивает'),
  M(PAGE, 'retry: booking.can_retry_payment,', 'retry: true,', 'оплачено'),
  M(PAGE, 'resume: inFlight(booking) ? booking.checkout_url : null,', 'resume: null,', 'оплата открыта: можно вернуться к ней'),
  // A booking paid by bank transfer: the account and the reference, and no asking again.
  M(PAGE, 'if (awaitingTransfer(booking)) {', 'if (false) {', 'страница не спрашивает почту, бронирует и ведёт к реквизитам'),
  M(PAGE, "booking.payment === 'card' && booking.status === 'awaiting_payment' && !booking.can_retry_payment;", "booking.status === 'awaiting_payment' && !booking.can_retry_payment;", 'пока ждёт перевод, страница не спрашивает API снова'),
  M(PAGE, 'details.hidden = !actions.transfer;', 'details.hidden = false;', 'перевод отмечен: бронь оплачена, реквизиты не показаны'),
  M(PAGE, 'reference.textContent = actions.transfer.id;', "reference.textContent = '';", 'страница не спрашивает почту, бронирует и ведёт к реквизитам'),
  M(PAGE, 'this.money(actions.transfer.amount_minor, actions.transfer.currency)', "this.money(actions.transfer.amount_minor, 'EUR')", 'страница не спрашивает почту, бронирует и ведёт к реквизитам'),
  M(PAGE, 'this.view.retry.hidden = !actions.retry;', 'this.view.retry.hidden = true;', 'Оплата не прошла: «Оплатить снова»'),
  M(PAGE, "if (failure === 'conflict') return this.watch(id);", 'if (false) return this.watch(id);', '«Оплатить снова», а бронь тем временем оплачена'),
  M(PAGE, "{ retry: failure !== 'not_found' });", '{});', '«Оплатить снова», а платёжный сервис не отвечает'),
  M('src/pages/[...locale]/booking/index.astro', 'if (event.persisted) window.location.reload();', 'if (false) window.location.reload();', 'возврат со страницы оплаты кнопкой «Назад» страница брони'),
  // Shared pieces the booking flow relies on.
  M('src/styles/base.css', '[hidden]{display:none!important}', '', 'оплата на проверке'),
  M('src/sections/Offers.astro', '{t.paymentNote}', '{t.paymentNote} Visa, Mastercard', 'обещает только те способы оплаты'),
  M('src/components/Header.astro', '<a href={`${home}#help`}>', '<a href="#help">', 'шапка ведёт на разделы главной'),
  // Languages: each page speaks its own, and links keep to it.
  M(LOCALES, "locale === DEFAULT_LOCALE ? path : `/${locale}${path}`;", 'path;', 'внутренние ссылки ведут на существующие страницы'),
  M(LOCALES, String.raw`return pathname.replace(/^\/[^/]+/, '') || '/';`, 'return pathname;', 'переключатель языка ведёт на ту же страницу'),
  M(HEADER, 'link.href = link.pathname + window.location.search + window.location.hash;', 'link.href = link.pathname;', 'переключатель языка ведёт на ту же страницу'),
  M(HEADER, "for (const a of document.querySelectorAll('[data-lang-switch]')) a.href = a.pathname + location.search + location.hash;", '', 'переключатель языка сохраняет параметры, даже пока скрипты'),
  M(HEADER, "aria-current={l === locale ? 'page' : undefined}", 'aria-current={undefined}', 'переключатель языка отмечает текущий язык'),
  M(HEADER, '.langs{display:flex;', '.langs{display:flex;flex-direction:column;', 'шапка на ширине'),
  M(HEADER, ':lang(ka) :is(.btn,.nav-links a){font-stretch:62.5%}', '', '[ka] шапка на ширине'),
  M(HEADER, '  :lang(ka) .nav-links{gap:16px}', '', '[ka] шапка на ширине 1241'),
  M(HEADER, '  :lang(ka) .name{font-size:17px}', '', '[ka] шапка на ширине 641'),
  M(HEADER, '  :lang(ka) .langs a{padding-inline:3px}', '', '[ka] шапка на ширине 360'),
  M(HEADER, 'href={links.veritas}', 'href={links.github}', '[ru] ссылка на Veritas в шапке'),
  M(VERITAS_NAME, '  .sign{display:block;width:24px;height:24px}', '', '[ru] ссылка на Veritas в шапке видна на ширине 320'),
  M(VERITAS_NAME, '.sign{display:none}', '', '[ka] шапка на ширине 641'),
  M(OFFERS, '.packages h3{min-height:2.5em}', '.packages h3{min-height:2.5em;white-space:nowrap;font-size:30px}', '[ru] на ширине 390 текст'),
  M(OFFERS, '<h3>{start.title}</h3>', '', 'цена стоит сразу под названием'),
  M(OFFERS, '.start .price{margin-top:14px}', '.start .price{margin:14px 0 0 40px}', 'цена стоит сразу под названием'),
  M(MODELS, '.idea{margin-top:20px;', '.idea{position:sticky;top:100px;margin-top:20px;', 'на ширине 1440 при прокрутке'),
  M('src/styles/tokens.css', '--measure:33em', '--measure:60em', 'на ширине 1440 строка не длиннее'),
  M(BASE, '<html lang={locale}>', '<html lang="ru">', 'страницы [en] /en/: объявляет свой язык'),
  M(BASE, "window.ritisEarlyBooking = trigger.getAttribute('data-book') || 'undecided';", '', 'кнопка брони, нажатая до загрузки скриптов'),
  M(BASE, 'hreflang={l} href={alternate(l)}', 'hreflang={l} href={alternate(DEFAULT_LOCALE)}', 'каждая страница называет поисковикам себя'),
  M(CLIENT_TEXT, 'return isLocale(lang) ? lang : DEFAULT_LOCALE;', 'return DEFAULT_LOCALE;', 'оплата на английском страница говорит'),
  M(FORM, "booking.checkout_url ?? `${localized(locale, '/booking/')}?id=", 'booking.checkout_url ?? `/booking/?id=', 'оплата на английском без открытой оплаты'),
  M('src/site.config.ts', "return others.length ? `(${others.join(', ')})` : '';", "return others.join(', ');", '[ru] цены из каталога'),
  M('src/site.config.ts', "formats[format].from_minor ?? booked(format)", "booked(format)", '[ru] цены из каталога'),
  M('src/sections/Faq.astro', 'prices: shownPricesIn(locale)', 'prices: pricesIn(locale)', 'и в тексте цена в евро', 'BROKEN (exit 1)'),
  M('src/sections/Offers.astro', 't.noteHtml(shownPricesIn(locale))', 't.noteHtml(prices)', 'и в тексте цена в евро'),
  M('src/site.config.ts', 'en: { amount: (n, sign) => `${sign}${n}`,', 'en: { amount: (n, sign) => `${n} ${sign}`,', '[en] цены из каталога'),
  M('src/site.config.ts', 'currency = catalog.currency[locale]): string {', 'currency = catalog.currency.ru): string {', '[ka] цены из каталога'),
  M('src/legal/index.ts', 'en: { Offer: EnOffer, Refund: EnRefund, Privacy: EnPrivacy, Details: EnDetails },', 'en: ru,', 'страницы [en] /en/offer/: объявляет свой язык'),
  M(BASE, 'let theme = root.dataset.chosen;', 'let theme;', 'с закрытым хранилищем тема'),
  M(BASE, '  .mbar{position:static}', '', 'на низком экране панели'),
  M(HEADER, '  .nav{position:static}', '', 'на низком экране панели'),
  M('src/sections/Hero.astro', 'height:min(100%,var(--tall))', 'height:100%', 'фото не растёт вместе с текстом'),
  M(BASE, "system.addEventListener('change', follow);", '', 'система сменила тему при открытой'),
  M(BASE, "if (theme !== 'light' && theme !== 'dark') theme = system.matches ? 'dark' : 'light';", "theme ??= 'dark';", 'тема без выбора — как в системе: light'),
  M(BASE, "try { theme ??= localStorage.getItem('ritis-theme'); } catch (_) {}", "try { theme ??= localStorage.getItem('ritis-theme'); } catch (_) { theme = 'light'; }", 'с закрытым хранилищем тема'),
  M(BASE, "theme ??= localStorage.getItem('ritis-theme');", '', 'сохранённая тёмная тема сильнее светлой системы'),
  // What catches the eye.
  M('src/i18n/en.ts', '<mark>Within 5 working days</mark>', 'Within 5 working days', 'главная мысль раздела отмечена'),
  M('src/styles/tokens.css', '--tint:#E0B040; --marker:#6B5523;', '--tint:#E0B040; --marker:#E6BE5C;', '[dark] Veritas не сливается'),
  M('src/sections/Veritas.astro', '.veritas{--bg:#E9EDEF;', '.veritas{--bg:#14181B;', '[dark] Veritas не сливается'),
  // The tab's icon.
  M(BASE, '<link rel="icon" href="/favicon.svg" type="image/svg+xml">', '', '[ru] значок вкладки'),
  M(ICON, 'head.writeUInt32LE(offset, entry + 12);', 'head.writeUInt32LE(0, entry + 12);', '[ru] значок вкладки'),
  M(ICON, '.flatten({ background: MUSTARD })', '', 'значок для iPhone'),
  // Hosting: the pages' «no-cache» stays off the API, whose own header is «no-store».
  M('../firebase.json', '"regex": "^/(?:[^a.][^.]*|a(?:[^p.][^.]*)?|ap(?:[^i.][^.]*)?|api(?:[^/.][^.]*)?)?$",', '"regex": "^[^.]*$",', 'правило «no-cache» для страниц'),
  // Search engines: a booking's page is not for them, and each page tells its other languages.
  M('src/pages/[...locale]/booking/index.astro', ' unlisted>', '>', 'в карте сайта все страницы'),
  M('src/pages/sitemap.xml.ts', "'/details/'", '', 'в карте сайта все страницы'),
  M(BASE, '<link rel="canonical" href={alternate(locale)}>', '<link rel="canonical" href={alternate(DEFAULT_LOCALE)}>', 'каждая страница называет свой адрес'),
  M(BASE, 'hreflang={l} href={alternate(l)}>)}', 'hreflang={l} href={alternate(locale)}>)}', 'каждая страница называет свой адрес'),
  M('../firebase.json', '{ "key": "X-Content-Type-Options", "value": "nosniff" },', '{ "key": "X-Robots-Tag", "value": "noindex" },', 'поисковикам закрыт только API'),
  M('public/robots.txt', 'Disallow: /api/', 'Disallow: /', 'поисковикам закрыт только API'),
  // Proves the broken-script path: this one must not count as caught.
  M(FORM, "byId('pay-fields', HTMLFieldSetElement)", "byId('no-such-id', HTMLFieldSetElement)", 'анкета уходит в API', 'BROKEN (script)'),
];

function restoreInterruptedRun() {
  if (!existsSync(BACKUP)) return;
  const { path, original } = JSON.parse(readFileSync(BACKUP, 'utf8'));
  writeFileSync(path, Buffer.from(original, 'base64'));
  unlinkSync(BACKUP);
  console.log(`restored ${path}, left mutated by an interrupted run`);
}

const escape = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/** Run the tests whose full titles start with one of the given prefixes; a fresh build each time. */
function run(titles) {
  const grep = titles.map((title) => `(^| )${escape(title)}`).join('|');
  const done = spawnSync(process.execPath, [PLAYWRIGHT, 'test', '--grep', grep, '--reporter=line'], {
    cwd: root,
    encoding: 'utf8',
  });
  const output = `${done.stdout}${done.stderr}`;
  const count = (word) => Number(output.match(new RegExp(`(\\d+) ${word}`))?.[1] ?? 0);
  return {
    code: done.status,
    failed: count('failed'),
    passed: count('passed'),
    // Set by the guard in tests/e2e/fixtures.ts: the mutant broke a page script, and the tests
    // failed for that rather than for the rule they check.
    scriptBroken: output.includes('uncaught error in a page script'),
  };
}

function verdict({ code, failed, scriptBroken }) {
  if (scriptBroken) return 'BROKEN (script)';
  if (code === 1 && failed > 0) return 'caught';
  if (code === 0) return 'SURVIVED';
  return `BROKEN (exit ${code})`;
}

/** `--shard I/N`: every N-th mutation from the I-th, counting from 0, so that N machines share the work. */
function shard(args) {
  if (!args.length) return { place: 0, total: 1 };
  const [, place, total] = (args.length === 2 && args[0] === '--shard' && /^(\d+)\/(\d+)$/.exec(args[1])) || [];
  if (!(Number(place) < Number(total))) throw new Error('usage: check-mutations.mjs [--shard I/N], I from 0 to N - 1');
  return { place: Number(place), total: Number(total) };
}

function main() {
  restoreInterruptedRun();
  const stale = MUTATIONS.filter((mutation) => !mutation.applies());
  for (const { file, original } of stale) console.log(`${file}: fragment not found exactly once: ${original}`);
  if (stale.length) return 1;
  const { place, total } = shard(process.argv.slice(2));
  if (place === 0) {
    const named = run([...new Set(MUTATIONS.map((m) => m.caughtBy))]);
    if (named.code !== 0 || named.passed === 0) {
      console.log('the named tests are not green without mutations; fix that first');
      return 1;
    }
  }
  const mine = [...MUTATIONS.entries()].filter(([index]) => index % total === place);
  let wrong = 0;
  mine.forEach(([index, mutation]) => {
    const original = mutation.apply();
    let outcome;
    try {
      outcome = verdict(run([mutation.caughtBy]));
    } finally {
      mutation.restore(original);
    }
    const note = outcome === mutation.expected ? '' : `  <- expected ${mutation.expected}`;
    if (note) wrong += 1;
    console.log(`${String(index + 1).padStart(2)} ${outcome.padEnd(15)} ${mutation.file}: ${mutation.caughtBy}${note}`);
  });
  console.log(`${mine.length - wrong}/${mine.length} as expected`);
  return wrong ? 1 : 0;
}

process.exitCode = main();
