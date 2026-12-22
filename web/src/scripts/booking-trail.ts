import type { Tell } from './happened';

/** How far a visitor got in the booking dialog. Fields are named, never what is in them. */
export class BookingTrail {
  private open = false;
  private lastField = 'none';

  constructor(private readonly tell: Tell) {}

  opened(format: string, part: string): void {
    this.open = true;
    this.lastField = 'none';
    this.tell('booking_opened', { format, part });
  }

  touched(field: string): void {
    this.lastField = field;
  }

  sent(format: string, currency: string): void {
    this.tell('booking_sent', { format, currency });
  }

  failed(reason: string): void {
    this.tell('booking_failed', { reason });
  }

  /** On to the checkout: the page closes, and that is not leaving. */
  paying(format: string, currency: string): void {
    this.open = false;
    this.tell('checkout_opened', { format, currency });
  }

  left(format: string): void {
    if (!this.open) return;
    this.open = false;
    this.tell('booking_left', { format, last_field: this.lastField });
  }
}
