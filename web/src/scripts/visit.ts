import { all, partOf } from './dom';
import type { Tell } from './happened';
import { Reading } from './reading';

/** Tells of a visit to any page: that it was opened, what was read, which links were followed. */
export function follow(tell: Tell): void {
  const now = () => performance.now();
  const reading = new Reading();
  let before: string | null = null; // the part in the middle of the screen
  const tellOfReading = () => {
    for (const read of reading.take(now())) tell('section_read', read);
  };

  tell('$pageview', {});
  // Back from another page the browser may show this one as it was left: it is opened anew.
  window.addEventListener('pageshow', (event) => {
    if (event.persisted) tell('$pageview', {});
  });
  window.addEventListener('pagehide', () => {
    tellOfReading();
    tell('$pageleave', {});
  });
  // On a phone a tab may be closed later with no word of it: what was read is told as it is hidden.
  document.addEventListener('visibilitychange', () => {
    reading.look(document.visibilityState === 'visible' ? before : null, now());
    if (document.visibilityState === 'hidden') tellOfReading();
  });

  // A line across the middle of the screen: one part crosses it at a time.
  const middle = new IntersectionObserver(
    (entries) => {
      for (const { target, isIntersecting } of entries) {
        const part = partOf(target);
        if (isIntersecting) before = part;
        else if (before === part) before = null;
      }
      if (document.visibilityState === 'visible') reading.look(before, now());
    },
    { rootMargin: '-50% 0px -50% 0px' },
  );
  for (const part of all('main [data-part]')) middle.observe(part);
  for (const sign of ['scroll', 'pointermove', 'pointerdown', 'keydown']) {
    document.addEventListener(sign, () => reading.stir(now()), { passive: true });
  }

  const followed = (event: MouseEvent) => {
    const link = event.target instanceof Element ? event.target.closest<HTMLAnchorElement>('a[href]') : null;
    if (!link || (event.type === 'auxclick' && event.button !== 1)) return;
    if (link.protocol === 'mailto:') tell('link_followed', { to: 'email', part: partOf(link) });
    else if (link.origin !== window.location.origin) tell('link_followed', { to: link.hostname, part: partOf(link) });
  };
  document.addEventListener('click', followed);
  document.addEventListener('auxclick', followed); // the middle button: in a new tab
}
