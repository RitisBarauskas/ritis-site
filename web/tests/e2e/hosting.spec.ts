// Firebase Hosting's header rules (firebase.json) do not apply under `astro preview`, so which
// paths the pages' «no-cache» rule reaches is checked against the rule itself. It must not reach
// /api: there it would replace the API's own «no-store», and a browser could keep a booking.
// Hosting reads the regex as RE2; the syntax it uses here means the same in JavaScript.
// No browser is needed, so this uses Playwright's own test, not the page guard of ./fixtures.
import { readdirSync, readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';

const ROOT = new URL('../../../', import.meta.url);

type HeaderRule = { regex?: string; headers: Array<{ key: string; value: string }> };
const rules: HeaderRule[] = JSON.parse(readFileSync(new URL('firebase.json', ROOT), 'utf8')).hosting.headers;
const pageRules = rules.filter((rule) => rule.headers.some((h) => h.key === 'Cache-Control' && h.value === 'no-cache'));

/** The address of every page the build makes: each index.html under web/dist. */
function pagePaths(): string[] {
  const dist = new URL('web/dist/', ROOT);
  return readdirSync(dist, { recursive: true, encoding: 'utf8' })
    .map((file) => file.replaceAll('\\', '/'))
    .filter((file) => file === 'index.html' || file.endsWith('/index.html'))
    .map((file) => `/${file.slice(0, -'index.html'.length)}`);
}

/** Every route of the API (api/src/ritis_api/http), as Hosting forwards it. */
const API_PATHS = [
  '/api/health',
  '/api/meetings',
  '/api/bookings',
  '/api/bookings/AbC123',
  '/api/payments/lava/notice',
  '/api/payments/lava/return',
  '/api/internal/sweep',
  '/api/internal/bookings/AbC123/transfer',
];

test('правило «no-cache» для страниц: все страницы да, /api нет', () => {
  expect(pageRules).toHaveLength(1);
  const pages = new RegExp(pageRules[0].regex ?? '');

  const built = pagePaths();
  expect(built).toContain('/');
  expect(built).toContain('/en/booking/');
  for (const path of built) expect(path, path).toMatch(pages);
  // Addresses that only start like /api are pages too.
  for (const path of ['/apple', '/ap', '/apis/']) expect(path, path).toMatch(pages);

  for (const path of API_PATHS) expect(path, path).not.toMatch(pages);
  // Files keep Hosting's own caching (or the /_astro rule).
  for (const path of ['/favicon.svg', '/_astro/app.js']) expect(path, path).not.toMatch(pages);
});
