import type { Tell } from './happened';

/** How far a visitor got in the meeting dialog. Fields are named, never what is in them. */
export class BookingTrail {
  private unfinished = false;
  private lastField = 'none';

  constructor(private readonly tell: Tell) {}

  opened(format: string, part: string): void {
    this.unfinished = true;
    this.lastField = 'none';
    this.tell('booking_opened', { format, part });
  }

  touched(field: string): void {
    this.lastField = field;
  }

  /** On its way: closing the dialog now is not giving up. */
  sending(): void {
    this.unfinished = false;
  }

  sent(format: string): void {
    this.tell('booking_sent', { format });
  }

  failed(reason: string): void {
    this.unfinished = true;
    this.tell('booking_failed', { reason });
  }

  left(format: string): void {
    if (!this.unfinished) return;
    this.unfinished = false;
    this.tell('booking_left', { format, last_field: this.lastField });
  }
}
