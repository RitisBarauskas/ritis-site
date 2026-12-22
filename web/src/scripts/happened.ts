// What happens on a page, for whoever counts it. The forms tell of their steps here and
// knows nothing of the statistics: blockers of ads stop scripts by names like that one, and a
// script that imports a blocked one does not run either.
/** Everything the site counts: the event and what is said of it. Nothing a visitor types. */
export interface Told {
  $pageview: Record<string, never>;
  $pageleave: Record<string, never>;
  /** How long a part of the page stood before the reader's eyes. */
  section_read: { part: string; seconds: number };
  link_followed: { to: string; part: string };
  booking_opened: { format: string; part: string };
  /** The dialog closed with nothing sent; `last_field` is the name of the last one touched. */
  booking_left: { format: string; last_field: string };
  /** The owner has the request for a meeting. */
  booking_sent: { format: string };
  booking_failed: { reason: string };
  /** The payment page (/pay/), whose link the owner sends after the meeting. */
  checkout_opened: { format: string; currency: string };
  payment_failed: { reason: string };
  booking_shown: { status: string };
}

export type Tell = <E extends keyof Told>(event: E, about: Told[E]) => void;

const waiting: Parameters<Tell>[] = [];
let listener: Tell | null = null;

export const tell: Tell = (event, about) => {
  if (listener) listener(event, about);
  else waiting.push([event, about]);
};

/** From now on `heard` is told of everything, beginning with what has happened already. */
export function hear(heard: Tell): void {
  listener = heard;
  for (const [event, about] of waiting.splice(0)) heard(event, about);
}
