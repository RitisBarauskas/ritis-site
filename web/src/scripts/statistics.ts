import { posthog } from '../site.config';
import type { Tell } from './happened';

/** Takes an event to where they are counted; `at`: when it happened, if that was not now. */
export type Send = (event: string, about: object, at?: Date) => void;

const REFUSED = 'ritis-statistics';

/**
 * What visitors do, counted without cookies. Only on the site itself: its tests, a local copy and
 * Hosting's own addresses count nobody. What happens before the sender has loaded waits for it.
 */
export class Statistics {
  private waiting: Parameters<Send>[] = [];
  private send: Send | null = null;

  /** `connect` loads the sender, some 60 KB: only for those who are counted, after the page. */
  constructor(private readonly connect: () => Promise<Send>) {}

  readonly tell: Tell = (event, about) => {
    if (!this.counted) return;
    if (this.send) this.send(event, about);
    else this.waiting.push([event, about, new Date()]);
  };

  async start(): Promise<void> {
    if (!this.counted) return;
    try {
      this.send = await this.connect();
    } catch {
      return; // Blocked or out of reach: the page works the same.
    }
    for (const event of this.waiting.splice(0)) if (this.counted) this.send(...event);
  }

  /** The visitor's own choice, made on the privacy page. */
  get refused(): boolean {
    try {
      return localStorage.getItem(REFUSED) === 'off';
    } catch {
      return false;
    }
  }

  set refused(refused: boolean) {
    try {
      if (refused) localStorage.setItem(REFUSED, 'off');
      else localStorage.removeItem(REFUSED);
    } catch {
      // Storage can be blocked: the choice is not kept, and `refused` goes on saying so.
    }
  }

  private get counted(): boolean {
    return window.location.hostname === posthog.countedOn && !askedNotTo() && !this.refused;
  }
}

/** The browser itself asks not to be tracked. */
function askedNotTo(): boolean {
  const { globalPrivacyControl } = navigator as Navigator & { globalPrivacyControl?: boolean };
  return globalPrivacyControl === true || navigator.doNotTrack === '1';
}

export const statistics = new Statistics(async () => (await import('./statistics-sender')).connect());
