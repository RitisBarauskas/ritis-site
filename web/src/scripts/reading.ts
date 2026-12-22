/** Someone who has not moved for this long has left the page open and is not reading it. */
const IDLE_MS = 60_000;

/** How long each part of a page was read. Times are in ms, by one clock that never goes back. */
export class Reading {
  private readonly read = new Map<string, number>();
  private part: string | null = null;
  private since = 0;
  private stirred = 0;

  /** The reader came to a part; null: they look at none, or at another tab. */
  look(part: string | null, now: number): void {
    this.settle(now);
    this.part = part;
    this.stirred = now;
  }

  /** They scrolled, moved or typed: they are here. */
  stir(now: number): void {
    this.settle(now);
    this.stirred = now;
  }

  /** What was read since this was last asked, in whole seconds; what is less waits for the next time. */
  take(now: number): { part: string; seconds: number }[] {
    this.settle(now);
    const taken = [];
    for (const [part, ms] of this.read) {
      const seconds = Math.floor(ms / 1000);
      if (seconds === 0) continue;
      this.read.set(part, ms - seconds * 1000);
      taken.push({ part, seconds });
    }
    return taken;
  }

  private settle(now: number): void {
    const until = Math.min(now, this.stirred + IDLE_MS);
    if (this.part && until > this.since) this.read.set(this.part, (this.read.get(this.part) ?? 0) + until - this.since);
    this.since = now;
  }
}
