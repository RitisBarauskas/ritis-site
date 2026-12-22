// What search engines are told: which pages to read, and which of them is the same one in another
// language. Read from the build itself, web/dist; no browser is needed, so this uses Playwright's
// own test, not the page guard of ./fixtures.
import { readdirSync, readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';

const ROOT = new URL('../../../', import.meta.url);
const DIST = new URL('web/dist/', ROOT);
const SITE = 'https://ritis.dev';
const LANGUAGES = ['ru', 'ka', 'en'];

interface Page {
  address: string;
  html: string;
  unlisted: boolean;
}

/** Read in a test, not as this file loads: the build may still be running then. */
const builtPages = (): Page[] =>
  readdirSync(DIST, { recursive: true, encoding: 'utf8' })
    .map((file) => file.replaceAll('\\', '/'))
    .filter((file) => file === 'index.html' || file.endsWith('/index.html'))
    .map((file) => {
      const html = readFileSync(new URL(file, DIST), 'utf8');
      return {
        address: `${SITE}/${file.slice(0, -'index.html'.length)}`,
        html,
        unlisted: /<meta name="robots" content="noindex"/.test(html),
      };
    });

const link = (html: string, attributes: string) => html.match(new RegExp(`<link ${attributes} href="([^"]+)"`))?.[1];

test('в карте сайта все страницы, кроме страниц брони и оплаты', () => {
  const built = builtPages();
  const unlisted = built.filter((page) => page.unlisted).map((page) => page.address);
  expect(unlisted.sort()).toEqual(['', 'en/', 'ka/'].flatMap((language) => [`${SITE}/${language}booking/`, `${SITE}/${language}pay/`]).sort());

  const map = readFileSync(new URL('sitemap.xml', DIST), 'utf8');
  const listed = [...map.matchAll(/<loc>([^<]+)<\/loc>/g)].map(([, address]) => address);
  const open = built.filter((page) => !page.unlisted).map((page) => page.address);
  expect(open).toContain(`${SITE}/`);
  expect(listed.sort()).toEqual(open.sort());
});

test('каждая страница называет свой адрес и себя на других языках', () => {
  const built = builtPages();
  for (const { address, html } of built) {
    expect(link(html, 'rel="canonical"'), address).toBe(address);
    const versions = LANGUAGES.map((language) => link(html, `rel="alternate" hreflang="${language}"`));
    // Search engines drop the link between versions unless each names all of them, itself too.
    expect(versions, address).toContain(address);
    for (const version of versions) expect(built.map((page) => page.address), address).toContain(version);
    expect(link(html, 'rel="alternate" hreflang="x-default"'), address).toBe(versions[0]);
  }
});

test('поисковикам закрыт только API', () => {
  const robots = readFileSync(new URL('robots.txt', DIST), 'utf8');
  expect(robots.match(/^Disallow:.*$/gm)).toEqual(['Disallow: /api/']);
  expect(robots).toContain(`Sitemap: ${SITE}/sitemap.xml`);
  // A header would close a page that says nothing of it itself.
  expect(readFileSync(new URL('firebase.json', ROOT), 'utf8')).not.toContain('X-Robots-Tag');
});
