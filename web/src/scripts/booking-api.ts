/** The booking API as the browser sees it (api/src/ritis_api/http): no personal data comes back. */
import type { Locale } from '../i18n/locales';
import { ApiError, ask } from './api';

const STATUSES = ['awaiting_payment', 'paid', 'declined', 'expired', 'refunded', 'needs_review'] as const;

export type BookingStatus = (typeof STATUSES)[number];

/** By card at the provider's checkout, or by bank transfer to the owner's account. */
const PAYMENTS = ['card', 'transfer'] as const;

export interface BookingView {
  id: string;
  status: BookingStatus;
  format: string;
  amount_minor: number;
  currency: string;
  payment: (typeof PAYMENTS)[number];
  /** When a transfer must arrive by (ISO 8601); null for a card. */
  transfer_by: string | null;
  checkout_url: string | null;
  can_retry_payment: boolean;
}

export interface BookingRequest {
  format: string;
  name: string;
  contact: string;
  /** Where the card payment's receipt goes; none for a booking paid by transfer. */
  email: string | null;
  /** The currency picked at payment; the language's own when there is no choice. */
  currency: string;
  consent: boolean;
  start_immediately: boolean;
  /** The page's language: the offer the customer read, the checkout and the way back follow it. */
  language: Locale;
  website: string; // honeypot: stays empty for people
}

export class BookingApi {
  /**
   * How far the API's clock is ahead of the device's, in ms, from the last answer's Date header
   * (to the second): 0 until an answer carries one. A device clock set wrong must not decide
   * whether a deadline the API set has passed.
   */
  clockOffsetMs = 0;

  constructor(private readonly base = '/api/bookings') {}

  create(request: BookingRequest, idempotencyKey: string): Promise<BookingView> {
    return this.send(this.base, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Idempotency-Key': idempotencyKey },
      body: JSON.stringify(request),
    });
  }

  status(id: string): Promise<BookingView> {
    return this.send(`${this.base}/${encodeURIComponent(id)}`, { method: 'GET' });
  }

  payAgain(id: string): Promise<BookingView> {
    return this.send(`${this.base}/${encodeURIComponent(id)}/payments`, { method: 'POST' });
  }

  private async send(url: string, init: RequestInit): Promise<BookingView> {
    const { body, headers } = await ask(url, init);
    const serverTime = Date.parse(headers.get('Date') ?? '');
    if (Number.isFinite(serverTime)) this.clockOffsetMs = serverTime - Date.now();
    if (!isBookingView(body)) throw new ApiError('server');
    return body;
  }
}

function isBookingView(body: unknown): body is BookingView {
  const view = body as Partial<BookingView> | null;
  return (
    typeof view?.id === 'string' &&
    (STATUSES as readonly unknown[]).includes(view.status) &&
    (PAYMENTS as readonly unknown[]).includes(view.payment) &&
    typeof view.amount_minor === 'number' &&
    typeof view.currency === 'string' &&
    (view.transfer_by === null || typeof view.transfer_by === 'string') &&
    (view.checkout_url === null || typeof view.checkout_url === 'string') &&
    typeof view.can_retry_payment === 'boolean'
  );
}
