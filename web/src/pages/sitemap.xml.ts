// The pages search engines are asked to read, in every language. Which page is which in another
// language each page says itself (layouts/Base.astro).
import type { APIRoute } from 'astro';
import { LOCALES, localized } from '../i18n/locales';

/** Every page but the unlisted ones: a page added here or left out by mistake fails search.spec.ts. */
const PAGES = ['/', '/offer/', '/refund/', '/privacy/', '/details/'];

export const GET: APIRoute = ({ site }) => {
  const addresses = PAGES.flatMap((path) => LOCALES.map((locale) => new URL(localized(locale, path), site).href));
  const urls = addresses.map((address) => `<url><loc>${address}</loc></url>`).join('\n');
  const map = `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}\n</urlset>\n`;
  return new Response(map, { headers: { 'Content-Type': 'application/xml' } });
};
