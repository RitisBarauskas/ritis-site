import type { ClientText, Screen } from '../i18n/client';
import { BookingApi, BookingApiError, type BookingView, type Failure } from './booking-api';

/**
 * What the customer can do from a screen: pay again, go back to the checkout still open, or
 * transfer the money for a booking paid by bank transfer.
 */
interface Actions {
  retry?: boolean;
  resume?: string | null;
  transfer?: BookingView;
}

const BOOKING_ID = /^[0-9a-f]{32}$/;

/**
 * A card payment is still to be settled: a checkout is open or being opened, or the provider told
 * of a payment whose charge it has yet to show. A transfer takes days and is recorded by hand, so
 * asking again would not see it arrive.
 */
const inFlight = (booking: BookingView) =>
  booking.payment === 'card' && booking.status === 'awaiting_payment' && !booking.can_retry_payment;

const awaitingTransfer = (booking: BookingView) =>
  booking.payment === 'transfer' && booking.status === 'awaiting_payment';

/**
 * How long a transfer may still arrive, in ms at `now`: past it, money arriving goes back (the
 * offer, 6.2). Infinity when the API names no deadline.
 */
const transferTimeLeft = (booking: BookingView, now: number) =>
  booking.transfer_by === null ? Infinity : Date.parse(booking.transfer_by) - now;

/** A timer may not count the time a device sleeps: the deadline is looked at once a minute. */
const DEADLINE_CHECK_MS = 60_000;

interface PollPolicy {
  intervalMs: number;
  attempts: number;
}

/** The page a customer lands on after the checkout: shows where the booking stands. */
export class BookingStatusPage {
  /** The transfer whose account is on screen, until its deadline. */
  private shownTransfer: BookingView | null = null;
  /**
   * The API's last answer, while it shows a transfer awaited: read again at the deadline, when
   * the tab is seen again, and after a read that failed, so a decision made without the API is
   * never the last one.
   */
  private awaitedTransfer: BookingView | null = null;
  private toldOf: BookingView['status'] | null = null;
  /** Reads started, and the latest one whose answer is on screen: an older answer loses. */
  private reads = 0;
  private answered = 0;
  private deadlineTimer: ReturnType<typeof setTimeout> | undefined;

  constructor(
    private readonly view: {
      title: HTMLElement;
      text: HTMLElement;
      retry: HTMLButtonElement;
      resume: HTMLAnchorElement;
      /** The account to transfer to; the amount, the reference and the deadline are the booking's. */
      transfer: { details: HTMLElement; amount: HTMLElement; reference: HTMLElement; due: HTMLElement };
    },
    private readonly api: BookingApi,
    private readonly poll: PollPolicy,
    private readonly text: ClientText,
    private readonly money: (amountMinor: number, currency: string) => string,
    private readonly moment: (iso: string) => string,
    /** The time by the API's clock, not the device's: the deadline is the API's. */
    private readonly now: () => number,
    /** Told where the booking stands, each time that is news. */
    private readonly onStatus: (status: BookingView['status']) => void,
  ) {}

  async start(params: URLSearchParams): Promise<void> {
    const id = params.get('id');
    // A booking id is 32 hex digits; anything else is a broken link, not a question for the API.
    if (!id || !BOOKING_ID.test(id)) {
      this.showFailure('not_found');
      return;
    }
    this.view.retry.addEventListener('click', () => void this.payAgain(id));
    // A tab left open, or a device asleep: the deadline may have passed while nobody looked, the
    // transfer may have been recorded, and the device's clock may have been set right.
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') void this.readAgain();
    });
    await this.watch(id);
  }

  /** Show the booking, asking again while its payment is in flight or the API is out of reach. */
  private async watch(id: string): Promise<void> {
    let waiting: BookingView | null = null;
    for (let attempt = 1; attempt <= this.poll.attempts; attempt++) {
      if (attempt > 1) await sleep(this.poll.intervalMs);
      try {
        const booking = await this.api.status(id);
        this.showBooking(booking);
        waiting = inFlight(booking) ? booking : null;
        if (!waiting) return;
      } catch (error) {
        const failure = BookingApiError.failureOf(error);
        this.showFailure(failure);
        waiting = null;
        // A booking the API does not know will not appear; any other failure may pass.
        if (failure === 'not_found') return;
      }
    }
    if (!waiting) return;
    if (waiting.checkout_url) this.show(this.text.stillWaiting, { resume: waiting.checkout_url });
    // Nothing to go back to: most often the provider told of the payment and has yet to show it.
    else this.show(this.text.paymentNotSeen);
  }

  private async payAgain(id: string): Promise<void> {
    this.view.retry.disabled = true;
    try {
      const booking = await this.api.payAgain(id);
      if (booking.checkout_url) window.location.assign(booking.checkout_url);
      else this.showBooking(booking);
    } catch (error) {
      const failure = BookingApiError.failureOf(error);
      // The booking moved on meanwhile (paid in another tab, say): show where it stands now.
      if (failure === 'conflict') return this.watch(id);
      this.show({ title: this.text.notOpened.title, text: this.text.failures[failure] }, { retry: failure !== 'not_found' });
      this.view.retry.focus();
    }
  }

  private showBooking(booking: BookingView): void {
    if (booking.status !== this.toldOf) this.onStatus((this.toldOf = booking.status));
    this.awaitedTransfer = awaitingTransfer(booking) ? booking : null;
    if (awaitingTransfer(booking)) {
      const open = transferTimeLeft(booking, this.now()) > 0;
      return open ? this.show(this.text.awaitingTransfer, { transfer: booking }) : this.show(this.text.transferClosed);
    }
    const failedToOpen = booking.status === 'awaiting_payment' && booking.can_retry_payment;
    this.show(failedToOpen ? this.text.notOpened : this.text.screens[booking.status], {
      retry: booking.can_retry_payment,
      resume: inFlight(booking) ? booking.checkout_url : null,
    });
  }

  private showFailure(failure: Failure): void {
    const title = failure === 'not_found' ? this.text.notFoundTitle : this.text.checkFailedTitle;
    this.show({ title, text: this.text.failures[failure] });
  }

  /**
   * The account stays on screen only until the deadline. Past it by the clock as last measured,
   * the booking is read again before the page says the time has passed: the transfer may have
   * been recorded meanwhile, and the answer measures the API's clock afresh.
   */
  private watchDeadline(): void {
    clearTimeout(this.deadlineTimer);
    const shown = this.shownTransfer;
    if (!shown) return;
    const left = transferTimeLeft(shown, this.now());
    if (left <= 0) void this.readAgain();
    else if (Number.isFinite(left)) this.deadlineTimer = setTimeout(() => this.watchDeadline(), Math.min(left, DEADLINE_CHECK_MS));
  }

  private async readAgain(): Promise<void> {
    const awaited = this.awaitedTransfer;
    if (!awaited) return;
    const read = ++this.reads;
    let booking: BookingView;
    try {
      booking = await this.api.status(awaited.id);
    } catch (error) {
      // Out of reach: decide on the API's last answer, by the clock as last measured, and ask
      // again in a minute if that closed the screen. A booking the API no longer knows (deleted
      // after its retention) will not come back.
      if (!this.awaitedTransfer) return;
      this.showBooking(this.awaitedTransfer);
      const gone = BookingApiError.failureOf(error) === 'not_found';
      if (!this.shownTransfer && !gone) this.deadlineTimer = setTimeout(() => void this.readAgain(), DEADLINE_CHECK_MS);
      return;
    }
    if (read < this.answered) return;
    this.answered = read;
    this.showBooking(booking);
  }

  private show(screen: Screen, actions: Actions = {}): void {
    this.shownTransfer = actions.transfer ?? null;
    this.view.title.textContent = screen.title;
    this.view.text.textContent = screen.text;
    this.view.retry.hidden = !actions.retry;
    this.view.retry.disabled = false;
    this.view.resume.hidden = !actions.resume;
    if (actions.resume) this.view.resume.href = actions.resume;
    const { details, amount, reference, due } = this.view.transfer;
    details.hidden = !actions.transfer;
    if (actions.transfer) {
      amount.textContent = this.money(actions.transfer.amount_minor, actions.transfer.currency);
      reference.textContent = actions.transfer.id;
      due.textContent = actions.transfer.transfer_by ? this.moment(actions.transfer.transfer_by) : '';
    }
    this.watchDeadline();
  }
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
