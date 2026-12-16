// The tab's icon: the look of the first screen's photograph, one eye narrowed and a brow up. One
// drawing, src/assets/icon.svg, gives every form of it, so they cannot come apart.
import type { APIRoute, GetStaticPaths } from 'astro';
import sharp from 'sharp';
import drawing from '../assets/icon.svg?raw';

const SIDE = 32; // of the drawing
const MUSTARD = '#DBA92F'; // its background

const drawn = (side: number) => sharp(Buffer.from(drawing), { density: (72 * side) / SIDE }).resize(side);

/** An .ico of PNGs: what tools that know no SVG ask for, by this very address. */
async function ico(...sides: number[]): Promise<Buffer> {
  const images = await Promise.all(sides.map((side) => drawn(side).png().toBuffer()));
  const head = Buffer.alloc(6 + 16 * images.length);
  head.writeUInt16LE(1, 2); // an icon, not a cursor
  head.writeUInt16LE(images.length, 4);
  let offset = head.length;
  images.forEach((image, n) => {
    const entry = 6 + 16 * n;
    head.writeUInt8(sides[n], entry);
    head.writeUInt8(sides[n], entry + 1);
    head.writeUInt16LE(1, entry + 4); // planes
    head.writeUInt16LE(32, entry + 6); // bits per pixel
    head.writeUInt32LE(image.length, entry + 8);
    head.writeUInt32LE(offset, entry + 12);
    offset += image.length;
  });
  return Buffer.concat([head, ...images]);
}

const FORMS: Record<string, () => Promise<Buffer>> = {
  'favicon.svg': async () => Buffer.from(drawing),
  'favicon.ico': () => ico(16, 32, 48),
  // iOS rounds the corners itself, and shows a transparent one black.
  'apple-touch-icon.png': () => drawn(180).flatten({ background: MUSTARD }).png().toBuffer(),
};

export const getStaticPaths: GetStaticPaths = () => Object.keys(FORMS).map((icon) => ({ params: { icon } }));

export const GET: APIRoute = async ({ params }) => new Response(new Uint8Array(await FORMS[params.icon!]()));
